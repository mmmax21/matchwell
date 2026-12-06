"""改写器：模型只负责把程序写好的句子说得自然，写出的每一句都要过确定性检查，过不了就用原句。"""

from __future__ import annotations

import json
from datetime import date
from typing import Sequence

from matchmaker.dialogue.check import check_text
from matchmaker.dialogue.params import DialogueParams
from matchmaker.dictionary import FieldDictionary
from matchmaker.llm import ChatMessage, ChatModel
from matchmaker.paths import PROMPTS_DIR
from matchmaker.profile import Profile

PHRASE_PROMPT_PATH = PROMPTS_DIR / "dialogue_phrase.md"


def require_profile_data(model: ChatModel | None) -> None:
    """改写和总结会把主人的档案内容发给模型。和精排一样（PRD 9.2 第 6 步、第 17 节第 5 条），
    模型配置里必须显式标明 allow_profile_data: true（布尔值），否则拒绝使用。model 为 None 时不检查。"""
    if model is not None and getattr(model, "allow_profile_data", False) is not True:
        raise ValueError(f"模型 {getattr(model, 'name', model)} 必须设置 allow_profile_data: true 才能用于 agent 对话")


def clean_model_text(text: str) -> str:
    """去掉首尾空白、成对的引号，把换行并成一行。"""
    s = " ".join(part.strip() for part in str(text).strip().splitlines() if part.strip())
    for left, right in (("“", "”"), ('"', '"'), ("「", "」"), ("'", "'")):
        if len(s) >= 2 and s.startswith(left) and s.endswith(right):
            s = s[1:-1].strip()
    return s


class Phraser:
    def __init__(self, model: ChatModel | None, params: DialogueParams):
        require_profile_data(model)
        self.model = model
        self.params = params
        self.attempts = 0          # 调用模型的次数
        self.fallbacks = 0         # 调用了模型但没有采用（失败、过长或没通过检查）的次数
        self._prompt = PHRASE_PROMPT_PATH.read_text(encoding="utf-8")

    def phrase(self, base_text: str, material: Sequence[str], speaker: Profile, dictionary: FieldDictionary,
               as_of: date, *, approved: frozenset[str] = frozenset()) -> str:
        """返回模型改写后的句子；模型为 None、调用失败、为空、超过 max_turn_chars 或检查有任何违规时返回原句。"""
        if self.model is None:
            return base_text
        self.attempts += 1
        payload = json.dumps({"原句": base_text, "素材": list(material)}, ensure_ascii=False)
        messages: list[ChatMessage] = [{"role": "system", "content": self._prompt},
                                       {"role": "user", "content": payload}]
        try:
            text = clean_model_text(self.model.chat(messages, temperature=0.0))
        except Exception:          # 模型接入层的任何失败都回退到固定文字
            self.fallbacks += 1
            return base_text
        if not text or len(text) > self.params.max_turn_chars \
                or check_text(text, speaker, dictionary, as_of, approved=approved):
            self.fallbacks += 1
            return base_text
        return text
