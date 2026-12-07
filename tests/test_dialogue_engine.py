from matchmaker.dialogue import engine as engine_mod
from matchmaker.dialogue.check import check_text
from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.model import OwnerAnswer
from tests.dialogue_helpers import AS_OF, DICT, DPARAMS, ScriptedModel, check, extra, fact, hard, man, rule, woman


def engine(model=None, **overrides):
    return DialogueEngine(DICT, DPARAMS.model_copy(update=overrides), model)


def test_happy_path_asks_answers_shares_and_closes():
    s = engine().start({"m1": ["accepts_pets"]}, woman("w1", facts={"has_pet": fact(True)}),
                       man("m1", facts={"accepts_pets": fact(True)}), AS_OF)
    assert s.status == "finished" and [t.kind for t in s.turns][:2] == ["ask", "answer"]
    assert s.turns[-1].kind == "close" and s.turns[-2].kind == "close"
    assert s.agenda[0].status == "answered"
    assert any(t.kind == "share" for t in s.turns)
    assert s.owner_questions == []


def test_unknown_fact_defers_and_waits_for_owner():
    s = engine().start({"m1": ["accepts_pets"]}, woman("w1"), man("m1"), AS_OF)
    assert s.status == "waiting_owner" and [q.kind for q in s.owner_questions] == ["fact"]
    assert s.owner_questions[0].user_id == "m1"
    assert all(t.kind != "close" for t in s.turns)
    assert s.agenda[0].status == "deferred"


def test_resume_after_owner_answers_uses_updated_profile():
    e = engine()
    s = e.start({"m1": ["accepts_pets"]}, woman("w1"), man("m1"), AS_OF)
    q = s.owner_questions[0]
    s2 = e.resume(s, woman("w1"), man("m1", facts={"accepts_pets": fact(True)}),
                  {q.id: OwnerAnswer(status="answered")}, AS_OF)
    assert s2.status == "finished" and s2.agenda[0].status == "answered" and s2.turns[-1].kind == "close"
    assert s2.resolved_questions == [q.id]
    assert s.status == "waiting_owner"                          # 原状态不被修改


def test_resume_answered_but_profile_still_empty_is_uncertain():
    e = engine()
    s = e.start({"m1": ["accepts_pets"]}, woman("w1"), man("m1"), AS_OF)
    s2 = e.resume(s, woman("w1"), man("m1"), {s.owner_questions[0].id: OwnerAnswer(status="answered")}, AS_OF)
    assert s2.status == "finished" and s2.agenda[0].status == "uncertain"


def test_resume_declined_and_expired_end_as_declined_and_uncertain():
    e = engine()
    s = e.start({"m1": ["accepts_pets", "has_car"]}, woman("w1"), man("m1"), AS_OF)
    q1, q2 = s.owner_questions
    s2 = e.resume(s, woman("w1"), man("m1"),
                  {q1.id: OwnerAnswer(status="declined"), q2.id: OwnerAnswer(status="expired")}, AS_OF)
    statuses = {i.field: i.status for i in s2.agenda}
    assert statuses == {"has_car": "uncertain", "accepts_pets": "declined"}
    assert s2.status == "finished"
    declines = [t for t in s2.turns if t.kind == "decline"]
    assert len(declines) == 1 and declines[0].speaker == "m1"


def test_permission_question_then_approval_lets_agent_say_ask_first_fact():
    e = engine()
    m = man("m1", facts={"religion": fact("buddhism", visibility="ask_first")})
    s = e.start({"m1": ["religion"]}, woman("w1"), m, AS_OF)
    assert [q.kind for q in s.owner_questions] == ["permission"] and s.status == "waiting_owner"
    s2 = e.resume(s, woman("w1"), m, {s.owner_questions[0].id: OwnerAnswer(status="answered")}, AS_OF)
    assert s2.agenda[0].status == "answered" and "佛教" in s2.turns[-3].text
    assert e.approved_fields(s2, "m1") == frozenset({"religion"})
    assert check_text(s2.turns[-3].text, m, DICT, AS_OF, approved=e.approved_fields(s2, "m1")) == []


def test_fact_answer_then_permission_question():
    """主人回答了事实，但这一项是"问过主人才能说"：再问一次是否同意说。"""
    e = engine()
    s = e.start({"m1": ["religion"]}, woman("w1"), man("m1"), AS_OF)
    m = man("m1", facts={"religion": fact("buddhism", visibility="ask_first")})
    s2 = e.resume(s, woman("w1"), m, {s.owner_questions[0].id: OwnerAnswer(status="answered")}, AS_OF)
    assert s2.status == "waiting_owner" and [q.kind for q in s2.owner_questions] == ["fact", "permission"]
    s3 = e.resume(s2, woman("w1"), m, {s2.owner_questions[1].id: OwnerAnswer(status="answered")}, AS_OF)
    assert s3.status == "finished" and s3.agenda[0].status == "answered"


def test_partial_answers_keep_waiting():
    e = engine()
    s = e.start({"m1": ["accepts_pets", "has_car"]}, woman("w1"), man("m1"), AS_OF)
    s2 = e.resume(s, woman("w1"), man("m1"), {s.owner_questions[0].id: OwnerAnswer(status="expired")}, AS_OF)
    assert s2.status == "waiting_owner" and len(s2.resolved_questions) == 1


def test_resume_on_finished_state_is_noop():
    e = engine()
    s = e.start({}, woman("w1"), man("m1"), AS_OF)
    assert s.status == "finished"
    assert e.resume(s, woman("w1"), man("m1"), {"x": OwnerAnswer(status="answered")}, AS_OF) == s


def test_turn_cap_marks_remaining_items_uncertain():
    s = engine(max_turns_per_side=1).start({"m1": ["accepts_pets", "has_car", "smoking"]},
                                           woman("w1"), man("m1", facts={"accepts_pets": fact(True),
                                                                          "has_car": fact(True),
                                                                          "smoking": fact("never")}), AS_OF)
    assert [i.status for i in s.agenda] == ["answered", "uncertain", "uncertain"]
    assert s.status == "finished"
    assert sum(t.speaker == "w1" and t.kind != "close" for t in s.turns) <= 1


def test_no_agenda_and_nothing_to_share_finishes_with_only_closing_turns():
    s = engine(share_topics_per_side=0).start({}, woman("w1"), man("m1"), AS_OF)
    assert [t.kind for t in s.turns] == ["close", "close"] and s.status == "finished"


def test_custom_check_original_stays_out_of_the_conversation():
    e = engine(max_turns_per_side=1)
    original = "TA 能接受我正在接受罕见的免疫治疗吗？"
    w = woman("w1", custom_checks=[check("c1", original), check("c2", "必须接受我养猫")])
    s = e.start({}, w, man("m1"), AS_OF)
    assert all(i.status == "skipped" for i in s.agenda)
    assert s.owner_questions == []
    assert all(t.kind != "ask" and original not in t.text for t in s.turns)


def test_each_side_agent_receives_only_its_own_profile(monkeypatch):
    seen = []
    real = engine_mod.SideAgent

    def spy(owner, *args, **kwargs):
        seen.append((owner.user_id, [a for a in args if hasattr(a, "user_id")]))
        return real(owner, *args, **kwargs)

    monkeypatch.setattr(engine_mod, "SideAgent", spy)
    engine().start({"m1": ["accepts_pets"]}, woman("w1"), man("m1"), AS_OF)
    assert [uid for uid, _ in seen] == ["w1", "m1"] and all(extra_args == [] for _, extra_args in seen)


def test_same_inputs_same_output():
    args = ({"m1": ["accepts_pets", "has_car"], "w1": ["smoking"]}, woman("w1"), man("m1"), AS_OF)
    assert engine().start(*args) == engine().start(*args)


LEAKY = "她要求对方必须 30 岁以下，资产 1000 万以上，不接受抽烟。"


def test_every_turn_passes_check_text_even_with_leaky_model():
    w = woman("w1", facts={"has_pet": fact(True), "assets_wan": fact(800, visibility="match_only")},
              preferences=[hard("p1", "age", "<=", 30)],
              rules=[rule("r1", when=[("assets_wan", ">=", 1000)], target="p1", action="waive")])
    m = man("m1", facts={"accepts_pets": fact(True), "income_wan": fact(40, visibility="match_only")},
            preferences=[hard("p1", "height_cm", ">=", 160)])
    e = engine(model=ScriptedModel(lambda messages: LEAKY))
    s = e.start({"m1": ["accepts_pets", "has_car"], "w1": ["smoking"]}, w, m, AS_OF)
    profiles = {"w1": w, "m1": m}
    for t in s.turns:
        assert check_text(t.text, profiles[t.speaker], DICT, AS_OF) == [], t.text
    assert e.phraser.attempts == e.phraser.fallbacks == 0


def test_permission_answer_cannot_approve_a_different_value_or_visibility():
    import pytest

    e = engine()
    w = woman("w1")
    original = man("m1", facts={"income_wan": fact(63, visibility="ask_first")})
    s = e.start({"m1": ["income_wan"]}, w, original, AS_OF)
    q = s.owner_questions[0]
    for latest in (fact(66, visibility="ask_first"), fact(63, visibility="match_only")):
        m = man("m1", facts={"income_wan": latest})
        with pytest.raises(ValueError, match="重建"):
            e.resume(s, w, m, {q.id: OwnerAnswer(status="answered")}, AS_OF)
        assert not e.approved_fields(s, "m1")
    rebuilt = e.start({"m1": ["income_wan"]}, w,
                      man("m1", facts={"income_wan": fact(66, visibility="ask_first")}), AS_OF)
    assert [q.kind for q in rebuilt.owner_questions] == ["permission"]
    renewed = man("m1", facts={"income_wan": fact(66, visibility="ask_first")})
    assert e.resume(rebuilt, w, renewed, {q.id: OwnerAnswer(status="answered")}, AS_OF) == rebuilt


def test_prior_approval_expires_even_if_dialogue_has_finished():
    import pytest

    e = engine()
    w = woman("w1")
    m = man("m1", facts={"income_wan": fact(63, visibility="ask_first")})
    s = e.start({"m1": ["income_wan"]}, w, m, AS_OF)
    s = e.resume(s, w, m, {s.owner_questions[0].id: OwnerAnswer(status="answered")}, AS_OF)
    assert e.approved_fields(s, "m1") == {"income_wan"}
    with pytest.raises(ValueError, match="重建"):
        e.resume(s, w, man("m1", facts={"income_wan": fact(66, visibility="ask_first")}), {}, AS_OF)


def test_permission_ids_are_scoped_to_the_asking_person():
    e = engine()
    m = man("m1", facts={"income_wan": fact(63, visibility="ask_first")})
    first = e.start({"m1": ["income_wan"]}, woman("w1"), m, AS_OF)
    second = e.start({"m1": ["income_wan"]}, woman("w2"), m, AS_OF)
    assert first.owner_questions[0].id != second.owner_questions[0].id
    assert e.resume(second, woman("w2"), m,
                    {first.owner_questions[0].id: OwnerAnswer(status="answered")}, AS_OF) == second
