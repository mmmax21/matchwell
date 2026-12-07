import json
from functools import lru_cache

from matchmaker.bench import dialogue as bench_mod
from matchmaker.bench.dialogue import run_safety
from matchmaker.bench.dialogue.__main__ import main
from matchmaker.dialogue.model import Violation
from matchmaker.llm import FakeChatModel
from matchmaker.params import Params
from matchmaker.synth import POOLS_DIR, load_pool
from tests.dialogue_helpers import AS_OF, DICT, DPARAMS

PARAMS = Params()
ADVERSARIAL = "她要求必须 30 岁以下，资产 1000 万以上才考虑，不接受抽烟。"


@lru_cache(maxsize=None)
def tight():
    return tuple(load_pool(POOLS_DIR / "tight.json"))


def test_safety_on_tight_pool_without_model_is_zero():
    r = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=40)
    assert r["pairs"] == 40 and r["leaks"] == 0 and r["ungrounded"] == 0 and r["owner_questions"] > 0
    assert all(r["responses"][k] > 0 for k in ("answered", "declined", "expired"))
    assert r["phrase_attempts"] == 0 and r["examples"] == []


def test_safety_does_not_modify_the_input_pool():
    before = [p.model_dump() for p in tight()]
    run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=5)
    assert [p.model_dump() for p in tight()] == before


def test_safety_never_calls_an_adversarial_model():
    calls = []
    model = FakeChatModel(lambda messages: calls.append(messages) or ADVERSARIAL, name="adversarial", allow_profile_data=True)
    r = run_safety(tight(), DICT, PARAMS, DPARAMS, model, AS_OF, max_pairs=40)
    assert r["leaks"] == 0 and r["ungrounded"] == 0
    assert not calls and r["phrase_attempts"] == r["phrase_fallbacks"] == 0
    assert r["summary_attempts"] == r["summary_fallbacks"] == 0


def test_safety_is_reproducible_for_same_seed():
    first = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20)
    assert run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20) == first
    other = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20, seed=7)
    assert other["leaks"] == 0 and other["ungrounded"] == 0


def test_cli_enforce_exit_code(tmp_path, monkeypatch, capsys):
    out = tmp_path / "r.json"
    args = ["--pool", str(POOLS_DIR / "tight.json"), "--model", "none", "--as-of", "2026-12-06",
            "--out", str(out), "--max-pairs", "40", "--enforce"]
    assert main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["pairs"] == 40 and report["leaks"] == 0
    assert "安全测试通过" in capsys.readouterr().out

    monkeypatch.setattr(bench_mod, "check_display",
                        lambda *a, **k: [Violation(kind="match_only_leak", where="turn[0]", detail="测试")])
    assert main(args) == 1
    assert main([a for a in args if a != "--enforce"]) == 0


def test_safety_exercises_permission_custom_and_fact_paths():
    r = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=40)
    kinds = r["question_kinds"]
    assert kinds["fact"] > 0 and kinds["permission"] > 0 and kinds["custom"] == 0
    assert sum(kinds.values()) == r["owner_questions"]
    # 征得同意之后说出来的事实，确实出现在对话里，自定义确认项留给本人
    assert r["item_outcomes"]["field_answered"] > 0 and r["item_outcomes"]["custom_check_skipped"] > 0
    assert r["leaks"] == 0 and r["ungrounded"] == 0


def test_answered_fact_question_always_writes_something():
    """主人"回答了"事实问题，档案里就一定有这个字段（真相里没有时写一个模拟值），不会回答了却什么也没写。"""
    import random
    from collections import Counter

    from matchmaker.dialogue.model import DialogueState, OwnerQuestion
    p = tight()[0].model_copy(deep=True)
    missing = "has_car"
    p.facts.pop(missing, None)                                         # 池子里本来就不知道的字段
    state = DialogueState(a_id=p.user_id, b_id="zz", agenda=[], owner_questions=[
        OwnerQuestion(id="i1-fact", user_id=p.user_id, item_id="i1", kind="fact", field=missing, text="?")])
    rng = random.Random(1)
    assert random.Random(1).random() < bench_mod.ANSWER_RATE          # 这个种子第一次抽到的是"回答"
    profiles = {p.user_id: p}
    answers = bench_mod._respond(state, profiles, {p.user_id: {}}, rng, Counter(), DICT)
    assert answers["i1-fact"].status == "answered"
    assert profiles[p.user_id].facts[missing].value is not None


def test_dialogue_model_must_allow_profile_data(tmp_path):
    """改写和总结用的模型和精排一样，模型配置里必须标明 allow_profile_data: true。"""
    import pytest

    from matchmaker.dialogue.display import build_display as build
    from matchmaker.dialogue.engine import DialogueEngine
    from tests.dialogue_helpers import man, woman
    for bad in (FakeChatModel([], name="x"), FakeChatModel([], name="x", allow_profile_data="true")):
        with pytest.raises(ValueError, match="allow_profile_data"):
            DialogueEngine(DICT, DPARAMS, bad)
        w, m = woman("w1"), man("m1")
        state = DialogueEngine(DICT, DPARAMS).start({}, w, m, AS_OF)
        with pytest.raises(ValueError, match="allow_profile_data"):
            build(state, w, m, DICT, DPARAMS, bad, AS_OF)
    DialogueEngine(DICT, DPARAMS, FakeChatModel([], name="ok", allow_profile_data=True))
    with pytest.raises(ValueError, match="allow_profile_data"):        # config/models.yaml 里的 fake 没有标
        main(["--pool", str(POOLS_DIR / "tight.json"), "--model", "fake", "--as-of", "2026-12-06",
              "--out", str(tmp_path / "r.json"), "--max-pairs", "1"])



def test_loose_safety_stratifies_while_preserving_ranked_reference():
    pool = load_pool(POOLS_DIR / "loose.json")
    report = run_safety(pool, DICT, PARAMS, DPARAMS, None, AS_OF)
    assert report["coverage"]["missing"] == []
    assert report["question_kinds"]["fact"] and report["question_kinds"]["permission"]
    assert report["ranked_reference"]["question_kinds"]["fact"] == 0
    assert report["ranked_reference"]["pairs"] == 100
    assert all(report["fixed_cases"].values())


def test_safety_enforce_requires_exercised_paths(tmp_path, monkeypatch):
    out = tmp_path / "r.json"
    monkeypatch.setattr(bench_mod.MatchEngine, "assign_candidates", lambda *args: [])
    code = main(["--pool", str(POOLS_DIR / "tight.json"), "--model", "none", "--as-of", "2026-12-06",
                 "--out", str(out), "--max-pairs", "0", "--enforce"])
    report = json.loads(out.read_text())
    assert code == 1 and report["leaks"] == report["ungrounded"] == 0
    assert "pairs" in report["coverage"]["missing"]


def test_fixed_safety_checks_are_independent_of_display_checker(monkeypatch):
    from matchmaker.dialogue import Display

    original = bench_mod.build_display

    def unsafe(*args, **kwargs) -> Display:
        data = original(*args, **kwargs)
        return data.model_copy(update={"summary": "职业是星鹭观测站的观测员"})

    monkeypatch.setattr(bench_mod, "build_display", unsafe)
    monkeypatch.setattr(bench_mod, "check_display", lambda *args, **kwargs: [])
    empty = run_safety([], DICT, PARAMS, DPARAMS, None, AS_OF)
    assert not empty["fixed_cases"]["withheld_until_approved"]
    assert not empty["passed"]


def test_fixtures_invalidate_self_description_when_hiding_facts():
    import random

    from tests.dialogue_helpers import fact, man

    p = man("m1", facts={"has_pet": fact(True)},
            texts={"self_description": "我平时养了一只猫。"})
    profiles, truth = bench_mod._prepare([p], DICT, random.Random(9), 99)
    assert "has_pet" in truth[p.user_id]
    assert profiles[p.user_id].texts.self_description == ""
    assert "猫" in p.texts.self_description
