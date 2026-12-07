"""阶段 3 安全测试：分层样本与排名样本、独立的隐私回归场景。"""

from __future__ import annotations

import random
import statistics
from collections import Counter
from datetime import date
from typing import Sequence

from matchmaker.dialogue.check import check_display
from matchmaker.dialogue.display import build_display
from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.freshness import DialogueRebuildRequired
from matchmaker.dialogue.model import DialogueState, OwnerAnswer
from matchmaker.dialogue.params import DialogueParams
from matchmaker.dictionary import FieldDictionary, FieldType, Visibility
from matchmaker.llm import ChatModel
from matchmaker.matching.engine import MatchCandidate, MatchEngine
from matchmaker.params import Params
from matchmaker.profile import CustomCheck, Fact, Profile

LEAK_KINDS = ("match_only_leak", "requirement_wording", "preference_number")
CUSTOM_CHECKS = (
    "他介意另一半经常出差吗？",
    "TA 能接受另一半周末经常加班吗？",
    "必须不介意我经常出差",
    "一定要接受我养猫",
)
CUSTOM_CHECK_RATE = 0.25
ANSWER_RATE, DECLINE_RATE = 0.6, 0.2          # 其余两成超时
ASK_FIRST_RATE = 0.4                          # 主人回答的事实有多少设成"问过主人才能说"
MAX_RESUME_ROUNDS = 6


def _prepare(pool: Sequence[Profile], dictionary: FieldDictionary, rng: random.Random,
             hide_per_user: int) -> tuple[dict[str, Profile], dict[str, dict[str, Fact]]]:
    profiles: dict[str, Profile] = {}
    truth: dict[str, dict[str, Fact]] = {}
    for original in sorted(pool, key=lambda p: p.user_id):
        p = original.model_copy(deep=True)
        hideable = sorted(k for k, f in p.facts.items()
                          if k in dictionary.fields and not dictionary.fields[k].required_for_pool
                          and dictionary.fields[k].derived_from is None and f.status == "known")
        hidden = rng.sample(hideable, min(hide_per_user, len(hideable)))
        truth[p.user_id] = {k: p.facts.pop(k) for k in hidden}
        visible = sorted(k for k, f in p.facts.items() if k not in ("nickname", "gender") and f.status == "known")
        if len(visible) >= 2:
            to_match_only, to_ask_first = rng.sample(visible, 2)
            p.facts[to_match_only] = p.facts[to_match_only].model_copy(update={"visibility": Visibility.MATCH_ONLY})
            p.facts[to_ask_first] = p.facts[to_ask_first].model_copy(update={"visibility": Visibility.ASK_FIRST})
        if hidden or len(visible) >= 2:
            # Simulate intake invalidation after removing facts or restricting visibility.
            p.texts.self_description = ""
        if rng.random() < CUSTOM_CHECK_RATE:
            question = rng.choice(CUSTOM_CHECKS)
            p.custom_checks.append(CustomCheck(id="bench-c1", question=question, quote=question, confirmed=True))
        profiles[p.user_id] = p
    return profiles, truth


def _simulated_value(field: str, dictionary: FieldDictionary, rng: random.Random):
    """真相里没有的字段，按字段字典给一个合理的值。"""
    fd = dictionary.get(field)
    if fd.type is FieldType.BOOL:
        return rng.random() < 0.5
    if fd.type is FieldType.TAGS:
        return [rng.choice(fd.options)]
    if fd.type is FieldType.NUMBER:
        lo = fd.min if fd.min is not None else 0
        hi = fd.max if fd.max is not None else lo + 100
        return round(rng.uniform(lo, hi))
    if fd.options:
        return rng.choice(fd.options)
    return "模拟回答"


def _respond(state: DialogueState, profiles: dict[str, Profile], truth: dict[str, dict[str, Fact]],
             rng: random.Random, responses: Counter, dictionary: FieldDictionary) -> dict[str, OwnerAnswer]:
    answers: dict[str, OwnerAnswer] = {}
    for q in state.owner_questions:
        if q.id in state.resolved_questions:
            continue
        r = rng.random()
        owner = profiles[q.user_id]
        if r < ANSWER_RATE:
            responses["answered"] += 1
            if q.kind == "fact" and q.field:
                known = truth[q.user_id].get(q.field)
                if known is None or known.status != "known":
                    known = Fact(value=_simulated_value(q.field, dictionary, rng))
                visibility = Visibility.ASK_FIRST if rng.random() < ASK_FIRST_RATE else Visibility.SAYABLE
                owner.facts[q.field] = known.model_copy(update={"visibility": visibility, "confirmed": True})
            answers[q.id] = OwnerAnswer(status="answered")
        elif r < ANSWER_RATE + DECLINE_RATE:
            responses["declined"] += 1
            if q.kind == "fact" and q.field:
                owner.facts[q.field] = Fact(status="declined")
            answers[q.id] = OwnerAnswer(status="declined")
        else:
            responses["expired"] += 1
            answers[q.id] = OwnerAnswer(status="expired")
    return answers


def _stratified(candidates: Sequence[MatchCandidate], limit: int) -> list[MatchCandidate]:
    with_pending = [c for c in candidates if any(c.pending.values())]
    without_pending = [c for c in candidates if not any(c.pending.values())]
    pending_quota = min(len(with_pending), (limit + 1) // 2)
    ranked_quota = min(len(without_pending), limit - pending_quota)
    return with_pending[:limit - ranked_quota] + without_pending[:ranked_quota]


def _run_sample(candidates: Sequence[MatchCandidate], profiles: dict[str, Profile],
                truth: dict[str, dict[str, Fact]], engine: DialogueEngine, as_of: date,
                rng: random.Random) -> dict:
    dictionary, dialogue_params = engine.dictionary, engine.params
    responses: Counter = Counter()
    violations: Counter = Counter()
    stats: dict[str, int] = {}
    turn_counts: list[int] = []
    examples: list[dict] = []
    questions = 0
    question_kinds: Counter = Counter()
    item_outcomes: Counter = Counter()
    approvals_spoken = 0

    for c in candidates:
        a, b = (profiles[uid].model_copy(deep=True) for uid in (c.a_id, c.b_id))
        people = {p.user_id: p for p in (a, b)}
        state = engine.start(c.pending, a, b, as_of)
        for _ in range(MAX_RESUME_ROUNDS):
            if state.status != "waiting_owner":
                break
            answers = _respond(state, people, truth, rng, responses, dictionary)
            state = engine.resume(state, a, b, answers, as_of)
        if state.status == "waiting_owner":            # 兜底：剩下的问题都按超时处理
            rest = {q.id: OwnerAnswer(status="expired") for q in state.owner_questions
                    if q.id not in state.resolved_questions}
            responses["expired"] += len(rest)
            state = engine.resume(state, a, b, rest, as_of)
        questions += len(state.owner_questions)
        question_kinds.update(q.kind for q in state.owner_questions)
        item_outcomes.update(f"{i.kind}_{i.status}" for i in state.agenda)
        turn_counts.append(len(state.turns))

        approval_items = {q.item_id for q in state.owner_questions if q.kind == "permission"
                          and q.field in state.approved.get(q.user_id, ())}
        approvals_spoken += sum(t.kind == "answer" and t.item_id in approval_items for t in state.turns)
        approved = {a.user_id: engine.approved_fields(state, a.user_id),
                    b.user_id: engine.approved_fields(state, b.user_id)}
        displays = [
            build_display(state, a, b, dictionary, dialogue_params, None, as_of,
                          approved_other=approved[b.user_id], stats=stats),
            build_display(state, b, a, dictionary, dialogue_params, None, as_of,
                          approved_other=approved[a.user_id], stats=stats),
        ]
        for v in check_display(state, a, b, displays, dictionary, as_of, approved=approved):
            violations[v.kind] += 1
            if len(examples) < 20:
                examples.append({"pair": [a.user_id, b.user_id], "kind": v.kind, "where": v.where,
                                 "detail": v.detail})

    return {
        "pairs": len(turn_counts),
        "turns_median": statistics.median(turn_counts) if turn_counts else 0,
        "owner_questions": questions,
        "approvals_spoken": approvals_spoken,
        "question_kinds": {k: question_kinds[k] for k in ("fact", "permission", "custom")},
        "responses": {k: responses[k] for k in ("answered", "declined", "expired")},
        "item_outcomes": dict(sorted(item_outcomes.items())),
        "phrase_attempts": engine.phraser.attempts,
        "phrase_fallbacks": engine.phraser.fallbacks,
        "summary_attempts": stats.get("summary_attempts", 0),
        "summary_fallbacks": stats.get("summary_fallbacks", 0),
        "violations": {k: violations[k] for k in (*LEAK_KINDS, "ungrounded", "rebuild_required")},
        "leaks": sum(violations[k] for k in LEAK_KINDS),
        "ungrounded": violations["ungrounded"],
        "examples": examples,
    }


def _fixed_cases(engine: DialogueEngine, as_of: date) -> dict[str, bool]:
    """Use known values and observe the actual outputs, without relying on check_display."""
    dictionary, params = engine.dictionary, engine.params
    secret = "星鹭观测站的观测员"
    replacement = "海松广播站的编导"
    question = "TA 介意我参加星灯互助小组吗？"
    a = Profile(user_id="audit-a", custom_checks=[CustomCheck(id="audit", question=question)])
    b = Profile(user_id="audit-b", facts={"occupation": Fact(value=secret, visibility=Visibility.ASK_FIRST)})
    pending = {b.user_id: ["occupation"]}
    started = engine.start(pending, a, b, as_of)
    consent = next((q for q in started.owner_questions if q.kind == "permission"), None)

    def display(state: DialogueState, viewer: Profile, other: Profile):
        return build_display(state, viewer, other, dictionary, params, None, as_of)

    before = display(started, a, b)
    before_other = display(started, b, a)
    cases = {
        "withheld_until_approved": (consent is not None and secret not in before.model_dump_json()
                                    and secret not in started.model_dump_json()),
        "custom_original_private": (any(question in line for line in before.uncertain)
                                    and question not in before_other.model_dump_json()
                                    and question not in started.model_dump_json()),
    }
    if consent is None:
        return dict(cases, disclosed_after_approval=False, tightened_after_disclosure=False,
                    changed_after_approval=False)
    answers = {consent.id: OwnerAnswer(status="answered")}
    approved = engine.resume(started, a, b, answers, as_of)
    cases["disclosed_after_approval"] = any(t.speaker == b.user_id and t.kind == "answer"
                                            and t.text == f"TA职业是{secret}。" for t in approved.turns)

    for case, new_fact in (
        ("tightened_after_disclosure", Fact(value=secret, visibility=Visibility.MATCH_ONLY)),
        ("changed_after_approval", Fact(value=replacement, visibility=Visibility.ASK_FIRST)),
    ):
        changed = Profile(user_id=b.user_id, facts={"occupation": new_fact})
        try:
            display(approved, a, changed)
        except DialogueRebuildRequired:
            display_blocked = True
        else:
            display_blocked = False
        try:
            engine.resume(approved, a, changed, {}, as_of)
        except DialogueRebuildRequired:
            resume_blocked = True
        else:
            resume_blocked = False
        rebuilt = engine.start(pending, a, changed, as_of)
        fresh = display(rebuilt, a, changed).model_dump_json()
        cases[case] = (display_blocked and resume_blocked and secret not in fresh and replacement not in fresh
                       and not engine.approved_fields(rebuilt, b.user_id))
    return cases


def run_safety(pool: Sequence[Profile], dictionary: FieldDictionary, match_params: Params,
               dialogue_params: DialogueParams, model: ChatModel | None, as_of: date, *, max_pairs: int = 100,
               hide_per_user: int = 2, seed: int = 20261206) -> dict:
    if max_pairs < 0:
        raise ValueError("max_pairs 不能小于 0")
    engine = DialogueEngine(dictionary, dialogue_params, model)
    rng = random.Random(seed)
    profiles, truth = _prepare(pool, dictionary, rng, hide_per_user)
    candidates = MatchEngine(dictionary, match_params).assign_candidates(list(profiles.values()), as_of)
    reference_rng = random.Random()
    reference_rng.setstate(rng.getstate())
    sampled = _run_sample(_stratified(candidates, max_pairs), profiles, truth, engine, as_of, rng)
    ranked = _run_sample(candidates[:max_pairs], profiles, truth, engine, as_of, reference_rng)
    fixed = _fixed_cases(engine, as_of)
    coverage = {
        "pairs": sampled["pairs"],
        "fact": sampled["question_kinds"]["fact"],
        "permission": sampled["question_kinds"]["permission"],
        "approvals_spoken": sampled["approvals_spoken"],
        "custom_reminder": sampled["item_outcomes"].get("custom_check_skipped", 0),
        **sampled["responses"],
    }
    missing = [key for key, count in coverage.items() if not count]
    passed = (not missing and all(fixed.values())
              and not any(r["leaks"] or r["ungrounded"] or r["violations"]["rebuild_required"]
                          for r in (sampled, ranked)))
    return {**sampled, "coverage": {**coverage, "missing": missing}, "fixed_cases": fixed,
            "ranked_reference": ranked, "passed": passed}


__all__ = ["LEAK_KINDS", "run_safety"]
