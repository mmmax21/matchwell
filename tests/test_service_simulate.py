"""阶段 3b Task 9：全流程模拟。launch 池子跑 14 天，所有不变量成立。"""

from __future__ import annotations

import pytest

from matchmaker.service.simulate import simulate
from matchmaker.synth import POOLS_DIR

LAUNCH_POOL = POOLS_DIR / "launch.json"


@pytest.fixture(scope="module")
def fourteen_days():
    return simulate(LAUNCH_POOL, days=14, seed=20261206)


def test_simulate_launch_pool_14_days_holds_all_invariants(fourteen_days):
    r = fourteen_days
    assert r["invariant_violations"] == []
    assert r["funnel"]["matches"] > 0 and r["funnel"]["met"] > 0
    assert r["max_deciding_per_user"] == 1
    f = r["funnel"]
    assert f["matches"] >= f["shown"] >= f["mutual_yes"] >= f["arranged"] >= f["met"]


def test_simulate_is_reproducible():
    a = simulate(LAUNCH_POOL, days=2, seed=7)
    b = simulate(LAUNCH_POOL, days=2, seed=7)
    assert a == b and a["funnel"]["matches"] > 0
