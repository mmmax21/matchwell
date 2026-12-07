"""IntakeEngine：一轮对话 = 提取模型听懂 → 代码校验、应用、决定下一步 → 回复模型措辞。

没有网络接口、没有数据库：调用方保存 IntakeState（可整体序列化），每收到一条用户消息调用一次 step。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from matchmaker.dictionary import FieldDictionary
from matchmaker.intake.controller import PoolCounter, absorb, next_goal, visibility_settings
from matchmaker.intake.extractor import TurnExtractor
from matchmaker.intake.params import IntakeParams
from matchmaker.intake.patch import MAX_TEXT_CHARS, Rejected, SetText, apply_patch
from matchmaker.intake.responder import Responder, unsafe_self_description
from matchmaker.intake.state import Goal, IntakeState, OwnerKind, Turn, clean_text
from matchmaker.intake.texts import fallback_text
from matchmaker.profile import Profile

TEXT_KEYS = ("self_description", "ideal_partner")
OWNER_QUESTION_PREFIX = "有位可能合适的对象想了解："


@dataclass(frozen=True)
class OwnerOutcome:
    """配对里"问主人"的结果（阶段 3b）。pending：这一轮还判断不出来，问题留着等下一轮或超时。"""
    question_id: str
    status: Literal["answered", "declined", "pending"]


@dataclass(frozen=True)
class StepResult:
    state: IntakeState
    reply: str
    goal: Goal
    rejected: tuple[Rejected, ...]
    owner_outcome: OwnerOutcome | None = None        # 只在有还没得到结果的"问主人"时有值


def _manual_text_field(goal: Goal | None) -> str | None:
    """上一轮是否在请用户自己写某一段文字描述（模型起草失败之后）。"""
    if goal is not None and goal.kind == "draft_texts" and goal.field in TEXT_KEYS:
        return goal.field
    return None


class IntakeEngine:
    def __init__(self, extractor: TurnExtractor, responder: Responder, dictionary: FieldDictionary,
                 params: IntakeParams, *, pool_counter: PoolCounter | None = None, pool_small_threshold: int = 10):
        self.extractor = extractor
        self.responder = responder
        self.dictionary = dictionary
        self.params = params
        self.pool_counter = pool_counter
        self.pool_small_threshold = pool_small_threshold

    # ---------------------------------------------------------------- 公开接口

    def start(self, user_id: str, as_of: date) -> StepResult:
        """新用户的第一句话：对空对话调用一次 next_goal（得到 greet）并生成回复。"""
        state, goal = self._next(IntakeState(profile=Profile(user_id=user_id)), as_of)
        return self._reply(state, goal, ())

    def step(self, state: IntakeState, user_message: str, as_of: date) -> StepResult:
        s = state.model_copy(deep=True)
        text = clean_text(user_message or "").strip()[:self.params.max_message_chars]
        s.transcript.append(Turn(role="user", content=text))

        if s.stage == "blocked":
            # 未成年人：不再调用任何模型，固定回复
            goal = Goal(kind="underage")
            s.awaiting = goal
            return self._record(s, goal, fallback_text(goal, self.dictionary), ())
        if not text:
            # 空消息：不调用提取模型，把上一个 Goal 再说一遍
            if s.awaiting is None:
                s, goal = self._next(s, as_of)
            else:
                goal = s.awaiting
            if goal.kind == "owner_question":
                return self._record(s, goal, goal.content, ())
            return self._reply(s, goal, ())

        awaiting = s.awaiting
        rejected: list[Rejected] = []
        manual = _manual_text_field(awaiting)
        if manual is not None:
            # 模型起草失败后请用户自己写：用户的回答直接作为这一段文字，不交给提取模型
            ops: list = [SetText(which=manual, text=text[:MAX_TEXT_CHARS])]
        else:
            ops = []
            for op in self.extractor.extract(s, as_of, keep_rejected=True):
                if isinstance(op, SetText) and (awaiting is None or awaiting.kind != "confirm_texts"):
                    rejected.append(Rejected(op=op, reason="模型只能在确认文字描述（confirm_texts）时修改文字描述"))
                else:
                    ops.append(op)
        said = self._user_messages(s)
        overrides = visibility_settings(s, self.dictionary)
        result = apply_patch(s.profile, ops, said, self.dictionary, as_of, self.params, visibility_overrides=overrides)
        candidate = s.model_copy(update={"profile": result.profile})
        unsafe = [op for op in result.applied if isinstance(op, SetText) and op.which == "self_description"
                  and (unsafe_self_description(op.text, s, self.dictionary)
                       or unsafe_self_description(op.text, candidate, self.dictionary))]
        if unsafe:
            rejected.extend(Rejected(op=op, reason="自我介绍包含非公开事实") for op in unsafe)
            result = apply_patch(s.profile, [op for op in ops if op not in unsafe], said, self.dictionary,
                                 as_of, self.params, visibility_overrides=overrides)
        rejected.extend(result.rejected)
        s = absorb(s, result, self.dictionary, as_of, self.params)
        outcome = self._owner_outcome(s, awaiting, result.signals)
        if outcome is not None and outcome.status != "pending":
            s.owner_question = None
        s, goal = self._next(s, as_of)
        if goal.kind == "draft_texts":
            s, goal, more = self._draft(s, goal, awaiting, as_of)
            rejected.extend(more)
        r = self._reply(s, goal, tuple(rejected))
        return StepResult(state=r.state, reply=r.reply, goal=r.goal, rejected=r.rejected, owner_outcome=outcome)

    @staticmethod
    def _owner_outcome(s: IntakeState, awaiting: Goal | None, signals) -> OwnerOutcome | None:
        """确定性判断"问主人"有没有结果。

        fact：这个字段已知且已确认 → answered；记为拒绝回答 → declined。新说的事实要先经过确认（confirm_items），
        所以常常要到下一轮才是 answered。permission：只看紧接着问题的那一轮，肯定 → answered，否定 → declined。
        """
        q = s.owner_question
        if q is None or q.question_id is None:
            return None
        status = "pending"
        if q.owner_kind == "fact":
            fact = s.profile.facts.get(q.field or "")
            if fact is not None and fact.status == "declined":
                status = "declined"
            elif fact is not None and fact.value is not None and fact.confirmed:
                status = "answered"
        elif awaiting is not None and awaiting.kind == "owner_question" and awaiting.question_id == q.question_id:
            sig = set(signals)
            if "deny" in sig and "affirm" not in sig:
                status = "declined"
            elif "affirm" in sig and "deny" not in sig:
                status = "answered"
        return OwnerOutcome(question_id=q.question_id, status=status)

    def ask_owner(self, state: IntakeState, question_id: str, kind: OwnerKind, field: str | None,
                  text: str) -> StepResult:
        """替配对里的对方问主人一件事（PRD 10.3）。固定文字，不调用模型；之后的 step 照常提取，并给出 owner_outcome。

        fact：问一个还不知道（或还没确认）的事实；permission：问"问过主人才能说"的事实能不能告诉对方。
        """
        if kind not in ("fact", "permission"):
            raise ValueError(f"不支持的问主人种类：{kind}")
        if kind == "fact" and (field is None or field not in self.dictionary.fields):
            raise ValueError(f"问事实必须给出字段字典里的字段：{field}")
        s = state.model_copy(deep=True)
        goal = Goal(kind="owner_question", field=field, content=OWNER_QUESTION_PREFIX + clean_text(text).strip(),
                    question_id=question_id, owner_kind=kind)
        s.awaiting = goal
        s.owner_question = goal
        return self._record(s, goal, goal.content, ())

    def set_photo_count(self, state: IntakeState, count: int) -> IntakeState:
        return state.model_copy(update={"photo_count": max(0, int(count))}, deep=True)

    # ---------------------------------------------------------------- 内部

    @staticmethod
    def _user_messages(state: IntakeState) -> list[str]:
        return [t.content for t in state.transcript if t.role == "user"]

    def _next(self, state: IntakeState, as_of: date) -> tuple[IntakeState, Goal]:
        return next_goal(state, self.dictionary, as_of, self.params, pool_counter=self.pool_counter,
                         pool_small_threshold=self.pool_small_threshold)

    def _draft(self, s: IntakeState, goal: Goal, previous: Goal | None,
               as_of: date) -> tuple[IntakeState, Goal, tuple[Rejected, ...]]:
        """下一步是 draft_texts：先让模型起草；失败（或已经在请用户自己写）时请用户写还空着的那一段。"""
        if _manual_text_field(previous) is None:
            drafted = self.responder.draft_texts(s)
            if drafted is not None:
                ops = [SetText(which=k, text=v) for k, v in zip(TEXT_KEYS, drafted)
                       if not getattr(s.profile.texts, k).strip()]
                result = apply_patch(s.profile, ops, [], self.dictionary, as_of, self.params)
                if not result.rejected:
                    s = s.model_copy(update={"profile": result.profile}, deep=True)
                    s, goal = self._next(s, as_of)
                    return s, goal, ()
        field = next(k for k in TEXT_KEYS if not getattr(s.profile.texts, k).strip())
        goal = Goal(kind="draft_texts", field=field)
        s = s.model_copy(update={"awaiting": goal}, deep=True)
        return s, goal, ()

    def _reply(self, s: IntakeState, goal: Goal, rejected: tuple[Rejected, ...]) -> StepResult:
        return self._record(s, goal, self.responder.say(s, goal), rejected)

    @staticmethod
    def _record(s: IntakeState, goal: Goal, reply: str, rejected: tuple[Rejected, ...]) -> StepResult:
        s = s.model_copy(deep=True)
        s.transcript.append(Turn(role="agent", content=reply))
        return StepResult(state=s, reply=reply, goal=goal, rejected=tuple(rejected))
