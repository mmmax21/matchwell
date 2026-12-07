"""阶段 3b Task 4：个人 agent 替配对"问主人"（IntakeEngine.ask_owner 和 owner_outcome）。"""

from __future__ import annotations

import pytest

from matchmaker.intake.engine import OWNER_QUESTION_PREFIX
from matchmaker.intake.state import IntakeState
from tests.intake_helpers import AS_OF, ops_json
from tests.test_intake_engine import FULL_SCRIPT, fact, run, scripted_engine, sig


def pooled(extract_after=()):
    """走完完整脚本、已达到入池门槛的状态，之后的提取输出按 extract_after 依次给出。"""
    engine, queue, _ = scripted_engine([e for _, e in FULL_SCRIPT] + list(extract_after))
    state, results = run(engine, [m for m, _ in FULL_SCRIPT])
    assert state.ready_for_pool
    return engine, state


def test_ask_owner_appends_message_and_sets_awaiting():
    engine, state = pooled()
    r = engine.ask_owner(state, "q1", "fact", "has_pet", "TA 平时养小动物吗？")
    assert r.reply == OWNER_QUESTION_PREFIX + "TA 平时养小动物吗？"
    assert r.state.transcript[-1].content == r.reply and r.state.transcript[-1].role == "agent"
    assert r.state.awaiting.kind == "owner_question" and r.state.awaiting.question_id == "q1"
    assert r.state.owner_question == r.state.awaiting
    assert IntakeState.model_validate_json(r.state.model_dump_json()) == r.state
    assert r.owner_outcome is None


def test_fact_question_answered():
    engine, state = pooled([ops_json(fact("has_pet", True, "养了一只猫"))])
    state = engine.ask_owner(state, "q1", "fact", "has_pet", "TA 平时养小动物吗？").state
    r = engine.step(state, "养了一只猫", AS_OF)
    assert r.owner_outcome.question_id == "q1" and r.owner_outcome.status == "answered"
    assert r.state.owner_question is None and r.state.profile.facts["has_pet"].value is True


def test_unconfirmed_fact_becomes_answered_only_after_confirmation():
    engine, state = pooled([ops_json(), ops_json(sig("affirm"))])
    p = state.profile.model_copy(deep=True)
    p.facts["occupation"] = p.facts["occupation"].model_copy(update={"confirmed": False})
    state = state.model_copy(update={"profile": p})
    state = engine.ask_owner(state, "q1", "fact", "occupation", "TA 现在做什么工作？").state
    r = engine.step(state, "嗯", AS_OF)            # 不是在回答确认：还没确认，结果待定，agent 接着请主人确认
    assert r.owner_outcome.status == "pending" and r.state.owner_question is not None
    assert r.goal.kind == "confirm_items"
    r = engine.step(r.state, "对", AS_OF)
    assert r.owner_outcome.status == "answered" and r.state.owner_question is None


def test_fact_question_declined():
    engine, state = pooled([ops_json({"kind": "decline_fact", "field": "has_pet"})])
    state = engine.ask_owner(state, "q1", "fact", "has_pet", "TA 平时养小动物吗？").state
    r = engine.step(state, "这个不想说", AS_OF)
    assert r.owner_outcome.status == "declined" and r.state.owner_question is None


@pytest.mark.parametrize("signal,status", [("affirm", "answered"), ("deny", "declined")])
def test_permission_question_affirm_and_deny(signal, status):
    engine, state = pooled([ops_json(sig(signal))])
    state = engine.ask_owner(state, "q2", "permission", "income_wan", "对方想了解你的年收入，可以告诉 TA 吗？").state
    r = engine.step(state, "可以" if signal == "affirm" else "先别说", AS_OF)
    assert r.owner_outcome.status == status and r.state.owner_question is None


def test_unrelated_reply_leaves_outcome_pending():
    engine, state = pooled([ops_json(), ops_json()])
    state = engine.ask_owner(state, "q2", "permission", "income_wan", "可以告诉 TA 吗？").state
    r = engine.step(state, "今天天气不错", AS_OF)
    assert r.owner_outcome.status == "pending" and r.state.owner_question is not None
    r = engine.step(r.state, "嗯", AS_OF)              # 同意只看紧接着问题的那一轮，之后仍是 pending
    assert r.owner_outcome.status == "pending"


def test_empty_message_repeats_the_question_without_calling_models():
    engine, state = pooled()
    state = engine.ask_owner(state, "q1", "fact", "has_pet", "TA 平时养小动物吗？").state
    r = engine.step(state, "   ", AS_OF)
    assert r.reply == OWNER_QUESTION_PREFIX + "TA 平时养小动物吗？"


def test_custom_and_bad_fields_are_rejected():
    engine, state = pooled()
    with pytest.raises(ValueError):
        engine.ask_owner(state, "q", "custom", None, "……")
    with pytest.raises(ValueError):
        engine.ask_owner(state, "q", "fact", "no_such_field", "……")


def test_no_outcome_without_owner_question():
    engine, state = pooled([ops_json()])
    assert engine.step(state, "你好", AS_OF).owner_outcome is None
