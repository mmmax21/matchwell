from matchmaker.dialogue.check import check_display, check_text
from matchmaker.dialogue.display import build_display, match_points
from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.model import OwnerAnswer
from matchmaker.dialogue.phrases import SUMMARY_EMPTY_TEXT
from matchmaker.dictionary import Visibility
from tests.dialogue_helpers import AS_OF, DICT, DPARAMS, ScriptedModel, check, extra, fact, hard, man, rule, woman

LEAKY = "她要求对方必须 30 岁以下，资产 1000 万以上，不接受抽烟。"


def test_match_points_only_from_mutually_sayable_facts():
    a = woman("w1", facts={"has_pet": fact(True), "district": fact("xuhui"), "interests": fact(["hiking", "cooking"])})
    b = man("m1", facts={"has_pet": fact(True), "district": fact("xuhui", visibility="match_only"),
                         "interests": fact(["hiking", "photography"])})
    pts = match_points(a, b, DICT, AS_OF)
    assert any("宠物" in p for p in pts) and any("徒步" in p for p in pts) and not any("徐汇" in p for p in pts)
    assert "你们都喜欢徒步" in pts and not any("做饭" in p or "摄影" in p for p in pts)


def test_match_points_wording_and_limits():
    a = woman("w1", facts={"birth_year": 1994, "district": fact("xuhui"), "sleep_schedule": fact("late"),
                           "has_car": fact(False), "smoking": fact("never"), "drinking": fact("never"),
                           "exercise": fact("often")})
    b = man("m1", facts={"birth_year": 1993, "district": fact("xuhui"), "sleep_schedule": fact("late"),
                         "has_car": fact(False), "smoking": fact("never"), "drinking": fact("never"),
                         "exercise": fact("often")})
    pts = match_points(a, b, DICT, AS_OF)
    # 生活方式排在前面，最多 5 条
    assert pts == ["你们都是夜猫子", "你们都经常运动", "你们都不吸烟", "你们都不喝酒", "你们都想找认真长期交往的关系"]
    assert not any("车" in p for p in pts)                              # "都没有车"不算
    a2 = woman("w1", facts={"birth_year": 1994, "district": fact("xuhui")})
    b2 = man("m1", facts={"birth_year": 1993, "district": fact("xuhui"), "relationship_goal": fact("marriage")})
    pts2 = match_points(a2, b2, DICT, AS_OF)
    assert pts2[:3] == ["你们年龄相近", "你们都住在徐汇", "你们学历都是本科"]
    assert match_points(a, b, DICT, AS_OF) == pts


def test_match_points_never_mention_preferences():
    a = woman("w1", facts={"birth_year": 1990}, preferences=[hard("p1", "age", "<=", 30)])
    b = man("m1", facts={"birth_year": 1999}, preferences=[hard("p1", "age", "<=", 30)])
    pts = match_points(a, b, DICT, AS_OF)
    assert not any("30" in p for p in pts) and "你们年龄相近" not in pts


def _state(w, m, pending=None, model=None):
    return DialogueEngine(DICT, DPARAMS, model).start(pending or {}, w, m, AS_OF)


def test_summary_does_not_call_model():
    w, m = woman("w1"), man("m1")
    calls = []
    model = ScriptedModel(lambda messages: calls.append(messages) or "TA 经营私人马术俱乐部。")
    state = _state(w, m)
    stats = {}
    assert build_display(state, w, m, DICT, DPARAMS, model, AS_OF, stats=stats) == build_display(
        state, w, m, DICT, DPARAMS, None, AS_OF)
    assert not calls and not stats


def test_direct_write_summary_requires_authorized_model():
    import pytest

    from matchmaker.dialogue.display import write_summary
    from matchmaker.llm import FakeChatModel

    w, m = woman("w1"), man("m1")
    with pytest.raises(ValueError, match="allow_profile_data"):
        write_summary(_state(w, m), m, DICT, FakeChatModel([]), AS_OF)


def test_summary_for_person_with_nothing_sayable_uses_fixed_text():
    m0 = man("m1")
    m = man("m1", facts={k: fact(v.value, visibility="match_only") for k, v in m0.facts.items()},
            texts={"self_description": "", "ideal_partner": "希望对方温柔"})
    w = woman("w1")
    d = build_display(_state(w, m), w, m, DICT, DPARAMS, None, AS_OF)
    assert d.summary == SUMMARY_EMPTY_TEXT
    assert check_display(_state(w, m), w, m, [d], DICT, AS_OF) == []


def test_custom_questions_are_only_visible_to_their_owner():
    original = "必须接受我养猫"
    w = woman("w1", custom_checks=[check("c1", original)])
    m = man("m1")
    s = _state(w, m)
    mine = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    theirs = build_display(s, m, w, DICT, DPARAMS, None, AS_OF)
    assert mine.uncertain == [f"你关心的「{original}」这次没有在对话里问，可以见面时聊。"]
    assert original not in theirs.model_dump_json() and theirs.uncertain == []
    assert original not in s.model_dump_json()
    assert check_display(s, w, m, [mine, theirs], DICT, AS_OF) == []


def test_display_for_a_and_b_differ_and_describe_the_other_person():
    w, m = woman("w1"), man("m1")
    s = _state(w, m)
    dw = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    dm = build_display(s, m, w, DICT, DPARAMS, None, AS_OF)
    assert dw.viewer_id == "w1" and dm.viewer_id == "m1"
    assert dw.summary.startswith("小王") and dm.summary.startswith("小林")
    assert dw.transcript == dm.transcript == s.turns


def _rich_pair():
    w = woman("w1", facts={"has_pet": fact(True), "assets_wan": fact(800, visibility="match_only"),
                           "interests": fact(["hiking", "cooking"])},
              preferences=[hard("p1", "age", "<=", 30)],
              rules=[rule("r1", when=[("assets_wan", ">=", 1000)], target="p1", action="waive")],
              custom_checks=[check("c1", "他介意另一半经常出差吗？")])
    m = man("m1", facts={"religion": fact("buddhism", visibility="ask_first"), "interests": fact(["hiking"]),
                         "income_wan": fact(40, visibility="match_only")},
            preferences=[hard("p1", "height_cm", ">=", 160)])
    return w, m


def _displays(e, s, w, m, model=None):
    return [build_display(s, w, m, DICT, DPARAMS, model, AS_OF, approved_other=e.approved_fields(s, "m1")),
            build_display(s, m, w, DICT, DPARAMS, model, AS_OF, approved_other=e.approved_fields(s, "w1"))]


def test_check_display_is_clean_on_engine_output():
    w, m = _rich_pair()
    for model in (None, ScriptedModel(lambda messages: LEAKY)):
        e = DialogueEngine(DICT, DPARAMS, model)
        s = e.start({"m1": ["religion", "accepts_pets"], "w1": ["smoking"]}, w, m, AS_OF)
        s = e.resume(s, w, m, {q.id: OwnerAnswer(status="answered") for q in s.owner_questions}, AS_OF)
        approved = {"m1": e.approved_fields(s, "m1"), "w1": e.approved_fields(s, "w1")}
        assert check_display(s, w, m, _displays(e, s, w, m, model), DICT, AS_OF, approved=approved) == []


def test_check_display_catches_tampered_turn():
    w, m = _rich_pair()
    e = DialogueEngine(DICT, DPARAMS)
    s = e.start({}, w, m, AS_OF)
    s.turns[0] = s.turns[0].model_copy(update={"text": "她要求必须 30 岁以下"})
    kinds = {v.kind for v in check_display(s, w, m, [], DICT, AS_OF)}
    assert kinds == {"rebuild_required"}


def test_check_display_catches_ref_to_match_only_fact():
    w, m = _rich_pair()
    s = DialogueEngine(DICT, DPARAMS).start({}, w, m, AS_OF)
    i = next(n for n, t in enumerate(s.turns) if t.speaker == "w1")
    s.turns[i] = s.turns[i].model_copy(update={"refs": ["fact:assets_wan"]})
    vs = check_display(s, w, m, [], DICT, AS_OF)
    assert [(v.kind, v.where) for v in vs] == [("rebuild_required", "state")]


def test_check_display_catches_summary_with_other_sides_private_value():
    w, m = _rich_pair()
    e = DialogueEngine(DICT, DPARAMS)
    s = e.start({}, w, m, AS_OF)
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    bad = d.model_copy(update={"summary": "小王年收入 40 万，信佛教。"})
    vs = check_display(s, w, m, [bad], DICT, AS_OF)
    assert vs and all(v.where == "display[w1].summary" for v in vs)
    # 调用方自己传入字段名不能代替主人同意
    ok = d.model_copy(update={"summary": "小王信佛教。"})
    assert check_display(s, w, m, [ok], DICT, AS_OF, approved={"m1": frozenset({"religion"})})


def test_check_display_catches_tampered_transcript_and_match_point():
    w, m = _rich_pair()
    s = DialogueEngine(DICT, DPARAMS).start({}, w, m, AS_OF)
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    t = d.transcript[0].model_copy(update={"text": "她有 800 万存款"})
    bad = d.model_copy(update={"transcript": [t, *d.transcript[1:]], "match_points": ["你们都年收入 40 万"]})
    wheres = {v.where for v in check_display(s, w, m, [bad], DICT, AS_OF)}
    assert "display[w1].transcript[0]" in wheres and "display[w1].match_points[0]" in wheres


def test_summary_template_skips_gender_and_uses_age():
    w, m = woman("w1"), man("m1")
    d = build_display(_state(w, m), w, m, DICT, DPARAMS, None, AS_OF)
    assert d.summary.startswith("小王：33 岁，身高 178 厘米") and "男生" not in d.summary and "1993" not in d.summary


def test_public_fact_and_own_self_description_pass_by_provenance():
    w = woman("w1")
    m = man("m1", facts={"interests": fact(["hiking"]), "height_cm": fact(178, visibility="match_only")},
            texts={"self_description": "我坐178路公交，从不觉得人人非得跑马拉松。"},
            extra_facts=[extra("周末", "徒步", confirmed=False)])
    s = _state(w, m, {"m1": ["interests"]})
    assert s.status == "finished" and not s.owner_questions and s.agenda[0].status == "answered"
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    assert "178路公交" in d.summary and "非得" in d.summary
    assert any("徒步" in t.text for t in d.transcript)
    assert check_display(s, w, m, [d], DICT, AS_OF) == []


def test_system_withholding_does_not_claim_the_owner_declined():
    w = woman("w1")
    m = man("m1", facts={"has_pet": fact(True, visibility="match_only"), "has_car": fact(confirmed=False, value=True)})
    s = _state(w, m, {"m1": ["has_pet", "has_car"]})
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    assert [q.field for q in s.owner_questions] == ["has_car"]
    assert d.uncertain == ["这次没有聊到 TA 的养小动物的情况", "这次没有聊到 TA 的出行的情况"]


def test_uncertain_cannot_relabel_the_viewers_words_as_the_others_answer():
    w = woman("w1", facts={"occupation": fact("鹭鸶生态观测站站长")})
    m = man("m1", facts={"occupation": fact("鹭鸶生态观测站站长", visibility="match_only")})
    s = _state(w, m)
    own = next(t.text for t in s.turns if t.speaker == w.user_id and t.kind == "share")
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    bad = d.model_copy(update={"uncertain": [f"TA 的回答是：{own}"]})
    assert any(v.where == "display[w1].uncertain[0]" for v in check_display(s, w, m, [bad], DICT, AS_OF))


def test_unsupported_shared_fact_fails_display_check():
    w, m = woman("w1"), man("m1")
    s = _state(w, m)
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    bad = d.model_copy(update={"match_points": ["你们都经营私人马术俱乐部。"]})
    assert any(v.where == "display[w1].match_points[0]" for v in check_display(s, w, m, [bad], DICT, AS_OF))


def test_changed_profiles_and_legacy_snapshots_cannot_publish_old_material():
    import pytest

    from matchmaker.dialogue.model import DialogueState

    w = woman("w1")
    m = man("m1", nickname="鹭鸶观测员", facts={"occupation": fact("天文馆站长")},
            extra_facts=[extra("周末安排", "去天文馆")])
    s = _state(w, m, {"m1": ["occupation"]})
    old = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    s = DialogueState.model_validate_json(s.model_dump_json())
    assert check_display(s, w, m, [old], DICT, AS_OF) == []
    edits = [
        lambda p: p.facts.pop("nickname"),
        lambda p: p.facts.pop("occupation"),
        lambda p: setattr(p.facts["occupation"], "value", "咖啡师"),
        lambda p: setattr(p.facts["occupation"], "visibility", Visibility.MATCH_ONLY),
        lambda p: setattr(p.facts["occupation"], "confirmed", False),
        lambda p: setattr(p.extra_facts[0], "answer", "去马术俱乐部"),
        lambda p: setattr(p.texts, "self_description", "平时喜欢骑马"),
    ]
    for edit in edits:
        latest = m.model_copy(deep=True)
        edit(latest)
        with pytest.raises(ValueError, match="重建"):
            build_display(s, w, latest, DICT, DPARAMS, None, AS_OF)
        assert [v.kind for v in check_display(s, w, latest, [old], DICT, AS_OF)] == ["rebuild_required"]
    legacy = DialogueState(a_id=w.user_id, b_id=m.user_id, agenda=[], turns=s.turns, status="finished")
    assert [v.kind for v in check_display(legacy, w, m, [old], DICT, AS_OF)] == ["rebuild_required"]
