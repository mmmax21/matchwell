"""按接口约定（docs/superpowers/plans/2026-12-06-phase3-api-contract.md）生成 JSON。只读，不改数据库。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from matchmaker.dialogue import Display
from matchmaker.params import Params
from matchmaker.service import repo
from matchmaker.service.clock import SHANGHAI
from matchmaker.service.lifecycle import MatchRecord, deadline, result_text, user_status
from matchmaker.service.photos import PhotoStore
from matchmaker.service.tables import Match, User

WECHAT_STATUSES = frozenset({"arranged", "awaiting_feedback"})
TODO_ORDER = {"decide": 0, "confirm_plan": 1, "availability": 2, "feedback": 3, "chat": 4, "photo": 5}
TODO_BY_STATUS = {"deciding": "decide", "availability": "availability", "confirm_plan": "confirm_plan",
                  "feedback": "feedback"}


def iso(dt: datetime | None) -> str | None:
    """接口里的时间一律用上海时区的 ISO 8601（2026-12-06T20:00:00+08:00）。"""
    return None if dt is None else dt.astimezone(SHANGHAI).isoformat()


def nickname(user: User | None) -> str:
    if user is None or user.intake_state is None:
        return ""
    fact = repo.load_profile(user).facts.get("nickname")
    return str(fact.value) if fact is not None and fact.value is not None else ""


def record_of(m: Match) -> MatchRecord:
    return MatchRecord.model_validate(m.record)


def list_item(session: Session, m: Match, user_id: str, params: Params) -> dict[str, Any] | None:
    rec = record_of(m)
    status = user_status(rec, user_id)
    if status is None:
        return None
    return {"match_id": m.id, "status": status, "other_nickname": nickname(repo.get_user(session, rec.other(user_id))),
            "deadline": iso(deadline(rec, user_id, params)), "result_text": result_text(rec, user_id)}


def _wechat_visible(rec: MatchRecord) -> bool:
    return rec.status in WECHAT_STATUSES or (rec.status == "ended" and rec.ended_from in WECHAT_STATUSES)


def card(session: Session, m: Match, user_id: str, params: Params, photos: PhotoStore,
         now: datetime) -> dict[str, Any] | None:
    """这个用户看到的配对卡片。看不到时返回 None。"""
    rec = record_of(m)
    status = user_status(rec, user_id)
    if status is None:
        return None
    other = repo.get_user(session, rec.other(user_id))
    ended = status == "ended"
    display = None if ended or not m.displays or user_id not in m.displays \
        else Display.model_validate(m.displays[user_id])
    return {
        "match_id": m.id,
        "status": status,
        "deadline": iso(deadline(rec, user_id, params)),
        "other": {
            "nickname": nickname(other),
            "photos": [] if ended or other is None
            else [photos.signed_url(p.id, now) for p in repo.photos_of(session, other.id)],
        },
        "summary": display.summary if display else None,
        "match_points": list(display.match_points) if display else [],
        "uncertain": list(display.uncertain) if display else [],
        "transcript": [{"speaker": "mine" if t.speaker == user_id else "theirs", "text": t.text}
                       for t in display.transcript] if display else [],
        "plan": None if rec.plan is None else rec.plan.model_dump(mode="json"),
        "wechat": (other.wechat_id if other is not None and _wechat_visible(rec) else None),
        "result_text": result_text(rec, user_id),
    }


def matches_list(session: Session, user_id: str, params: Params) -> list[dict[str, Any]]:
    """当前用户看得到的配对，最新的在前。"""
    ms = sorted(repo.matches_of(session, user_id), key=lambda m: (m.created_at, m.id), reverse=True)
    return [item for m in ms if (item := list_item(session, m, user_id, params)) is not None]


def me(session: Session, user: User, params: Params) -> dict[str, Any]:
    state = repo.load_intake_state(user)
    stage = user.status if user.status in ("onboarding", "in_pool", "paused", "blocked") else "onboarding"
    if not state.ready_for_pool and user.status not in ("in_pool", "paused"):
        pool = "not_ready"
    elif user.status == "onboarding":
        pool = "not_ready"
    else:
        pool = "matching" if repo.has_job_run(session, "pool_open", "once") else "waiting"
    todo: list[tuple[tuple, dict[str, Any]]] = []
    for m in repo.matches_of(session, user.id, active_only=True):
        rec = record_of(m)
        kind = TODO_BY_STATUS.get(user_status(rec, user.id) or "")
        if kind is not None:
            due = deadline(rec, user.id, params)
            todo.append(((TODO_ORDER[kind], due.timestamp() if due else float("inf"), m.id),
                         {"kind": kind, "match_id": m.id}))
    if state.owner_question is not None or (user.status == "onboarding" and state.awaiting is not None):
        todo.append(((TODO_ORDER["chat"], 0, ""), {"kind": "chat"}))
    if state.photo_count < 1:
        todo.append(((TODO_ORDER["photo"], 0, ""), {"kind": "photo"}))
    return {"user_id": user.id, "nickname": nickname(user) or None, "stage": stage,
            "photo_count": state.photo_count, "pool": pool, "todo": [t for _, t in sorted(todo, key=lambda x: x[0])]}
