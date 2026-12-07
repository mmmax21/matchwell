"""配对状态变化的公共部分：调用状态机、带乐观锁保存、执行副作用（通知、可靠度、交换微信）。

互聊推进（dialogue_job）、第四步（matches）和后台 tick（worker）都通过 transition 改配对，保证规则只有一份。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Sequence

from sqlalchemy.orm import Session

from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.params import DialogueParams
from matchmaker.dictionary import FieldDictionary
from matchmaker.llm import ChatModel
from matchmaker.params import Params
from matchmaker.service import notify, repo
from matchmaker.service.chat import ChatService
from matchmaker.service.clock import local_date
from matchmaker.service.lifecycle import Effect, MatchRecord, apply, occupies_slot
from matchmaker.service.reliability import adjust
from matchmaker.service.tables import Match


@dataclass
class Deps:
    dictionary: FieldDictionary
    params: Params
    dialogue_params: DialogueParams
    dialogue_engine: DialogueEngine
    chat_service: ChatService
    summary_model: ChatModel | None = None
    district_order: Sequence[str] = field(default_factory=tuple)


def make_dialogue_params(base: DialogueParams, params: Params) -> DialogueParams:
    """每方轮数上限用 Params.agent_turn_cap。"""
    return base.model_copy(update={"max_turns_per_side": params.agent_turn_cap})


def record_of(m: Match) -> MatchRecord:
    return MatchRecord.model_validate(m.record)


def save_record(session: Session, m: Match, record: MatchRecord, now: datetime, **extra: Any) -> Match:
    """带乐观锁写回配对。版本不符时抛 repo.StaleMatch。"""
    values: dict[str, Any] = {"record": record.model_dump(mode="json"), "status": record.status,
                              "occupies_slot": occupies_slot(record), **extra}
    if record.status == "ended" and m.ended_at is None:
        values["ended_at"] = now
    return repo.update_match(session, m, **values)


def transition(session: Session, deps: Deps, m: Match, event, now: datetime, **extra: Any) -> MatchRecord:
    """对配对应用一个事件：状态机 → 保存 → 副作用。返回新的 MatchRecord。"""
    record, effects = apply(record_of(m), event, now, deps.params)
    save_record(session, m, record, now, **extra)
    apply_effects(session, deps, m, record, effects, now)
    if record.status == "ended":
        for row in repo.owner_questions_of_match(session, m.id):
            deps.chat_service.close_owner_question(session, row, "cancelled", now)
    return record


def apply_effects(session: Session, deps: Deps, m: Match, record: MatchRecord, effects: Sequence[Effect],
                  now: datetime) -> None:
    for e in effects:
        if e.kind == "notify":
            if e.detail == "question":           # 和 ChatService 一样：同一用户同一天只通知一次，问题本身就是聊天消息
                notify.enqueue(session, e.user_id, "question", f"question:{e.user_id}:{local_date(now)}", now)
                continue
            key = f"{m.id}:{e.user_id}:{e.detail}:v{m.version}"
            if notify.enqueue(session, e.user_id, e.detail, key, now):
                user = repo.get_user(session, e.user_id)
                if user is not None and user.status not in ("deleted",):
                    deps.chat_service.post_system_message(session, e.user_id, notify.NOTIFY_TEXTS[e.detail], now)
        elif e.kind == "reliability":
            user = repo.get_user(session, e.user_id)
            if user is not None:
                user.reliability = adjust(user.reliability, e.delta, deps.params)
        # exchange_wechat：不另做事，卡片从 arranged 起带上对方的微信号
    session.flush()
