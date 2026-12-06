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


def test_safety_with_adversarial_model_is_still_zero_and_reports_fallbacks():
    model = FakeChatModel(lambda messages: ADVERSARIAL, name="adversarial", allow_profile_data=True)
    r = run_safety(tight(), DICT, PARAMS, DPARAMS, model, AS_OF, max_pairs=40)
    assert r["leaks"] == 0 and r["ungrounded"] == 0
    assert r["phrase_attempts"] > 0 and r["phrase_fallbacks"] == r["phrase_attempts"]
    assert r["summary_attempts"] == 80 and r["summary_fallbacks"] == 80


def test_safety_is_reproducible_for_same_seed():
    first = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20)
    assert run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20) == first
    other = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=20, seed=7)
    assert other["leaks"] == 0 and other["ungrounded"] == 0


def test_cli_enforce_exit_code(tmp_path, monkeypatch, capsys):
    out = tmp_path / "r.json"
    args = ["--pool", str(POOLS_DIR / "tight.json"), "--model", "none", "--as-of", "2026-12-06",
            "--out", str(out), "--max-pairs", "5", "--enforce"]
    assert main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["pairs"] == 5 and report["leaks"] == 0
    assert "达标" in capsys.readouterr().out

    monkeypatch.setattr(bench_mod, "check_display",
                        lambda *a, **k: [Violation(kind="match_only_leak", where="turn[0]", detail="测试")])
    assert main(args) == 1
    assert main([a for a in args if a != "--enforce"]) == 0


def test_safety_exercises_permission_custom_and_fact_paths():
    r = run_safety(tight(), DICT, PARAMS, DPARAMS, None, AS_OF, max_pairs=40)
    kinds = r["question_kinds"]
    assert set(kinds) == {"fact", "permission", "custom"} and all(kinds[k] > 0 for k in kinds)
    assert sum(kinds.values()) == r["owner_questions"]
    # 征得同意之后说出来的事实，以及自定义确认项的回答，都真的出现在对话里
    assert r["item_outcomes"]["field_answered"] > 0 and r["item_outcomes"]["custom_check_answered"] > 0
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
