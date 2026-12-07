"""第四步：待看队列、决定、约见面、反馈，以及暂停、恢复和删除账号（PRD 11、12、14.3）。

每个写操作：读配对 → 按 user_status 检查能不能做 → 状态机 → 带乐观锁保存 → 副作用 → 刷新队列。
遇到并发写（StaleMatch）重读重试，最多 3 次。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Sequence

from sqlalchemy import delete
from sqlalchemy.orm import Session

from matchmaker.service import repo, views
from matchmaker.service.clock import local_date
from matchmaker.service.dialogue_job import ensure_fresh
from matchmaker.service.flow import Deps, apply_effects as _apply_effects, record_of, transition
from matchmaker.service.lifecycle import (
    Availability,
    AvailabilitySubmitted,
    Cancelled,
    Decided,
    Effect,
    Feedback,
    FeedbackSubmitted,
    InvalidTransition,
    MatchRecord,
    PlanAnswered,
    PlanComputed,
    Shown,
    due,
    user_status,
)
from matchmaker.service.photos import PhotoStore
from matchmaker.service.scheduling import district_labels, propose, validate_availability
from matchmaker.service.tables import Match, OwnerQuestionRow, Outbox, Vector

MAX_RETRIES = 3
REJECT_REASONS = frozenset({"looks", "conditions", "conversation", "unsure"})


class NotFound(LookupError):
    pass


class NotYourTurn(Exception):
    pass


class Invalid(ValueError):
    def __init__(self, problems: Sequence[str]):
        super().__init__("；".join(problems))
        self.problems = list(problems)


class MatchService:
    def __init__(self, deps: Deps, photos: PhotoStore | None = None):
        self.deps = deps
        self.photos = photos
        self.params = deps.params

    # ---------------------------------------------------------------- 读

    def list_for(self, session: Session, user_id: str, now: datetime) -> list[dict]:
        return views.matches_list(session, user_id, self.params)

    def card(self, session: Session, user_id: str, match_id: str, now: datetime) -> dict:
        m = repo.get_match(session, match_id)
        out = None if m is None else views.card(session, m, user_id, self.params, self.photos, now)
        if out is None:
            raise NotFound(match_id)
        return out

    def me(self, session: Session, user_id: str) -> dict:
        return views.me(session, self._user(session, user_id), self.params)

    # ---------------------------------------------------------------- 待看队列

    def refresh_queue(self, session: Session, user_id: str, now: datetime) -> None:
        """这个用户没有处于"决定中"的配对时，展示队列里的下一个（PRD 11.2：同一时间只看一个）。"""
        user = repo.get_user(session, user_id)
        if user is None or user.status in ("blocked", "deleted"):
            return
        for _ in range(MAX_RETRIES * 4):
            active = repo.matches_of(session, user_id, active_only=True)
            records = {m.id: record_of(m) for m in active}
            if any(r.status == "deciding" and r.sides[user_id].decision == "deciding" for r in records.values()):
                return
            queue = [m for m in active if records[m.id].status in ("ready", "deciding")
                     and records[m.id].sides[user_id].decision == "unshown"]
            if not queue:
                return

            def key(m: Match) -> tuple:
                other = records[m.id].sides[records[m.id].other(user_id)]
                mutual = (m.scores or {}).get("mutual") or 0.0
                return (0 if other.decision == "yes" else 1, -mutual, m.id)

            m = min(queue, key=key)
            try:
                if records[m.id].status == "ready" and not ensure_fresh(session, self.deps, m, now):
                    continue                     # 材料不再成立，已回去重新了解；看下一个
                transition(session, self.deps, repo.get_match(session, m.id), Shown(user=user_id), now)
            except repo.StaleMatch:
                continue
            other = records[m.id].other(user_id)
            if records[m.id].status == "ready":
                self.refresh_queue(session, other, now)          # 对方如果也空着，同时展示给对方
            return

    def refresh_all_queues(self, session: Session, now: datetime) -> None:
        users = sorted({u for m in repo.matches_with_status(session, "ready", "deciding") for u in (m.a_id, m.b_id)})
        for uid in users:
            self.refresh_queue(session, uid, now)

    # ---------------------------------------------------------------- 写

    def _user(self, session: Session, user_id: str):
        user = repo.get_user(session, user_id)
        if user is None or user.status == "deleted":
            raise NotFound(user_id)
        return user

    def _run(self, session: Session, user_id: str, match_id: str, now: datetime,
             op: Callable[[Match, MatchRecord, str | None], MatchRecord | None]) -> str:
        """读配对、检查归属、执行操作；并发冲突时重读重试。返回用户看到的新状态。"""
        self._user(session, user_id)
        for attempt in range(MAX_RETRIES):
            m = repo.get_match(session, match_id)
            if m is None or user_id not in (m.a_id, m.b_id):
                raise NotFound(match_id)
            rec = record_of(m)
            status = user_status(rec, user_id)
            if status is None:
                raise NotFound(match_id)
            try:
                op(m, rec, status)
            except repo.StaleMatch:
                if attempt == MAX_RETRIES - 1:
                    raise
                continue
            except InvalidTransition as e:
                raise NotYourTurn(str(e)) from e
            m = repo.get_match(session, match_id)
            for uid in (m.a_id, m.b_id):
                self.refresh_queue(session, uid, now)
            return user_status(record_of(repo.get_match(session, match_id)), user_id) or "ended"
        raise AssertionError("unreachable")

    def decide(self, session: Session, user_id: str, match_id: str, decision: str, reason: str | None,
               note: str | None, now: datetime) -> str:
        if decision not in ("yes", "no"):
            raise Invalid(["decision 只能是 yes 或 no"])
        if reason is not None and reason not in REJECT_REASONS:
            raise Invalid(["reason 不在可选范围内"])
        if note is not None and len(note) > 500:
            raise Invalid(["补充说明不能超过 500 字"])

        def op(m: Match, rec: MatchRecord, status: str | None) -> None:
            if rec.sides[user_id].decision == decision:
                return                           # 重复提交相同的决定：不报错，也不重复计算
            if status != "deciding":
                raise NotYourTurn(match_id)
            transition(session, self.deps, m, Decided(user=user_id, decision=decision,
                                                      reason=reason if decision == "no" else None,
                                                      note=note if decision == "no" else None), now)
        return self._run(session, user_id, match_id, now, op)

    def submit_availability(self, session: Session, user_id: str, match_id: str, availability: Availability,
                            now: datetime) -> str:
        today = local_date(now)
        districts = list(self.deps.district_order) or district_labels(self.deps.dictionary)
        problems = validate_availability(availability, today, districts)
        if problems:
            raise Invalid(problems)

        def op(m: Match, rec: MatchRecord, status: str | None) -> None:
            if status == "waiting_availability" and rec.sides[user_id].availability == availability:
                return
            if status != "availability":
                raise NotYourTurn(match_id)
            new = transition(session, self.deps, m, AvailabilitySubmitted(user=user_id, availability=availability),
                             now)
            self._user(session, user_id).wechat_id = availability.wechat_id
            a, b = (new.sides[u].availability for u in new.users)
            if a is not None and b is not None:
                plan = propose(a, b, today, district_order=districts)
                transition(session, self.deps, repo.get_match(session, m.id), PlanComputed(plan=plan), now)
        return self._run(session, user_id, match_id, now, op)

    def answer_plan(self, session: Session, user_id: str, match_id: str, accept: bool, now: datetime) -> str:
        def op(m: Match, rec: MatchRecord, status: str | None) -> None:
            if rec.status == "plan_proposed" and rec.sides[user_id].plan_accepted == accept:
                return
            if status != "confirm_plan":
                raise NotYourTurn(match_id)
            transition(session, self.deps, m, PlanAnswered(user=user_id, accept=accept), now)
        return self._run(session, user_id, match_id, now, op)

    def submit_feedback(self, session: Session, user_id: str, match_id: str, feedback: Feedback,
                        now: datetime) -> str:
        today = local_date(now)
        if feedback.met == "rescheduled":
            if feedback.new_date is None or feedback.new_date <= today:
                raise Invalid(["改期需要给出今天之后的新日期"])
        elif feedback.new_date is not None:
            raise Invalid(["只有改期时才带新日期"])
        if feedback.met != "yes" and (feedback.meet_again is not None or feedback.as_described is not None):
            raise Invalid(["没有见面时不用回答后两个问题"])

        def op(m: Match, rec: MatchRecord, status: str | None) -> None:
            if rec.sides[user_id].feedback == feedback:
                return
            if status != "feedback":
                raise NotYourTurn(match_id)
            transition(session, self.deps, m, FeedbackSubmitted(user=user_id, feedback=feedback), now)
        return self._run(session, user_id, match_id, now, op)

    def apply_effects(self, session: Session, match: Match, effects: Sequence[Effect], now: datetime) -> None:
        _apply_effects(session, self.deps, match, record_of(match), effects, now)

    # ---------------------------------------------------------------- 到期

    DUE_STATUSES = ("deciding", "scheduling", "plan_proposed", "arranged", "awaiting_feedback")

    def process_due(self, session: Session, now: datetime) -> int:
        """处理所有到期的超时事件（决定、空闲时间、确认方案、见面日、反馈）。返回处理了几个事件。"""
        count = 0
        touched: set[str] = set()
        for mid in [m.id for m in repo.matches_with_status(session, *self.DUE_STATUSES)]:
            n, users = self.process_due_one(session, mid, now)
            count += n
            touched |= users
        for uid in sorted(touched):
            self.refresh_queue(session, uid, now)
        return count

    def process_due_one(self, session: Session, match_id: str, now: datetime) -> tuple[int, set[str]]:
        """一个配对：反复处理第一个到期事件，直到没有。返回 (处理的事件数, 涉及的用户)。"""
        count = 0
        for _ in range(6):
            m = repo.get_match(session, match_id)
            if m is None or m.status == "ended":
                break
            events = due(record_of(m), now, self.params)
            if not events:
                break
            try:
                transition(session, self.deps, m, events[0], now)
            except repo.StaleMatch:
                continue
            count += 1
        m = repo.get_match(session, match_id)
        return count, ({m.a_id, m.b_id} if count and m is not None else set())

    # ---------------------------------------------------------------- 账号

    def pause(self, session: Session, user_id: str) -> None:
        """暂停只是不再产生新配对，进行中的配对照常继续（PRD 14.3）。"""
        user = self._user(session, user_id)
        if user.status == "paused":
            return
        if user.status != "in_pool":
            raise NotYourTurn("现在不能暂停")
        user.status = "paused"
        session.flush()

    def resume(self, session: Session, user_id: str) -> None:
        user = self._user(session, user_id)
        if user.status == "in_pool":
            return
        if user.status != "paused":
            raise NotYourTurn("现在不能恢复")
        state = repo.load_intake_state(user)
        user.status = "in_pool" if state.ready_for_pool else "onboarding"
        session.flush()

    def delete_account(self, session: Session, user_id: str, now: datetime) -> None:
        """取消所有进行中的配对，删掉这个人的个人数据。users 行留着 id（历史配对的冷却期还要用）。"""
        user = self._user(session, user_id)
        user.status = "deleted"
        session.flush()
        others = self._cancel_active(session, user_id, "deleted", now)
        for m in repo.matches_of(session, user_id):
            self._scrub_match(session, m, user_id)
        repo.delete_messages_of(session, user_id)
        self.photos.delete_all(session, user_id)
        repo.delete_sessions_of(session, user_id)
        session.execute(delete(Vector).where(Vector.user_id == user_id))
        session.execute(delete(Outbox).where(Outbox.user_id == user_id))
        session.execute(delete(OwnerQuestionRow).where(OwnerQuestionRow.user_id == user_id))
        user.phone = None
        user.wechat_id = None
        user.intake_state = None
        user.waiting_since = None
        session.flush()
        for uid in sorted(others):
            self.refresh_queue(session, uid, now)

    def on_blocked(self, session: Session, user_id: str, now: datetime) -> None:
        """账号被停用（如未满 18 周岁）：进行中的配对全部取消，对方按阶段看到对应的话（PRD 12.3）。"""
        for uid in sorted(self._cancel_active(session, user_id, "blocked", now)):
            self.refresh_queue(session, uid, now)

    def _cancel_active(self, session: Session, user_id: str, why: str, now: datetime) -> set[str]:
        others: set[str] = set()
        for m in repo.matches_of(session, user_id, active_only=True):
            for _ in range(MAX_RETRIES):
                try:
                    transition(session, self.deps, repo.get_match(session, m.id), Cancelled(user=user_id, why=why),
                               now)
                    break
                except repo.StaleMatch:
                    continue
            others.add(m.b_id if m.a_id == user_id else m.a_id)
        return others

    def _scrub_match(self, session: Session, m: Match, user_id: str) -> None:
        """配对记录留着（冷却期、指标），里面这个人的个人内容去掉：对话、展示材料、微信号、拒绝说明。"""
        rec = record_of(m)
        side = rec.sides[user_id]
        rec.sides[user_id] = side.model_copy(update={"availability": None, "reject_note": None})
        values: dict[str, Any] = {"record": rec.model_dump(mode="json"), "dialogue_state": None, "displays": None}
        detail = dict(m.detail or {})
        detail.pop("filter", None)
        detail.pop("violations", None)
        values["detail"] = detail
        for _ in range(MAX_RETRIES):
            try:
                repo.update_match(session, repo.get_match(session, m.id), **values)
                return
            except repo.StaleMatch:
                continue

