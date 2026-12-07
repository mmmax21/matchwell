"""配对流程的状态机（PRD 9.3、10.3、10.4、11、12）。纯函数，不碰数据库。

apply(配对, 事件, 现在, 参数) 返回新的配对和要做的副作用（通知、可靠度、交换微信）。
due(配对, 现在, 参数) 给出到期该发生的超时事件；调用方每次只处理第一个，处理完再问一次 due。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

Date = date      # Slot、Plan 里有名为 date 的字段，注解用这个别名
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from matchmaker.params import Params
from matchmaker.service.clock import local_date

Status = Literal["assigned", "dialogue", "waiting_owner", "review", "ready", "deciding", "scheduling",
                 "plan_proposed", "arranged", "awaiting_feedback", "ended"]
Result = Literal["hard_fail", "not_matched", "schedule_failed", "met", "not_met", "inconsistent",
                 "no_feedback", "cancelled"]
Period = Literal["morning", "afternoon", "evening"]

BEFORE_SHOWN: frozenset[str] = frozenset({"assigned", "dialogue", "waiting_owner", "review", "ready"})
AFTER_MUTUAL_YES: frozenset[str] = frozenset({"scheduling", "plan_proposed", "arranged", "awaiting_feedback"})
SLOT_STATUSES: frozenset[str] = BEFORE_SHOWN | {"deciding", "scheduling", "plan_proposed"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Slot(_Model):
    date: Date
    period: Period


class Availability(_Model):
    slots: list[Slot]
    districts: list[str]
    wechat_id: str


class Plan(_Model):
    date: Date | None = None
    period: Period | None = None
    district: str | None = None
    self_arranged: bool = False


class Feedback(_Model):
    met: Literal["yes", "rescheduled", "no"]
    new_date: Date | None = None
    meet_again: bool | None = None
    as_described: bool | None = None


class Side(_Model):
    decision: Literal["unshown", "deciding", "yes", "no", "timeout"] = "unshown"
    shown_at: datetime | None = None
    reject_reason: str | None = None
    reject_note: str | None = None
    availability: Availability | None = None
    availability_round: int = 0
    plan_accepted: bool | None = None
    feedback: Feedback | None = None
    cancel_seen: str | None = None         # 配对被取消时，这一方看到的话（看不到时为 None）


class MatchRecord(_Model):
    id: str
    a_id: str
    b_id: str
    status: Status = "assigned"
    result: Result | None = None
    sides: dict[str, Side]
    plan: Plan | None = None
    schedule_round: int = 1
    stage_started_at: datetime
    meet_date: Date | None = None
    owner_wait_started_at: datetime | None = None
    ended_from: Status | None = None       # 结束前处在哪个状态（决定对方看到什么）
    cancelled_by: str | None = None

    @classmethod
    def new(cls, match_id: str, a_id: str, b_id: str, now: datetime) -> "MatchRecord":
        return cls(id=match_id, a_id=a_id, b_id=b_id, sides={a_id: Side(), b_id: Side()}, stage_started_at=now)

    def other(self, user_id: str) -> str:
        if user_id not in self.sides:
            raise KeyError(user_id)
        return self.b_id if user_id == self.a_id else self.a_id

    @property
    def users(self) -> tuple[str, str]:
        return self.a_id, self.b_id


class Effect(_Model):
    kind: Literal["notify", "reliability", "exchange_wechat"]
    user_id: str
    detail: str = ""        # notify：通知种类；reliability：原因
    delta: float = 0.0


class InvalidTransition(Exception):
    pass


# ---------------------------------------------------------------- 事件


class _Event(_Model):
    pass


class DialogueStarted(_Event):
    kind: Literal["dialogue_started"] = "dialogue_started"


class DialogueRestarted(_Event):
    """档案变了，对话要按最新档案重新开始（阶段 3a 的 DialogueRebuildRequired）。"""
    kind: Literal["dialogue_restarted"] = "dialogue_restarted"


class OwnerAsked(_Event):
    kind: Literal["owner_asked"] = "owner_asked"
    users: list[str]                       # 这次被问的主人


class OwnerResolved(_Event):
    kind: Literal["owner_resolved"] = "owner_resolved"
    answered: list[str] = Field(default_factory=list)     # 按时回答（含"不想说"）的主人，各加一次可靠度


class OwnerTimeout(_Event):
    kind: Literal["owner_timeout"] = "owner_timeout"
    silent: list[str] = Field(default_factory=list)       # 超时没回答的主人，各减一次可靠度
    answered: list[str] = Field(default_factory=list)


class DialogueFinished(_Event):
    kind: Literal["dialogue_finished"] = "dialogue_finished"
    check_ok: bool


class HardFail(_Event):
    kind: Literal["hard_fail"] = "hard_fail"


class Shown(_Event):
    kind: Literal["shown"] = "shown"
    user: str


class Decided(_Event):
    kind: Literal["decided"] = "decided"
    user: str
    decision: Literal["yes", "no"]
    reason: str | None = None
    note: str | None = None


class DecisionTimeout(_Event):
    kind: Literal["decision_timeout"] = "decision_timeout"
    user: str


class AvailabilitySubmitted(_Event):
    kind: Literal["availability_submitted"] = "availability_submitted"
    user: str
    availability: Availability


class PlanComputed(_Event):
    kind: Literal["plan_computed"] = "plan_computed"
    plan: Plan | None


class ScheduleTimeout(_Event):
    kind: Literal["schedule_timeout"] = "schedule_timeout"


class PlanAnswered(_Event):
    kind: Literal["plan_answered"] = "plan_answered"
    user: str
    accept: bool


class PlanTimeout(_Event):
    kind: Literal["plan_timeout"] = "plan_timeout"


class MeetDayPassed(_Event):
    kind: Literal["meet_day_passed"] = "meet_day_passed"


class FeedbackSubmitted(_Event):
    kind: Literal["feedback_submitted"] = "feedback_submitted"
    user: str
    feedback: Feedback


class FeedbackTimeout(_Event):
    kind: Literal["feedback_timeout"] = "feedback_timeout"


class Cancelled(_Event):
    kind: Literal["cancelled"] = "cancelled"
    user: str
    why: Literal["deleted", "paused_by_admin", "blocked"] = "deleted"


Event = Annotated[Union[DialogueStarted, DialogueRestarted, OwnerAsked, OwnerResolved, OwnerTimeout,
                        DialogueFinished, HardFail, Shown, Decided, DecisionTimeout, AvailabilitySubmitted,
                        PlanComputed, ScheduleTimeout, PlanAnswered, PlanTimeout, MeetDayPassed,
                        FeedbackSubmitted, FeedbackTimeout, Cancelled], Field(discriminator="kind")]

# ---------------------------------------------------------------- 文案

NOT_MATCHED_TEXT = "这次没有匹配成功"
CANCELLED_AFTER_YES_TEXT = "对方暂时无法继续，这次见面取消了"
RESULT_TEXTS: dict[str, str] = {
    "not_matched": NOT_MATCHED_TEXT,
    "schedule_failed": "这次没能约上见面的时间，配对结束了",
    "met": "你们已经见过面了，谢谢你的反馈",
    "not_met": "这次没有见成，配对结束了",
    "inconsistent": "谢谢你的反馈，这次配对结束了",
    "no_feedback": "这次配对结束了",
}


# ---------------------------------------------------------------- 小工具


def _bad(m: MatchRecord, event) -> InvalidTransition:
    return InvalidTransition(f"配对 {m.id} 在 {m.status} 状态下不能处理 {event.kind}")


def _notify(user_id: str, kind: str) -> Effect:
    return Effect(kind="notify", user_id=user_id, detail=kind)


def _reward(user_id: str, params: Params, why: str) -> Effect:
    return Effect(kind="reliability", user_id=user_id, detail=why, delta=params.reliability_reward)


def _penalty(user_id: str, params: Params, why: str) -> Effect:
    return Effect(kind="reliability", user_id=user_id, detail=why, delta=-params.reliability_penalty)


def _side(m: MatchRecord, user_id: str, event) -> Side:
    if user_id not in m.sides:
        raise InvalidTransition(f"{user_id} 不属于配对 {m.id}（{event.kind}）")
    return m.sides[user_id]


def _end(m: MatchRecord, result: str, now: datetime) -> None:
    m.ended_from = m.status
    m.status = "ended"
    m.result = result
    m.stage_started_at = now


def _start_schedule_round(m: MatchRecord, round_no: int, now: datetime, fx: list[Effect]) -> None:
    m.status = "scheduling"
    m.schedule_round = round_no
    m.plan = None
    m.stage_started_at = now
    for uid in m.users:
        m.sides[uid].availability = None
        m.sides[uid].plan_accepted = None
        fx.append(_notify(uid, "availability"))


def _self_arranged(m: MatchRecord, now: datetime, params: Params, fx: list[Effect]) -> None:
    m.plan = Plan(self_arranged=True)
    _arranged(m, local_date(now) + timedelta(days=params.self_arranged_feedback_days), now, fx)


def _arranged(m: MatchRecord, meet_date: date, now: datetime, fx: list[Effect]) -> None:
    m.status = "arranged"
    m.meet_date = meet_date
    m.stage_started_at = now
    for uid in m.users:
        fx.append(Effect(kind="exchange_wechat", user_id=uid))
        fx.append(_notify(uid, "arranged"))


def _merge_decisions(m: MatchRecord, now: datetime, fx: list[Effect]) -> None:
    """PRD 11.3：任一方不愿意或超时，等双方都有结果后，两边才看到同一句话。"""
    finals = {"yes", "no", "timeout"}
    a, b = (m.sides[u] for u in m.users)
    negative = [u for u in m.users if m.sides[u].decision in ("no", "timeout")]
    unshown = [u for u in m.users if m.sides[u].decision == "unshown"]
    if negative and unshown:
        _end(m, "not_matched", now)                  # 另一方永远看不到这个配对，不通知
        return
    if a.decision in finals and b.decision in finals:
        if a.decision == "yes" and b.decision == "yes":
            _start_schedule_round(m, 1, now, fx)
        else:
            _end(m, "not_matched", now)
            fx.extend(_notify(u, "result") for u in m.users)


def _finish_feedback(m: MatchRecord, now: datetime) -> None:
    answers = [m.sides[u].feedback.met for u in m.users if m.sides[u].feedback is not None]
    if not answers:
        result = "no_feedback"
    elif "yes" in answers and "no" in answers:
        result = "inconsistent"
    elif "yes" in answers:
        result = "met"
    else:
        result = "not_met"
    _end(m, result, now)


# ---------------------------------------------------------------- apply


def apply(m: MatchRecord, event, now: datetime, params: Params) -> tuple[MatchRecord, list[Effect]]:
    m = m.model_copy(deep=True)
    fx: list[Effect] = []
    k = event.kind
    st = m.status

    if st == "ended":
        raise _bad(m, event)

    if k == "cancelled":
        _side(m, event.user, event)
        other = m.other(event.user)
        if st in BEFORE_SHOWN:
            seen = None
        elif st == "deciding":
            seen = NOT_MATCHED_TEXT if m.sides[other].decision != "unshown" else None
        else:
            seen = CANCELLED_AFTER_YES_TEXT
        m.sides[other].cancel_seen = seen
        m.cancelled_by = event.user
        _end(m, "cancelled", now)
        if seen is not None:
            fx.append(_notify(other, "result"))
        return m, fx

    if k == "hard_fail":
        if st in BEFORE_SHOWN:
            _end(m, "hard_fail", now)                # 没有任何通知
        elif st == "deciding":
            _end(m, "not_matched", now)
            fx.extend(_notify(u, "result") for u in m.users if m.sides[u].decision != "unshown")
        else:
            raise _bad(m, event)                     # 双方同意之后不自动结束（PRD 9.6）
        return m, fx

    if k == "dialogue_started" and st == "assigned":
        m.status = "dialogue"
        m.stage_started_at = now
    elif k == "dialogue_restarted" and st in ("dialogue", "waiting_owner", "review", "ready"):
        m.status = "dialogue"
        m.owner_wait_started_at = None
        m.stage_started_at = now
    elif k == "owner_asked" and st == "dialogue":
        m.status = "waiting_owner"
        m.owner_wait_started_at = now
        fx.extend(_notify(u, "question") for u in sorted(set(event.users)))
    elif k in ("owner_resolved", "owner_timeout") and st == "waiting_owner":
        m.status = "dialogue"
        m.owner_wait_started_at = None
        fx.extend(_reward(u, params, "owner_answer") for u in sorted(set(event.answered)))
        if k == "owner_timeout":
            fx.extend(_penalty(u, params, "owner_timeout") for u in sorted(set(event.silent)))
    elif k == "dialogue_finished" and st == "dialogue":
        m.status = "ready" if event.check_ok else "review"
        m.stage_started_at = now
    elif k == "shown" and st in ("ready", "deciding"):
        side = _side(m, event.user, event)
        if side.decision != "unshown":
            raise _bad(m, event)
        side.decision, side.shown_at = "deciding", now
        m.status = "deciding"
        fx.append(_notify(event.user, "new_match"))
    elif k == "decided" and st == "deciding":
        side = _side(m, event.user, event)
        if side.decision != "deciding":
            raise _bad(m, event)
        side.decision = event.decision
        if event.decision == "no":
            side.reject_reason, side.reject_note = event.reason, event.note
        fx.append(_reward(event.user, params, "decision"))       # 不愿意也按时做了决定，不扣分
        _merge_decisions(m, now, fx)
    elif k == "decision_timeout" and st == "deciding":
        side = _side(m, event.user, event)
        if side.decision != "deciding" or side.shown_at is None \
                or now < side.shown_at + timedelta(hours=params.decision_hours):
            raise _bad(m, event)
        side.decision = "timeout"
        if m.sides[m.other(event.user)].decision != "no":
            fx.append(_penalty(event.user, params, "decision_timeout"))
        _merge_decisions(m, now, fx)
    elif k == "availability_submitted" and st == "scheduling":
        side = _side(m, event.user, event)
        if side.availability is not None:
            raise _bad(m, event)
        side.availability = event.availability
        side.availability_round = m.schedule_round
        fx.append(_reward(event.user, params, "availability"))
    elif k == "plan_computed" and st == "scheduling":
        if any(m.sides[u].availability is None for u in m.users):
            raise _bad(m, event)
        if event.plan is not None:
            m.status, m.plan, m.stage_started_at = "plan_proposed", event.plan, now
            fx.extend(_notify(u, "confirm_plan") for u in m.users)
        elif m.schedule_round == 1:
            _start_schedule_round(m, 2, now, fx)
        else:
            _self_arranged(m, now, params, fx)
    elif k == "schedule_timeout" and st == "scheduling":
        if now < m.stage_started_at + timedelta(hours=params.schedule_availability_hours):
            raise _bad(m, event)
        fx.extend(_penalty(u, params, "availability_timeout") for u in m.users if m.sides[u].availability is None)
        _end(m, "schedule_failed", now)
        fx.extend(_notify(u, "result") for u in m.users)
    elif k == "plan_answered" and st == "plan_proposed":
        side = _side(m, event.user, event)
        if side.plan_accepted is not None:
            raise _bad(m, event)
        side.plan_accepted = event.accept
        fx.append(_reward(event.user, params, "plan"))
        if not event.accept:
            if m.schedule_round == 1:
                _start_schedule_round(m, 2, now, fx)
            else:
                _self_arranged(m, now, params, fx)
        elif all(m.sides[u].plan_accepted for u in m.users):
            _arranged(m, m.plan.date, now, fx)
    elif k == "plan_timeout" and st == "plan_proposed":
        if now < m.stage_started_at + timedelta(hours=params.schedule_confirm_hours):
            raise _bad(m, event)
        fx.extend(_penalty(u, params, "plan_timeout") for u in m.users if m.sides[u].plan_accepted is None)
        _end(m, "schedule_failed", now)
        fx.extend(_notify(u, "result") for u in m.users)
    elif k == "meet_day_passed" and st == "arranged":
        if m.meet_date is None or local_date(now) <= m.meet_date:
            raise _bad(m, event)
        m.status, m.stage_started_at = "awaiting_feedback", now
        for u in m.users:
            m.sides[u].feedback = None
            fx.append(_notify(u, "feedback"))
    elif k == "feedback_submitted" and st == "awaiting_feedback":
        side = _side(m, event.user, event)
        if side.feedback is not None:
            raise _bad(m, event)
        fx.append(_reward(event.user, params, "feedback"))
        if event.feedback.met == "rescheduled":
            if event.feedback.new_date is None:
                raise InvalidTransition("改期必须带新的日期")
            m.meet_date = event.feedback.new_date
            m.status, m.stage_started_at = "arranged", now
            for u in m.users:
                m.sides[u].feedback = None
        else:
            side.feedback = event.feedback
            if all(m.sides[u].feedback is not None for u in m.users):
                _finish_feedback(m, now)
    elif k == "feedback_timeout" and st == "awaiting_feedback":
        if now < m.stage_started_at + timedelta(hours=params.feedback_answer_hours):
            raise _bad(m, event)
        _finish_feedback(m, now)                     # 不影响可靠度
    else:
        raise _bad(m, event)
    return m, fx


# ---------------------------------------------------------------- 到期事件


def due(m: MatchRecord, now: datetime, params: Params) -> list:
    st = m.status
    if st == "deciding":
        return [DecisionTimeout(user=u) for u in sorted(m.users)
                if m.sides[u].decision == "deciding" and m.sides[u].shown_at is not None
                and now >= m.sides[u].shown_at + timedelta(hours=params.decision_hours)]
    if st == "scheduling" and now >= m.stage_started_at + timedelta(hours=params.schedule_availability_hours):
        return [ScheduleTimeout()]
    if st == "plan_proposed" and now >= m.stage_started_at + timedelta(hours=params.schedule_confirm_hours):
        return [PlanTimeout()]
    if st == "arranged" and m.meet_date is not None and local_date(now) > m.meet_date:
        return [MeetDayPassed()]
    if st == "awaiting_feedback" and now >= m.stage_started_at + timedelta(hours=params.feedback_answer_hours):
        return [FeedbackTimeout()]
    return []


def deadline(m: MatchRecord, user_id: str, params: Params) -> datetime | None:
    """这个用户当前要做的事的截止时间（接口里的 deadline）。"""
    side = m.sides.get(user_id)
    if side is None:
        return None
    if m.status == "deciding" and side.decision == "deciding" and side.shown_at is not None:
        return side.shown_at + timedelta(hours=params.decision_hours)
    if m.status == "scheduling":
        return m.stage_started_at + timedelta(hours=params.schedule_availability_hours)
    if m.status == "plan_proposed":
        return m.stage_started_at + timedelta(hours=params.schedule_confirm_hours)
    if m.status == "awaiting_feedback":
        return m.stage_started_at + timedelta(hours=params.feedback_answer_hours)
    return None


# ---------------------------------------------------------------- 视角


def occupies_slot(m: MatchRecord) -> bool:
    """从分配到确认方案之前都占名额；交换微信（arranged）后释放。"""
    return m.status in SLOT_STATUSES


def user_status(m: MatchRecord, user_id: str) -> str | None:
    """接口约定里这个用户看到的 status；None 表示这个用户看不到这个配对。"""
    side = m.sides.get(user_id)
    if side is None:
        return None
    st = m.status
    if st in BEFORE_SHOWN:
        return None
    if st == "deciding":
        if side.decision == "deciding":
            return "deciding"
        if side.decision in ("yes", "no", "timeout"):
            return "waiting_other"
        return None
    if st == "scheduling":
        return "availability" if side.availability is None else "waiting_availability"
    if st == "plan_proposed":
        return "confirm_plan" if side.plan_accepted is None else "waiting_plan"
    if st == "arranged":
        return "arranged"
    if st == "awaiting_feedback":
        return "feedback" if side.feedback is None else "arranged"
    # ended
    if m.result == "hard_fail" or side.shown_at is None:
        return None
    if m.result == "cancelled" and m.cancelled_by != user_id and side.cancel_seen is None:
        return None
    return "ended"


def result_text(m: MatchRecord, user_id: str) -> str | None:
    if m.status != "ended" or user_status(m, user_id) is None:
        return None
    if m.result == "cancelled":
        side = m.sides[user_id]
        return side.cancel_seen or (NOT_MATCHED_TEXT if m.ended_from == "deciding" else CANCELLED_AFTER_YES_TEXT)
    return RESULT_TEXTS.get(m.result or "", RESULT_TEXTS["no_feedback"])
