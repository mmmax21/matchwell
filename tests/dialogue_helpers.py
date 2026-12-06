"""阶段 3a（agent 互聊）测试共用的小工具。基于 tests.matching_helpers，不修改它。"""

from __future__ import annotations

from datetime import date
from typing import Callable

from matchmaker.dialogue.model import AgendaItem
from matchmaker.dialogue.params import load_dialogue_config
from matchmaker.dialogue.phrases import FIXED_TEXTS
from matchmaker.dictionary import load_dictionary
from matchmaker.llm import FakeChatModel
from matchmaker.profile import CustomCheck, ExtraFact
from tests.matching_helpers import hard, man as _man, soft, woman as _woman

DICT = load_dictionary()
AS_OF = date(2026, 12, 6)
DPARAMS = load_dialogue_config()

__all__ = ["AS_OF", "DICT", "DPARAMS", "FIXED_TEXTS", "ScriptedModel", "check", "check_item", "extra", "fact", "field_item",
           "hard", "man", "rule", "soft", "woman"]


def fact(value=None, *, visibility: str = "sayable", confirmed: bool = True, status: str = "known") -> dict:
    """make_profile 能接受的事实写法。status="declined" 时不带值。"""
    if status == "declined":
        return {"status": "declined", "visibility": visibility, "confirmed": confirmed}
    return {"value": value, "visibility": visibility, "confirmed": confirmed}


def rule(rule_id: str, *, when: list[tuple], target: str, action: str, value=None, weight: int = 3) -> dict:
    return {"id": rule_id, "when": [{"field": f, "op": op, "value": v} for f, op, v in when],
            "then": {"target": target, "action": action, "value": value, "weight": weight}}


def check(check_id: str, question: str, *, confirmed: bool = True) -> CustomCheck:
    return CustomCheck(id=check_id, question=question, quote=question, confirmed=confirmed)


def extra(topic: str, answer: str, *, visibility: str = "sayable", confirmed: bool = True) -> ExtraFact:
    return ExtraFact(topic=topic, answer=answer, visibility=visibility, confirmed=confirmed)


def _person(maker, user_id, facts, nickname, kw):
    facts = dict(facts or {})
    if nickname is not None:
        facts["nickname"] = nickname
    return maker(user_id, facts=facts, **kw)


def woman(user_id: str = "w1", facts: dict | None = None, *, nickname: str | None = None, **kw):
    return _person(_woman, user_id, facts, nickname, kw)


def man(user_id: str = "m1", facts: dict | None = None, *, nickname: str | None = None, **kw):
    return _person(_man, user_id, facts, nickname, kw)


def field_item(field: str, *, asker: str = "w1", answerer: str | None = None, item_id: str = "i1") -> AgendaItem:
    if answerer is None:
        answerer = "m1" if asker == "w1" else "w1"
    return AgendaItem(id=item_id, kind="field", asker=asker, answerer=answerer, field=field)


def check_item(check_id: str, *, asker: str = "w1", answerer: str | None = None, item_id: str = "i1") -> AgendaItem:
    if answerer is None:
        answerer = "m1" if asker == "w1" else "w1"
    return AgendaItem(id=item_id, kind="custom_check", asker=asker, answerer=answerer, check_id=check_id)


def ScriptedModel(responses: list[str] | Callable) -> FakeChatModel:
    """按顺序返回预设回复的假模型；回复用完后再调用会抛错（相当于模型调用失败）。"""
    return FakeChatModel(responses, name="scripted", allow_profile_data=True)
