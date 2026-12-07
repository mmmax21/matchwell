"""agent 互聊的参数（放在 config/dialogue.yaml）。"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from matchmaker.dictionary import DEFAULT_DICTIONARY_PATH, FieldDictionary, load_dictionary
from matchmaker.paths import CONFIG_DIR

DEFAULT_DIALOGUE_PATH = CONFIG_DIR / "dialogue.yaml"

DEFAULT_SHARE_FIELDS = ["occupation", "interests", "sleep_schedule", "exercise", "has_pet", "hometown",
                        "drinking", "smoking"]


class QuestionTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ask: str = Field(min_length=1)
    lead_in: str | None = None      # 提问方自己的哪个字段可以用来引出问题
    topic: str | None = None        # "还不确定的地方"里这个字段怎么称呼；不给时用字段中文名


class DialogueParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 默认值只用于测试和安全测试；阶段 3b 接入时用 Params.agent_turn_cap 覆盖
    max_turns_per_side: int = Field(12, ge=1)
    max_turn_chars: int = Field(200, ge=20)
    share_topics_per_side: int = Field(3, ge=0)
    share_fields: list[str] = Field(default_factory=lambda: list(DEFAULT_SHARE_FIELDS))
    questions: dict[str, QuestionTemplate] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _no_duplicate_share_fields(self) -> "DialogueParams":
        if len(set(self.share_fields)) != len(self.share_fields):
            raise ValueError("share_fields 里有重复的字段")
        return self


def check_against_dictionary(params: DialogueParams, dictionary: FieldDictionary) -> list[str]:
    """参数里引用的字段都必须在字段字典里，且不是派生字段。返回所有问题（中文说明）。"""
    errors: list[str] = []

    def bad(key: str) -> bool:
        fd = dictionary.fields.get(key)
        return fd is None or fd.derived_from is not None

    errors += [f"share_fields 里的 {k} 不是字段字典里可以直接保存的字段" for k in params.share_fields if bad(k)]
    for key, tmpl in params.questions.items():
        if bad(key):
            errors.append(f"questions 里的 {key} 不是字段字典里可以直接保存的字段")
        if tmpl.lead_in is not None and bad(tmpl.lead_in):
            errors.append(f"questions.{key} 的 lead_in {tmpl.lead_in} 不是字段字典里可以直接保存的字段")
    return errors


def load_dialogue_config(path: Path = DEFAULT_DIALOGUE_PATH,
                         dictionary_path: Path = DEFAULT_DICTIONARY_PATH) -> DialogueParams:
    """读取 config/dialogue.yaml。没写的键用默认值；多出的键、超出范围的值、字典里没有的字段都报错。"""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"参数文件 {path} 的顶层必须是映射")
    params = DialogueParams.model_validate(raw)
    errors = check_against_dictionary(params, load_dictionary(dictionary_path))
    if errors:
        raise ValueError("；".join(errors))
    return params
