"""单方 agent：只拿到自己主人的档案（PRD 10.1）。说什么由这里的规则决定，模型只改写措辞。"""

from __future__ import annotations

from datetime import date

from matchmaker.dialogue.check import check_text, sayable_material
from matchmaker.dialogue.model import AgendaItem, DTurn, OwnerQuestion
from matchmaker.dialogue.params import DialogueParams, QuestionTemplate
from matchmaker.dialogue.phraser import Phraser
from matchmaker.dialogue.phrases import (
    DECLINE_PRIVATE_TEXT,
    DECLINE_REFUSED_TEXT,
    DEFER_TEXT,
    UNSURE_TEXT,
    fact_access,
    fact_phrase,
    owner_name,
    plain_label,
)
from matchmaker.dictionary import FieldDictionary, Visibility
from matchmaker.intake.texts import ask_fact_question
from matchmaker.profile import Profile


class SideAgent:
    def __init__(self, owner: Profile, dictionary: FieldDictionary, params: DialogueParams,
                 phraser: Phraser, as_of: date):
        self.owner = owner
        self.dictionary = dictionary
        self.params = params
        self.phraser = phraser
        self.as_of = as_of
        self.name = owner_name(owner, dictionary, as_of)

    @property
    def user_id(self) -> str:
        return self.owner.user_id

    # ------------------------------------------------------------ 小工具

    def _ok(self, text: str, approved: frozenset[str] = frozenset()) -> bool:
        return not check_text(text, self.owner, self.dictionary, self.as_of, approved=approved)

    def _phrase(self, base: str, material: list[str], approved: frozenset[str] = frozenset()) -> str:
        return self.phraser.phrase(base, material, self.owner, self.dictionary, self.as_of, approved=approved)

    def _turn(self, kind, item: AgendaItem | None, text: str, refs: list[str] | None = None) -> DTurn:
        return DTurn(speaker=self.user_id, kind=kind, item_id=item.id if item else None, text=text, refs=refs or [])

    def _template(self, field: str) -> QuestionTemplate:
        tmpl = self.params.questions.get(field)
        if tmpl is not None:
            return tmpl
        return QuestionTemplate(ask=f"想了解一下 TA {plain_label(field, self.dictionary)}方面的情况，方便说说吗？")

    def _public_phrase(self, field: str, approved: frozenset[str] = frozenset()) -> str | None:
        acc = fact_access(self.owner, field, self.dictionary, self.as_of, approved)
        if acc.state != "public":
            return None
        try:
            return f"{self.name}{fact_phrase(field, acc.value, self.dictionary)}"
        except (KeyError, TypeError, ValueError):
            return None

    # ------------------------------------------------------------ 提问

    def ask(self, item: AgendaItem) -> DTurn | None:
        """问对方一项。返回 None：这一项不能问（引擎记为 skipped）。"""
        if item.kind == "field":
            return self._ask_field(item)
        return self._ask_custom(item)

    def _ask_field(self, item: AgendaItem) -> DTurn | None:
        tmpl = self._template(item.field or "")
        lead = self._public_phrase(tmpl.lead_in) if tmpl.lead_in else None
        if lead is not None and self._ok(f"{lead}，{tmpl.ask}"):
            base, refs, material = f"{lead}，{tmpl.ask}", [f"fact:{tmpl.lead_in}"], [lead]
        elif self._ok(tmpl.ask):
            base, refs, material = tmpl.ask, [], []
        else:
            return None
        return self._turn("ask", item, self._phrase(base, material), refs)

    def _ask_custom(self, item: AgendaItem) -> DTurn | None:
        check = next((c for c in self.owner.custom_checks if c.id == item.check_id and c.confirmed), None)
        if check is None or not check.question.strip():
            return None
        material = sayable_material(self.owner, self.dictionary, self.as_of).lines()
        # 改写结果通不过检查时 Phraser 返回原文；原文也通不过（例如带着"必须"的口吻）就不问
        text = self._phrase(check.question.strip(), material)
        if not self._ok(text):
            return None
        return self._turn("ask", item, text)

    # ------------------------------------------------------------ 回答

    def answer(self, item: AgendaItem, approved: frozenset[str] = frozenset(), extra_topic: str | None = None,
               *, question_text: str = "") -> tuple[DTurn, OwnerQuestion | None]:
        """回答对方的一项。question_text：对方那句问话（自定义确认项要原样交给主人）。"""
        if item.kind == "field":
            return self._answer_field(item, approved)
        return self._answer_custom(item, extra_topic, question_text)

    def _question(self, item: AgendaItem, kind, text: str) -> OwnerQuestion:
        return OwnerQuestion(id=f"{item.id}-{kind}", user_id=self.user_id, item_id=item.id, kind=kind,
                             field=item.field, text=text)

    def _answer_field(self, item: AgendaItem, approved: frozenset[str]) -> tuple[DTurn, OwnerQuestion | None]:
        field = item.field or ""
        acc = fact_access(self.owner, field, self.dictionary, self.as_of, approved)
        if acc.state == "public":
            base = f"{self._public_phrase(field, approved)}。"
            if self._ok(base, approved):
                return self._turn("answer", item, self._phrase(base, [base], approved), [f"fact:{field}"]), None
            # 极少见：说法和非公开内容撞上。主人没有拒绝，不能说成"不方便说"；记为 defer 且不问主人，
            # 引擎收尾时把这一项记为"还不确定"
            return self._turn("defer", item, UNSURE_TEXT), None
        if acc.state == "ask_first":
            text = f"对方想了解你的{plain_label(field, self.dictionary)}，可以告诉 TA 吗？"
            return self._turn("defer", item, DEFER_TEXT), self._question(item, "permission", text)
        if acc.state == "match_only":
            return self._turn("decline", item, DECLINE_PRIVATE_TEXT), None
        if acc.state == "declined":
            return self._turn("decline", item, DECLINE_REFUSED_TEXT), None
        text = f"对方想了解一下：{self._owner_fact_question(field)}"   # 没有这一项，或还没确认
        return self._turn("defer", item, DEFER_TEXT), self._question(item, "fact", text)

    def _owner_fact_question(self, field: str) -> str:
        """问主人某个事实：个人 agent 有专门问句的字段用它的问句，其余把提问模板里的"TA"换成"你"。"""
        intake = ask_fact_question(field, self.dictionary)
        if intake != f"方便说一下你的{plain_label(field, self.dictionary)}吗？":
            return intake
        ask = self._template(field).ask
        return ask.replace("TA ", "你").replace("TA", "你") if "TA" in ask else f"你{ask}"

    def _answer_custom(self, item: AgendaItem, extra_topic: str | None,
                       question_text: str) -> tuple[DTurn, OwnerQuestion | None]:
        if extra_topic is not None:
            extra = next((e for e in self.owner.extra_facts if e.topic == extra_topic and e.confirmed
                          and e.visibility is Visibility.SAYABLE and e.answer.strip()), None)
            if extra is not None:
                base = f"关于这个，{self.name}的回答是：{extra.answer.strip()}"
                if self._ok(base):
                    return self._turn("answer", item, base, [f"extra:{extra.topic}"]), None
        text = question_text.strip() or "对方想多了解你一些，有个问题想问你。"
        return self._turn("defer", item, DEFER_TEXT), self._question(item, "custom", text)

    # ------------------------------------------------------------ 主动介绍

    def share(self, already: frozenset[str]) -> DTurn | None:
        """按 share_fields 的顺序介绍一件还没说过的事实；都说过了介绍一次自我介绍；再没有返回 None。"""
        for field in self.params.share_fields:
            ref = f"fact:{field}"
            if ref in already:
                continue
            phrase = self._public_phrase(field)
            if phrase is None:
                continue
            base = f"{phrase}。"
            if self._ok(base):
                return self._turn("share", None, self._phrase(base, [phrase]), [ref])
        self_text = self.owner.texts.self_description.strip()
        if self_text and "text:self" not in already:
            base = f"{self.name}这样介绍自己：{self_text}"
            if self._ok(base):
                return self._turn("share", None, base, ["text:self"])
        return None
