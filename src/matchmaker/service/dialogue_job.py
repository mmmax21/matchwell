"""推进 agent 互聊、问主人、重新校验和展示前检查（PRD 10.3、10.4、10.6）。

档案变化时阶段 3a 的对话要整份重建（DialogueRebuildRequired）：这里按最新档案重算待确认清单，取消旧的追问，
重新 start。主人回答本配对的追问而写进档案的变化，3a 允许直接 resume，不会触发重建。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from matchmaker.dialogue import (
    DialogueRebuildRequired,
    DialogueState,
    Display,
    OwnerAnswer,
    build_display,
    check_display,
)
from matchmaker.dictionary import FieldDictionary
from matchmaker.evaluate import hard_filter
from matchmaker.matching.revalidate import revalidate
from matchmaker.profile import Profile
from matchmaker.service import repo
from matchmaker.service.chat import owner_question_row_id
from matchmaker.service.clock import local_date
from matchmaker.service.flow import Deps, record_of, transition
from matchmaker.service.lifecycle import (
    AFTER_MUTUAL_YES,
    BEFORE_SHOWN,
    DialogueFinished,
    DialogueRestarted,
    DialogueStarted,
    HardFail,
    OwnerAsked,
    OwnerResolved,
    OwnerTimeout,
)
from matchmaker.service.tables import Match

log = logging.getLogger("matchmaker.service.dialogue_job")
MAX_STEPS = 8          # 一次推进里同一配对最多走几步（防止规则出错时死循环）


# ---------------------------------------------------------------- 小工具


def pending_for(a: Profile, b: Profile, dictionary: FieldDictionary, as_of: date) -> dict[str, list[str]]:
    """待确认清单：a 的偏好判断 b 时不知道的字段要去问 b，反之亦然（和匹配算法一致）。"""
    r = hard_filter(a, b, dictionary, as_of)
    return {b.user_id: list(r.a_to_b.pending_fields), a.user_id: list(r.b_to_a.pending_fields)}


def profiles_of(session: Session, m: Match) -> tuple[Profile, Profile]:
    def load(uid: str) -> Profile:
        user = repo.get_user(session, uid)
        return repo.load_profile(user).model_copy(update={"status": "in_pool", "user_id": uid})
    return load(m.a_id), load(m.b_id)


def generation(m: Match) -> int:
    return int((m.detail or {}).get("dialogue_gen", 0))


def dialogue_state(m: Match) -> DialogueState | None:
    return DialogueState.model_validate(m.dialogue_state) if m.dialogue_state else None


def displays_of(m: Match) -> dict[str, Display]:
    return {uid: Display.model_validate(d) for uid, d in (m.displays or {}).items()}


def _stage_for_revalidate(status: str) -> str:
    if status in BEFORE_SHOWN:
        return "before_shown"
    if status == "deciding":
        return "deciding"
    return "after_mutual_yes"


def _build_displays(deps: Deps, state: DialogueState, a: Profile, b: Profile,
                    today: date) -> tuple[dict[str, Display] | None, list]:
    """给双方各建展示材料并检查。需要重建时返回 (None, [])。"""
    eng = deps.dialogue_engine
    approved = {uid: eng.approved_fields(state, uid) for uid in (a.user_id, b.user_id)}
    try:
        displays = {
            a.user_id: build_display(state, a, b, deps.dictionary, deps.dialogue_params, deps.summary_model, today,
                                     approved_other=approved[b.user_id]),
            b.user_id: build_display(state, b, a, deps.dictionary, deps.dialogue_params, deps.summary_model, today,
                                     approved_other=approved[a.user_id]),
        }
    except DialogueRebuildRequired:
        return None, []
    violations = check_display(state, a, b, list(displays.values()), deps.dictionary, today, approved=approved)
    if any(v.kind == "rebuild_required" for v in violations):
        return None, []
    return displays, violations


def _dump_displays(displays: dict[str, Display] | None) -> dict | None:
    return None if displays is None else {uid: d.model_dump(mode="json") for uid, d in displays.items()}


# ---------------------------------------------------------------- 推进


def advance_dialogues(session: Session, deps: Deps, now: datetime) -> None:
    """推进所有 assigned、dialogue、waiting_owner 的配对。"""
    for mid in [m.id for m in repo.matches_with_status(session, "assigned", "dialogue", "waiting_owner")]:
        advance_one(session, deps, mid, now)


def advance_one(session: Session, deps: Deps, mid: str, now: datetime) -> None:
    today = local_date(now)
    for _ in range(MAX_STEPS):
        m = repo.get_match(session, mid)
        status = m.status
        if status == "assigned":
            a, b = profiles_of(session, m)
            if revalidate(a, b, "before_shown", deps.dictionary, today) != "keep":
                transition(session, deps, m, HardFail(), now)
                return
            state = deps.dialogue_engine.start(pending_for(a, b, deps.dictionary, today), a, b, today)
            detail = {**(m.detail or {}), "pending": pending_for(a, b, deps.dictionary, today)}
            transition(session, deps, m, DialogueStarted(), now, dialogue_state=state.model_dump(mode="json"),
                       detail=detail)
        elif status == "dialogue":
            state = dialogue_state(m)
            if state is None:
                restart(session, deps, m, now)
            elif state.status == "waiting_owner":
                _ask_owners(session, deps, m, state, now)
            elif state.status == "finished":
                _finish(session, deps, m, state, now)
                return
            else:
                restart(session, deps, m, now)
        elif status == "waiting_owner":
            if not _collect_and_resume(session, deps, m, now):
                return
        else:
            return
    log.warning("配对 %s 在一次推进里走了 %d 步还没停下", mid, MAX_STEPS)


def _ask_owners(session: Session, deps: Deps, m: Match, state: DialogueState, now: datetime) -> None:
    gen = generation(m)
    open_questions = [q for q in state.owner_questions if q.id not in state.resolved_questions]
    deps.chat_service.enqueue_owner_questions(session, m.id, open_questions, now, generation=gen)
    users = sorted({q.user_id for q in open_questions})
    transition(session, deps, repo.get_match(session, m.id), OwnerAsked(users=users), now)


def _collect_and_resume(session: Session, deps: Deps, m: Match, now: datetime) -> bool:
    """收集这个配对的问题状态。有可以处理的（已回答、不想说、超时）就 resume；返回是否有进展。"""
    today = local_date(now)
    gen = generation(m)
    state = dialogue_state(m)
    if state is None:
        restart(session, deps, m, now)
        return True
    rows = [r for r in repo.owner_questions_of_match(session, m.id)
            if r.id == owner_question_row_id(m.id, r.question_id, gen)]
    deadline = timedelta(hours=deps.params.owner_answer_hours)
    answers: dict[str, OwnerAnswer] = {}
    answered_users: set[str] = set()
    silent_users: set[str] = set()
    for r in rows:
        if r.question_id in state.resolved_questions:
            continue
        if r.status in ("answered", "declined"):
            answers[r.question_id] = OwnerAnswer(status=r.status, extra_topic=r.extra_topic)
            answered_users.add(r.user_id)
        elif r.status in ("queued", "asked") and now >= r.created_at + deadline:
            answers[r.question_id] = OwnerAnswer(status="expired")
            silent_users.add(r.user_id)
        elif r.status in ("expired", "cancelled"):
            answers[r.question_id] = OwnerAnswer(status="expired")
    for q in state.owner_questions:              # 自定义确认项不转给主人（见 ChatService），直接当作没问到
        if q.kind == "custom" and q.id not in state.resolved_questions:
            answers[q.id] = OwnerAnswer(status="expired")
    if not answers:
        return False
    a, b = profiles_of(session, m)
    if revalidate(a, b, "before_shown", deps.dictionary, today) != "keep":
        transition(session, deps, m, HardFail(), now)            # 悄悄结束，双方都不知道（PRD 10.4）
        return True
    try:
        state = deps.dialogue_engine.resume(state, a, b, answers, today)
    except DialogueRebuildRequired:
        restart(session, deps, m, now)
        return True
    for r in rows:
        if r.question_id in answers and r.status in ("queued", "asked"):
            deps.chat_service.close_owner_question(session, r, "expired", now)
    answered_users -= silent_users
    event = OwnerTimeout(silent=sorted(silent_users), answered=sorted(answered_users)) if silent_users \
        else OwnerResolved(answered=sorted(answered_users))
    transition(session, deps, repo.get_match(session, m.id), event, now, dialogue_state=state.model_dump(mode="json"))
    return True


def _finish(session: Session, deps: Deps, m: Match, state: DialogueState, now: datetime) -> None:
    today = local_date(now)
    a, b = profiles_of(session, m)
    if revalidate(a, b, "before_shown", deps.dictionary, today) != "keep":
        transition(session, deps, m, HardFail(), now)
        return
    displays, violations = _build_displays(deps, state, a, b, today)
    if displays is None:
        restart(session, deps, m, now)
        return
    if violations:
        log.warning("配对 %s 展示前检查没通过，转人工处理：%s", m.id, [v.kind for v in violations])
    transition(session, deps, m, DialogueFinished(check_ok=not violations), now, displays=_dump_displays(displays),
               detail={**(m.detail or {}), "violations": [v.model_dump(mode="json") for v in violations]})


def restart(session: Session, deps: Deps, m: Match, now: datetime) -> None:
    """档案变了：取消旧追问，按最新档案重算待确认清单，重新开始对话（PRD 7.3 收紧立即生效）。"""
    today = local_date(now)
    for row in repo.owner_questions_of_match(session, m.id):
        deps.chat_service.close_owner_question(session, row, "cancelled", now)
    m = repo.get_match(session, m.id)
    a, b = profiles_of(session, m)
    pending = pending_for(a, b, deps.dictionary, today)
    state = deps.dialogue_engine.start(pending, a, b, today)
    detail = {**(m.detail or {}), "pending": pending, "dialogue_gen": generation(m) + 1}
    transition(session, deps, m, DialogueRestarted(), now, dialogue_state=state.model_dump(mode="json"),
               displays=None, detail=detail, a_version=a.profile_version, b_version=b.profile_version)


def ensure_fresh(session: Session, deps: Deps, m: Match, now: datetime) -> bool:
    """展示前（ready）再按最新档案核对一次材料；不再成立时重新开始对话，返回 False。"""
    state = dialogue_state(m)
    if state is None:
        restart(session, deps, m, now)
        return False
    a, b = profiles_of(session, m)
    today = local_date(now)
    if revalidate(a, b, "before_shown", deps.dictionary, today) != "keep":
        transition(session, deps, m, HardFail(), now)
        return False
    displays = displays_of(m)
    approved = {uid: deps.dialogue_engine.approved_fields(state, uid) for uid in (a.user_id, b.user_id)}
    violations = check_display(state, a, b, [displays[u] for u in (a.user_id, b.user_id) if u in displays],
                               deps.dictionary, today, approved=approved) if len(displays) == 2 else ["missing"]
    if violations:
        restart(session, deps, m, now)
        return False
    return True


# ---------------------------------------------------------------- 档案变化


def on_profile_changed(session: Session, deps: Deps, user_id: str, now: datetime) -> None:
    """重新校验这个用户所有进行中的配对（PRD 9.6）。展示之前的配对在推进或展示时再按最新档案重建；
    已经展示的配对按最新档案刷新展示材料，收紧的信息立即从卡片上消失。"""
    today = local_date(now)
    for m in repo.matches_of(session, user_id, active_only=True):
        a, b = profiles_of(session, m)
        status = record_of(m).status
        action = revalidate(a, b, _stage_for_revalidate(status), deps.dictionary, today)
        if action != "keep" and status not in AFTER_MUTUAL_YES:
            transition(session, deps, m, HardFail(), now)
            continue
        if status not in BEFORE_SHOWN:
            refresh_shown_displays(session, deps, m, now)


def refresh_shown_displays(session: Session, deps: Deps, m: Match, now: datetime) -> None:
    """已展示的配对：用最新档案重新生成一段不带追问的对话和展示材料；检查不过就不再展示材料。"""
    today = local_date(now)
    a, b = profiles_of(session, m)
    state = dialogue_state(m)
    if state is not None:
        displays, violations = _build_displays(deps, state, a, b, today)
        if displays is not None and not violations:
            return                                          # 原来的材料仍然成立
    fresh = deps.dialogue_engine.start({}, a, b, today)
    displays, violations = (None, []) if fresh.status != "finished" else _build_displays(deps, fresh, a, b, today)
    ok = displays is not None and not violations
    repo.update_match(session, m, dialogue_state=fresh.model_dump(mode="json"),
                      displays=_dump_displays(displays) if ok else None)
