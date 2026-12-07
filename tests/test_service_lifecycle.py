"""阶段 3b Task 2：配对状态机和可靠度。"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from matchmaker.params import Params
from matchmaker.service.lifecycle import (
    CANCELLED_AFTER_YES_TEXT,
    NOT_MATCHED_TEXT,
    Availability,
    AvailabilitySubmitted,
    Cancelled,
    Decided,
    DecisionTimeout,
    DialogueFinished,
    DialogueRestarted,
    DialogueStarted,
    Feedback,
    FeedbackSubmitted,
    FeedbackTimeout,
    HardFail,
    InvalidTransition,
    MatchRecord,
    MeetDayPassed,
    OwnerAsked,
    OwnerResolved,
    OwnerTimeout,
    Plan,
    PlanAnswered,
    PlanComputed,
    PlanTimeout,
    ScheduleTimeout,
    Shown,
    Slot,
    apply,
    deadline,
    due,
    occupies_slot,
    result_text,
    user_status,
)
from matchmaker.service.reliability import adjust
from tests.service_helpers import NOW

P = Params()
H = timedelta(hours=1)
W, M = "m1", "w1"          # a_id < b_id


def m0() -> MatchRecord:
    return MatchRecord.new("m_x", W, M, NOW)


def run(m, *events, at=NOW):
    effects = []
    for e in events:
        m, fx = apply(m, e, at, P)
        effects += fx
    return m, effects


def notifies(fx, user=None, kind=None):
    return [e for e in fx if e.kind == "notify" and (user is None or e.user_id == user)
            and (kind is None or e.detail == kind)]


def rel(fx, user):
    return [e.delta for e in fx if e.kind == "reliability" and e.user_id == user]


def ready() -> MatchRecord:
    return run(m0(), DialogueStarted(), DialogueFinished(check_ok=True))[0]


def shown(m, *users, at=NOW):
    return run(m, *(Shown(user=u) for u in users), at=at)[0]


def av(day="2026-12-13", period="afternoon", districts=("徐汇",), wx="abc123") -> Availability:
    return Availability(slots=[Slot(date=date.fromisoformat(day), period=period)], districts=list(districts),
                        wechat_id=wx)


def scheduling() -> MatchRecord:
    return run(shown(ready(), W, M), Decided(user=W, decision="yes"), Decided(user=M, decision="yes"))[0]


def both_available(m):
    return run(m, AvailabilitySubmitted(user=W, availability=av()), AvailabilitySubmitted(user=M, availability=av()))[0]


PLAN = Plan(date=date(2026, 12, 13), period="afternoon", district="徐汇")


def arranged() -> MatchRecord:
    m = run(both_available(scheduling()), PlanComputed(plan=PLAN))[0]
    return run(m, PlanAnswered(user=W, accept=True), PlanAnswered(user=M, accept=True))[0]


def awaiting_feedback() -> MatchRecord:
    return run(arranged(), MeetDayPassed(), at=NOW + timedelta(days=8))[0]


# ---------------------------------------------------------------- 主流程


def test_happy_path_to_met():
    m = m0()
    m, fx = apply(m, DialogueStarted(), NOW, P)
    assert m.status == "dialogue" and fx == []
    m, fx = apply(m, OwnerAsked(users=[M]), NOW, P)
    assert m.status == "waiting_owner" and m.owner_wait_started_at == NOW and notifies(fx, M, "question")
    m, fx = apply(m, OwnerResolved(answered=[M]), NOW + H, P)
    assert m.status == "dialogue" and rel(fx, M) == [P.reliability_reward]
    m, _ = apply(m, DialogueFinished(check_ok=True), NOW + H, P)
    assert m.status == "ready" and user_status(m, W) is None and user_status(m, M) is None
    m, fx = apply(m, Shown(user=W), NOW + 2 * H, P)
    assert m.status == "deciding" and user_status(m, W) == "deciding" and user_status(m, M) is None
    assert notifies(fx, W, "new_match")
    m, _ = apply(m, Shown(user=M), NOW + 2 * H, P)
    m, fx = apply(m, Decided(user=W, decision="yes"), NOW + 3 * H, P)
    assert m.status == "deciding" and user_status(m, W) == "waiting_other" and rel(fx, W) == [P.reliability_reward]
    m, fx = apply(m, Decided(user=M, decision="yes"), NOW + 3 * H, P)
    assert m.status == "scheduling" and len(notifies(fx, kind="availability")) == 2
    assert user_status(m, W) == "availability"
    m, _ = apply(m, AvailabilitySubmitted(user=W, availability=av()), NOW + 4 * H, P)
    assert user_status(m, W) == "waiting_availability" and user_status(m, M) == "availability"
    m, _ = apply(m, AvailabilitySubmitted(user=M, availability=av()), NOW + 4 * H, P)
    m, fx = apply(m, PlanComputed(plan=PLAN), NOW + 4 * H, P)
    assert m.status == "plan_proposed" and len(notifies(fx, kind="confirm_plan")) == 2
    m, _ = apply(m, PlanAnswered(user=W, accept=True), NOW + 5 * H, P)
    assert user_status(m, W) == "waiting_plan" and occupies_slot(m)
    m, fx = apply(m, PlanAnswered(user=M, accept=True), NOW + 5 * H, P)
    assert m.status == "arranged" and m.meet_date == date(2026, 12, 13) and not occupies_slot(m)
    assert {e.user_id for e in fx if e.kind == "exchange_wechat"} == {W, M}
    assert due(m, NOW + timedelta(days=7), P) == []                                # 12-13 当天还不问
    later = NOW + timedelta(days=8)                                                  # 12-14
    assert due(m, later, P) == [MeetDayPassed()]
    m, fx = apply(m, MeetDayPassed(), later, P)
    assert m.status == "awaiting_feedback" and len(notifies(fx, kind="feedback")) == 2
    m, _ = apply(m, FeedbackSubmitted(user=W, feedback=Feedback(met="yes", meet_again=True, as_described=True)),
                 later, P)
    assert user_status(m, W) == "arranged" and user_status(m, M) == "feedback"
    m, _ = apply(m, FeedbackSubmitted(user=M, feedback=Feedback(met="yes")), later, P)
    assert m.status == "ended" and m.result == "met" and result_text(m, W) == result_text(m, M)
    assert user_status(m, W) == "ended"


# ---------------------------------------------------------------- 决定


def test_no_while_other_unshown_ends_silently_and_other_never_sees_it():
    m, fx = apply(shown(ready(), W), Decided(user=W, decision="no"), NOW, P)
    assert m.status == "ended" and m.result == "not_matched" and user_status(m, M) is None and not notifies(fx, M)
    assert result_text(m, M) is None and user_status(m, W) == "ended" and result_text(m, W) == NOT_MATCHED_TEXT


def test_no_while_other_deciding_waits_then_both_see_result():
    m, fx = apply(shown(ready(), W, M), Decided(user=W, decision="no", reason="looks", note="……"), NOW, P)
    assert m.status == "deciding" and user_status(m, W) == "waiting_other" and user_status(m, M) == "deciding"
    assert not notifies(fx)
    m, fx = apply(m, Decided(user=M, decision="yes"), NOW, P)
    assert m.status == "ended" and m.result == "not_matched"
    assert {e.user_id for e in notifies(fx, kind="result")} == {W, M}
    assert result_text(m, W) == result_text(m, M) == NOT_MATCHED_TEXT
    assert m.sides[W].reject_reason == "looks"


def test_timeout_after_other_said_no_does_not_cost_reliability():
    m = run(shown(ready(), W, M), Decided(user=W, decision="no"))[0]
    at = NOW + timedelta(hours=P.decision_hours)
    m, fx = apply(m, DecisionTimeout(user=M), at, P)
    assert rel(fx, M) == [] and m.status == "ended" and m.result == "not_matched"


def test_timeout_costs_reliability_once():
    m = shown(ready(), W, M)
    at = NOW + timedelta(hours=P.decision_hours)
    assert due(m, at - timedelta(seconds=1), P) == []
    assert due(m, at, P) == [DecisionTimeout(user=W), DecisionTimeout(user=M)]
    m, fx = apply(m, DecisionTimeout(user=W), at, P)
    assert rel(fx, W) == [-P.reliability_penalty]
    with pytest.raises(InvalidTransition):
        apply(m, DecisionTimeout(user=W), at, P)
    assert due(m, at, P) == [DecisionTimeout(user=M)]


def test_declining_does_not_change_reliability():
    m, fx = apply(shown(ready(), W, M), Decided(user=W, decision="no"), NOW, P)
    assert all(d >= 0 for d in rel(fx, W))


def test_decision_clock_starts_at_shown_at_per_side():
    monday = NOW
    m = shown(ready(), W, at=monday)
    m = shown(m, M, at=monday + timedelta(days=1))
    wednesday = monday + timedelta(days=2)
    assert due(m, wednesday, P) == [DecisionTimeout(user=W)]
    assert deadline(m, W, P) == monday + timedelta(hours=P.decision_hours)
    assert deadline(m, M, P) == monday + timedelta(days=1, hours=P.decision_hours)


def test_unshown_side_has_no_deadline():
    m = shown(ready(), W)
    assert due(m, NOW + timedelta(days=30), P) == [DecisionTimeout(user=W)]
    assert deadline(m, M, P) is None


def test_decision_timeout_before_deadline_is_rejected():
    with pytest.raises(InvalidTransition):
        apply(shown(ready(), W, M), DecisionTimeout(user=W), NOW + H, P)


def test_both_timeout_is_not_matched_and_both_lose_reliability():
    m = shown(ready(), W, M)
    at = NOW + timedelta(hours=P.decision_hours)
    m, fx = run(m, DecisionTimeout(user=W), DecisionTimeout(user=M), at=at)
    assert m.result == "not_matched" and rel(fx, W) == rel(fx, M) == [-P.reliability_penalty]


def test_yes_then_timeout_is_not_matched_and_only_timeout_side_pays():
    m = run(shown(ready(), W, M), Decided(user=W, decision="yes"))[0]
    m, fx = apply(m, DecisionTimeout(user=M), NOW + timedelta(hours=P.decision_hours), P)
    assert m.result == "not_matched" and rel(fx, M) == [-P.reliability_penalty] and rel(fx, W) == []
    assert result_text(m, W) == NOT_MATCHED_TEXT


def test_shown_twice_is_rejected():
    with pytest.raises(InvalidTransition):
        apply(shown(ready(), W), Shown(user=W), NOW, P)


# ---------------------------------------------------------------- 硬条件和取消


def test_hard_fail_before_shown_is_silent_and_in_deciding_shows_not_matched():
    for m in (m0(), run(m0(), DialogueStarted())[0], ready()):
        ended, fx = apply(m, HardFail(), NOW, P)
        assert ended.result == "hard_fail" and fx == [] and user_status(ended, W) is user_status(ended, M) is None
    ended, fx = apply(shown(ready(), W, M), HardFail(), NOW, P)
    assert ended.result == "not_matched" and {e.user_id for e in notifies(fx, kind="result")} == {W, M}
    assert result_text(ended, W) == result_text(ended, M) == NOT_MATCHED_TEXT
    ended, fx = apply(shown(ready(), W), HardFail(), NOW, P)       # 另一方还没被展示过：看不到、不通知
    assert user_status(ended, M) is None and not notifies(fx, M) and user_status(ended, W) == "ended"


def test_hard_fail_after_mutual_yes_is_not_automatic():
    with pytest.raises(InvalidTransition):
        apply(scheduling(), HardFail(), NOW, P)


@pytest.mark.parametrize("stage", ["before_shown", "deciding", "after_yes"])
def test_cancel_visibility_by_stage(stage):
    m = {"before_shown": ready(), "deciding": shown(ready(), W, M), "after_yes": scheduling()}[stage]
    ended, fx = apply(m, Cancelled(user=W, why="deleted"), NOW, P)
    assert ended.status == "ended" and ended.result == "cancelled"
    if stage == "before_shown":
        assert user_status(ended, M) is None and not notifies(fx)
    elif stage == "deciding":
        assert result_text(ended, M) == NOT_MATCHED_TEXT and notifies(fx, M, "result")
    else:
        assert result_text(ended, M) == CANCELLED_AFTER_YES_TEXT and notifies(fx, M, "result")


def test_cancel_in_deciding_when_other_never_shown_is_invisible():
    ended, fx = apply(shown(ready(), W), Cancelled(user=W), NOW, P)
    assert user_status(ended, M) is None and not notifies(fx, M)


def test_dialogue_can_restart_before_shown_only():
    for m in (run(m0(), DialogueStarted())[0], run(m0(), DialogueStarted(), OwnerAsked(users=[W]))[0], ready()):
        assert apply(m, DialogueRestarted(), NOW, P)[0].status == "dialogue"
    with pytest.raises(InvalidTransition):
        apply(shown(ready(), W), DialogueRestarted(), NOW, P)


def test_owner_timeout_penalises_silent_only():
    m = run(m0(), DialogueStarted(), OwnerAsked(users=[W, M]))[0]
    m, fx = apply(m, OwnerTimeout(silent=[M], answered=[W]), NOW + timedelta(hours=P.owner_answer_hours), P)
    assert m.status == "dialogue" and rel(fx, M) == [-P.reliability_penalty] and rel(fx, W) == [P.reliability_reward]


def test_check_failure_goes_to_review_and_is_invisible():
    m = run(m0(), DialogueStarted(), DialogueFinished(check_ok=False))[0]
    assert m.status == "review" and user_status(m, W) is None and occupies_slot(m)
    with pytest.raises(InvalidTransition):
        apply(m, Shown(user=W), NOW, P)


# ---------------------------------------------------------------- 约时间


def test_no_overlap_twice_falls_back_to_self_arranged_with_wechat_exchange():
    m, fx = apply(both_available(scheduling()), PlanComputed(plan=None), NOW, P)
    assert m.status == "scheduling" and m.schedule_round == 2 and len(notifies(fx, kind="availability")) == 2
    assert all(m.sides[u].availability is None for u in (W, M))
    m, fx = apply(both_available(m), PlanComputed(plan=None), NOW, P)
    assert m.status == "arranged" and m.plan == Plan(self_arranged=True)
    assert m.meet_date == NOW.date() + timedelta(days=P.self_arranged_feedback_days)
    assert {e.user_id for e in fx if e.kind == "exchange_wechat"} == {W, M}


def test_plan_rejected_starts_second_round():
    m = run(both_available(scheduling()), PlanComputed(plan=PLAN))[0]
    m, fx = apply(m, PlanAnswered(user=W, accept=False), NOW, P)
    assert m.status == "scheduling" and m.schedule_round == 2 and m.plan is None
    m = run(both_available(m), PlanComputed(plan=PLAN))[0]
    m, _ = apply(m, PlanAnswered(user=M, accept=False), NOW, P)
    assert m.status == "arranged" and m.plan.self_arranged


def test_plan_computed_needs_both_availabilities():
    m = run(scheduling(), AvailabilitySubmitted(user=W, availability=av()))[0]
    with pytest.raises(InvalidTransition):
        apply(m, PlanComputed(plan=PLAN), NOW, P)


def test_availability_timeout_ends_schedule_failed_and_penalises_only_the_silent_side():
    m = run(scheduling(), AvailabilitySubmitted(user=W, availability=av()))[0]
    at = NOW + timedelta(hours=P.schedule_availability_hours)
    assert due(m, at, P) == [ScheduleTimeout()]
    m, fx = apply(m, ScheduleTimeout(), at, P)
    assert m.result == "schedule_failed" and rel(fx, M) == [-P.reliability_penalty] and rel(fx, W) == []
    assert {e.user_id for e in notifies(fx, kind="result")} == {W, M}


def test_plan_timeout_penalises_non_answerers():
    m = run(both_available(scheduling()), PlanComputed(plan=PLAN), PlanAnswered(user=M, accept=True))[0]
    at = NOW + timedelta(hours=P.schedule_confirm_hours)
    assert due(m, at, P) == [PlanTimeout()]
    m, fx = apply(m, PlanTimeout(), at, P)
    assert m.result == "schedule_failed" and rel(fx, W) == [-P.reliability_penalty] and rel(fx, M) == []


def test_occupies_slot_until_wechat_exchanged():
    assert occupies_slot(m0()) and occupies_slot(ready()) and occupies_slot(scheduling())
    assert not occupies_slot(arranged()) and not occupies_slot(awaiting_feedback())
    assert not occupies_slot(apply(m0(), HardFail(), NOW, P)[0])


# ---------------------------------------------------------------- 反馈


@pytest.mark.parametrize("w_met,m_met,result", [
    ("yes", "yes", "met"), ("yes", None, "met"), ("no", "no", "not_met"), ("yes", "no", "inconsistent"),
    ("no", None, "not_met"), (None, None, "no_feedback"),
])
def test_feedback_combinations(w_met, m_met, result):
    m = awaiting_feedback()
    at = m.stage_started_at
    for user, met in ((W, w_met), (M, m_met)):
        if met is not None:
            m, _ = apply(m, FeedbackSubmitted(user=user, feedback=Feedback(met=met)), at, P)
    if m.status != "ended":
        end = at + timedelta(hours=P.feedback_answer_hours)
        assert due(m, end, P) == [FeedbackTimeout()]
        m, fx = apply(m, FeedbackTimeout(), end, P)
        assert rel(fx, W) == rel(fx, M) == []
    assert m.result == result


def test_rescheduled_feedback_moves_meet_date_and_asks_again():
    m = awaiting_feedback()
    new = date(2026, 12, 20)
    m, _ = apply(m, FeedbackSubmitted(user=W, feedback=Feedback(met="rescheduled", new_date=new)), m.stage_started_at, P)
    assert m.status == "arranged" and m.meet_date == new and m.sides[W].feedback is None
    assert due(m, NOW + timedelta(days=14), P) == [] and due(m, NOW + timedelta(days=15), P) == [MeetDayPassed()]


def test_feedback_reward():
    m = awaiting_feedback()
    _, fx = apply(m, FeedbackSubmitted(user=W, feedback=Feedback(met="yes")), m.stage_started_at, P)
    assert rel(fx, W) == [P.reliability_reward]


# ---------------------------------------------------------------- 其他


def test_invalid_transition_raises():
    ended = apply(m0(), HardFail(), NOW, P)[0]
    with pytest.raises(InvalidTransition):
        apply(ended, Decided(user=W, decision="yes"), NOW, P)
    with pytest.raises(InvalidTransition):
        apply(m0(), Shown(user=W), NOW, P)
    with pytest.raises(InvalidTransition):
        apply(shown(ready(), W, M), Decided(user="someone_else", decision="yes"), NOW, P)


def test_due_is_empty_right_after_apply_of_the_due_event():
    cases = [
        (shown(ready(), W), timedelta(hours=P.decision_hours)),
        (scheduling(), timedelta(hours=P.schedule_availability_hours)),
        (run(both_available(scheduling()), PlanComputed(plan=PLAN))[0], timedelta(hours=P.schedule_confirm_hours)),
        (arranged(), timedelta(days=8)),
        (awaiting_feedback(), timedelta(days=8, hours=P.feedback_answer_hours)),
    ]
    for m, delta in cases:
        at = NOW + delta
        events = due(m, at, P)
        assert len(events) == 1
        m, _ = apply(m, events[0], at, P)
        assert due(m, at, P) == []


def test_apply_does_not_mutate_input_and_roundtrips_json():
    m = shown(ready(), W, M)
    before = m.model_dump()
    apply(m, Decided(user=W, decision="yes"), NOW, P)
    assert m.model_dump() == before
    assert MatchRecord.model_validate_json(m.model_dump_json()) == m


def test_reliability_adjust_is_clamped():
    assert adjust(1.0, 0.05, P) == P.reliability_initial
    assert adjust(0.55, -0.1, P) == P.reliability_min
    assert adjust(0.7, -0.1, P) == pytest.approx(0.6)
