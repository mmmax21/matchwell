"""把主人的一条事实说成中文（agent 回答和分享时用），以及检查泄露时要找的说法。

这些文字不经过模型。说法里不能有"要求""不接受"之类的口吻（有测试检查）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from matchmaker.dictionary import FieldDictionary, FieldType, Visibility
from matchmaker.profile import Profile, age_from_birth_year, is_number


def plain_label(field: str, dictionary: FieldDictionary) -> str:
    """去掉括号里的单位：身高（厘米）→ 身高。"""
    fd = dictionary.fields.get(field)
    return re.sub(r"（.*?）", "", fd.label) if fd is not None else field


def fmt_number(x: float) -> str:
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:g}"


_NUMBER_PHRASES = {
    "age": "{} 岁",
    "birth_year": "{} 年出生",
    "height_cm": "身高 {} 厘米",
    "weight_kg": "体重 {} 公斤",
    "income_wan": "年收入 {} 万",
    "assets_wan": "资产 {} 万",
}
_OPTION_PHRASES: dict[str, dict[str, str]] = {
    "gender": {"male": "是男生", "female": "是女生"},
    "smoking": {"never": "不吸烟", "occasionally": "偶尔吸烟", "regularly": "经常吸烟"},
    "drinking": {"never": "不喝酒", "socially": "只在社交场合喝酒", "regularly": "经常喝酒"},
    "exercise": {"rarely": "很少运动", "sometimes": "偶尔运动", "often": "经常运动"},
    "sleep_schedule": {"early": "习惯早睡早起", "normal": "作息正常", "late": "是个夜猫子"},
    "wants_children": {"yes": "想要孩子", "no": "不想要孩子", "open": "要不要孩子看情况"},
    "marital_status": {"never_married": "未婚", "divorced": "离异", "widowed": "丧偶"},
    "relationship_goal": {"open_to_meet": "想先认识看看", "long_term": "想找认真长期交往的关系",
                          "marriage": "以结婚为目的"},
    "religion": {"none": "没有宗教信仰", "other": "有其他宗教信仰"},
}
_OPTION_TEMPLATES = {
    "district": "住在{}",
    "hometown": "老家是{}",
    "education": "学历是{}",
    "industry": "在{}行业工作",
    "hukou": "是{}",
    "religion": "信仰{}",
}
_BOOL_PHRASES = {
    "has_pet": ("养了宠物", "没有养宠物"),
    "accepts_pets": ("可以接受养宠物", "不太能接受养宠物"),
    "has_property": ("在上海有房", "在上海没有房"),
    "has_car": ("有车", "没有车"),
    "has_children": ("有孩子", "没有孩子"),
}
_TEXT_TEMPLATES = {"occupation": "职业是{}", "nickname": "叫{}"}


def fact_phrase(field: str, value: Any, dictionary: FieldDictionary) -> str:
    """不带主语的中文说法："身高 178 厘米""住在徐汇""喜欢徒步、做饭"。"""
    fd = dictionary.get(field)
    if fd.type is FieldType.BOOL:
        if field in _BOOL_PHRASES:
            return _BOOL_PHRASES[field][0 if value else 1]
        return f"{plain_label(field, dictionary)}：{'是' if value else '否'}"
    if fd.type is FieldType.NUMBER:
        template = _NUMBER_PHRASES.get(field)
        return template.format(fmt_number(value)) if template else \
            f"{plain_label(field, dictionary)}是 {fmt_number(value)}"
    if fd.type is FieldType.TAGS:
        return "喜欢" + "、".join(dictionary.option_label(field, v) for v in value)
    if fd.type is FieldType.TEXT:
        return _TEXT_TEMPLATES.get(field, plain_label(field, dictionary) + "是{}").format(value)
    special = _OPTION_PHRASES.get(field, {})
    if value in special:
        return special[value]
    label = dictionary.option_label(field, value)
    return _OPTION_TEMPLATES.get(field, plain_label(field, dictionary) + "是{}").format(label)


# ---------------------------------------------------------------- 检查泄露时要找的说法

# 太常见、会和问句撞上的选项名，不单独拿来查（仍然查整句说法）
_GENERIC_LABELS = frozenset({"上海", "其他", "宠物", "无", "是", "否", "男", "女"})
_BOOL_EXTRA = {
    ("has_pet", True): ("有宠物", "养了猫", "养了狗", "养猫", "养狗", "养了一只"),
    ("has_pet", False): ("没养宠物", "不养宠物", "没有宠物"),
    ("accepts_pets", True): ("接受宠物", "接受养宠物", "不介意宠物"),
    ("accepts_pets", False): ("不喜欢宠物", "不接受宠物", "接受不了宠物"),
    ("has_property", True): ("有房", "买了房"),
    ("has_property", False): ("没有房", "没房", "没买房"),
    ("has_car", True): ("有车",),
    ("has_car", False): ("没有车", "没车"),
    ("has_children", True): ("有孩子", "有小孩"),
    ("has_children", False): ("没有孩子", "没孩子", "没有小孩"),
}
# 问句里的"有没有车""是否有房"不是在陈述事实，检查前先抹掉这些问法
_QUESTION_FORMS = re.compile(r"有没有|是否有|是否|有无")


def neutralize_questions(text: str) -> str:
    return _QUESTION_FORMS.sub("□", text)


def leak_strings(field: str, value: Any, dictionary: FieldDictionary) -> list[str]:
    """非公开事实的值在文字里可能的样子（数值除外，数值按数字比较）。"""
    fd = dictionary.get(field)
    if fd.type is FieldType.NUMBER:
        return []
    if fd.type is FieldType.TEXT:
        text = str(value).strip()
        return [text] if len(text) >= 2 else []
    out = [fact_phrase(field, value, dictionary)]
    if fd.type is FieldType.BOOL:
        out += _BOOL_EXTRA.get((field, bool(value)), ())
        return out
    options = value if fd.type is FieldType.TAGS else [value]
    for option in options:
        label = dictionary.option_label(field, option)
        if len(label) >= 2 and label not in _GENERIC_LABELS:
            out.append(label)
        if fd.type is FieldType.TAGS:
            out.append(f"喜欢{label}")
        if field == "hometown":
            out += [f"{label}人", f"来自{label}", f"老家是{label}"]
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- 一条事实能不能说

AccessState = Literal["public", "ask_first", "match_only", "unconfirmed", "declined", "unknown"]


@dataclass(frozen=True)
class Access:
    state: AccessState
    value: Any = None

    @property
    def private(self) -> bool:
        """有值、但不能对外说。"""
        return self.state in ("ask_first", "match_only", "unconfirmed")


def fact_access(owner: Profile, field: str, dictionary: FieldDictionary, as_of: date,
                approved: frozenset[str] = frozenset()) -> Access:
    """主人的某个字段现在能不能对外说。派生字段（年龄）跟随来源字段（出生年份）的状态和可见性。

    approved 里是主人在这段对话里同意说的"问过主人才能说"的字段（派生字段看来源字段是否在里面）。
    """
    fd = dictionary.fields.get(field)
    if fd is None:
        return Access("unknown")
    source = fd.derived_from or field
    fact = owner.facts.get(source)
    if fact is None:
        return Access("unknown")
    if fact.status == "declined":
        return Access("declined")
    if fact.value is None:
        return Access("unknown")
    value = fact.value
    if fd.derived_from is not None:
        if not is_number(value):
            return Access("unknown")
        value = age_from_birth_year(value, as_of)
    if not fact.confirmed:
        return Access("unconfirmed", value)
    if fact.visibility is Visibility.SAYABLE or (fact.visibility is Visibility.ASK_FIRST and source in approved):
        return Access("public", value)
    if fact.visibility is Visibility.ASK_FIRST:
        return Access("ask_first", value)
    return Access("match_only", value)


def owner_name(owner: Profile, dictionary: FieldDictionary, as_of: date) -> str:
    """agent 称呼主人用的名字：昵称可以说时用昵称，否则用"TA"。"""
    acc = fact_access(owner, "nickname", dictionary, as_of)
    if acc.state == "public" and isinstance(acc.value, str) and acc.value.strip():
        return acc.value.strip()
    return "TA"


# ---------------------------------------------------------------- 固定文字（不经过模型）

DEFER_TEXT = "这个我需要问一下 TA，回头告诉你。"
DECLINE_PRIVATE_TEXT = "这个不太方便说。"
DECLINE_REFUSED_TEXT = "这个 TA 暂时不想说。"
# 可以说的事实，固定说法却撞上了非公开内容（检查宁可误判）：不说成拒绝，也不去问主人
UNSURE_TEXT = "这个我这边暂时说不准，见面时可以直接聊聊。"
CLOSE_TEXT = "今天先了解到这里，谢谢！我回去跟{name}说说。"
SUMMARY_EMPTY_TEXT = "TA 还没有留下太多介绍，可以看看下面的对话。"
FIXED_TEXTS = (DEFER_TEXT, DECLINE_PRIVATE_TEXT, DECLINE_REFUSED_TEXT, UNSURE_TEXT, CLOSE_TEXT.format(name="TA"),
               SUMMARY_EMPTY_TEXT)
