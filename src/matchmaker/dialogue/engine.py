"""对话引擎：推进两个 agent 的对话（PRD 10.2、10.3）。

引擎给每一方各建一个 SideAgent，各自只拿到自己主人的档案。本模块不碰数据库、不发通知：
"回去问主人"以 OwnerQuestion 的形式留在状态里，由调用方交给主人，答案回来后调用 resume。
引擎不判断硬条件是否仍然满足，那是调用方的事（PRD 10.4，用 matchmaker.matching.revalidate）。
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Mapping, Sequence

from matchmaker.dialogue.agenda import build_agenda
from matchmaker.dialogue.freshness import assert_current, profile_fingerprints, state_fingerprint
from matchmaker.dialogue.model import AgendaItem, DialogueState, DTurn, OwnerAnswer
from matchmaker.dialogue.params import DialogueParams
from matchmaker.dialogue.phraser import Phraser
from matchmaker.dialogue.phrases import CLOSE_TEXT, DECLINE_REFUSED_TEXT, fact_access, plain_label
from matchmaker.dialogue.side import SideAgent
from matchmaker.dictionary import FieldDictionary
from matchmaker.llm import ChatModel
from matchmaker.profile import Profile

_STATUS_BY_KIND = {"answer": "answered", "decline": "declined", "defer": "deferred", "withheld": "withheld"}


class DialogueEngine:
    def __init__(self, dictionary: FieldDictionary, params: DialogueParams, model: ChatModel | None = None):
        self.dictionary = dictionary
        self.params = params
        self.phraser = Phraser(model, params)

    # ------------------------------------------------------------ 公开接口

    def start(self, pending: Mapping[str, Sequence[str]], a: Profile, b: Profile, as_of: date) -> DialogueState:
        """建议程，两方轮流问和答，没有可问的就主动介绍；需要问主人时停在 waiting_owner。"""
        agenda = build_agenda(pending, a, b, self.dictionary)
        topics = {field: self.params.questions[field].topic for field in self.params.questions}
        state = DialogueState(
            a_id=a.user_id, b_id=b.user_id, agenda=agenda,
            field_topics={item.field: topics.get(item.field) or plain_label(item.field, self.dictionary)
                          for item in agenda if item.field},
            source_fingerprints={p.user_id: profile_fingerprints(p) for p in (a, b)},
            source_year=as_of.year,
        )
        sides = self._sides(state, a, b, as_of)
        self._converse(state, sides)
        self._finish_if_possible(state, sides)
        state.content_fingerprint = state_fingerprint(state)
        return state

    def resume(self, state: DialogueState, a: Profile, b: Profile,
               answers: Mapping[str, OwnerAnswer], as_of: date) -> DialogueState:
        """处理主人的回答。answers 的键是 OwnerQuestion.id；没有给出回答的问题继续等待。"""
        profiles = {p.user_id: p for p in (a, b)}
        resolved = set(state.resolved_questions)
        # A queued fact question is the one path where a new answer belongs to this dialogue.
        allowed = {(q.user_id, f"fact:{q.field}") for q in state.owner_questions
                   if state.status == "waiting_owner" and q.kind == "fact" and q.field != "nickname"
                   and q.id not in resolved and q.id in answers and answers[q.id].status != "expired"}
        allowed |= {(uid, "profile_version") for uid, _ in allowed}
        assert_current(state, (a, b), as_of, allowed_updates=allowed)
        state = state.model_copy(deep=True)
        if state.status == "finished":
            return state
        sides = self._sides(state, a, b, as_of)
        items = {i.id: i for i in state.agenda}
        for q in list(state.owner_questions):
            if q.id in state.resolved_questions or q.id not in answers:
                continue
            state.resolved_questions.append(q.id)
            item, ans = items[q.item_id], answers[q.id]
            side = sides[item.answerer]
            if ans.status == "expired":
                item.status = "uncertain"
            elif ans.status == "declined":
                state.turns.append(DTurn(speaker=side.user_id, kind="decline", item_id=item.id,
                                         text=DECLINE_REFUSED_TEXT))
                item.status = "declined"
            else:
                if (q.kind == "permission" and q.field
                        and fact_access(profiles[q.user_id], q.field, self.dictionary, as_of).state == "ask_first"):
                    # The freshness check above binds permission to the value at the time of the question.
                    approved = state.approved.setdefault(side.user_id, [])
                    if q.field not in approved:
                        approved.append(q.field)
                turn, follow_up = side.answer(item, self.approved_fields(state, side.user_id), ans.extra_topic)
                if turn.kind in ("answer", "decline", "withheld"):
                    state.turns.append(turn)
                    item.status = _STATUS_BY_KIND[turn.kind]
                elif follow_up is not None and follow_up.id not in {x.id for x in state.owner_questions}:
                    state.owner_questions.append(follow_up)        # 例如回答了事实，但这一项要先征得同意
                else:
                    item.status = "uncertain"
        self._finish_if_possible(state, sides)
        state.source_fingerprints = {p.user_id: profile_fingerprints(p) for p in (a, b)}
        state.content_fingerprint = state_fingerprint(state)
        return state

    def approved_fields(self, state: DialogueState, user_id: str) -> frozenset[str]:
        return frozenset(state.approved.get(user_id, ()))

    # ------------------------------------------------------------ 内部

    def _sides(self, state: DialogueState, a: Profile, b: Profile, as_of: date) -> dict[str, SideAgent]:
        if (a.user_id, b.user_id) != (state.a_id, state.b_id):
            raise ValueError("档案和对话状态里的两个人对不上")
        return {p.user_id: SideAgent(p, self.dictionary, self.params, self.phraser, as_of) for p in (a, b)}

    def _converse(self, state: DialogueState, sides: dict[str, SideAgent]) -> None:
        cap, order = self.params.max_turns_per_side, (state.a_id, state.b_id)
        spoken: Counter[str] = Counter()
        shared: Counter[str] = Counter()
        used: dict[str, set[str]] = {uid: set() for uid in order}
        idle, index = 0, 0
        while idle < 2 and all(spoken[uid] < cap for uid in order):
            speaker = order[index % 2]
            other = order[(index + 1) % 2]
            index += 1
            item = next((i for i in state.agenda if i.status == "todo" and i.asker == speaker), None)
            if item is not None:
                idle = 0
                ask = sides[speaker].ask(item)
                if ask is None:
                    item.status = "skipped"
                    index -= 1                           # 同一方接着处理下一项
                    continue
                state.turns.append(ask)
                spoken[speaker] += 1
                used[speaker].update(ask.refs)
                item.status = "asked"
                reply, question = sides[other].answer(item, self.approved_fields(state, other))
                state.turns.append(reply)
                spoken[other] += 1
                used[other].update(reply.refs)
                item.status = _STATUS_BY_KIND[reply.kind]
                if question is not None:
                    state.owner_questions.append(question)
                continue
            share = sides[speaker].share(frozenset(used[speaker])) \
                if shared[speaker] < self.params.share_topics_per_side else None
            if share is None:
                idle += 1
                continue
            idle = 0
            state.turns.append(share)
            spoken[speaker] += 1
            shared[speaker] += 1
            used[speaker].update(share.refs)
        for item in state.agenda:                        # 到了轮数上限还没问到的
            if item.status == "todo":
                item.status = "uncertain"

    def _finish_if_possible(self, state: DialogueState, sides: dict[str, SideAgent]) -> None:
        if any(q.id not in state.resolved_questions for q in state.owner_questions):
            state.status = "waiting_owner"
            return
        for item in state.agenda:                        # 问题都处理完了但仍是"等待中"的项
            if item.status in ("deferred", "asked"):
                item.status = "uncertain"
        for uid in (state.a_id, state.b_id):
            state.turns.append(DTurn(speaker=uid, kind="close", text=CLOSE_TEXT.format(name=sides[uid].name)))
        state.status = "finished"
