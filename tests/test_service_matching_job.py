"""阶段 3b Task 5：每日匹配。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from matchmaker.dictionary import load_dictionary
from matchmaker.evaluate import hard_filter
from matchmaker.llm import FakeEmbeddingModel
from matchmaker.matching.embed import embed_pool
from matchmaker.params import Params
from matchmaker.service import repo
from matchmaker.service.db import session_scope
from matchmaker.service.lifecycle import MatchRecord
from matchmaker.service.matching_job import current_pool, current_vectors, run_daily_matching
from matchmaker.service.tables import Vector
from matchmaker.synth import POOLS_DIR, load_pool
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）

D = load_dictionary()
P = Params()
TODAY = NOW.date()
LAUNCH = load_pool(POOLS_DIR / "launch.json")


@pytest.fixture
def launch(db):
    seed_users(db, LAUNCH)
    return db


def run(db, today=TODAY, params=P):
    with session_scope(db) as s:
        return run_daily_matching(s, D, params, today, NOW + timedelta(days=(today - TODAY).days))


def test_creates_matches_with_versions_scores_and_pending(launch):
    ids = run(launch)
    assert len(ids) > 50
    with session_scope(launch) as s:
        for mid in ids:
            m = repo.get_match(s, mid)
            rec = MatchRecord.model_validate(m.record)
            assert m.status == rec.status == "assigned" and m.occupies_slot and m.a_id < m.b_id
            assert (rec.a_id, rec.b_id) == (m.a_id, m.b_id) and set(rec.sides) == {m.a_id, m.b_id}
            assert m.a_version == repo.get_user(s, m.a_id).profile_version
            assert 0 <= m.scores["mutual"] <= 1 and m.scores["ranking"] is not None
            assert set(m.detail["pending"]) == {m.a_id, m.b_id} and m.detail["filter"]["passed"] is True
            assert repo.get_user(s, m.a_id).waiting_since == TODAY


def test_second_run_same_day_creates_nothing(launch):
    first = run(launch)
    assert first and run(launch) == []
    with session_scope(launch) as s:
        assert len(repo.all_matches(s)) == len(first)


def test_respects_capacity_from_existing_active_matches(launch):
    run(launch)
    with session_scope(launch) as s:
        counts: dict[str, int] = {}
        for m in repo.all_matches(s):
            for u in (m.a_id, m.b_id):
                counts[u] = counts.get(u, 0) + 1
    full = {u for u, n in counts.items() if n >= P.max_active_matches}
    tomorrow = run(launch, TODAY + timedelta(days=1))
    with session_scope(launch) as s:
        for mid in tomorrow:
            m = repo.get_match(s, mid)
            assert m.a_id not in full and m.b_id not in full
        totals: dict[str, int] = {}
        for m in repo.all_matches(s):
            if m.occupies_slot:
                for u in (m.a_id, m.b_id):
                    totals[u] = totals.get(u, 0) + 1
        assert max(totals.values()) <= P.max_active_matches


def _end_all(db, when):
    with session_scope(db) as s:
        for m in repo.all_matches(s):
            m.status, m.occupies_slot, m.ended_at = "ended", False, when


def test_cooldown_and_max_pairings_come_from_history(launch):
    first = run(launch)
    with session_scope(launch) as s:
        pairs = {(m.a_id, m.b_id) for m in (repo.get_match(s, i) for i in first)}
    _end_all(launch, NOW)
    soon = run(launch, TODAY + timedelta(days=1))
    with session_scope(launch) as s:
        again = {(m.a_id, m.b_id) for m in (repo.get_match(s, i) for i in soon)}
    assert not (pairs & again)                                   # 冷却期内不再配同一对
    params = Params(max_pairings_per_pair=1, rematch_cooldown_days=0)
    _end_all(launch, NOW)
    later = run(launch, TODAY + timedelta(days=60), params)
    with session_scope(launch) as s:
        again = {(m.a_id, m.b_id) for m in (repo.get_match(s, i) for i in later)}
    assert not (pairs & again)                                   # 已配过 1 次、上限 1 次


def test_paused_and_onboarding_users_are_not_matched(launch):
    with session_scope(launch) as s:
        repo.get_user(s, "s0001").status = "paused"
        repo.get_user(s, "s0002").status = "onboarding"
    ids = run(launch)
    with session_scope(launch) as s:
        users = {u for i in ids for u in (repo.get_match(s, i).a_id, repo.get_match(s, i).b_id)}
    assert "s0001" not in users and "s0002" not in users


def test_pool_below_minimum_creates_nothing_and_pool_open_is_sent_once_when_reached(db):
    seed_users(db, LAUNCH[:150])            # 不到每种性别 100 人
    assert run(db) == []
    with session_scope(db) as s:
        assert not [o for o in repo.all_outbox(s) if o.kind == "pool_open"]
    seed_users(db, LAUNCH[150:])
    assert run(db, TODAY + timedelta(days=1))
    with session_scope(db) as s:
        opened = [o for o in repo.all_outbox(s) if o.kind == "pool_open"]
        assert len(opened) == 200 and len({o.user_id for o in opened}) == 200
    _end_all(db, NOW)
    run(db, TODAY + timedelta(days=2))
    with session_scope(db) as s:
        assert len([o for o in repo.all_outbox(s) if o.kind == "pool_open"]) == 200


def test_no_hard_violation_in_created_matches(launch):
    ids = run(launch)
    with session_scope(launch) as s:
        profiles = {p.user_id: p for p in current_pool(s)}
        for mid in ids:
            m = repo.get_match(s, mid)
            assert hard_filter(profiles[m.a_id], profiles[m.b_id], D, TODAY).passed


def test_stale_vectors_are_ignored(launch):
    embed = FakeEmbeddingModel()
    with session_scope(launch) as s:
        pool = current_pool(s)
        vectors = embed_pool(pool[:3], embed)
        for uid, uv in vectors.items():
            s.add(Vector(user_id=uid, model=embed.name, self_vec=list(uv.self_vec), want_vec=list(uv.want_vec),
                         self_sha256=uv.source_hashes[0], want_sha256=uv.source_hashes[1], created_at=NOW))
        s.flush()
        stale = repo.get_vector(s, pool[0].user_id)
        stale.self_sha256 = "0" * 64
        s.flush()
        got = current_vectors(s, pool)
    assert set(got) == {pool[1].user_id, pool[2].user_id}


def test_once_open_matching_keeps_running_when_pool_dips_below_minimum(launch):
    assert run(launch)
    _end_all(launch, NOW)
    with session_scope(launch) as s:
        for u in repo.users_with_status(s, "in_pool")[:5]:
            u.status = "paused"
    later = run(launch, TODAY + timedelta(days=31))
    assert later                                                  # 开闸之后不再按最低人数停


def test_pair_with_arranged_match_is_not_matched_again(launch):
    first = run(launch)
    with session_scope(launch) as s:
        for m in repo.all_matches(s):
            m.status, m.occupies_slot = "arranged", False         # 交换微信之后不占名额，但两人之间仍在进行
        pairs = {(m.a_id, m.b_id) for m in repo.all_matches(s)}
    later = run(launch, TODAY + timedelta(days=1))
    with session_scope(launch) as s:
        again = {(repo.get_match(s, i).a_id, repo.get_match(s, i).b_id) for i in later}
    assert first and not (pairs & again)
