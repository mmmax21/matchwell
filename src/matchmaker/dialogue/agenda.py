"""议程：两个 agent 这次要互相问的事（PRD 10.2 的第 1、2 项）。"""

from __future__ import annotations

from typing import Mapping, Sequence

from matchmaker.dialogue.model import AgendaItem
from matchmaker.dictionary import FieldDictionary
from matchmaker.profile import Profile


def build_agenda(pending: Mapping[str, Sequence[str]], a: Profile, b: Profile,
                 dictionary: FieldDictionary) -> list[AgendaItem]:
    """待确认清单里的字段由另一方的 agent 来问；自定义确认项由它的主人一方来问。

    字段项按 a、b 的顺序，各自按字段字典的顺序排列；字典里没有的字段、派生字段、不属于这两个人的键都忽略。
    之后是 a、b 的已确认自定义确认项，按档案里的顺序。id 依次为 i1、i2……
    """
    people = {a.user_id: a, b.user_id: b}
    other = {a.user_id: b.user_id, b.user_id: a.user_id}
    order = list(dictionary.fields)
    raw: list[dict] = []

    for answerer in (a.user_id, b.user_id):
        fields = {f for f in pending.get(answerer, ())
                  if f in dictionary.fields and dictionary.fields[f].derived_from is None}
        for field in sorted(fields, key=order.index):
            raw.append({"kind": "field", "asker": other[answerer], "answerer": answerer, "field": field})

    for asker in (a.user_id, b.user_id):
        for check in people[asker].custom_checks:
            if check.confirmed:
                raw.append({"kind": "custom_check", "asker": asker, "answerer": other[asker],
                            "check_id": check.id, "status": "skipped"})

    return [AgendaItem(id=f"i{n}", **item) for n, item in enumerate(raw, start=1)]
