"""阶段 3b Task 6：推进 agent 互聊、问主人、重新校验和展示前检查。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from matchmaker.dialogue import DialogueEngine, Display, Violation, load_dialogue_config
from matchmaker.dictionary import load_dictionary
from matchmaker.params import Params
from matchmaker.profile import Fact
from matchmaker.service import dialogue_job, repo
from matchmaker.service.chat import ChatService, owner_question_row_id
from matchmaker.service.db import session_scope
from matchmaker.service.dialogue_job import advance_dialogues, on_profile_changed
from matchmaker.service.flow import Deps, make_dialogue_params, record_of, transition
from matchmaker.service.lifecycle import NOT_MATCHED_TEXT, MatchRecord, Shown, result_text, user_status
from matchmaker.service.photos import PhotoStore
from tests.matching_helpers import hard, man, woman
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）
from tests.test_intake_engine import scripted_engine

D = load_dictionary()
P = Params(min_pool_per_gender=1, pool_small_threshold=0)
PETS = [hard("p1", "accepts_pets", "==", True)]


@pytest.fixture
def deps(tmp_path):
    intake, _, _ = scripted_engine([])
    chat = ChatService(intake, D, P, PhotoStore(tmp_path / "photos", b"k" * 32))
    dparams = make_dialogue_params(load_dialogue_config(), P)
    return Deps(dictionary=D, params=P, dialogue_params=dparams, dialogue_engine=DialogueEngine(D, dparams),
                chat_service=chat)


def make_match(db, w, m) -> str:
    seed_users(db, [w, m])
    with session_scope(db) as s:
        mid = repo.match_id(w.user_id, m.user_id, NOW.date())
        a, b = sorted((w.user_id, m.user_id))
        rec = MatchRecord.new(mid, a, b, NOW)
        repo.create_match(s, a, b, NOW, record=rec.model_dump(mode="json"), status=rec.status)
    return mid


def advance(db, deps, now=NOW):
    with session_scope(db) as s:
        advance_dialogues(s, deps, now)


def get(db, mid):
    with session_scope(db) as s:
        return repo.get_match(s, mid)


def rows(db, mid):
    with session_scope(db) as s:
        return repo.owner_questions_of_match(s, mid)


def set_fact(db, uid, field, value):
    """主人在聊天里回答了问题：事实写进档案（profile_version 加一）。"""
    with session_scope(db) as s:
        user = repo.get_user(s, uid)
        state = repo.load_intake_state(user)
        p = state.profile
        p = p.model_copy(update={"facts": {**p.facts, field: Fact(value=value, confirmed=True)},
                                 "profile_version": p.profile_version + 1})
        repo.save_intake_state(s, user, state.model_copy(update={"profile": p}))


def mark(db, mid, status):
    with session_scope(db) as s:
        for r in repo.owner_questions_of_match(s, mid):
            if r.status in ("queued", "asked"):
                r.status = status


def outbox_of_match(db, mid):
    with session_scope(db) as s:
        return [(o.user_id, o.kind) for o in repo.all_outbox(s) if o.dedupe_key.startswith(mid)]


def displays(db, mid) -> dict[str, Display]:
    return {uid: Display.model_validate(d) for uid, d in get(db, mid).displays.items()}


# ---------------------------------------------------------------- 测试


def test_assigned_match_with_nothing_pending_goes_straight_to_ready(db, deps):
    mid = make_match(db, woman("w1"), man("m1"))
    advance(db, deps)
    m = get(db, mid)
    assert m.status == "ready" and m.dialogue_state["status"] == "finished"
    assert set(m.displays) == {"w1", "m1"} and rows(db, mid) == []
    assert all(user_status(record_of(m), u) is None for u in ("w1", "m1"))     # 还没展示


def test_unknown_fact_enqueues_owner_question_and_waits(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    m = get(db, mid)
    assert m.status == "waiting_owner" and m.detail["pending"] == {"m1": ["accepts_pets"], "w1": []}
    [r] = rows(db, mid)
    assert (r.user_id, r.kind, r.field, r.status) == ("m1", "fact", "accepts_pets", "asked")
    assert r.id == owner_question_row_id(mid, r.question_id)
    with session_scope(db) as s:
        assert [o.kind for o in repo.outbox_for(s, "m1")] == ["question"] and not repo.outbox_for(s, "w1")
    advance(db, deps, NOW + timedelta(hours=1))                     # 还没回答、没超时：继续等
    assert get(db, mid).status == "waiting_owner"


def test_owner_answer_resumes_and_reaches_ready(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    set_fact(db, "m1", "accepts_pets", True)
    mark(db, mid, "answered")
    advance(db, deps, NOW + timedelta(hours=2))
    m = get(db, mid)
    assert m.status == "ready"
    items = {i["field"]: i["status"] for i in m.dialogue_state["agenda"]}
    assert items["accepts_pets"] == "answered"


def test_owner_answer_that_breaks_hard_condition_ends_silently_without_any_notification(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    set_fact(db, "m1", "accepts_pets", False)
    mark(db, mid, "answered")
    advance(db, deps, NOW + timedelta(hours=2))
    m = get(db, mid)
    rec = record_of(m)
    assert (m.status, rec.result) == ("ended", "hard_fail") and not m.occupies_slot
    assert outbox_of_match(db, mid) == []
    assert all(user_status(rec, u) is None and result_text(rec, u) is None for u in ("w1", "m1"))


def test_owner_timeout_resumes_with_expired_and_item_is_uncertain_in_display(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    advance(db, deps, NOW + timedelta(hours=P.owner_answer_hours, minutes=1))
    m = get(db, mid)
    assert m.status == "ready"
    assert [r.status for r in rows(db, mid)] == ["expired"]
    assert displays(db, mid)["w1"].uncertain                         # 女方看到"这一项没确认"
    with session_scope(db) as s:
        state = repo.load_intake_state(repo.get_user(s, "m1"))
        assert state.owner_question is None                           # 主人那边不再等这个问题


@pytest.mark.parametrize("how, expected", [("declined", 0.85), ("silent", 0.7)])
def test_wont_say_does_not_cost_reliability_but_silence_does(db, deps, how, expected):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    with session_scope(db) as s:
        repo.get_user(s, "m1").reliability = 0.8
    advance(db, deps)
    if how == "declined":
        mark(db, mid, "declined")
        advance(db, deps, NOW + timedelta(hours=1))
    else:
        advance(db, deps, NOW + timedelta(hours=P.owner_answer_hours + 1))
    assert get(db, mid).status == "ready"
    with session_scope(db) as s:
        assert repo.get_user(s, "m1").reliability == pytest.approx(expected)


def test_display_check_failure_goes_to_review_and_is_not_visible(db, deps, monkeypatch):
    bad = Violation(kind="ungrounded", where="summary", detail="测试")
    monkeypatch.setattr(dialogue_job, "check_display", lambda *a, **k: [bad])
    mid = make_match(db, woman("w1"), man("m1"))
    advance(db, deps)
    m = get(db, mid)
    assert m.status == "review" and m.detail["violations"][0]["kind"] == "ungrounded"
    assert all(user_status(record_of(m), u) is None for u in ("w1", "m1"))
    assert outbox_of_match(db, mid) == []


def test_late_answer_after_shown_revalidates_per_stage(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    advance(db, deps, NOW + timedelta(hours=P.owner_answer_hours + 1))      # 超时，带着"没确认"展示
    later = NOW + timedelta(hours=P.owner_answer_hours + 2)
    with session_scope(db) as s:
        for uid in ("w1", "m1"):
            transition(s, deps, repo.get_match(s, mid), Shown(user=uid), later)
    set_fact(db, "m1", "accepts_pets", False)                             # 晚到的回答
    with session_scope(db) as s:
        on_profile_changed(s, deps, "m1", later)
    m = get(db, mid)
    rec = record_of(m)
    assert (m.status, rec.result) == ("ended", "not_matched")
    assert all(result_text(rec, u) == NOT_MATCHED_TEXT for u in ("w1", "m1"))
    assert sorted(outbox_of_match(db, mid)).count(("w1", "result")) == 1
    assert ("m1", "result") in outbox_of_match(db, mid)


def test_profile_change_keeping_hard_conditions_does_not_end_shown_match(db, deps):
    mid = make_match(db, woman("w1"), man("m1"))
    advance(db, deps)
    with session_scope(db) as s:
        transition(s, deps, repo.get_match(s, mid), Shown(user="w1"), NOW)
    set_fact(db, "m1", "occupation", "老师")
    with session_scope(db) as s:
        on_profile_changed(s, deps, "m1", NOW)
    m = get(db, mid)
    assert m.status == "deciding"
    assert "职业是老师" in displays(db, mid)["w1"].summary                   # 展示材料按最新档案刷新


def test_ready_match_with_changed_profile_is_rebuilt_before_showing(db, deps):
    mid = make_match(db, woman("w1"), man("m1"))
    advance(db, deps)
    set_fact(db, "m1", "occupation", "老师")
    with session_scope(db) as s:
        assert dialogue_job.ensure_fresh(s, deps, repo.get_match(s, mid), NOW) is False
    advance(db, deps)
    assert get(db, mid).status == "ready" and "职业是老师" in displays(db, mid)["w1"].summary
    with session_scope(db) as s:
        assert dialogue_job.ensure_fresh(s, deps, repo.get_match(s, mid), NOW) is True


def test_profile_change_while_waiting_rebuilds_dialogue(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    [old] = rows(db, mid)
    set_fact(db, "m1", "accepts_pets", True)
    set_fact(db, "w1", "occupation", "设计师")                           # 另一方的档案也变了：整份重建
    mark(db, mid, "answered")
    advance(db, deps, NOW + timedelta(hours=1))
    m = get(db, mid)
    assert m.status == "ready" and m.detail["dialogue_gen"] == 1
    assert m.detail["pending"] == {"m1": [], "w1": []}                    # 按最新档案重算
    assert [r.id for r in rows(db, mid)] == [old.id]


def test_profile_change_with_open_question_cancels_it_and_asks_again(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    set_fact(db, "w1", "occupation", "设计师")
    advance(db, deps, NOW + timedelta(hours=P.owner_answer_hours + 1))   # 超时后 resume 发现档案变了
    m = get(db, mid)
    assert m.status == "waiting_owner" and m.detail["dialogue_gen"] == 1
    statuses = {r.id: r.status for r in rows(db, mid)}
    assert len(statuses) == 2 and sorted(statuses.values()) == ["asked", "cancelled"]
    with session_scope(db) as s:
        assert repo.get_user(s, "m1").reliability == Params().reliability_initial       # 重建不算没回答


def test_advance_twice_is_idempotent(db, deps):
    mid = make_match(db, woman("w1", preferences=PETS), man("m1"))
    advance(db, deps)
    before = (get(db, mid).version, [r.id for r in rows(db, mid)])
    with session_scope(db) as s:
        out_before = len(repo.all_outbox(s))
    advance(db, deps)
    advance(db, deps, NOW + timedelta(minutes=5))
    assert (get(db, mid).version, [r.id for r in rows(db, mid)]) == before
    with session_scope(db) as s:
        assert len(repo.all_outbox(s)) == out_before
    ready = make_match(db, woman("w2"), man("m2"))
    advance(db, deps)
    v = get(db, ready).version
    advance(db, deps)
    assert get(db, ready).version == v and get(db, ready).status == "ready"
