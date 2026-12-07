"""存取函数。只管读写，不含任何业务规则。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime
from typing import Any, Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from matchmaker.intake.state import IntakeState
from matchmaker.params import Params
from matchmaker.profile import Profile
from matchmaker.service.clock import local_date
from matchmaker.service.tables import (
    JobRun,
    Match,
    Message,
    Outbox,
    OwnerQuestionRow,
    Photo,
    SessionToken,
    User,
    Vector,
)


class StaleMatch(Exception):
    """配对在读出之后被别人改过（乐观锁版本不符）。"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


# ---------------------------------------------------------------- 用户


def create_user(session: Session, phone: str | None, now: datetime, *, user_id: str | None = None,
                reliability: float | None = None) -> User:
    user = User(id=user_id or new_id("u"), phone=phone, status="onboarding",
                reliability=Params().reliability_initial if reliability is None else reliability,
                intake_state=None, profile_version=0, created_at=now)
    session.add(user)
    session.flush()
    return user


def get_user(session: Session, user_id: str) -> User | None:
    return session.get(User, user_id)


def get_user_by_phone(session: Session, phone: str) -> User | None:
    return session.scalars(select(User).where(User.phone == phone)).first()


def all_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.id)))


def users_with_status(session: Session, *statuses: str) -> list[User]:
    return list(session.scalars(select(User).where(User.status.in_(statuses)).order_by(User.id)))


def load_intake_state(user: User) -> IntakeState:
    if not user.intake_state:
        return IntakeState(profile=Profile(user_id=user.id))
    return IntakeState.model_validate(user.intake_state)


def save_intake_state(session: Session, user: User, state: IntakeState) -> None:
    user.intake_state = state.model_dump(mode="json")
    user.profile_version = state.profile.profile_version
    session.flush()


def load_profile(user: User) -> Profile:
    return load_intake_state(user).profile


# ---------------------------------------------------------------- 登录会话


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def add_session(session: Session, user_id: str, token: str, expires_at: datetime, now: datetime) -> None:
    session.add(SessionToken(token=token_hash(token), user_id=user_id, expires_at=expires_at, created_at=now))
    session.flush()


def user_for_token(session: Session, token: str, now: datetime) -> User | None:
    row = session.get(SessionToken, token_hash(token))
    if row is None or row.expires_at <= now:
        return None
    return session.get(User, row.user_id)


def delete_session(session: Session, token: str) -> None:
    session.execute(delete(SessionToken).where(SessionToken.token == token_hash(token)))


def delete_sessions_of(session: Session, user_id: str) -> None:
    session.execute(delete(SessionToken).where(SessionToken.user_id == user_id))


# ---------------------------------------------------------------- 聊天消息


def append_message(session: Session, user_id: str, role: str, text: str, now: datetime) -> Message:
    last = session.scalar(select(func.max(Message.seq)).where(Message.user_id == user_id)) or 0
    msg = Message(user_id=user_id, seq=last + 1, role=role, text=text, created_at=now)
    session.add(msg)
    session.flush()
    return msg


def messages_after(session: Session, user_id: str, after: int | None) -> list[Message]:
    q = select(Message).where(Message.user_id == user_id)
    if after is not None:
        q = q.where(Message.seq > after)
    return list(session.scalars(q.order_by(Message.seq)))


def delete_messages_of(session: Session, user_id: str) -> None:
    session.execute(delete(Message).where(Message.user_id == user_id))


# ---------------------------------------------------------------- 照片和向量


def photos_of(session: Session, user_id: str) -> list[Photo]:
    return list(session.scalars(select(Photo).where(Photo.user_id == user_id).order_by(Photo.position, Photo.id)))


def get_vector(session: Session, user_id: str) -> Vector | None:
    return session.get(Vector, user_id)


def all_vectors(session: Session) -> list[Vector]:
    return list(session.scalars(select(Vector)))


# ---------------------------------------------------------------- 配对


def match_id(a_id: str, b_id: str, day: date) -> str:
    """同一对一天最多产生一个配对，所以用(双方, 日期)算出确定的 id，重复插入会被主键挡住。"""
    lo, hi = sorted((a_id, b_id))
    return "m_" + hashlib.sha256(f"{lo}|{hi}|{day.isoformat()}".encode("utf-8")).hexdigest()[:16]


def create_match(session: Session, a_id: str, b_id: str, now: datetime, *, record: dict[str, Any],
                 status: str = "assigned", a_version: int = 0, b_version: int = 0,
                 scores: dict | None = None, detail: dict | None = None, day: date | None = None) -> Match:
    lo, hi = sorted((a_id, b_id))
    m = Match(id=match_id(lo, hi, day or local_date(now)), a_id=lo, b_id=hi, record=record, status=status,
              occupies_slot=True, a_version=a_version, b_version=b_version, scores=scores, detail=detail,
              version=1, created_at=now)
    session.add(m)
    session.flush()
    return m


def get_match(session: Session, mid: str) -> Match | None:
    return session.get(Match, mid)


def matches_of(session: Session, user_id: str, *, active_only: bool = False) -> list[Match]:
    q = select(Match).where((Match.a_id == user_id) | (Match.b_id == user_id))
    if active_only:
        q = q.where(Match.status != "ended")
    return list(session.scalars(q.order_by(Match.created_at, Match.id)))


def matches_with_status(session: Session, *statuses: str) -> list[Match]:
    return list(session.scalars(select(Match).where(Match.status.in_(statuses)).order_by(Match.id)))


def all_matches(session: Session) -> list[Match]:
    return list(session.scalars(select(Match).order_by(Match.id)))


def update_match(session: Session, m: Match, **values: Any) -> Match:
    """带乐观锁更新：只有库里的版本还等于 m.version 才写入，并把版本加 1；否则抛 StaleMatch。"""
    expected = m.version
    result = session.execute(
        update(Match).where(Match.id == m.id, Match.version == expected)
        .values(**values, version=expected + 1)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        session.expire(m)
        raise StaleMatch(m.id)
    session.expire(m)
    session.refresh(m)
    return m


# ---------------------------------------------------------------- 给主人的问题


def add_owner_question(session: Session, row: OwnerQuestionRow) -> bool:
    """同一个问题只入队一次；已有时返回 False。"""
    if session.get(OwnerQuestionRow, row.id) is not None:
        return False
    session.add(row)
    session.flush()
    return True


def owner_questions_of_match(session: Session, mid: str) -> list[OwnerQuestionRow]:
    return list(session.scalars(select(OwnerQuestionRow).where(OwnerQuestionRow.match_id == mid)
                                .order_by(OwnerQuestionRow.created_at, OwnerQuestionRow.id)))


def owner_questions_of_user(session: Session, user_id: str, *statuses: str) -> list[OwnerQuestionRow]:
    q = select(OwnerQuestionRow).where(OwnerQuestionRow.user_id == user_id)
    if statuses:
        q = q.where(OwnerQuestionRow.status.in_(statuses))
    return list(session.scalars(q.order_by(OwnerQuestionRow.created_at, OwnerQuestionRow.id)))


def get_owner_question(session: Session, qid: str) -> OwnerQuestionRow | None:
    return session.get(OwnerQuestionRow, qid)


# ---------------------------------------------------------------- 发件箱和任务记录


def _insert_unique(session: Session, row) -> bool:
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        return False
    return True


def outbox_add(session: Session, user_id: str, kind: str, dedupe_key: str, now: datetime) -> bool:
    """写一条通知；同一个 dedupe_key 只写一次，重复时返回 False。"""
    if session.scalar(select(Outbox.id).where(Outbox.dedupe_key == dedupe_key)) is not None:
        return False
    return _insert_unique(session, Outbox(user_id=user_id, kind=kind, dedupe_key=dedupe_key, created_at=now))


def outbox_for(session: Session, user_id: str) -> list[Outbox]:
    return list(session.scalars(select(Outbox).where(Outbox.user_id == user_id).order_by(Outbox.id)))


def all_outbox(session: Session) -> list[Outbox]:
    return list(session.scalars(select(Outbox).order_by(Outbox.id)))


def claim_job_run(session: Session, name: str, run_key: str, now: datetime) -> bool:
    """登记一次任务运行；同名同 key 已登记过时返回 False（调用方据此跳过）。"""
    if session.scalar(select(JobRun.id).where(JobRun.name == name, JobRun.run_key == run_key)) is not None:
        return False
    return _insert_unique(session, JobRun(name=name, run_key=run_key, created_at=now))


def has_job_run(session: Session, name: str, run_key: str) -> bool:
    return session.scalar(select(JobRun.id).where(JobRun.name == name, JobRun.run_key == run_key)) is not None


def ids(rows: Sequence) -> list[str]:
    return [r.id for r in rows]
