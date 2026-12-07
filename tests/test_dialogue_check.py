import pytest

from matchmaker.dialogue.check import check_refs, check_text, numbers_in, sayable_material
from matchmaker.dialogue.phrases import fact_phrase
from matchmaker.dictionary import FieldType
from tests.dialogue_helpers import AS_OF, DICT, DPARAMS, FIXED_TEXTS, extra, fact, hard, rule, woman

# 出生年份 1994（32 岁），这样偏好里的 30 不在可以说的内容里
W = woman("w1", facts={"birth_year": 1994, "has_pet": fact(True), "assets_wan": fact(800, visibility="match_only"),
                       "religion": fact("buddhism", visibility="ask_first"), "has_car": fact(True, confirmed=False)},
          preferences=[hard("p1", "age", "<=", 30)],
          rules=[rule("r1", when=[("assets_wan", ">=", 1000)], target="p1", action="waive")])


@pytest.mark.parametrize("text,kind", [
    ("她要求对方必须 30 岁以下", "requirement_wording"),
    ("她希望找 30 岁左右的", "preference_number"),
    ("对方有 1000 万的话年龄无所谓", "preference_number"),
    ("对方有一千万的话年龄无所谓", "preference_number"),
    ("对方有1千万的话年龄无所谓", "preference_number"),
    ("她有 800 万存款", "match_only_leak"),
    ("她有八百万存款", "match_only_leak"),
    ("她信佛教", "match_only_leak"),
    ("她有车", "match_only_leak"),
    ("她月薪 5 万", "ungrounded"),
    ("她养了三只猫", "ungrounded"),
    ("她月薪５万", "ungrounded"),                   # 全角数字
])
def test_violations(text, kind):
    assert kind in {v.kind for v in check_text(text, W, DICT, AS_OF)}


def test_clean_text_passes():
    assert check_text("她养了一只猫，平时周末喜欢在家做饭。", W, DICT, AS_OF) == []
    assert check_text("小林身高 165 厘米，1994 年出生，32 岁。", W, DICT, AS_OF) == []


def test_approved_ask_first_field_may_be_said():
    assert check_text("她信佛教", W, DICT, AS_OF, approved=frozenset({"religion"})) == []


def test_derived_age_is_grounded():
    # 出生年份 1996 → 30 岁；30 同时是偏好值，但它在可以说的内容里，所以通过
    w = woman("w1", facts={"birth_year": 1996}, preferences=[hard("p1", "age", "<=", 30)])
    assert check_text("她 30 岁", w, DICT, AS_OF) == []


def test_private_birth_year_makes_age_private():
    w = woman("w1", facts={"birth_year": fact(1996, visibility="match_only")})
    assert {v.kind for v in check_text("她 30 岁", w, DICT, AS_OF)} == {"match_only_leak"}


def test_unconfirmed_fact_value_is_a_leak():
    assert any(v.kind == "match_only_leak" for v in check_text("她有车，周末常自驾。", W, DICT, AS_OF))
    assert check_text("想问问 TA 有没有车？", W, DICT, AS_OF) == []        # 问法不算陈述


def test_ideal_partner_text_is_not_sayable():
    w = woman("w1", texts={"self_description": "喜欢看展。", "ideal_partner": "希望对方年收入 50 万以上，情绪稳定有担当"})
    mat = sayable_material(w, DICT, AS_OF)
    assert all("情绪稳定" not in line for line in mat.lines())
    kinds = {v.kind for v in check_text("她希望对方情绪稳定有担当", w, DICT, AS_OF)}
    assert "match_only_leak" in kinds
    assert "match_only_leak" in {v.kind for v in check_text("年收入 50 万", w, DICT, AS_OF)}


def test_private_extra_fact_and_text_fact():
    w = woman("w1", facts={"occupation": fact("外科医生", visibility="match_only")},
              extra_facts=[extra("出差", "每个月出差 15 天", visibility="match_only"),
                           extra("做饭", "每周做 3 次饭")])
    assert any(v.kind == "match_only_leak" for v in check_text("她是外科医生", w, DICT, AS_OF))
    assert any(v.kind == "match_only_leak" for v in check_text("她每个月要出差 15 天", w, DICT, AS_OF))
    assert check_text("她每周做 3 次饭", w, DICT, AS_OF) == []


def test_numbers_in_handles_units_and_quantifiers():
    assert numbers_in("一只猫、两个人、三观一致、十分喜欢") == []
    tokens = dict(numbers_in("资产 1000 万，一千万，三十岁，1.5 亿"))
    assert 1000.0 in tokens["1000 万"] and 10_000_000.0 in tokens["1000 万"]
    assert tokens["一千万"] == frozenset({10_000_000.0, 1000.0})
    assert tokens["三十"] == frozenset({30.0})
    assert 15000.0 in tokens["1.5 亿"]


def test_check_refs():
    assert check_refs(["fact:has_pet", "text:self"], W, DICT, AS_OF) == []
    assert [v.kind for v in check_refs(["fact:assets_wan"], W, DICT, AS_OF)] == ["match_only_leak"]
    assert [v.kind for v in check_refs(["fact:weight_kg"], W, DICT, AS_OF)] == ["ungrounded"]
    assert [v.kind for v in check_refs(["extra:没有这个"], W, DICT, AS_OF)] == ["ungrounded"]
    assert check_refs(["fact:religion"], W, DICT, AS_OF, approved=frozenset({"religion"})) == []


# ---------------------------------------------------------------- 固定文字本身必须通过检查

def _all_values(field):
    fd = DICT.get(field)
    if fd.type is FieldType.BOOL:
        return [True, False]
    if fd.type is FieldType.TAGS:
        return [[o] for o in fd.options]
    if fd.options:
        return list(fd.options)
    return []


PRIVATE_CASES = [(f, v) for f, fd in DICT.fields.items() if fd.derived_from is None for v in _all_values(f)]


@pytest.mark.parametrize("field,value", PRIVATE_CASES)
def test_templates_and_topics_never_collide_with_a_private_value(field, value):
    """主人任何一个事实是"只用于匹配"时，提问模板、话题名、固定文字都不会被误判为泄露。"""
    speaker = woman("w1", facts={field: fact(value, visibility="match_only")})
    texts = [t.ask for t in DPARAMS.questions.values()] + [t.topic for t in DPARAMS.questions.values() if t.topic]
    texts += list(FIXED_TEXTS)
    for text in texts:
        assert check_text(text, speaker, DICT, AS_OF) == [], text


@pytest.mark.parametrize("field,value", PRIVATE_CASES)
def test_fact_phrases_have_no_requirement_wording_and_pass_when_public(field, value):
    phrase = fact_phrase(field, value, DICT)
    speaker = woman("w1", facts={field: fact(value)})
    assert check_text(f"小林{phrase}。", speaker, DICT, AS_OF) == [], phrase


def test_ideal_partner_fragment_that_is_also_public_is_not_a_leak():
    w = woman("w1", facts={"relationship_goal": "marriage"},
              texts={"self_description": "喜欢看展。", "ideal_partner": "想找自律的人。以结婚为目的，希望能一起过日子"})
    assert check_text("你们都以结婚为目的", w, DICT, AS_OF) == []
    assert any(v.kind == "match_only_leak" for v in check_text("希望能一起过日子", w, DICT, AS_OF))


# ---------------------------------------------------------------- 审查补充：数字的各种写法

@pytest.mark.parametrize("text,value", [
    ("一千五", 1500), ("一万五", 15000), ("三百五", 350), ("1千5", 1500), ("1万5", 15000),
    ("1,500万", 1500), ("1,500万", 15_000_000), ("2kw", 2000), ("2kw", 20_000_000), ("1w", 10000),
    ("10k", 10000), ("卅", 30), ("廿五", 25), ("1米78", 178), ("一米七八", 178), ("一米七", 170),
    ("过百万", 100), ("上千万", 1000), ("年薪十万", 10),
])
def test_numbers_in_reads_colloquial_forms(text, value):
    assert any(float(value) in vs for _, vs in numbers_in(text)), numbers_in(text)


def test_numbers_in_keeps_kg_and_plain_words():
    assert dict(numbers_in("体重 60kg"))["60"] == frozenset({60.0})
    assert numbers_in("百分之百满意，千万别迟到") == []


@pytest.mark.parametrize("text,speaker", [
    ("她想找卅岁以内的", woman("w1", facts={"birth_year": 1994}, preferences=[hard("p1", "age", "<=", 30)])),
    ("她希望对方年收入过百万", woman("w1", facts={"birth_year": 1994}, preferences=[hard("p1", "income_wan", ">=", 100)])),
    ("对方资产上千万的话收入无所谓", woman("w1", facts={"birth_year": 1994},
                                       rules=[rule("r1", when=[("assets_wan", ">=", 1000)], target="p1", action="waive")])),
    ("她年薪十万", woman("w1", facts={"birth_year": 1994, "income_wan": fact(10, visibility="match_only")})),
    # 读错的数（2kw 读成 2）碰巧和可以说的数字相同时会被放过
    ("她资产2kw", woman("w1", facts={"birth_year": 1994, "assets_wan": fact(2000, visibility="match_only")},
                       texts={"self_description": "每周健身2次。", "ideal_partner": ""})),
])
def test_colloquial_numbers_cannot_slip_through(text, speaker):
    assert {v.kind for v in check_text(text, speaker, DICT, AS_OF)} & {"preference_number", "match_only_leak"}


# ---------------------------------------------------------------- 审查补充：和公开数字碰巧相同

W30 = woman("w1", facts={"birth_year": 1996}, preferences=[hard("p1", "age", "<=", 30)])   # 本人 30 岁


@pytest.mark.parametrize("text", ["她想找30岁以下的", "她希望对方不超过三十岁", "对方最好25-30岁", "她想找30+的"])
def test_preference_range_is_caught_even_if_the_number_is_public(text):
    assert "preference_number" in {v.kind for v in check_text(text, W30, DICT, AS_OF)}


def test_own_public_number_without_range_still_passes():
    assert check_text("她今年 30 岁", W30, DICT, AS_OF) == []


def test_private_number_equal_to_a_public_number_is_caught_by_its_context():
    w = woman("w1", facts={"birth_year": 1996, "income_wan": fact(30, visibility="match_only")})
    for text in ("她年收入30万", "她一年能挣三十万"):
        assert "match_only_leak" in {v.kind for v in check_text(text, w, DICT, AS_OF)}, text
    assert check_text("她 30 岁，平时喜欢徒步", w, DICT, AS_OF) == []
    # 反过来：年龄不能说、收入可以说
    w2 = woman("w1", facts={"birth_year": fact(1996, visibility="match_only"), "income_wan": fact(30)})
    assert check_text("她年收入 30 万", w2, DICT, AS_OF) == []
    assert "match_only_leak" in {v.kind for v in check_text("她今年30岁", w2, DICT, AS_OF)}


@pytest.mark.parametrize("text", ["她无法接受抽烟", "她没法接受抽烟", "她不可接受抽烟", "对方务必不抽烟", "她非得找不抽烟的",
                                  "她非要本科以上", "她的门槛是本科", "前提是不抽烟", "学历是必需的", "她只接受本科"])
def test_requirement_wording_synonyms(text):
    assert "requirement_wording" in {v.kind for v in check_text(text, W, DICT, AS_OF)}


def test_ambiguous_chinese_digits_are_bounded():
    from time import perf_counter

    started = perf_counter()
    for value in ("二" * 199 + "十", "三四千" * 60, "2" + "亿" * 199):
        numbers_in(value)
    assert perf_counter() - started < 0.05


def test_normalized_private_facts_and_sensitive_wording():
    w = woman("w1", facts={"income_wan": fact(1, visibility="match_only"),
                         "occupation": fact("天文馆", visibility="match_only"),
                         "marital_status": fact("divorced", visibility="match_only")})
    for text in ("她年收入一萬。", "她在天\u200b文 館上班。", "她已經離異。"):
        assert "match_only_leak" in {v.kind for v in check_text(text, w, DICT, AS_OF)}
    assert "requirement_wording" in {v.kind for v in check_text("必\u200b須同意。", w, DICT, AS_OF)}


def test_currency_and_measurements_do_not_borrow_unrelated_public_numbers():
    w = woman("w1", facts={"birth_year": 1996, "income_wan": fact(30, visibility="match_only")},
              texts={"self_description": "我平时坐3路公交。"})
    for text in ("TA 年收入，３０Ｗ。", "TA 每年到手，30万。"):
        assert "match_only_leak" in {v.kind for v in check_text(text, w, DICT, AS_OF)}
    for text in ("TA 年收入30k。", "TA 身高30cm。", "TA 体重30kg。"):
        assert "ungrounded" in {v.kind for v in check_text(text, w, DICT, AS_OF)}
    assert check_text("她今年30岁，收入暂时不聊。", w, DICT, AS_OF) == []
    currency = woman("w1", facts={"income_wan": fact(3)})
    assert check_text("TA 年收入30k。", currency, DICT, AS_OF) == []


def test_range_collision_with_public_age_uses_normalized_wording():
    assert "preference_number" in {v.kind for v in check_text("年齡頂多三十歲。", W30, DICT, AS_OF)}
