from matchmaker.dialogue.check import check_display, check_text
from matchmaker.dialogue.display import build_display, match_points
from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.model import OwnerAnswer
from matchmaker.dialogue.phrases import SUMMARY_EMPTY_TEXT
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


def test_summary_falls_back_when_model_leaks():
    w, m = woman("w1"), man("m1", preferences=[hard("p1", "age", "<=", 30)])
    stats = {}
    d = build_display(_state(w, m), w, m, DICT, DPARAMS, ScriptedModel([LEAKY]), AS_OF, stats=stats)
    assert d.summary.startswith("小王") and "要求" not in d.summary
    assert check_text(d.summary, m, DICT, AS_OF) == []
    assert stats == {"summary_attempts": 1, "summary_fallbacks": 1}


def test_summary_uses_clean_model_output():
    w, m = woman("w1"), man("m1")
    d = build_display(_state(w, m), w, m, DICT, DPARAMS, ScriptedModel(["小王是做产品的，周末喜欢去郊外走走。"]), AS_OF)
    assert d.summary == "小王是做产品的，周末喜欢去郊外走走。"


def test_summary_for_person_with_nothing_sayable_uses_fixed_text():
    m0 = man("m1")
    m = man("m1", facts={k: fact(v.value, visibility="match_only") for k, v in m0.facts.items()},
            texts={"self_description": "", "ideal_partner": "希望对方温柔"})
    w = woman("w1")
    d = build_display(_state(w, m), w, m, DICT, DPARAMS, None, AS_OF)
    assert d.summary == SUMMARY_EMPTY_TEXT
    assert check_display(_state(w, m), w, m, [d], DICT, AS_OF) == []


def test_uncertain_lists_declined_expired_skipped_and_custom_answers():
    e = DialogueEngine(DICT, DPARAMS)
    w = woman("w1", custom_checks=[check("c1", "他介意另一半经常出差吗？"), check("c2", "必须接受我养猫"),
                                   check("c3", "他平时做饭吗？")])
    m = man("m1", facts={"income_wan": fact(status="declined")})
    s = e.start({"m1": ["income_wan", "has_car", "accepts_pets"]}, w, m, AS_OF)
    qs = {q.item_id: q for q in s.owner_questions}
    items = {(i.field or i.check_id): i for i in s.agenda}
    m2 = man("m1", facts={"income_wan": fact(status="declined")},
             extra_facts=[extra("出差", "不介意，我也常出差")])
    s2 = e.resume(s, w, m2, {
        qs[items["has_car"].id].id: OwnerAnswer(status="expired"),
        qs[items["accepts_pets"].id].id: OwnerAnswer(status="declined"),
        qs[items["c1"].id].id: OwnerAnswer(status="answered", extra_topic="出差"),
        qs[items["c3"].id].id: OwnerAnswer(status="expired"),
    }, AS_OF)
    d = build_display(s2, w, m2, DICT, DPARAMS, None, AS_OF)
    text = "\n".join(d.uncertain)
    assert "TA 暂时不想说收入" in text and "还没问到 TA 的出行的情况" in text
    assert "TA 暂时不想说对养宠物的看法" in text
    assert "关于你问的「他介意另一半经常出差吗？」，TA 的回答是：不介意，我也常出差" in text
    assert "你关心的一个问题这次没来得及问" in text and "「他平时做饭吗？」，还没有得到回答" in text
    assert "必须" not in text and "你的要求" not in text
    d_m = build_display(s2, m2, w, DICT, DPARAMS, None, AS_OF)
    assert d_m.uncertain == []                                          # 男方没有问任何事
    assert check_display(s2, w, m2, [d, d_m], DICT, AS_OF) == []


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
    assert "requirement_wording" in kinds


def test_check_display_catches_ref_to_match_only_fact():
    w, m = _rich_pair()
    s = DialogueEngine(DICT, DPARAMS).start({}, w, m, AS_OF)
    i = next(n for n, t in enumerate(s.turns) if t.speaker == "w1")
    s.turns[i] = s.turns[i].model_copy(update={"refs": ["fact:assets_wan"]})
    vs = check_display(s, w, m, [], DICT, AS_OF)
    assert [(v.kind, v.where) for v in vs] == [("match_only_leak", f"turn[{i}].refs")]


def test_check_display_catches_summary_with_other_sides_private_value():
    w, m = _rich_pair()
    e = DialogueEngine(DICT, DPARAMS)
    s = e.start({}, w, m, AS_OF)
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    bad = d.model_copy(update={"summary": "小王年收入 40 万，信佛教。"})
    vs = check_display(s, w, m, [bad], DICT, AS_OF)
    assert {v.kind for v in vs} == {"match_only_leak"} and all(v.where == "display[w1].summary" for v in vs)
    # 同一个值，男方同意说宗教信仰之后就不算泄露
    ok = d.model_copy(update={"summary": "小王信佛教。"})
    assert check_display(s, w, m, [ok], DICT, AS_OF, approved={"m1": frozenset({"religion"})}) == []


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


def test_public_fact_misjudged_as_leak_shows_as_uncertain_not_refused():
    e = DialogueEngine(DICT, DPARAMS)
    w = woman("w1")
    m = man("m1", facts={"interests": fact(["hiking"])}, extra_facts=[extra("周末", "徒步", confirmed=False)])
    s = e.start({"m1": ["interests"]}, w, m, AS_OF)
    assert s.status == "finished" and s.owner_questions == [] and s.agenda[0].status == "uncertain"
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    assert not any("不想说" in line for line in d.uncertain) and any("兴趣爱好" in line for line in d.uncertain)
    assert check_display(s, w, m, [d, build_display(s, m, w, DICT, DPARAMS, None, AS_OF)], DICT, AS_OF) == []


def test_skipped_field_item_still_shows_in_uncertain():
    """提问模板撞上提问方自己还没确认的补充事实"开车"，这一项问不出口（skipped），仍要写进还不确定的地方。"""
    e = DialogueEngine(DICT, DPARAMS)
    w = woman("w1", extra_facts=[extra("爱好", "开车", confirmed=False)])
    m = man("m1", facts={"has_car": fact(True)})
    s = e.start({"m1": ["has_car"]}, w, m, AS_OF)
    assert s.agenda[0].status == "skipped"
    d = build_display(s, w, m, DICT, DPARAMS, None, AS_OF)
    assert d.uncertain == ["还没问到 TA 的出行的情况"]
    assert check_display(s, w, m, [d, build_display(s, m, w, DICT, DPARAMS, None, AS_OF)], DICT, AS_OF) == []
