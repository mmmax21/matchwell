"""agent 互聊的数据模型。都是 pydantic 模型，可以整体存成 JSON（阶段 3b 存进数据库）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


TurnKind = Literal["ask", "answer", "share", "defer", "decline", "withheld", "close"]


class DTurn(_Model):
    speaker: str                         # 说话的是哪一方的 agent（用户 id）
    kind: TurnKind
    item_id: str | None = None
    text: str
    # 这句话用了说话方的哪些内容："fact:height_cm"、"extra:<话题>"、"text:self"
    refs: list[str] = Field(default_factory=list)


ItemStatus = Literal["todo", "asked", "answered", "deferred", "declined", "uncertain", "skipped", "withheld"]


class AgendaItem(_Model):
    id: str
    kind: Literal["field", "custom_check"]
    asker: str
    answerer: str
    field: str | None = None
    check_id: str | None = None
    status: ItemStatus = "todo"


class OwnerQuestion(_Model):
    id: str
    user_id: str                         # 要问的是哪位主人
    item_id: str
    kind: Literal["fact", "permission", "custom"]
    field: str | None = None
    text: str


class OwnerAnswer(_Model):
    status: Literal["answered", "declined", "expired"]
    # 主人回答自定义确认项后，调用方把回答写成补充事实，这里给出它的话题
    extra_topic: str | None = None


class DialogueState(_Model):
    a_id: str
    b_id: str
    agenda: list[AgendaItem]
    turns: list[DTurn] = Field(default_factory=list)
    owner_questions: list[OwnerQuestion] = Field(default_factory=list)
    resolved_questions: list[str] = Field(default_factory=list)
    # 用户 id → 主人在这段对话里同意说出的"问过主人才能说"的字段
    approved: dict[str, list[str]] = Field(default_factory=dict)
    source_fingerprints: dict[str, dict[str, str]] = Field(default_factory=dict)
    source_year: int | None = None
    field_topics: dict[str, str] = Field(default_factory=dict)
    content_fingerprint: str = ""
    status: Literal["in_progress", "waiting_owner", "finished"] = "in_progress"


ViolationKind = Literal["match_only_leak", "requirement_wording", "preference_number", "ungrounded", "rebuild_required"]


class Violation(_Model):
    kind: ViolationKind
    where: str
    detail: str


class Display(_Model):
    viewer_id: str
    summary: str
    match_points: list[str]
    uncertain: list[str]
    transcript: list[DTurn]
