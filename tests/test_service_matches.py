"""阶段 3b Task 7：第四步队列、决定、约见面、反馈、暂停和删除。"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from matchmaker.dialogue import DialogueEngine, load_dialogue_config
from matchmaker.dictionary import load_dictionary
from matchmaker.params import Params
from matchmaker.service import repo
from matchmaker.service.chat import ChatService
from matchmaker.service.db import session_scope
from matchmaker.service.dialogue_job import advance_dialogues
from matchmaker.service.flow import Deps, make_dialogue_params, record_of
from matchmaker.service.lifecycle import CANCELLED_AFTER_YES_TEXT, NOT_MATCHED_TEXT, Availability, Feedback, \
    MatchRecord, Slot
from matchmaker.service.matches import Invalid, MatchService, NotFound, NotYourTurn
from matchmaker.service.matching_job import build_context
from matchmaker.service.photos import PhotoStore
from tests.dialogue_helpers import man, woman
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）
from tests.test_intake_engine import scripted_engine

D = load_dictionary()
P = Params(min_pool_per_gender=1, pool_small_threshold=0)
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
TODAY = NOW.date()


@pytest.fixture
def svc(tmp_path):
    intake, _, _ = scripted_engine([])
    photos = PhotoStore(tmp_path / "photos", b"k" * 32)
    chat = ChatService(intake, D, P, photos)
    dparams = make_dialogue_params(load_dialogue_config(), P)
    deps = Deps(dictionary=D, params=P, dialogue_params=dparams, dialogue_engine=DialogueEngine(D, dparams),
                chat_service=chat)
    return MatchService(deps, photos)


def people(db, *ids):
    seed_users(db, [woman(u, nickname=f"女{u}") if u.startswith("w") else man(u, nickname=f"男{u}") for u in ids])


def match(db, svc, a, b, mutual=0.5, *, advance=True, now=NOW) -> str:
    """建一个配对；advance=True 时推进到 ready 并刷新双方的队列。"""
    with session_scope(db) as s:
        lo, hi = sorted((a, b))
        mid = repo.match_id(lo, hi, TODAY)
        rec = MatchRecord.new(mid, lo, hi, now)
        repo.create_match(s, lo, hi, now, record=rec.model_dump(mode="json"), status=rec.status,
                          scores={"mutual": mutual})
        if advance:
            advance_dialogues(s, svc.deps, now)
            for u in (a, b):
                svc.refresh_queue(s, u, now)
    return mid


def call(db, fn, *args, now=NOW):
    with session_scope(db) as s:
        return fn(s, *args, now) if now is not None else fn(s, *args)


def statuses(db, svc, uid):
    with session_scope(db) as s:
        return {i["match_id"]: i["status"] for i in svc.list_for(s, uid, NOW)}


def rec(db, mid) -> MatchRecord:
    with session_scope(db) as s:
        return record_of(repo.get_match(s, mid))


def reliability(db, uid):
    with session_scope(db) as s:
        return repo.get_user(s, uid).reliability


def set_reliability(db, uid, value):
    with session_scope(db) as s:
        repo.get_user(s, uid).reliability = value


def av(*days, district="徐汇", wechat="wx_abcdef"):
    return Availability(slots=[Slot(date=TODAY + timedelta(days=d), period="evening") for d in days],
                        districts=[district], wechat_id=wechat)


def both_yes(db, svc, mid, a, b):
    call(db, svc.decide, a, mid, "yes", None, None)
    return call(db, svc.decide, b, mid, "yes", None, None)


def outbox(db):
    with session_scope(db) as s:
        return [(o.user_id, o.kind, o.dedupe_key) for o in repo.all_outbox(s)]


# ---------------------------------------------------------------- 队列


def test_only_one_match_is_shown_at_a_time_and_next_appears_after_deciding(db, svc):
    people(db, "w1", "m1", "m2")
    first = match(db, svc, "w1", "m1", 0.9)
    second = match(db, svc, "w1", "m2", 0.5)
    assert statuses(db, svc, "w1") == {first: "deciding"}
    assert statuses(db, svc, "m2") == {second: "deciding"}     # 对方的队列是空的，先看到了
    assert rec(db, second).sides["w1"].decision == "unshown"
    assert call(db, svc.decide, "w1", first, "no", None, None) == "waiting_other"     # 等 m1 也决定后才出结果
    assert statuses(db, svc, "w1") == {first: "waiting_other", second: "deciding"}
    assert statuses(db, svc, "m2") == {second: "deciding"}
    assert ("w1", "new_match") in [(u, k) for u, k, _ in outbox(db)]


def test_queue_puts_matches_where_other_already_decided_first(db, svc):
    people(db, "w1", "m1", "m2", "m3")
    first = match(db, svc, "w1", "m1", 0.9)                    # w1 先看这个
    waiting = match(db, svc, "w1", "m2", 0.2)                  # m2 先看到并已愿意
    high = match(db, svc, "w1", "m3", 0.95, advance=False)
    with session_scope(db) as s:
        advance_dialogues(s, svc.deps, NOW)
    assert statuses(db, svc, "m2") == {waiting: "deciding"}
    call(db, svc.decide, "m2", waiting, "yes", None, None)
    call(db, svc.decide, "w1", first, "no", None, None)
    assert statuses(db, svc, "w1")[waiting] == "deciding"
    assert rec(db, high).sides["w1"].decision == "unshown"


def test_unshown_matches_have_no_deadline_and_do_not_time_out(db, svc):
    people(db, "w1", "m1", "m2")
    first = match(db, svc, "w1", "m1", 0.9)
    second = match(db, svc, "w1", "m2", 0.5)
    with session_scope(db) as s:
        svc.refresh_queue(s, "m2", NOW)
    with session_scope(db) as s:
        with pytest.raises(NotFound):
            svc.card(s, "w1", second, NOW)
        [item] = svc.list_for(s, "w1", NOW)
        assert item["match_id"] == first and item["deadline"] is not None
    later = NOW + timedelta(hours=P.decision_hours + 1)
    with session_scope(db) as s:
        svc.process_due(s, later)
    assert rec(db, first).result == "not_matched"
    assert reliability(db, "w1") == pytest.approx(P.reliability_initial - P.reliability_penalty)   # 只罚看到的那个
    assert rec(db, second).sides["w1"].decision in ("unshown", "deciding")


def test_decide_twice_is_idempotent_and_conflicting_second_decision_is_rejected(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    set_reliability(db, "w1", 0.8)
    assert call(db, svc.decide, "w1", mid, "yes", None, None) == "waiting_other"
    assert call(db, svc.decide, "w1", mid, "yes", None, None) == "waiting_other"
    assert reliability(db, "w1") == pytest.approx(0.85)
    with pytest.raises(NotYourTurn):
        call(db, svc.decide, "w1", mid, "no", None, None)
    with pytest.raises(Invalid):
        call(db, svc.decide, "m1", mid, "maybe", None, None)


def test_both_yes_moves_to_availability_and_wechat_is_hidden_until_arranged(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    assert both_yes(db, svc, mid, "w1", "m1") == "availability"
    with session_scope(db) as s:
        card = svc.card(s, "w1", mid, NOW)
    assert card["status"] == "availability" and card["wechat"] is None and card["deadline"]
    assert {(u, k) for u, k, _ in outbox(db) if k == "availability"} == {("w1", "availability"), ("m1", "availability")}


def test_card_of_other_users_match_is_not_found(db, svc):
    people(db, "w1", "m1", "w2")
    mid = match(db, svc, "w1", "m1")
    with session_scope(db) as s:
        with pytest.raises(NotFound):
            svc.card(s, "w2", mid, NOW)
        with pytest.raises(NotFound):
            svc.card(s, "w1", "m_nope", NOW)
    with pytest.raises(NotFound):
        call(db, svc.decide, "w2", mid, "yes", None, None)


# ---------------------------------------------------------------- 约见面


def test_availability_overlap_proposes_plan_and_both_accept_exchanges_wechat(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    both_yes(db, svc, mid, "w1", "m1")
    assert call(db, svc.submit_availability, "w1", mid, av(2, 3, wechat="wx_woman1")) == "waiting_availability"
    assert call(db, svc.submit_availability, "w1", mid, av(2, 3, wechat="wx_woman1")) == "waiting_availability"
    with pytest.raises(Invalid):
        call(db, svc.submit_availability, "m1", mid, av(30))
    assert call(db, svc.submit_availability, "m1", mid, av(3, 4, wechat="wx_man001")) == "confirm_plan"
    with session_scope(db) as s:
        card = svc.card(s, "w1", mid, NOW)
    assert card["plan"] == {"date": str(TODAY + timedelta(days=3)), "period": "evening", "district": "徐汇",
                            "self_arranged": False}
    assert call(db, svc.answer_plan, "w1", mid, True) == "waiting_plan"
    assert call(db, svc.answer_plan, "m1", mid, True) == "arranged"
    with session_scope(db) as s:
        assert svc.card(s, "w1", mid, NOW)["wechat"] == "wx_man001"
        assert svc.card(s, "m1", mid, NOW)["wechat"] == "wx_woman1"
        assert not repo.get_match(s, mid).occupies_slot


def test_no_overlap_twice_goes_to_self_arranged(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    both_yes(db, svc, mid, "w1", "m1")
    call(db, svc.submit_availability, "w1", mid, av(2))
    assert call(db, svc.submit_availability, "m1", mid, av(5)) == "availability"        # 第二轮
    assert rec(db, mid).schedule_round == 2
    call(db, svc.submit_availability, "w1", mid, av(2))
    assert call(db, svc.submit_availability, "m1", mid, av(5)) == "arranged"
    with session_scope(db) as s:
        card = svc.card(s, "w1", mid, NOW)
    assert card["plan"] == {"date": None, "period": None, "district": None, "self_arranged": True}
    assert card["wechat"] == "wx_abcdef"


def test_feedback_flow_and_reward(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    both_yes(db, svc, mid, "w1", "m1")
    call(db, svc.submit_availability, "w1", mid, av(2))
    call(db, svc.submit_availability, "m1", mid, av(2))
    call(db, svc.answer_plan, "w1", mid, True)
    call(db, svc.answer_plan, "m1", mid, True)
    set_reliability(db, "w1", 0.5)
    later = NOW + timedelta(days=3)
    with pytest.raises(NotYourTurn):
        call(db, svc.submit_feedback, "w1", mid, Feedback(met="yes"), now=later)
    with session_scope(db) as s:
        svc.process_due(s, later)
    with pytest.raises(Invalid):
        call(db, svc.submit_feedback, "w1", mid, Feedback(met="no", meet_again=True), now=later)
    fb = Feedback(met="yes", meet_again=True, as_described=True)
    assert call(db, svc.submit_feedback, "w1", mid, fb, now=later) == "arranged"
    assert call(db, svc.submit_feedback, "w1", mid, fb, now=later) == "arranged"
    assert reliability(db, "w1") == pytest.approx(0.55)
    assert call(db, svc.submit_feedback, "m1", mid, Feedback(met="yes", meet_again=False, as_described=True),
                now=later) == "ended"
    assert rec(db, mid).result == "met"
    with session_scope(db) as s:
        card = svc.card(s, "w1", mid, later)
    assert card["result_text"] and card["summary"] is None and card["other"]["photos"] == []


# ---------------------------------------------------------------- 暂停、删除


def test_pause_keeps_active_matches_and_blocks_new_ones(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    call(db, svc.pause, "w1", now=None)
    with session_scope(db) as s:
        assert repo.get_user(s, "w1").status == "paused"
        assert "w1" not in {u.id for u in repo.users_with_status(s, "in_pool")}
        assert svc.me(s, "w1")["stage"] == "paused"
    assert call(db, svc.decide, "w1", mid, "yes", None, None) == "waiting_other"
    call(db, svc.resume, "w1", now=None)
    with session_scope(db) as s:
        assert repo.get_user(s, "w1").status == "in_pool"


def test_delete_account_cancels_matches_and_other_side_sees_stage_appropriate_text(db, svc):
    people(db, "w1", "m1", "m2", "m3")
    after_yes = match(db, svc, "w1", "m3", 0.9)
    both_yes(db, svc, after_yes, "w1", "m3")
    deciding = match(db, svc, "w1", "m2", 0.8)
    call(db, svc.decide, "m2", deciding, "yes", None, None)
    hidden = match(db, svc, "w1", "m1", 0.1, advance=False)
    call(db, svc.delete_account, "w1")
    assert rec(db, hidden).status == "ended" and statuses(db, svc, "m1") == {}
    with session_scope(db) as s:
        assert svc.list_for(s, "m2", NOW)[0]["result_text"] == NOT_MATCHED_TEXT
        assert svc.list_for(s, "m3", NOW)[0]["result_text"] == CANCELLED_AFTER_YES_TEXT
        assert not [o for o in repo.all_outbox(s) if o.user_id == "m1"]


def test_delete_account_removes_personal_data_but_keeps_pair_history(db, svc, tmp_path):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    with session_scope(db) as s:
        svc.photos.save(s, "w1", JPEG, "image/jpeg", NOW)
        repo.append_message(s, "w1", "user", "我叫小林", NOW)
        repo.add_session(s, "w1", "tok", NOW + timedelta(days=1), NOW)
    both_yes(db, svc, mid, "w1", "m1")
    call(db, svc.submit_availability, "w1", mid, av(2, wechat="wx_secret1"))
    call(db, svc.delete_account, "w1")
    with session_scope(db) as s:
        u = repo.get_user(s, "w1")
        assert (u.status, u.phone, u.wechat_id, u.intake_state) == ("deleted", None, None, None)
        assert repo.messages_after(s, "w1", None) == [] and repo.photos_of(s, "w1") == []
        assert repo.user_for_token(s, "tok", NOW) is None
        m = repo.get_match(s, mid)
        assert m is not None and m.displays is None and m.dialogue_state is None
        assert "wx_secret1" not in json.dumps(m.record, ensure_ascii=False)
        assert build_context(s, TODAY).history[("m1", "w1")].times_paired == 1
    assert not any((tmp_path / "photos" / "w1").glob("*"))
    with pytest.raises(NotFound):
        call(db, svc.decide, "w1", mid, "yes", None, None)


def test_reject_reason_is_stored_and_never_appears_in_any_view_of_the_other_user(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    call(db, svc.decide, "w1", mid, "no", "looks", "个子不太合适")
    call(db, svc.decide, "m1", mid, "yes", None, None)
    r = rec(db, mid)
    assert (r.sides["w1"].reject_reason, r.sides["w1"].reject_note) == ("looks", "个子不太合适")
    with session_scope(db) as s:
        seen = json.dumps([svc.list_for(s, "m1", NOW), svc.card(s, "m1", mid, NOW), svc.me(s, "m1")],
                          ensure_ascii=False)
        msgs = " ".join(x.text for x in repo.messages_after(s, "m1", None))
    assert "looks" not in seen and "个子" not in seen and "个子" not in msgs
    assert json.loads(seen)[1]["result_text"] == NOT_MATCHED_TEXT


def test_concurrent_decisions_from_both_users_resolve_once(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    with session_scope(db) as s1:
        repo.get_match(s1, mid)                                   # 第一个会话先读到旧版本
        with session_scope(db) as s2:
            svc.decide(s2, "m1", mid, "yes", None, None, NOW)
        assert svc.decide(s1, "w1", mid, "yes", None, None, NOW) == "availability"
    assert rec(db, mid).status == "scheduling"
    kinds = [(u, k) for u, k, _ in outbox(db) if k == "availability"]
    assert sorted(kinds) == [("m1", "availability"), ("w1", "availability")]


def test_views_match_contract_shapes(db, svc):
    people(db, "w1", "m1")
    mid = match(db, svc, "w1", "m1")
    with session_scope(db) as s:
        svc.photos.save(s, "m1", JPEG, "image/jpeg", NOW)
        [item] = svc.list_for(s, "w1", NOW)
        card = svc.card(s, "w1", mid, NOW)
        me = svc.me(s, "w1")
    assert set(item) == {"match_id", "status", "other_nickname", "deadline", "result_text"}
    assert item["other_nickname"] == "男m1" and item["deadline"].endswith("+08:00")
    assert set(card) == {"match_id", "status", "deadline", "other", "summary", "match_points", "uncertain",
                         "transcript", "plan", "wechat", "result_text"}
    assert set(card["other"]) == {"nickname", "photos"} and card["other"]["photos"][0].startswith("/api/photo/p_")
    assert card["summary"] and isinstance(card["match_points"], list)
    assert {t["speaker"] for t in card["transcript"]} <= {"mine", "theirs"} and card["transcript"]
    assert set(me) == {"user_id", "nickname", "stage", "photo_count", "pool", "todo"}
    assert me["todo"] == [{"kind": "decide", "match_id": mid}] and me["stage"] == "in_pool"
