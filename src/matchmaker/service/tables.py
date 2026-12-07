"""数据库表（SQLAlchemy 2）。JSON 列在 PostgreSQL 用 JSONB，在 SQLite 用 JSON；时间都带时区。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonType = JSON().with_variant(JSONB(), "postgresql")


class TZDateTime(TypeDecorator):
    """存 UTC、取出来带时区。SQLite 不保存时区，这里统一处理。"""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("数据库里只存带时区的时间")
        value = value.astimezone(timezone.utc)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JsonType, list[Any]: JsonType, datetime: TZDateTime}


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone: Mapped[str | None] = mapped_column(String(32), unique=True)
    # onboarding / in_pool / paused / blocked / deleted
    status: Mapped[str] = mapped_column(String(16), default="onboarding", index=True)
    reliability: Mapped[float] = mapped_column(Float)
    waiting_since: Mapped[date | None] = mapped_column(Date)
    wechat_id: Mapped[str | None] = mapped_column(String(32))
    intake_state: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    profile_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class SessionToken(Base):
    __tablename__ = "sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)     # token 的 SHA-256，不存原文
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("user_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(8))          # agent / user
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Photo(Base):
    __tablename__ = "photos"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(32))
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Vector(Base):
    __tablename__ = "vectors"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    model: Mapped[str] = mapped_column(String(128))
    self_vec: Mapped[list[Any] | None] = mapped_column(JsonType)
    want_vec: Mapped[list[Any] | None] = mapped_column(JsonType)
    self_sha256: Mapped[str] = mapped_column(String(64))
    want_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Match(Base):
    __tablename__ = "matches"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    a_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    b_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    record: Mapped[dict[str, Any]] = mapped_column(JsonType)          # 整个 MatchRecord
    status: Mapped[str] = mapped_column(String(24), index=True)
    occupies_slot: Mapped[bool] = mapped_column(Boolean, default=True)
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    a_version: Mapped[int] = mapped_column(Integer, default=0)
    b_version: Mapped[int] = mapped_column(Integer, default=0)
    scores: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JsonType)   # 判断明细和待确认清单
    dialogue_state: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    displays: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    version: Mapped[int] = mapped_column(Integer, default=1)          # 乐观锁
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class OwnerQuestionRow(Base):
    __tablename__ = "owner_questions"
    id: Mapped[str] = mapped_column(String(160), primary_key=True)    # 配对 id + ":" + 对话里的问题 id
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"), index=True)
    question_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    field: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    # queued / asked / answered / declined / expired / cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    asked_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    extra_topic: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Block(Base):
    __tablename__ = "blocks"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    other_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class Outbox(Base):
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(TZDateTime)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (UniqueConstraint("name", "run_key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))
    run_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class RateLimit(Base):
    """登录限流：每个(手机号, 种类)的最近事件时间。"""
    __tablename__ = "rate_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(TZDateTime, index=True)
