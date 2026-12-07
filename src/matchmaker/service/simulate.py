"""用虚拟用户走完整流程（PRD 9 到 12），检查不变量。

    python -m matchmaker.service.simulate --pool benchmarks/matching/pools/launch.json --days 14 --seed 20261206

内存数据库、假时钟，每 15 分钟调用一次 tick。个人 agent 的提取用一个确定性的脚本模型：主人被问到哪个字段，
就按虚拟用户的真相直接产出对应的修改指令（"不想说"产出拒绝回答）。回复、互聊和总结不用模型（固定文字）。
"""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from matchmaker.dialogue import check_display
from matchmaker.evaluate import hard_filter
from matchmaker.intake.state import IntakeState
from matchmaker.llm import FakeChatModel
from matchmaker.params import Params
from matchmaker.profile import Profile
from matchmaker.service import repo
from matchmaker.service.api import Models, Runtime, build_runtime
from matchmaker.service.clock import SHANGHAI, FakeClock, local_date, local_midnight
from matchmaker.service.dialogue_job import dialogue_state, displays_of, profiles_of
from matchmaker.service.flow import record_of
from matchmaker.service.lifecycle import Availability, Feedback, Slot, user_status
from matchmaker.service.scheduling import district_labels
from matchmaker.service.settings import Settings
from matchmaker.service.worker import tick
from matchmaker.synth import load_pool

START = datetime(2026, 12, 7, 8, 0, tzinfo=SHANGHAI)
STEP = timedelta(minutes=15)
EMPTY_OPS = '{"ops": []}'


class ScriptedExtractor:
    """提取模型：返回模拟器预先放好的指令，用过一次就清空。"""

    def __init__(self):
        self.next = EMPTY_OPS
        self.model = FakeChatModel(self._chat, name="sim-extract")

    def _chat(self, _messages) -> str:
        out, self.next = self.next, EMPTY_OPS
        return out


def _seed(rt: Runtime, pool: list[Profile], seed: int) -> dict[str, Profile]:
    """档案直接写成已入池用户；每人随机拿掉 2 个非必填事实，留给互聊去问。返回真相。"""
    fields = rt.dictionary.fields
    truth: dict[str, Profile] = {}
    with rt.session() as s:
        for n, p in enumerate(pool):
            truth[p.user_id] = p
            optional = sorted(k for k in p.facts if k in fields and not fields[k].required_for_pool and k != "nickname")
            drop = set(random.Random(f"{seed}:drop:{p.user_id}").sample(optional, min(2, len(optional))))
            seeded = p.model_copy(update={"status": "in_pool",
                                          "facts": {k: v for k, v in p.facts.items() if k not in drop}})
            # 真实用户走完入池对话后，这些"已经问过"的记录都在；直接写入的档案要补上，否则入池后一说话就被追问一遍
            prefs = [x.id for x in seeded.preferences]
            state = IntakeState(
                profile=seeded, stage="done", photo_count=1, ready_for_pool=True, texts_confirmed=True,
                notice_acked=True, readback_version=seeded.profile_version,
                probed=[x.id for x in seeded.preferences if x.strength == "hard"],
                tradeoffs_done=[[x, y] for i, x in enumerate(prefs) for y in prefs[i + 1:]],
                clarified_rules=[r.id for r in seeded.rules],
                explained_declines=[k for k, f in seeded.facts.items() if f.status == "declined"],
                asked_facts=[k for k, fd in fields.items() if fd.required_for_pool or fd.ask_at_intake])
            user = repo.create_user(s, f"139{n:08d}", START, user_id=p.user_id)
            repo.save_intake_state(s, user, state)
            user.status = "in_pool"
            user.waiting_since = local_date(START)
    return truth


class Simulation:
    def __init__(self, pool_path: Path, days: int, seed: int, params: Params | None = None):
        self.seed, self.days = seed, days
        self.clock = FakeClock(START)
        self.extractor = ScriptedExtractor()
        self._tmp = tempfile.TemporaryDirectory()
        settings = Settings(database_url="sqlite+pysqlite:///:memory:", photo_dir=Path(self._tmp.name),
                            signing_key=b"s" * 32)
        models = Models(extract=self.extractor.model, respond=FakeChatModel(lambda _: "好的。", name="sim-respond"))
        self.rt = build_runtime(settings, clock=self.clock, models=models, params=params or Params())
        self.params = self.rt.params
        self.truth = _seed(self.rt, load_pool(pool_path), seed)
        self.districts = district_labels(self.rt.dictionary)
        self.plans: dict[str, tuple[str, datetime]] = {}       # 行动键 → (做什么, 什么时候做)
        self.violations: list[str] = []
        self.checked_shown: set[str] = set()
        self.max_deciding = 0

    # ------------------------------------------------------------ 随机行动

    def _rng(self, key: str) -> random.Random:
        return random.Random(f"{self.seed}:{key}")

    def _plan(self, key: str, choices: list[tuple[float, str]], hours: tuple[float, float]) -> tuple[str, datetime]:
        if key not in self.plans:
            rng = self._rng(key)
            x, acc, action = rng.random(), 0.0, choices[-1][1]
            for p, a in choices:
                acc += p
                if x < acc:
                    action = a
                    break
            self.plans[key] = (action, self.clock.now() + timedelta(hours=rng.uniform(*hours)))
        return self.plans[key]

    def _due(self, key, choices, hours) -> str | None:
        action, when = self._plan(key, choices, hours)
        return action if self.clock.now() >= when else None

    def act(self) -> None:
        now = self.clock.now()
        self._answer_owners(now)
        self._answer_follow_ups(now)
        with self.rt.session() as s:
            active = [(m.id, record_of(m)) for m in repo.matches_with_status(
                s, "deciding", "scheduling", "plan_proposed", "awaiting_feedback")]
        for mid, rec in active:
            for uid in rec.users:
                try:
                    with self.rt.session() as s:
                        self._act_on_match(s, uid, mid, rec, now)
                except Exception as e:                              # noqa: BLE001  409 之类：状态刚变，下一轮再看
                    if type(e).__name__ not in ("NotYourTurn", "StaleMatch"):
                        raise

    def _answer_owners(self, now: datetime) -> None:
        with self.rt.session() as s:
            rows = [(r.id, r.user_id) for u in repo.all_users(s)
                    for r in repo.owner_questions_of_user(s, u.id, "asked")]
        for row_id, uid in rows:
            action = self._due(f"q:{row_id}", [(0.8, "answer"), (0.1, "decline"), (0.1, "ignore")], (0.5, 6))
            if action in (None, "ignore"):
                continue
            with self.rt.session() as s:
                user = repo.get_user(s, uid)
                goal = repo.load_intake_state(user).owner_question
                if goal is None or goal.question_id != row_id:
                    continue
                text, ops = self._reply(uid, goal.owner_kind, goal.field, action == "answer")
                self.extractor.next = json.dumps({"ops": ops}, ensure_ascii=False)
                self.rt.chat.send(s, uid, text, now)

    FOLLOW_UPS = frozenset({"readback", "confirm_items", "explain_decline", "visibility_notice", "confirm_visibility",
                            "confirm_texts", "pool_small"})

    def _answer_follow_ups(self, now: datetime) -> None:
        """回答完主人问题后，个人 agent 可能要复述、确认或说明拒绝的后果（入池后档案变了要重新确认）。
        虚拟用户过一会儿回一句"对"，和真实用户一样回到池子里。"""
        with self.rt.session() as s:
            waiting = []
            for u in repo.users_with_status(s, "onboarding"):
                st = repo.load_intake_state(u)
                if st.awaiting is not None and st.awaiting.kind in self.FOLLOW_UPS and st.owner_question is None:
                    waiting.append((u.id, len(st.transcript), st.awaiting.kind))
        for uid, turn, kind in waiting:
            if not self._due(f"r:{uid}:{turn}", [(1.0, "affirm")], (0.2, 3)):
                continue
            with self.rt.session() as s:
                if kind == "pool_small":                     # 人少的提醒：不放宽，接着等
                    self.extractor.next, text = EMPTY_OPS, "先不改了"
                else:
                    self.extractor.next, text = json.dumps({"ops": [{"kind": "signal", "name": "affirm"}]}), "对"
                self.rt.chat.send(s, uid, text, now)

    def _reply(self, uid: str, kind: str | None, field: str | None, answer: bool) -> tuple[str, list[dict]]:
        if kind == "permission":
            return ("可以", [{"kind": "signal", "name": "affirm"}]) if answer else \
                ("先别说", [{"kind": "signal", "name": "deny"}])
        fact = self.truth[uid].facts.get(field or "")
        value = fact.value if fact is not None and fact.status == "known" else self._invent(uid, field)
        if not answer or value is None:
            return "这个不想说", [{"kind": "decline_fact", "field": field}]
        text = f"{field}是{'、'.join(map(str, value)) if isinstance(value, list) else value}"
        return text, [{"kind": "set_fact", "field": field, "value": value, "quote": text}]

    def _invent(self, uid: str, field: str | None):
        """虚拟用户的档案里本来就没有这一项（池子没生成）：按字段字典随机给一个合法的真相，固定下来。"""
        fd = self.rt.dictionary.fields.get(field or "")
        if fd is None:
            return None
        rng = self._rng(f"truth:{uid}:{field}")
        kind = fd.type.value
        if kind == "bool":
            return rng.random() < 0.5
        if kind in ("enum", "ordered_enum", "district") and fd.options:
            return rng.choice(fd.options)
        if kind == "tags" and fd.options:
            return sorted(rng.sample(fd.options, min(2, len(fd.options))))
        if kind == "number" and fd.min is not None and fd.max is not None:
            return int(rng.uniform(fd.min, fd.max))
        return None

    def _act_on_match(self, s, uid: str, mid: str, rec, now: datetime) -> None:
        status = user_status(rec, uid)
        svc = self.rt.matches
        if status == "deciding":
            a = self._due(f"d:{mid}:{uid}", [(0.7, "yes"), (0.2, "no"), (0.1, "ignore")], (1, 24))
            if a in ("yes", "no"):
                svc.decide(s, uid, mid, a, "unsure" if a == "no" else None, None, now)
        elif status == "availability":
            key = f"a:{mid}:{uid}:{rec.schedule_round}"
            if self._due(key, [(1.0, "submit")], (1, 12)):
                svc.submit_availability(s, uid, mid, self._availability(key, now), now)
        elif status == "confirm_plan":
            a = self._due(f"p:{mid}:{uid}:{rec.schedule_round}", [(0.9, "accept"), (0.1, "reject")], (1, 12))
            if a:
                svc.answer_plan(s, uid, mid, a == "accept", now)
        elif status == "feedback":
            key = f"f:{mid}:{uid}:{rec.meet_date}"
            a = self._due(key, [(0.72, "met"), (0.18, "not_met"), (0.1, "ignore")], (1, 24))
            if a == "met":
                fb = Feedback(met="yes", meet_again=self._rng(key).random() < 0.5, as_described=True)
            elif a == "not_met":
                fb = Feedback(met="no")
            else:
                return
            svc.submit_feedback(s, uid, mid, fb, now)

    def _availability(self, key: str, now: datetime) -> Availability:
        rng = self._rng(key + ":slots")
        today = local_date(now)
        slots = [(today + timedelta(days=d), p) for d in range(1, 15) for p in ("morning", "afternoon", "evening")]
        chosen = sorted(rng.sample(slots, rng.randint(3, 6)))
        districts = rng.sample(self.districts, rng.randint(2, 4))
        return Availability(slots=[Slot(date=d, period=p) for d, p in chosen], districts=districts,
                            wechat_id=f"wx{rng.randrange(10**8):08d}")

    # ------------------------------------------------------------ 不变量

    def check(self, new_matches: list[str]) -> None:
        now = self.clock.now()
        p = self.params
        with self.rt.session() as s:
            slots: Counter[str] = Counter()
            deciding: Counter[str] = Counter()
            for m in [m for m in repo.all_matches(s) if m.status != "ended"]:
                rec = record_of(m)
                for u in rec.users:
                    if m.occupies_slot:
                        slots[u] += 1
                    if rec.status == "deciding" and rec.sides[u].decision == "deciding":
                        deciding[u] += 1
                self._check_stuck(m.id, rec, now)
                if rec.status == "deciding" and m.id not in self.checked_shown:
                    self.checked_shown.add(m.id)
                    self._check_display(s, m)
            for u, n in slots.items():
                if n > p.max_active_matches:
                    self.violations.append(f"{now}: {u} 占了 {n} 个名额")
            for u, n in deciding.items():
                if n > 1:
                    self.violations.append(f"{now}: {u} 同时有 {n} 个决定中的配对")
            self.max_deciding = max([self.max_deciding, *deciding.values()])
            for mid in new_matches:
                m = repo.get_match(s, mid)
                a, b = profiles_of(s, m)
                if not hard_filter(a, b, self.rt.dictionary, local_date(now)).passed:
                    self.violations.append(f"新配对 {mid} 没通过硬条件")

    def _check_display(self, s, m) -> None:
        state = dialogue_state(m)
        displays = displays_of(m)
        a, b = profiles_of(s, m)
        eng = self.rt.deps.dialogue_engine
        approved = {u: eng.approved_fields(state, u) for u in (a.user_id, b.user_id)}
        v = check_display(state, a, b, [displays[u] for u in (a.user_id, b.user_id)], self.rt.dictionary,
                          local_date(self.clock.now()), approved=approved)
        if v:
            self.violations.append(f"展示的配对 {m.id} 检查不通过：{[x.kind for x in v]}")

    def _check_stuck(self, mid: str, rec, now: datetime) -> None:
        p, grace = self.params, timedelta(hours=1)
        limit = None
        if rec.status in ("assigned", "dialogue"):
            limit = rec.stage_started_at + grace
        elif rec.status == "waiting_owner" and rec.owner_wait_started_at is not None:
            limit = rec.owner_wait_started_at + timedelta(hours=p.owner_answer_hours) + grace
        elif rec.status == "deciding":
            shown = [rec.sides[u].shown_at for u in rec.users if rec.sides[u].decision == "deciding"]
            limit = min(shown) + timedelta(hours=p.decision_hours) + grace if shown else None
        elif rec.status == "scheduling":
            limit = rec.stage_started_at + timedelta(hours=p.schedule_availability_hours) + grace
        elif rec.status == "plan_proposed":
            limit = rec.stage_started_at + timedelta(hours=p.schedule_confirm_hours) + grace
        elif rec.status == "arranged" and rec.meet_date is not None:
            limit = local_midnight(rec.meet_date + timedelta(days=1)) + grace
        elif rec.status == "awaiting_feedback":
            limit = rec.stage_started_at + timedelta(hours=p.feedback_answer_hours) + grace
        if limit is not None and now > limit:
            self.violations.append(f"{now}: 配对 {mid} 卡在 {rec.status}")

    def final_checks(self) -> dict[str, Any]:
        p = self.params
        with self.rt.session() as s:
            matches = repo.all_matches(s)
            outbox = repo.all_outbox(s)
            keys = [o.dedupe_key for o in outbox]
            if len(keys) != len(set(keys)):
                self.violations.append("发件箱有重复的 dedupe_key")
            by_match = defaultdict(list)
            for o in outbox:
                by_match[o.dedupe_key.split(":", 1)[0]].append(o.kind)
            pairs: dict[tuple[str, str], list] = defaultdict(list)
            funnel = Counter()
            results: Counter[str] = Counter()
            for m in matches:
                rec = record_of(m)
                pairs[(m.a_id, m.b_id)].append(m)
                shown = any(rec.sides[u].shown_at is not None for u in rec.users)
                funnel["matches"] += 1
                funnel["shown"] += int(shown)
                funnel["mutual_yes"] += int(all(rec.sides[u].decision == "yes" for u in rec.users))
                funnel["arranged"] += int(rec.meet_date is not None)
                funnel["met"] += int(rec.result == "met")
                if rec.status == "ended":
                    if rec.result is None:
                        self.violations.append(f"已结束的配对 {m.id} 没有结果")
                    results[rec.result or "none"] += 1
                    if not shown and by_match.get(m.id):
                        self.violations.append(f"展示前结束的配对 {m.id} 发过通知：{by_match[m.id]}")
                else:
                    results[f"active:{rec.status}"] += 1
            for pair, ms in pairs.items():
                if len(ms) > p.max_pairings_per_pair:
                    self.violations.append(f"{pair} 配对了 {len(ms)} 次")
                ms = sorted(ms, key=lambda x: x.created_at)
                for prev, nxt in zip(ms, ms[1:]):
                    if prev.ended_at is None or (local_date(nxt.created_at) - local_date(prev.ended_at)).days \
                            < p.rematch_cooldown_days:
                        self.violations.append(f"{pair} 冷却期内再次配对")
        return {"funnel": dict(funnel), "results": dict(sorted(results.items()))}

    # ------------------------------------------------------------ 主循环

    def run(self) -> dict[str, Any]:
        end = START + timedelta(days=self.days)
        errors: list[str] = []
        while self.clock.now() < end:
            self.act()
            report = tick(self.rt.engine, self.rt.deps, self.clock.now(),
                          daily_matching_time=self.rt.settings.daily_matching_time)
            errors += report.errors
            self.check(report.matched)
            self.clock.advance(minutes=15)
        out = self.final_checks()
        self.violations += [f"tick 出错：{e}" for e in errors]
        self._tmp.cleanup()
        return {"days": self.days, "seed": self.seed, **out, "max_deciding_per_user": self.max_deciding,
                "invariant_violations": self.violations}


def simulate(pool_path: Path, days: int, seed: int, *, params: Params | None = None) -> dict[str, Any]:
    return Simulation(Path(pool_path), days, seed, params).run()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="用虚拟用户走完整流程并检查不变量")
    ap.add_argument("--pool", type=Path, default=Path("benchmarks/matching/pools/launch.json"))
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--seed", type=int, default=20261206)
    args = ap.parse_args(argv)
    r = simulate(args.pool, args.days, args.seed)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    raise SystemExit(1 if r["invariant_violations"] else 0)


if __name__ == "__main__":
    main()
