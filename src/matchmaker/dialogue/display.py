"""展示材料（PRD 10.5、11.1）：总结、匹配点、还不确定的地方、对话记录。

匹配点和还不确定的地方由固定规则生成；总结可以由模型写，但必须通过检查，否则用固定模板。
四样材料展示前都要过 check_display（PRD 10.6）。
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import MutableMapping

from matchmaker.dialogue.check import check_text, sayable_material
from matchmaker.dialogue.model import DialogueState, Display
from matchmaker.dialogue.params import DialogueParams
from matchmaker.dialogue.phraser import clean_model_text, require_profile_data
from matchmaker.dialogue.phrases import SUMMARY_EMPTY_TEXT, fact_access, fact_phrase, plain_label
from matchmaker.dictionary import FieldDictionary, FieldType, Visibility
from matchmaker.llm import ChatMessage, ChatModel
from matchmaker.paths import PROMPTS_DIR
from matchmaker.profile import Profile

SUMMARY_PROMPT_PATH = PROMPTS_DIR / "dialogue_summary.md"
_SUMMARY_SKIP_FIELDS = frozenset({"gender", "birth_year"})      # 固定模板里不说性别，年龄说"x 岁"而不是出生年份
MAX_MATCH_POINTS = 5
MAX_SUMMARY_CHARS = 300
AGE_CLOSE_YEARS = 3
_SKIP_MATCH_FIELDS = frozenset({"nickname", "gender", "birth_year"})
_SKIP_MATCH_VALUES = frozenset({("wants_children", "open")})
# 生活方式和兴趣更像"契合点"，排在前面；其余字段按字段字典的顺序排在后面
MATCH_POINT_PRIORITY = ("interests", "has_pet", "sleep_schedule", "exercise", "smoking", "drinking",
                        "wants_children", "relationship_goal", "age", "district", "hometown", "education")

# ---------------------------------------------------------------- 匹配点


def _shared_phrase(field: str, value, dictionary: FieldDictionary) -> str:
    """"住在徐汇" → "你们都住在徐汇"；"学历是本科" → "你们学历都是本科"；"是个夜猫子" → "你们都是夜猫子"。"""
    phrase = fact_phrase(field, value, dictionary)
    if phrase.startswith("是"):
        return "你们都是" + phrase[1:].removeprefix("个")
    m = re.match(r"^([^是]{1,6})是(.+)$", phrase)
    if m:
        return f"你们{m.group(1)}都是{m.group(2)}"
    return "你们都" + phrase


def match_points(a: Profile, b: Profile, dictionary: FieldDictionary, as_of: date) -> list[str]:
    """两个人在哪些方面相同或相近。只看双方都已知、已确认、可以说的事实，不看任何偏好。
    先按 MATCH_POINT_PRIORITY，其余按字段字典的顺序，最多 5 条。"""
    points: list[str] = []
    order = [f for f in MATCH_POINT_PRIORITY if f in dictionary.fields]
    order += [f for f in dictionary.fields if f not in order]
    for field in order:
        fd = dictionary.fields[field]
        if field in _SKIP_MATCH_FIELDS or fd.type is FieldType.TEXT:
            continue
        aa, ab = fact_access(a, field, dictionary, as_of), fact_access(b, field, dictionary, as_of)
        if aa.state != "public" or ab.state != "public":
            continue
        if field == "age":
            if abs(aa.value - ab.value) <= AGE_CLOSE_YEARS:
                points.append("你们年龄相近")
        elif fd.type is FieldType.NUMBER:
            continue
        elif fd.type is FieldType.TAGS:
            common = [o for o in fd.options or [] if o in aa.value and o in ab.value]
            if common:
                points.append("你们都喜欢" + "、".join(dictionary.option_label(field, o) for o in common))
        elif aa.value == ab.value and (field, aa.value) not in _SKIP_MATCH_VALUES:
            if fd.type is FieldType.BOOL and not aa.value:
                continue                                  # "你们都没有车"不算契合点
            points.append(_shared_phrase(field, aa.value, dictionary))
        if len(points) >= MAX_MATCH_POINTS:
            break
    return points


# ---------------------------------------------------------------- 总结


def _summary_template(name: str, phrases: list[str], answers: list[str], self_text: str) -> list[str]:
    """从详到简的几种固定写法，调用方取第一个通过检查的。"""
    if phrases:
        head = f"{name}：" + "，".join(phrases[:4]) + "。"
    elif answers:
        head = "对话里 TA 提到：" + "".join(answers[:3])
    else:
        head = ""
    options = []
    if self_text:
        options.append(f"{head}TA 这样介绍自己：{self_text}" if head else f"TA 这样介绍自己：{self_text}")
    if head:
        options.append(head)
    return options


def _model_summary(model: ChatModel, name: str, material: list[str], other: Profile,
                   dictionary: FieldDictionary, as_of: date, approved: frozenset[str],
                   stats: MutableMapping[str, int]) -> str | None:
    stats["summary_attempts"] = stats.get("summary_attempts", 0) + 1
    messages: list[ChatMessage] = [
        {"role": "system", "content": SUMMARY_PROMPT_PATH.read_text(encoding="utf-8")},
        {"role": "user", "content": json.dumps({"称呼": name, "素材": material}, ensure_ascii=False)},
    ]
    try:
        text = clean_model_text(model.chat(messages, temperature=0.0))
    except Exception:              # 模型接入层的任何失败都回退到固定模板
        text = ""
    if text and len(text) <= MAX_SUMMARY_CHARS and not check_text(text, other, dictionary, as_of, approved=approved):
        return text
    stats["summary_fallbacks"] = stats.get("summary_fallbacks", 0) + 1
    return None


def write_summary(state: DialogueState, other: Profile, dictionary: FieldDictionary, model: ChatModel | None,
                  as_of: date, *, approved: frozenset[str] = frozenset(),
                  stats: MutableMapping[str, int] | None = None) -> str:
    stats = {} if stats is None else stats
    mat = sayable_material(other, dictionary, as_of, approved=approved)
    answers = list(dict.fromkeys(t.text for t in state.turns if t.speaker == other.user_id and t.kind == "answer"))
    material = list(dict.fromkeys(mat.lines() + answers))
    if not material:
        return SUMMARY_EMPTY_TEXT
    if model is not None:
        text = _model_summary(model, mat.name, material, other, dictionary, as_of, approved, stats)
        if text is not None:
            return text
    phrases = [p for f, p in mat.phrases.items() if f not in _SUMMARY_SKIP_FIELDS]
    for option in _summary_template(mat.name, phrases, answers, mat.self_text):
        if not check_text(option, other, dictionary, as_of, approved=approved):
            return option
    return SUMMARY_EMPTY_TEXT


# ---------------------------------------------------------------- 还不确定的地方


def _topic(field: str, params: DialogueParams, dictionary: FieldDictionary) -> str:
    tmpl = params.questions.get(field)
    return tmpl.topic if tmpl is not None and tmpl.topic else plain_label(field, dictionary)


def _about(topic: str) -> str:
    return topic if topic.startswith("对") else f"的{topic}"


def uncertain_lines(state: DialogueState, viewer: Profile, other: Profile, params: DialogueParams,
                    dictionary: FieldDictionary) -> list[str]:
    asked = {t.item_id: t.text for t in state.turns if t.kind == "ask"}
    answered_refs = {t.item_id: t.refs for t in state.turns if t.kind == "answer"}
    lines: list[str] = []
    for item in state.agenda:
        if item.kind == "field" and item.answerer == other.user_id:
            topic = _topic(item.field or "", params, dictionary)
            if item.status in ("uncertain", "skipped"):      # skipped：提问模板这次问不出口
                lines.append(f"还没问到 TA {_about(topic)}")
            elif item.status == "declined":
                lines.append(f"TA 暂时不想说{topic}")
        elif item.kind == "custom_check" and item.asker == viewer.user_id:
            question = asked.get(item.id, "")
            if item.status == "answered":
                topics = [r.removeprefix("extra:") for r in answered_refs.get(item.id, []) if r.startswith("extra:")]
                answer = next((e.answer.strip() for e in other.extra_facts if topics and e.topic == topics[0]
                               and e.confirmed and e.visibility is Visibility.SAYABLE), "")
                if answer:
                    lines.append(f"关于你问的「{question}」，TA 的回答是：{answer}")
            elif item.status == "skipped":
                lines.append("你关心的一个问题这次没来得及问，见面时可以自己了解")
            elif item.status == "declined":
                lines.append(f"你问的「{question}」，TA 暂时不想回答")
            elif item.status == "uncertain":
                lines.append(f"你问的「{question}」，还没有得到回答")
    return lines


# ---------------------------------------------------------------- 展示材料


def build_display(state: DialogueState, viewer: Profile, other: Profile, dictionary: FieldDictionary,
                  params: DialogueParams, model: ChatModel | None, as_of: date,
                  *, approved_other: frozenset[str] = frozenset(),
                  stats: MutableMapping[str, int] | None = None) -> Display:
    """给 viewer 看的配对材料，描述的是 other。approved_other：other 在对话里同意说的"问过主人才能说"的字段。
    model 不为 None 时必须标明 allow_profile_data: true。"""
    require_profile_data(model)
    return Display(
        viewer_id=viewer.user_id,
        summary=write_summary(state, other, dictionary, model, as_of, approved=approved_other, stats=stats),
        match_points=match_points(viewer, other, dictionary, as_of),
        uncertain=uncertain_lines(state, viewer, other, params, dictionary),
        transcript=list(state.turns),
    )


__all__ = ["build_display", "match_points", "uncertain_lines", "write_summary"]
