"""阶段 3b Task 1：数据库表、存取和时钟。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from matchmaker.intake.state import IntakeState
from matchmaker.service import repo
from matchmaker.service.clock import SHANGHAI, FakeClock
from matchmaker.service.db import session_scope
from tests.factories import make_profile
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）


def test_create_user_and_roundtrip_intake_state(db):
    state = IntakeState(profile=make_profile("ignored"), photo_count=2, ready_for_pool=True)
    with session_scope(db) as s:
        user = repo.create_user(s, "13800000000", NOW)
        uid = user.id
        repo.save_intake_state(s, user, state.model_copy(update={"profile": state.profile.model_copy(
            update={"user_id": uid})}))
    with session_scope(db) as s:
        user = repo.get_user(s, uid)
        got = repo.load_intake_state(user)
    assert uid.startswith("u_")
    assert got.profile.user_id == uid and got.photo_count == 2 and got.ready_for_pool
    assert got == state.model_copy(update={"profile": state.profile.model_copy(update={"user_id": uid})})
    assert user.profile_version == got.profile.profile_version


def test_new_user_gets_an_empty_intake_state(db):
    with session_scope(db) as s:
        user = repo.create_user(s, "13800000001", NOW)
        state = repo.load_intake_state(user)
    assert state.profile.user_id == user.id and state.transcript == []


def test_message_seq_increments_per_user(db):
    with session_scope(db) as s:
        a = repo.create_user(s, "13800000000", NOW).id
        b = repo.create_user(s, "13800000001", NOW).id
        seqs = [repo.append_message(s, uid, "user", "你好", NOW).seq for uid in (a, a, b, a, b)]
    assert seqs == [1, 2, 1, 3, 2]
    with session_scope(db) as s:
        assert [m.seq for m in repo.messages_after(s, a, 1)] == [2, 3]
        assert [m.seq for m in repo.messages_after(s, b, None)] == [1, 2]


def test_update_match_with_stale_version_raises(db):
    seed_users(db, [make_profile("w1"), make_profile("m1", facts={"gender": "male"})])
    with session_scope(db) as s:
        mid = repo.create_match(s, "w1", "m1", NOW, record={"status": "assigned"}).id
    with session_scope(db) as s1, session_scope(db) as s2:
        first, second = repo.get_match(s1, mid), repo.get_match(s2, mid)
        repo.update_match(s1, first, record={"status": "dialogue"})
        s1.commit()
        with pytest.raises(repo.StaleMatch):
            repo.update_match(s2, second, record={"status": "ready"})
    with session_scope(db) as s:
        m = repo.get_match(s, mid)
        assert m.record == {"status": "dialogue"} and m.version == 2


def test_match_ids_are_deterministic_and_pairs_are_ordered(db):
    seed_users(db, [make_profile("w1"), make_profile("m1", facts={"gender": "male"})])
    with session_scope(db) as s:
        m = repo.create_match(s, "w1", "m1", NOW, record={})
        assert (m.a_id, m.b_id) == ("m1", "w1")
        assert m.id == repo.match_id("m1", "w1", NOW.date()) and m.id.startswith("m_")
        # 上海时间 12 月 7 日 01:00 是 UTC 12 月 6 日：日期按上海算
        late = datetime(2026, 12, 6, 17, 0, tzinfo=timezone.utc)
        assert repo.create_match(s, "w1", "m1", late, record={}).id == repo.match_id("m1", "w1", date(2026, 12, 7))


def test_phone_is_unique(db):
    with session_scope(db) as s:
        repo.create_user(s, "13800000000", NOW)
    with pytest.raises(IntegrityError):
        with session_scope(db) as s:
            repo.create_user(s, "13800000000", NOW)


def test_outbox_dedupe_key_is_unique(db):
    with session_scope(db) as s:
        uid = repo.create_user(s, "13800000000", NOW).id
        assert repo.outbox_add(s, uid, "new_match", "k1", NOW) is True
        assert repo.outbox_add(s, uid, "new_match", "k1", NOW) is False
        assert repo.outbox_add(s, uid, "new_match", "k2", NOW) is True
    with session_scope(db) as s:
        assert len(repo.outbox_for(s, uid)) == 2


def test_job_run_key_is_unique(db):
    with session_scope(db) as s:
        assert repo.claim_job_run(s, "daily_matching", "2026-12-06", NOW) is True
        assert repo.claim_job_run(s, "daily_matching", "2026-12-06", NOW) is False
        assert repo.claim_job_run(s, "daily_matching", "2026-12-07", NOW) is True


def test_datetimes_come_back_timezone_aware(db):
    with session_scope(db) as s:
        uid = repo.create_user(s, "13800000000", NOW).id
    with session_scope(db) as s:
        created = repo.get_user(s, uid).created_at
    assert created.tzinfo is not None and created == NOW


def test_seed_users_puts_profiles_in_pool(db):
    seed_users(db, [make_profile("w1"), make_profile("m1", facts={"gender": "male"})])
    with session_scope(db) as s:
        users = repo.users_with_status(s, "in_pool")
        assert sorted(u.id for u in users) == ["m1", "w1"]
        assert repo.load_intake_state(users[0]).ready_for_pool


def test_fake_clock_advances_and_is_timezone_aware():
    clock = FakeClock(datetime(2026, 12, 6, 9, 0, tzinfo=SHANGHAI))
    clock.advance(hours=25)
    assert clock.now() == datetime(2026, 12, 7, 10, 0, tzinfo=SHANGHAI)
    assert clock.now().tzinfo is not None
    with pytest.raises(ValueError):
        FakeClock(datetime(2026, 12, 6, 9, 0))
    assert clock.now() - timedelta(hours=1) < clock.now()
