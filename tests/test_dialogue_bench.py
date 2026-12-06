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
    model = FakeChatModel(lambda messages: ADVERSARIAL, name="adversarial")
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
