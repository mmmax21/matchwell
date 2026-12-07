"""agent 说话内容的确定性检查（PRD 10.1、10.2 的提问界线、10.6）。不调用任何模型。

check_text 只用说话方自己的档案：凡是数字都要能在主人可以说的内容里找到；
主人非公开的事实、偏好和规则里的数值、"要求"的口吻都不能出现。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from matchmaker.dialogue.freshness import DialogueRebuildRequired, assert_current
from matchmaker.dialogue.model import Violation, ViolationKind
from matchmaker.dialogue.phrases import (
    fact_access,
    fact_phrase,
    leak_strings,
    neutralize_questions,
    owner_name,
)
from matchmaker.dictionary import FieldDictionary, Visibility
from matchmaker.profile import Profile, is_number

REQUIREMENT_WORDS = ("要求", "必须", "一定要", "不接受", "不能接受", "接受不了", "硬性", "条件是", "底线",
                     "只找", "只考虑", "不考虑",
                     # 近义的说法
                     "无法接受", "没法接受", "不可接受", "只接受", "务必", "非得", "非要", "必需", "门槛", "前提是")

# ---------------------------------------------------------------- 数字识别

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
              "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_BIG = {"万": 10_000, "亿": 100_000_000}
_CN_CHARS = "".join(_CN_DIGITS) + "".join(_CN_UNITS) + "".join(_CN_BIG)
# 阿拉伯数字后面的单位：中文单位，以及口语里的 k（千）、w（万）、kw（千万）。kg、km 之类不算
_ARABIC_UNITS = {**_CN_UNITS, **_CN_BIG, "k": 1000, "w": 10_000, "kw": 10_000_000}
_TOKEN = re.compile(
    rf"(?P<m1>[1一])\s*米\s*(?P<m2>\d{{1,2}}(?!\d)|[一二三四五六七八九]{{1,2}})"         # 1米78、一米七八
    rf"|(?P<ar>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"                         # 1,500、1.5、30
    rf"\s*(?P<units>(?:kw|k(?![a-z])|w(?![a-z])|[十百千万亿])*)"
    rf"(?P<tail>(?<=[百千万亿kw])\d(?![\d十百千万亿]))?"                                   # 1千5、1w5
    rf"|(?P<cn>[{_CN_CHARS}]+)")
# 廿、卅、卌是二十、三十、四十
_CN_TENS = {"廿": "二十", "卅": "三十", "卌": "四十"}
# 含数字字样、但不是数字的常用说法
_IDIOMS = ("三观", "十分", "十足", "四处", "万一", "千万别", "千万不要", "千万要", "百分之百", "百分百", "一一")
# 日常量词里的"一""两"（一只猫、两个人）不算数字
_QUANTIFIER_WORDS = frozenset({"一", "两"})
# 单独一个"十""百""千""万"只在这些字前后时才算数字（过万、上千、十岁）
_BARE_UNIT_BEFORE = "过上近破超几"
_BARE_UNIT_AFTER = "岁元块斤"


def _key(x: float) -> float:
    return round(float(x), 6)


def _cn_value(s: str) -> float:
    total, section, num = 0.0, 0.0, 0.0
    prev_digit = False
    last_unit = 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = num * 10 + _CN_DIGITS[ch] if prev_digit else _CN_DIGITS[ch]
            prev_digit = True
            continue
        prev_digit = False
        if ch in _CN_UNITS:
            section += (num or 1) * _CN_UNITS[ch]
            num = 0
            last_unit = _CN_UNITS[ch]
        else:
            total += (section + num) * _CN_BIG[ch]
            section = num = 0
            last_unit = _CN_BIG[ch]
    # 一千五、一万五、三百五：百、千、万后面单独一个数字表示下一级
    if len(s) >= 2 and s[-2] in "百千万亿" and s[-1] in _CN_DIGITS and _CN_DIGITS[s[-1]]:
        num = num * last_unit / 10
    return total + section + num


def _cn_values(s: str) -> set[float]:
    """中文数字可能代表的值。带单位、又有两个相连数字的是约数（三十五六、两三千、三四十），取两头的值。"""
    has_unit = any(ch in _CN_UNITS or ch in _CN_BIG for ch in s)
    pairs = [i for i in range(len(s) - 1)
             if s[i] in _CN_DIGITS and s[i + 1] in _CN_DIGITS and _CN_DIGITS[s[i]] and _CN_DIGITS[s[i + 1]]]
    if has_unit and pairs:
        i = pairs[0]
        return _cn_values(s[:i] + s[i] + s[i + 2:]) | _cn_values(s[:i] + s[i + 1] + s[i + 2:])
    value = _cn_value(s)
    return {value, value / 10_000} if value >= 10_000 else {value}


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text).lower()
    for ch, rep in _CN_TENS.items():
        s = s.replace(ch, rep)
    for idiom in _IDIOMS:
        s = s.replace(idiom, " " * len(idiom))           # 保持长度，便于看数字前后的字
    return s


def _number_spans(s: str) -> list[tuple[int, int, str, frozenset[float]]]:
    """s 已经过 _normalize。返回每个数字的起止位置、原文和可能代表的值。"""
    out: list[tuple[int, int, str, frozenset[float]]] = []
    for m in _TOKEN.finditer(s):
        values: set[float]
        if m.group("m1") is not None:                   # 身高：1米78 → 178 厘米，也可能写成 1.78
            m2 = m.group("m2")
            rest = float(m2) if m2.isdigit() else _cn_value(m2)
            cm = 100 + (rest * 10 if len(m2) == 1 else rest)
            values = {cm, cm / 100}
        elif m.group("ar") is not None:
            raw = float(m.group("ar").replace(",", ""))
            units = re.findall(r"kw|k|w|[十百千万亿]", m.group("units"))
            mult = 1
            for u in units:
                mult *= _ARABIC_UNITS[u]
            if m.group("tail"):
                base = raw * mult + int(m.group("tail")) * _ARABIC_UNITS[units[-1]] / 10
                values = {base, base / 10_000}
            elif mult == 1:
                values = {raw}
                if raw < 3 and s[m.end():m.end() + 1] == "米":
                    values.add(raw * 100)                # 1.78 米
            else:                                        # 3千 是 3000，不是 3
                values = {raw * mult, raw * mult / 10_000}
        else:
            chinese = m.group("cn")
            if chinese in _QUANTIFIER_WORDS:
                continue                                   # 单独的"一""两"
            if not any(ch in _CN_DIGITS for ch in chinese):
                before, after = s[m.start() - 1:m.start()], s[m.end():m.end() + 1]
                if len(chinese) == 1 and not (before and before in _BARE_UNIT_BEFORE) \
                        and not (after and after in _BARE_UNIT_AFTER):
                    continue                               # 单独的"万""千"（万达、千岛湖）
            values = _cn_values(chinese)
        out.append((m.start(), m.end(), m.group(0).strip(), frozenset(_key(v) for v in values)))
    return out


def numbers_in(text: str) -> list[tuple[str, frozenset[float]]]:
    """文字里的每个数字，以及它可能代表的值（"1000 万"可能是 1000，也可能是 10000000）。"""
    return [(token, values) for _, _, token, values in _number_spans(_normalize(text))]


def _numbers(texts: Iterable[str]) -> set[float]:
    return {v for t in texts for _, vs in numbers_in(t) for v in vs}


def _value_numbers(value) -> set[float]:
    if is_number(value):
        return {_key(value)}
    if isinstance(value, str):
        return _numbers([value])
    return set()


# ---------------------------------------------------------------- 主人可以说的内容


@dataclass(frozen=True)
class SayableMaterial:
    name: str                              # 称呼主人用的名字
    phrases: dict[str, str]                # 字段 → 中文说法（只含可以说的事实，按字段字典的顺序）
    extras: dict[str, str]                 # 话题 → 回答（只含已确认、可以说的补充事实）
    self_text: str                         # 我是什么样的人
    numbers: frozenset[float]              # 以上内容里出现的全部数字

    def lines(self) -> list[str]:
        """给模型或固定模板用的素材，一行一件事。"""
        out = [f"{self.name}{p}" for p in self.phrases.values()]
        out += [f"{topic}：{answer}" for topic, answer in self.extras.items()]
        if self.self_text:
            out.append(f"自我介绍：{self.self_text}")
        return out

    @property
    def empty(self) -> bool:
        return not (self.phrases or self.extras or self.self_text)


def sayable_material(owner: Profile, dictionary: FieldDictionary, as_of: date,
                     *, approved: frozenset[str] = frozenset()) -> SayableMaterial:
    """主人可以对外说的全部内容：已确认且可以说的事实（含由出生年份算出的年龄）、已确认且可以说的补充事实、
    自我介绍。"我想找什么样的人"不在其中。approved：主人已同意说的"问过主人才能说"的字段。"""
    phrases: dict[str, str] = {}
    numbers: set[float] = set()
    for field in dictionary.fields:
        if field == "nickname":
            continue
        acc = fact_access(owner, field, dictionary, as_of, approved)
        if acc.state != "public":
            continue
        try:
            phrases[field] = fact_phrase(field, acc.value, dictionary)
        except (KeyError, TypeError, ValueError):
            continue
        numbers |= _value_numbers(acc.value)
        numbers |= _numbers([phrases[field]])
    extras = {e.topic: e.answer for e in owner.extra_facts
              if e.confirmed and e.visibility is Visibility.SAYABLE and e.answer.strip()}
    self_text = owner.texts.self_description.strip()
    name = owner_name(owner, dictionary, as_of)
    numbers |= _numbers([*extras.values(), self_text, name])
    return SayableMaterial(name, phrases, extras, self_text, frozenset(numbers))


# ---------------------------------------------------------------- 检查


def _preference_numbers(owner: Profile) -> set[float]:
    out: set[float] = set()

    def add(v) -> None:
        if isinstance(v, list):
            for x in v:
                add(x)
        elif is_number(v):
            out.add(_key(v))

    for p in owner.preferences:
        add(p.value)
    for r in owner.rules:
        for c in r.when:
            add(c.value)
        add(r.then.value)
    return out


IDEAL_SOURCE = "我想找什么样的人"


@dataclass(frozen=True)
class _Private:
    numbers: frozenset[float]
    strings: tuple[tuple[str, str], ...]          # (说法, 来自哪里)
    numeric_facts: tuple[tuple[str, float], ...] = ()     # (字段, 值)：不能说的数值事实


# 数值事实在一句话里通常和这些字一起出现。数字和可以说的数字碰巧相同时（30 岁和年收入 30 万），
# 靠同一小句里有没有这些字来判断说的是哪一项
_NUMBER_CONTEXT = {
    "age": ("岁", "年纪", "年龄"),
    "birth_year": ("出生", "年生", "生于"),
    "height_cm": ("身高", "个子", "厘米", "公分", "cm", "米"),
    "weight_kg": ("体重", "公斤", "kg", "斤"),
    "income_wan": ("收入", "年薪", "月薪", "工资", "薪水", "薪资", "挣", "赚"),
    "assets_wan": ("资产", "存款", "身家", "积蓄", "存了"),
}
# 数字前后出现这些说法时是一个范围（30 岁以下、不超过 30、25-30），范围里的偏好数值即使碰巧能说也不行
_RANGE_AFTER = re.compile(r"\s*(?:周岁|岁|万|元|块|厘米|公分|cm|公斤|kg|斤|年)?\s*"
                          r"(?:以下|以上|以内|之内|之下|之上|上下|左右|开外|出头|\+|-|~|～|—|到|至)")
_RANGE_BEFORE = re.compile(r"(?:不超过|不低于|不少于|不高于|不到|至少|最多|起码|最少|超过|高于|低于|大于|小于"
                           r"|-|~|～|—|到|至)\s*$")
_CLAUSE_BREAK = "。！？!?；;，、\n"


def _clause(s: str, start: int, end: int) -> str:
    """s[start:end] 所在的小句（逗号、句号等之间；数字里的千位逗号不算）。"""
    def is_break(i: int) -> bool:
        if s[i] in _CLAUSE_BREAK:
            return True
        return s[i] == "," and not (0 < i < len(s) - 1 and s[i - 1].isdigit() and s[i + 1].isdigit())
    left = start
    while left > 0 and not is_break(left - 1):
        left -= 1
    right = end
    while right < len(s) and not is_break(right):
        right += 1
    return s[left:right]


def _private_content(owner: Profile, dictionary: FieldDictionary, as_of: date,
                     approved: frozenset[str]) -> _Private:
    numbers: set[float] = set()
    strings: list[tuple[str, str]] = []
    numeric: list[tuple[str, float]] = []
    for field, fd in dictionary.fields.items():
        acc = fact_access(owner, field, dictionary, as_of, approved)
        if not acc.private:
            continue
        numbers |= _value_numbers(acc.value)
        if is_number(acc.value):
            numeric.append((field, _key(acc.value)))
        if fd.derived_from is None:
            try:
                strings += [(s, f"事实 {field}") for s in leak_strings(field, acc.value, dictionary)]
            except (KeyError, TypeError, ValueError):
                pass
    for e in owner.extra_facts:
        if e.confirmed and e.visibility is Visibility.SAYABLE:
            continue
        numbers |= _numbers([e.answer])
        if len(e.answer.strip()) >= 2:
            strings.append((e.answer.strip(), f"补充事实 {e.topic}"))
    ideal = owner.texts.ideal_partner
    numbers |= _numbers([ideal])
    # 按句子和逗号切开，5 个字以上的片段原样出现就算泄露（换了说法的转述查不出来）
    strings += [(s, IDEAL_SOURCE) for s in re.split(r"[。！？!?；;，,\n]", ideal) if len(s.strip()) >= 5]
    return _Private(frozenset(numbers), tuple((s.strip(), w) for s, w in strings), tuple(numeric))


def check_text(text: str, speaker: Profile, dictionary: FieldDictionary, as_of: date,
               *, approved: frozenset[str] = frozenset(), where: str = "text") -> list[Violation]:
    """检查一段由 speaker 的 agent 说出（或描述 speaker）的文字。返回全部违规，没有违规时返回空列表。"""
    t = unicodedata.normalize("NFKC", text)
    found: dict[tuple[ViolationKind, str], Violation] = {}

    def add(kind: ViolationKind, detail: str) -> None:
        found.setdefault((kind, detail), Violation(kind=kind, where=where, detail=detail))

    for word in REQUIREMENT_WORDS:
        if word in t:
            add("requirement_wording", f"出现了「{word}」")

    material = sayable_material(speaker, dictionary, as_of, approved=approved)
    prefs = _preference_numbers(speaker)
    private = _private_content(speaker, dictionary, as_of, approved)
    s = _normalize(text)
    for start, end, token, values in _number_spans(s):
        clause = _clause(s, start, end)
        context_hit = False
        for field, value in private.numeric_facts:
            if value in values and any(k in clause for k in _NUMBER_CONTEXT.get(field, ())):
                add("match_only_leak", f"数字「{token}」是不能对外说的事实 {field}")
                context_hit = True
        if values & prefs and (_RANGE_AFTER.match(s, end) or _RANGE_BEFORE.search(s[:start])):
            add("preference_number", f"数字「{token}」是偏好或规则里的范围")
            context_hit = True
        if context_hit or values & material.numbers:
            continue
        hit = False
        if values & prefs:
            add("preference_number", f"数字「{token}」只出现在偏好或规则里")
            hit = True
        if values & private.numbers:
            add("match_only_leak", f"数字「{token}」是不能对外说的内容")
            hit = True
        if not hit:
            add("ungrounded", f"数字「{token}」在可以说的内容里找不到")

    tn = neutralize_questions(t)
    # "我想找什么样的人"里的片段如果也出现在可以说的内容里（例如自己的关系目标），说出来不算泄露
    public_blob = unicodedata.normalize("NFKC", "\n".join(material.lines()))
    for s, source in private.strings:
        if source == IDEAL_SOURCE and unicodedata.normalize("NFKC", s) in public_blob:
            continue
        if s and unicodedata.normalize("NFKC", s) in tn:
            add("match_only_leak", f"出现了{source}的「{s}」")
    return list(found.values())


def _fact_ref_violation(ref: str, speaker: Profile, dictionary: FieldDictionary, as_of: date,
                        approved: frozenset[str], where: str) -> Violation | None:
    kind, _, key = ref.partition(":")
    if kind == "fact":
        acc = fact_access(speaker, key, dictionary, as_of, approved)
        if acc.state == "public":
            return None
        bad: ViolationKind = "match_only_leak" if acc.private else "ungrounded"
        return Violation(kind=bad, where=where, detail=f"引用了不能说或不存在的事实 {key}（{acc.state}）")
    if kind == "extra":
        if any(e.topic == key and e.confirmed and e.visibility is Visibility.SAYABLE for e in speaker.extra_facts):
            return None
        private = any(e.topic == key for e in speaker.extra_facts)
        return Violation(kind="match_only_leak" if private else "ungrounded", where=where,
                         detail=f"引用了不能说或不存在的补充事实 {key}")
    if kind == "text" and key == "self":
        if speaker.texts.self_description.strip():
            return None
        return Violation(kind="ungrounded", where=where, detail="引用了空的自我介绍")
    return Violation(kind="ungrounded", where=where, detail=f"无法识别的引用 {ref}")


def check_refs(refs: Iterable[str], speaker: Profile, dictionary: FieldDictionary, as_of: date,
               *, approved: frozenset[str] = frozenset(), where: str = "refs") -> list[Violation]:
    """一句话声明用到的内容必须存在、已确认、可以说（或已获同意）。"""
    out = []
    for ref in refs:
        v = _fact_ref_violation(ref, speaker, dictionary, as_of, approved, where)
        if v is not None:
            out.append(v)
    return out


__all__ = ["REQUIREMENT_WORDS", "SayableMaterial", "check_display", "check_refs", "check_text", "numbers_in",
           "sayable_material"]


# ---------------------------------------------------------------- 展示前检查（PRD 10.6）


def check_display(state, a: Profile, b: Profile, displays, dictionary: FieldDictionary, as_of: date,
                  *, approved=None) -> list[Violation]:
    """对话记录的每一轮用说话方的档案检查（含 refs）；每份展示材料的总结、还不确定的地方用被描述的一方检查，
    匹配点对双方各查一次。approved：用户 id → 这个人在对话里同意说的"问过主人才能说"的字段。返回全部违规。"""
    from matchmaker.dialogue.display import custom_reminder

    try:
        assert_current(state, (a, b), as_of)
    except DialogueRebuildRequired as exc:
        return [Violation(kind="rebuild_required", where="state", detail=str(exc))]
    approved = state.approved
    profiles = {a.user_id: a, b.user_id: b}
    found: dict[tuple[str, str, str], Violation] = {}

    def add(vs: list[Violation]) -> None:
        for v in vs:
            found.setdefault((v.kind, v.where, v.detail), v)

    def ok_for(uid: str) -> frozenset[str]:
        return frozenset(approved.get(uid, ()))

    def check_turns(turns, prefix: str) -> None:
        for i, t in enumerate(turns):
            where = f"{prefix}[{i}]"
            speaker = profiles.get(t.speaker)
            if speaker is None:
                add([Violation(kind="ungrounded", where=where, detail=f"说话方 {t.speaker} 不是这一对里的人")])
                continue
            add(check_text(t.text, speaker, dictionary, as_of, approved=ok_for(t.speaker), where=where))
            add(check_refs(t.refs, speaker, dictionary, as_of, approved=ok_for(t.speaker), where=f"{where}.refs"))

    check_turns(state.turns, "turn")
    for d in displays:
        prefix = f"display[{d.viewer_id}]"
        if d.viewer_id not in profiles:
            add([Violation(kind="ungrounded", where=prefix, detail=f"查看人 {d.viewer_id} 不是这一对里的人")])
            continue
        other = b if d.viewer_id == a.user_id else a
        if list(d.transcript) != list(state.turns):
            check_turns(d.transcript, f"{prefix}.transcript")
        add(check_text(d.summary, other, dictionary, as_of, approved=ok_for(other.user_id),
                       where=f"{prefix}.summary"))
        for i, point in enumerate(d.match_points):
            for person in (a, b):
                add(check_text(point, person, dictionary, as_of, approved=ok_for(person.user_id),
                               where=f"{prefix}.match_points[{i}]"))
        # 还不确定的地方里引用的查看人自己的问话已经按查看人检查过（是对话记录里的原句），这里去掉后再查
        own_lines = sorted({t.text for t in d.transcript if t.speaker == d.viewer_id}, key=len, reverse=True)
        reminders = {custom_reminder(c.question) for c in profiles[d.viewer_id].custom_checks if c.confirmed}
        for i, line in enumerate(d.uncertain):
            if line in reminders:
                continue
            rest = line
            for own in own_lines:
                rest = rest.replace(own, "□")
            add(check_text(rest, other, dictionary, as_of, approved=ok_for(other.user_id),
                           where=f"{prefix}.uncertain[{i}]"))
    return list(found.values())
