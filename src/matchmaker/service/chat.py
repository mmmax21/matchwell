"""个人 agent 接入服务：聊天、替配对问主人、入池状态变化、池子反馈、向量。

每个方法都在调用方给的数据库会话（一个事务）里完成，"现在"也由调用方给（服务用 Clock，测试用 FakeClock）。
"""

from __future__ import annotations

import copy
from datetime import date, datetime
from typing import Callable, Sequence

from sqlalchemy.orm import Session

from matchmaker.dialogue.model import OwnerQuestion
from matchmaker.dictionary import FieldDictionary
from matchmaker.intake.engine import IntakeEngine
from matchmaker.intake.state import IntakeState
from matchmaker.llm import EmbeddingModel
from matchmaker.matching.context import pool_ready
from matchmaker.matching.embed import embed_pool
from matchmaker.matching.pool_feedback import compatible_count
from matchmaker.params import Params
from matchmaker.profile import Profile, pool_entry_gaps
from matchmaker.service import notify, repo
from matchmaker.service.clock import local_date
from matchmaker.service.photos import PhotoStore
from matchmaker.service.tables import Message, OwnerQuestionRow, User, Vector

MAX_MESSAGE_CHARS = 2000
WAITING_FOR_POOL_TEXT = "你的资料已经完整了！现在报名的人还不够多，匹配开始时会第一时间通知你。"
POOL_LEFT_TEXT = "你的资料现在还差一点才能继续匹配（比如照片被删光了），补齐之后我会继续帮你留意。"

ProfileChanged = Callable[[Session, str, datetime], None]


class InvalidInput(ValueError):
    """用户输入不合法。message 是给用户看的中文。"""


class Blocked(Exception):
    """账号已停用（例如未满 18 周岁）。"""


def owner_question_row_id(match_id: str, question_id: str, generation: int = 0) -> str:
    """配对 id + 问题 id。对话因档案变化重新开始过（generation > 0）时带上第几次，避免和旧问题撞 id。"""
    return f"{match_id}:{question_id}" if generation == 0 else f"{match_id}:g{generation}:{question_id}"


class ChatService:
    def __init__(self, intake: IntakeEngine, dictionary: FieldDictionary, params: Params, photos: PhotoStore,
                 *, embedder: EmbeddingModel | None = None, on_profile_changed: ProfileChanged | None = None,
                 on_blocked: ProfileChanged | None = None):
        self.intake = intake
        self.dictionary = dictionary
        self.params = params
        self.photos = photos
        self.embedder = embedder
        self.on_profile_changed = on_profile_changed
        self.on_blocked = on_blocked

    # ---------------------------------------------------------------- 聊天

    def history(self, session: Session, user_id: str, after: int | None, now: datetime) -> list[Message]:
        """新用户第一次调用时先生成开场白（只生成一次）。"""
        user = self._user(session, user_id)
        self._ensure_greeting(session, user, now)
        return repo.messages_after(session, user_id, after)

    def send(self, session: Session, user_id: str, text: str, now: datetime) -> list[Message]:
        """存用户消息 → 个人 agent 走一轮 → 存回复和状态 → 处理"问主人"的结果和状态变化。返回这一轮新增的消息。"""
        text = (text or "").strip()
        if not text:
            raise InvalidInput("消息不能为空")
        if len(text) > MAX_MESSAGE_CHARS:
            raise InvalidInput(f"一条消息最多 {MAX_MESSAGE_CHARS} 字")
        user = self._user(session, user_id)
        if user.status == "blocked":
            raise Blocked(user_id)
        self._ensure_greeting(session, user, now)
        first = repo.append_message(session, user_id, "user", text, now)
        old = repo.load_intake_state(user)
        today = local_date(now)
        result = self._engine(session, today, exclude=user_id).step(old, text, today)
        repo.append_message(session, user_id, "agent", result.reply, now)
        repo.save_intake_state(session, user, result.state)
        outcome = result.owner_outcome
        if outcome is not None and outcome.status != "pending":
            row = repo.get_owner_question(session, outcome.question_id)
            if row is not None and row.status in ("queued", "asked"):
                row.status = outcome.status
        self._state_changed(session, user, old, result.state, now)
        self.ask_next_owner_question(session, user_id, now)
        return repo.messages_after(session, user_id, first.seq - 1)

    def post_system_message(self, session: Session, user_id: str, text: str, now: datetime) -> None:
        """系统的提醒（"有新的配对可以看了"）以 agent 的消息出现在聊天里。"""
        repo.append_message(session, user_id, "agent", text, now)

    # ---------------------------------------------------------------- 问主人

    def enqueue_owner_questions(self, session: Session, match_id: str, questions: Sequence[OwnerQuestion],
                                now: datetime, *, generation: int = 0) -> list[str]:
        """把互聊里要问主人的问题排进队列。同一用户同一天只通知一次；问题在聊天里一个一个问。返回新入队的行 id。"""
        added: list[str] = []
        for q in questions:
            if q.kind == "custom":             # 阶段 3a 之后自定义确认项不在对话里问，不会出现；出现也不转给主人
                continue
            row = OwnerQuestionRow(id=owner_question_row_id(match_id, q.id, generation), match_id=match_id, question_id=q.id,
                                   user_id=q.user_id, kind=q.kind, field=q.field, text=q.text, status="queued",
                                   created_at=now)
            if repo.add_owner_question(session, row):
                added.append(row.id)
                notify.enqueue(session, q.user_id, "question", f"question:{q.user_id}:{local_date(now)}", now)
        for uid in sorted({q.user_id for q in questions}):
            self.ask_next_owner_question(session, uid, now)
        return added

    def ask_next_owner_question(self, session: Session, user_id: str, now: datetime) -> bool:
        """这个用户现在没有在等回答的问题、队列里还有排着的，就问下一个。"""
        user = self._user(session, user_id)
        if user.status in ("blocked", "deleted"):
            return False
        state = repo.load_intake_state(user)
        if state.owner_question is not None:
            open_row = repo.get_owner_question(session, state.owner_question.question_id or "")
            if open_row is not None and open_row.status in ("queued", "asked"):
                return False
            state = state.model_copy(update={"owner_question": None})        # 已超时或取消：不再等它
        queued = repo.owner_questions_of_user(session, user_id, "queued")
        if not queued:
            if state != repo.load_intake_state(user):
                repo.save_intake_state(session, user, state)
            return False
        row = queued[0]
        kind = "permission" if row.kind == "permission" else "fact"
        result = self.intake.ask_owner(state, row.id, kind, row.field, row.text)
        repo.append_message(session, user_id, "agent", result.reply, now)
        repo.save_intake_state(session, user, result.state)
        row.status, row.asked_at = "asked", now
        session.flush()
        return True

    def close_owner_question(self, session: Session, row: OwnerQuestionRow, status: str, now: datetime) -> None:
        """问题超时（expired）或配对已结束（cancelled）：从队列里拿掉，主人那边不再等它，接着问下一个。"""
        if row.status not in ("queued", "asked"):
            return
        row.status = status
        session.flush()
        user = repo.get_user(session, row.user_id)
        if user is None:
            return
        state = repo.load_intake_state(user)
        if state.owner_question is not None and state.owner_question.question_id == row.id:
            repo.save_intake_state(session, user, state.model_copy(update={"owner_question": None}))
        self.ask_next_owner_question(session, row.user_id, now)

    # ---------------------------------------------------------------- 照片

    def photo_count_changed(self, session: Session, user_id: str, now: datetime) -> None:
        """照片数变了：写进个人 agent 的状态。照片删光后不再满足入池门槛（PRD 8.6），提醒用户。"""
        user = self._user(session, user_id)
        old = repo.load_intake_state(user)
        state = self.intake.set_photo_count(old, len(repo.photos_of(session, user_id)))
        if state.ready_for_pool and pool_entry_gaps(state.profile, self.dictionary, state.photo_count):
            state = state.model_copy(update={"ready_for_pool": False})
        repo.save_intake_state(session, user, state)
        self._state_changed(session, user, old, state, now)

    # ---------------------------------------------------------------- 内部

    def _user(self, session: Session, user_id: str) -> User:
        user = repo.get_user(session, user_id)
        if user is None or user.status == "deleted":
            raise KeyError(user_id)
        return user

    def _ensure_greeting(self, session: Session, user: User, now: datetime) -> None:
        if user.intake_state is not None or repo.messages_after(session, user.id, None):
            return                                   # 已经开始聊过（或档案是直接写进来的）
        r = self.intake.start(user.id, local_date(now))
        repo.append_message(session, user.id, "agent", r.reply, now)
        repo.save_intake_state(session, user, r.state)

    def _engine(self, session: Session, today: date, *, exclude: str) -> IntakeEngine:
        """带池子反馈的个人 agent：计数时对当前所有已入池的人调用 compatible_count（PRD 8.5）。"""
        cache: list[Profile] = []

        def counter(profile: Profile) -> int:
            if not cache:
                cache.extend(p for p in self._pool(session) if p.user_id != exclude)
            return compatible_count(profile, cache, self.dictionary, today)

        engine = copy.copy(self.intake)
        engine.pool_counter = counter
        engine.pool_small_threshold = self.params.pool_small_threshold
        return engine

    def _pool(self, session: Session) -> list[Profile]:
        return [repo.load_profile(u).model_copy(update={"status": "in_pool"})
                for u in repo.users_with_status(session, "in_pool")]

    def _state_changed(self, session: Session, user: User, old: IntakeState, new: IntakeState,
                       now: datetime) -> None:
        if new.stage == "blocked" and user.status != "blocked":
            user.status = "blocked"
            session.flush()
            if self.on_blocked is not None:
                self.on_blocked(session, user.id, now)
            return
        if user.status in ("onboarding", "in_pool"):
            if new.ready_for_pool and user.status != "in_pool":
                user.status = "in_pool"
                user.waiting_since = local_date(now)
                session.flush()
                if not pool_ready(self._pool(session), self.params, self.dictionary, local_date(now)):
                    self.post_system_message(session, user.id, WAITING_FOR_POOL_TEXT, now)
            elif not new.ready_for_pool and user.status == "in_pool":
                user.status = "onboarding"                 # 进行中的配对不动
                session.flush()
                notify.enqueue(session, user.id, "pool_closed", f"pool_closed:{user.id}:{new.profile.profile_version}:"
                               f"{new.photo_count}", now)
                if old.photo_count > 0 and new.photo_count == 0:
                    self.post_system_message(session, user.id, POOL_LEFT_TEXT, now)
        if new.profile.profile_version != old.profile.profile_version or new.profile != old.profile:
            if new.profile.texts != old.profile.texts:
                self.refresh_vectors(session, new.profile, now)
            if self.on_profile_changed is not None:
                self.on_profile_changed(session, user.id, now)

    def refresh_vectors(self, session: Session, profile: Profile, now: datetime) -> None:
        """两段文字变了才重算；没有向量模型时跳过（匹配退回结构分）。"""
        if self.embedder is None:
            return
        row = repo.get_vector(session, profile.user_id)
        vectors = embed_pool([profile], self.embedder)
        uv = vectors.get(profile.user_id)
        if uv is None:
            if row is not None:
                session.delete(row)
            return
        hashes = uv.source_hashes or ("", "")
        if row is None:
            row = Vector(user_id=profile.user_id, created_at=now)
            session.add(row)
        row.model = self.embedder.name
        row.self_vec, row.want_vec = list(uv.self_vec), list(uv.want_vec)
        row.self_sha256, row.want_sha256 = hashes
        row.created_at = now
        session.flush()
