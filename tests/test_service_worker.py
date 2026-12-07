"""阶段 3b Task 9：后台 tick。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from matchmaker.dialogue import DialogueEngine, load_dialogue_config
from matchmaker.dictionary import load_dictionary
from matchmaker.params import Params
from matchmaker.service import dialogue_job, repo
from matchmaker.service.chat import ChatService
from matchmaker.service.db import session_scope
from matchmaker.service.flow import Deps, make_dialogue_params, record_of
from matchmaker.service.lifecycle import Availability, MatchRecord, Slot
from matchmaker.service.matches import MatchService
from matchmaker.service.photos import PhotoStore
from matchmaker.service.worker import tick
from matchmaker.synth import POOLS_DIR, load_pool
from tests.dialogue_helpers import man, woman
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）
from tests.test_intake_engine import scripted_engine

D = load_dictionary()
P = Params(min_pool_per_gender=1, pool_small_threshold=0)
TODAY = NOW.date()
LAUNCH = load_pool(POOLS_DIR / "launch.json")


@pytest.fixture
def deps(tmp_path):
    intake, _, _ = scripted_engine([])
    chat = ChatService(intake, D, P, PhotoStore(tmp_path / "photos", b"k" * 32))
    dparams = make_dialogue_params(load_dialogue_config(), P)
    return Deps(dictionary=D, params=P, dialogue_params=dparams, dialogue_engine=DialogueEngine(D, dparams),
                chat_service=chat)


def snapshot(db) -> str:
    with session_scope(db) as s:
        return json.dumps({
            "matches": [(m.id, m.status, m.version, m.record) for m in repo.all_matches(s)],
            "outbox": sorted(o.dedupe_key for o in repo.all_outbox(s)),
            "users": [(u.id, u.status, u.reliability) for u in repo.all_users(s)],
            "messages": sum(len(repo.messages_after(s, u.id, None)) for u in repo.all_users(s)),
        }, sort_keys=True, default=str)


def make_match(db, a, b, mutual=0.5) -> str:
    with session_scope(db) as s:
        lo, hi = sorted((a, b))
        mid = repo.match_id(lo, hi, TODAY)
        rec = MatchRecord.new(mid, lo, hi, NOW)
        repo.create_match(s, lo, hi, NOW, record=rec.model_dump(mode="json"), status=rec.status,
                          scores={"mutual": mutual})
    return mid


def test_tick_runs_daily_matching_once_per_day_after_configured_time(db, deps):
    seed_users(db, LAUNCH)
    deps.params = Params()
    early = NOW.replace(hour=9, minute=59)
    assert tick(db, deps, early).matched == []
    first = tick(db, deps, NOW.replace(hour=10, minute=0))
    assert len(first.matched) > 50
    assert tick(db, deps, NOW.replace(hour=15)).matched == []
    with session_scope(db) as s:
        assert repo.has_job_run(s, "daily_matching", TODAY.isoformat())


def test_tick_twice_at_same_time_changes_nothing(db, deps):
    seed_users(db, LAUNCH)
    deps.params = Params()
    at = NOW.replace(hour=10, minute=5)
    tick(db, deps, at)
    before = snapshot(db)
    report = tick(db, deps, at)
    assert snapshot(db) == before
    assert report.matched == [] and report.due_events == 0 and report.reminders == 0 and not report.errors


def test_tick_processes_decision_timeouts_and_refreshes_queue(db, deps):
    seed_users(db, [woman("w1"), man("m1"), man("m2")])
    first = make_match(db, "w1", "m1", 0.9)
    second = make_match(db, "w1", "m2", 0.5)
    tick(db, deps, NOW)
    with session_scope(db) as s:
        assert record_of(repo.get_match(s, first)).sides["w1"].decision == "deciding"
        assert record_of(repo.get_match(s, second)).sides["w1"].decision == "unshown"
        MatchService(deps).decide(s, "m2", second, "yes", None, None, NOW)       # m2 先看到并愿意
    later = NOW + timedelta(hours=P.decision_hours, minutes=1)
    report = tick(db, deps, later)
    assert report.due_events >= 1
    with session_scope(db) as s:
        assert repo.get_match(s, first).status == "ended"
        assert record_of(repo.get_match(s, second)).sides["w1"].decision == "deciding"   # 下一个立即展示


def _arrange(db, deps, meet_in_days: int) -> str:
    seed_users(db, [woman("w1"), man("m1")])
    mid = make_match(db, "w1", "m1")
    tick(db, deps, NOW)
    svc = MatchService(deps)
    av = Availability(slots=[Slot(date=TODAY + timedelta(days=meet_in_days), period="evening")],
                      districts=["徐汇"], wechat_id="wx_abcdef")
    with session_scope(db) as s:
        for u in ("w1", "m1"):
            svc.decide(s, u, mid, "yes", None, None, NOW)
        for u in ("w1", "m1"):
            svc.submit_availability(s, u, mid, av, NOW)
        for u in ("w1", "m1"):
            svc.answer_plan(s, u, mid, True, NOW)
        assert repo.get_match(s, mid).status == "arranged"
    return mid


def test_tick_sends_meet_reminder_once_the_day_before(db, deps):
    mid = _arrange(db, deps, 3)
    assert tick(db, deps, NOW + timedelta(days=1)).reminders == 0
    day_before = NOW + timedelta(days=2)
    assert tick(db, deps, day_before).reminders == 2
    assert tick(db, deps, day_before + timedelta(hours=3)).reminders == 0
    with session_scope(db) as s:
        kinds = [o.kind for o in repo.all_outbox(s) if o.dedupe_key.startswith(mid)]
    assert kinds.count("meet_reminder") == 2


def test_tick_survives_an_exception_in_one_match_and_processes_the_rest(db, deps, monkeypatch):
    seed_users(db, [woman("w1"), man("m1"), woman("w2"), man("m2")])
    bad = make_match(db, "w1", "m1")
    good = make_match(db, "w2", "m2")
    real = dialogue_job.advance_one

    def flaky(session, deps_, mid, now):
        if mid == bad:
            raise RuntimeError("boom")
        return real(session, deps_, mid, now)
    monkeypatch.setattr(dialogue_job, "advance_one", flaky)
    report = tick(db, deps, NOW)
    assert len(report.errors) == 1 and bad in report.errors[0]
    with session_scope(db) as s:
        assert repo.get_match(s, bad).status == "assigned"
        assert repo.get_match(s, good).status == "deciding"
