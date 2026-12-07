"""保留改写接口。本阶段只使用程序生成的固定文字。"""

from __future__ import annotations

from datetime import date
from typing import Sequence

from matchmaker.dialogue.params import DialogueParams
from matchmaker.dictionary import FieldDictionary
from matchmaker.llm import ChatModel
from matchmaker.profile import Profile


def require_profile_data(model: ChatModel | None) -> None:
    """改写和总结会把主人的档案内容发给模型。和精排一样（PRD 9.2 第 6 步、第 17 节第 5 条），
    模型配置里必须显式标明 allow_profile_data: true（布尔值），否则拒绝使用。model 为 None 时不检查。"""
    if model is not None and getattr(model, "allow_profile_data", False) is not True:
        raise ValueError(f"模型 {getattr(model, 'name', model)} 必须设置 allow_profile_data: true 才能用于 agent 对话")


class Phraser:
    def __init__(self, model: ChatModel | None, params: DialogueParams):
        require_profile_data(model)
        self.attempts = 0
        self.fallbacks = 0

    def phrase(self, base_text: str, material: Sequence[str], speaker: Profile, dictionary: FieldDictionary,
               as_of: date, *, approved: frozenset[str] = frozenset()) -> str:
        return base_text
