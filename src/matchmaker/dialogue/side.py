"""单方 agent：只拿到自己主人的档案（PRD 10.1）。说什么由这里的规则决定，模型只改写措辞。"""

from __future__ import annotations

from datetime import date

from matchmaker.dialogue.freshness import fingerprint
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
        return None

    def _ask_field(self, item: AgendaItem) -> DTurn | None:
        tmpl = self._template(item.field or "")
        lead = self._public_phrase(tmpl.lead_in) if tmpl.lead_in else None
        if lead is not None:
            return self._turn("ask", item, f"{lead}，{tmpl.ask}", [f"fact:{tmpl.lead_in}"])
        return self._turn("ask", item, tmpl.ask)

    # ------------------------------------------------------------ 回答

    def answer(self, item: AgendaItem, approved: frozenset[str] = frozenset(), extra_topic: str | None = None,
               *, question_text: str = "") -> tuple[DTurn, OwnerQuestion | None]:
        """回答字段项，自定义确认项留待见面时由主人自己聊。"""
        if item.kind == "field":
            return self._answer_field(item, approved)
        return self._turn("defer", item, UNSURE_TEXT), None

    def _question(self, item: AgendaItem, kind, text: str) -> OwnerQuestion:
        question_id = f"{item.id}-{kind}"
        if kind == "permission" and item.field:
            version = fingerprint([
                item.asker, self.user_id, item.field, self.owner.profile_version,
                self.owner.facts[item.field].model_dump(mode="json", exclude={"verified"}),
            ])
            question_id = f"{question_id}-{version[:24]}"
        return OwnerQuestion(id=question_id, user_id=self.user_id, item_id=item.id, kind=kind,
                             field=item.field, text=text)

    def _answer_field(self, item: AgendaItem, approved: frozenset[str]) -> tuple[DTurn, OwnerQuestion | None]:
        field = item.field or ""
        acc = fact_access(self.owner, field, self.dictionary, self.as_of, approved)
        if acc.state == "public":
            phrase = self._public_phrase(field, approved)
            if phrase is not None:
                return self._turn("answer", item, f"{phrase}。", [f"fact:{field}"]), None
            return self._turn("defer", item, UNSURE_TEXT), None
        if acc.state == "ask_first":
            text = f"对方想了解你的{plain_label(field, self.dictionary)}，可以告诉 TA 吗？"
            return self._turn("defer", item, DEFER_TEXT), self._question(item, "permission", text)
        if acc.state == "match_only":
            return self._turn("withheld", item, DECLINE_PRIVATE_TEXT), None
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
            return self._turn("share", None, f"{phrase}。", [ref])
        self_text = self.owner.texts.self_description.strip()
        if self_text and "text:self" not in already:
            return self._turn("share", None, f"{self.name}这样介绍自己：{self_text}", ["text:self"])
        return None
