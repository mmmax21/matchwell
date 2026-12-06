import inspect

import pytest

from matchmaker.dialogue.check import check_text
from matchmaker.dialogue.phraser import Phraser
from matchmaker.dialogue.side import SideAgent
from tests.dialogue_helpers import (
    AS_OF,
    DICT,
    DPARAMS,
    ScriptedModel,
    check,
    check_item,
    extra,
    fact,
    field_item,
    hard,
    man,
    rule,
    woman,
)

W = woman("w1", facts={"birth_year": 1994, "has_pet": fact(True), "assets_wan": fact(800, visibility="match_only")},
          preferences=[hard("p1", "age", "<=", 30)],
          rules=[rule("r1", when=[("assets_wan", ">=", 1000)], target="p1", action="waive")])


def agent(owner, model=None, params=DPARAMS):
    return SideAgent(owner, DICT, params, Phraser(model, params), AS_OF)


def test_side_agent_constructor_takes_exactly_one_profile():
    assert list(inspect.signature(SideAgent.__init__).parameters) == \
        ["self", "owner", "dictionary", "params", "phraser", "as_of"]
    sigs = "".join(str(inspect.signature(f)) for f in (SideAgent.ask, SideAgent.answer, SideAgent.share))
    assert "Profile" not in sigs


def test_ask_uses_lead_in_from_own_sayable_fact():
    t = agent(woman("w1", nickname="小林", facts={"has_pet": fact(True)})).ask(field_item("accepts_pets", asker="w1"))
    assert "小林" in t.text and "对养宠物怎么看" in t.text and t.refs == ["fact:has_pet"]
    assert t.kind == "ask" and t.speaker == "w1" and t.item_id == "i1"


def test_ask_without_lead_in_when_own_fact_is_match_only():
    t = agent(woman("w1", facts={"has_pet": fact(True, visibility="match_only")})).ask(field_item("accepts_pets"))
    assert t.text == "对养宠物怎么看？" and t.refs == []


@pytest.mark.parametrize("fact_kw,approved,kind,question_kind", [
    (dict(value=True), frozenset(), "answer", None),
    (dict(value="buddhism", visibility="ask_first"), frozenset(), "defer", "permission"),
    (dict(value="buddhism", visibility="ask_first"), frozenset({"religion"}), "answer", None),
    (dict(value="buddhism", visibility="match_only"), frozenset(), "decline", None),
    (dict(status="declined"), frozenset(), "decline", None),
    (None, frozenset(), "defer", "fact"),
    (dict(value="buddhism", confirmed=False), frozenset(), "defer", "fact"),
])
def test_answer_table(fact_kw, approved, kind, question_kind):
    field = "religion"
    if fact_kw is not None and fact_kw.get("value") is True:
        field = "accepts_pets"
    facts = {} if fact_kw is None else {field: fact(**fact_kw)}
    turn, question = agent(man("m1", facts=facts)).answer(field_item(field), approved)
    assert turn.kind == kind and turn.speaker == "m1"
    assert (question.kind if question else None) == question_kind
    if kind == "answer":
        assert turn.refs == [f"fact:{field}"]
    if question is not None:
        assert question.user_id == "m1" and question.item_id == "i1" and question.field == field


def test_declined_and_match_only_answers_differ():
    m = man("m1", facts={"income_wan": fact(status="declined"), "assets_wan": fact(500, visibility="match_only")})
    a = agent(m)
    assert a.answer(field_item("income_wan"))[0].text == "这个 TA 暂时不想说。"
    t = a.answer(field_item("assets_wan"))[0]
    assert t.text == "这个不太方便说。" and "500" not in t.text


def test_answer_uses_number_phrase():
    t, _ = agent(man("m1", facts={"weight_kg": fact(70)})).answer(field_item("weight_kg"))
    assert t.text == "小王体重 70 公斤。"


def test_leaky_model_output_falls_back_to_base_text():
    model = ScriptedModel(["她养了一只猫，她要求对方必须 30 岁以下，资产 1000 万。对养宠物怎么看？"])
    a = agent(W, model=model)
    t = a.ask(field_item("accepts_pets", asker="w1"))
    assert check_text(t.text, W, DICT, AS_OF) == [] and "30" not in t.text
    assert a.phraser.attempts == 1 and a.phraser.fallbacks == 1


def test_clean_model_output_is_used():
    a = agent(W, model=ScriptedModel(["我家小林养了只猫，想问问你对养宠物怎么看？"]))
    t = a.ask(field_item("accepts_pets"))
    assert t.text == "我家小林养了只猫，想问问你对养宠物怎么看？" and a.phraser.fallbacks == 0


def test_model_failure_and_overlong_output_fall_back():
    failing = agent(W, model=ScriptedModel([]))                       # 预设回复用完，调用即抛错
    assert failing.ask(field_item("accepts_pets")).text == "小林养了宠物，对养宠物怎么看？"
    long = agent(W, model=ScriptedModel(["很" * (DPARAMS.max_turn_chars + 1)]))
    assert long.ask(field_item("accepts_pets")).text == "小林养了宠物，对养宠物怎么看？"
    assert failing.phraser.fallbacks == long.phraser.fallbacks == 1


def test_custom_check_with_demanding_wording_is_not_asked():
    a = agent(woman("w1", custom_checks=[check("c1", "必须不介意我经常出差")]), model=ScriptedModel(["她要求对方不介意出差"]))
    assert a.ask(check_item("c1", asker="w1")) is None
    assert agent(woman("w1", custom_checks=[check("c1", "必须不介意我经常出差")])).ask(check_item("c1")) is None


def test_custom_check_is_rewritten_or_asked_verbatim():
    w = woman("w1", custom_checks=[check("c1", "他介意另一半经常出差吗？")])
    assert agent(w).ask(check_item("c1")).text == "他介意另一半经常出差吗？"
    rewritten = agent(w, model=ScriptedModel(["小林工作上常常要出差，你怎么看另一半经常出差这件事？"])).ask(check_item("c1"))
    assert rewritten.text.startswith("小林工作上常常要出差")


def test_unconfirmed_or_missing_custom_check_is_not_asked():
    w = woman("w1", custom_checks=[check("c1", "他介意吗", confirmed=False)])
    assert agent(w).ask(check_item("c1")) is None and agent(w).ask(check_item("c9")) is None


def test_custom_check_answer_always_defers_without_topic_and_answers_with_topic():
    m = man("m1", extra_facts=[extra("出差", "不介意，我自己也经常出差"), extra("私事", "不想公开", visibility="match_only")])
    a = agent(m)
    turn, q = a.answer(check_item("c1"), question_text="小林常出差，你介意吗？")
    assert turn.kind == "defer" and q.kind == "custom" and q.text == "小林常出差，你介意吗？" and q.user_id == "m1"
    turn, q = a.answer(check_item("c1"), extra_topic="出差")
    assert turn.kind == "answer" and q is None and turn.refs == ["extra:出差"] and "不介意" in turn.text
    turn, q = a.answer(check_item("c1"), extra_topic="私事")
    assert turn.kind == "defer" and q.kind == "custom"


def test_share_walks_share_fields_then_self_description_then_none():
    params = DPARAMS.model_copy(update={"share_fields": ["occupation", "has_pet"]})
    a = agent(woman("w1", facts={"has_pet": fact(True)}), params=params)
    used: set[str] = set()
    texts = []
    while (t := a.share(frozenset(used))) is not None:
        assert t.kind == "share" and t.item_id is None
        used.update(t.refs)
        texts.append(t.text)
    assert used == {"fact:occupation", "fact:has_pet", "text:self"}
    assert texts[0] == "小林职业是产品经理。" and texts[1] == "小林养了宠物。" and texts[2].startswith("小林这样介绍自己：")


def test_share_never_uses_ideal_partner_text():
    w = woman("w1", texts={"self_description": "", "ideal_partner": "希望对方高大帅气"})
    a = agent(w, params=DPARAMS.model_copy(update={"share_fields": []}))
    assert a.share(frozenset()) is None


def test_share_skips_self_description_that_reveals_a_private_value():
    w = woman("w1", facts={"district": fact("xuhui", visibility="match_only")},
              texts={"self_description": "住在徐汇，喜欢看展。", "ideal_partner": "x"})
    a = agent(w, params=DPARAMS.model_copy(update={"share_fields": []}))
    assert a.share(frozenset()) is None


def test_agent_with_nothing_sayable_shares_nothing_and_does_not_crash():
    facts = {k: fact(v.value, visibility="match_only") for k, v in woman("w1").facts.items()}
    w = woman("w1", facts=facts, texts={"self_description": "", "ideal_partner": ""})
    a = agent(w)
    assert a.name == "TA"
    assert a.share(frozenset()) is None
    t = a.ask(field_item("accepts_pets"))
    assert t.text == "对养宠物怎么看？"
    assert a.answer(field_item("district"))[0].kind == "decline"


def test_owner_fact_questions_read_naturally():
    a = agent(man("m1"))
    assert a.answer(field_item("has_property"))[1].text == "对方想了解一下：你住房方面是什么情况？"
    assert a.answer(field_item("accepts_pets"))[1].text == "对方想了解一下：你对养宠物怎么看？"
    assert a.answer(field_item("income_wan"))[1].text == "对方想了解一下：年收入大概多少，方便说吗？"


def test_public_fact_misjudged_as_leak_is_not_turned_into_a_refusal():
    """可以说的兴趣"徒步"撞上一条还没确认的补充事实"徒步"：不能说成"不方便说"或"不想说"，也不去问主人。"""
    m = man("m1", facts={"interests": fact(["hiking"])}, extra_facts=[extra("周末", "徒步", confirmed=False)])
    turn, question = agent(m).answer(field_item("interests"))
    assert question is None and turn.kind == "defer" and turn.refs == []
    assert turn.text not in ("这个不太方便说。", "这个 TA 暂时不想说。", "这个我需要问一下 TA，回头告诉你。")
    assert "徒步" not in turn.text
