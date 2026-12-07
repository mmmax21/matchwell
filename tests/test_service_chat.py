"""阶段 3b Task 4：个人 agent 接入服务（聊天、问主人、入池状态、照片、通知发件箱）。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from matchmaker.dialogue.model import OwnerQuestion
from matchmaker.dictionary import load_dictionary
from matchmaker.intake.engine import OWNER_QUESTION_PREFIX
from matchmaker.llm import FakeEmbeddingModel
from matchmaker.params import Params
from matchmaker.service import repo
from matchmaker.service.chat import ChatService, InvalidInput, owner_question_row_id
from matchmaker.service.db import session_scope
from matchmaker.service.notify import NOTIFY_TEXTS
from matchmaker.service.photos import PhotoError, PhotoStore
from tests.factories import make_profile
from tests.intake_helpers import ops_json
from tests.service_helpers import NOW, db, seed_users  # noqa: F401  （db 是 fixture）
from tests.test_intake_engine import FULL_SCRIPT, fact, scripted_engine, sig

D = load_dictionary()
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, session, user_id, now):
        self.calls.append(user_id)


@pytest.fixture
def photos(tmp_path):
    return PhotoStore(tmp_path / "photos", b"k" * 32)


def service(photos, script=(), **kw):
    engine, queue, _ = scripted_engine(list(script))
    changed = Recorder()
    svc = ChatService(engine, D, Params(min_pool_per_gender=1, pool_small_threshold=0), photos, on_profile_changed=changed, **kw)
    return svc, queue, changed


def new_user(db, phone="13800000000") -> str:
    with session_scope(db) as s:
        return repo.create_user(s, phone, NOW).id


def chat_until_pool(db, svc, photos, uid):
    """按完整脚本聊到可以入池；agent 请上传照片时存一张照片。"""
    with session_scope(db) as s:
        svc.history(s, uid, None, NOW)
    for text, _ in FULL_SCRIPT:
        with session_scope(db) as s:
            svc.send(s, uid, text, NOW)
            state = repo.load_intake_state(repo.get_user(s, uid))
            if state.awaiting is not None and state.awaiting.kind == "upload_photo":
                photos.save(s, uid, JPEG, "image/jpeg", NOW)
                svc.photo_count_changed(s, uid, NOW)


def test_pool_feedback_counts_in_pool_users(db, photos):
    """池子反馈接的是当前已入池用户的 compatible_count（PRD 8.5）。"""
    svc, _, _ = service(photos)
    seed_users(db, [make_profile("m1", facts={"gender": "male", "birth_year": 1993}),
                    make_profile("m2", facts={"gender": "male", "birth_year": 1990}), make_profile("w2")])
    with session_scope(db) as s:
        counter = svc._engine(s, NOW.date(), exclude="w9").pool_counter
        assert counter(make_profile("w9")) == 2


def test_first_history_call_creates_greeting_once(db, photos):
    svc, queue, _ = service(photos)
    uid = new_user(db)
    with session_scope(db) as s:
        first = svc.history(s, uid, None, NOW)
        again = svc.history(s, uid, None, NOW)
    assert len(first) == 1 and first[0].role == "agent" and [m.seq for m in again] == [1]
    assert queue.calls == 0


def test_seeded_user_is_not_greeted_again(db, photos):
    svc, _, _ = service(photos)
    seed_users(db, [make_profile("w1")])
    with session_scope(db) as s:
        assert svc.history(s, "w1", None, NOW) == []
        assert repo.load_intake_state(repo.get_user(s, "w1")).ready_for_pool


def test_send_persists_both_messages_and_state(db, photos):
    svc, _, _ = service(photos, [FULL_SCRIPT[0][1]])
    uid = new_user(db)
    with session_scope(db) as s:
        msgs = svc.send(s, uid, FULL_SCRIPT[0][0], NOW)
    assert [(m.seq, m.role) for m in msgs] == [(2, "user"), (3, "agent")]
    with session_scope(db) as s:
        state = repo.load_intake_state(repo.get_user(s, uid))
        assert state.profile.facts["nickname"].value == "小林" and len(repo.messages_after(s, uid, None)) == 3


def test_user_becomes_in_pool_when_ready_and_leaves_when_not(db, photos):
    svc, _, _ = service(photos, [e for _, e in FULL_SCRIPT])
    uid = new_user(db)
    chat_until_pool(db, svc, photos, uid)
    with session_scope(db) as s:
        user = repo.get_user(s, uid)
        assert user.status == "in_pool" and user.waiting_since == NOW.date()
        assert repo.load_intake_state(user).ready_for_pool
        # 池子只有这一个人，没到门槛：告诉用户在等更多人
        assert any("还不够多" in m.text for m in repo.messages_after(s, uid, None))
        photo = repo.photos_of(s, uid)[0]
        photos.delete(s, uid, photo.id)
        svc.photo_count_changed(s, uid, NOW)
    with session_scope(db) as s:
        user = repo.get_user(s, uid)
        assert user.status == "onboarding" and not repo.load_intake_state(user).ready_for_pool
        assert [o.kind for o in repo.outbox_for(s, uid)] == ["pool_closed"]


def test_profile_change_triggers_callback_and_vector_refresh_only_when_texts_change(db, photos):
    embed = FakeEmbeddingModel()
    svc, _, changed = service(photos, [e for _, e in FULL_SCRIPT] + [ops_json(fact("has_pet", True, "养了一只猫"))],
                              embedder=embed)
    uid = new_user(db)
    chat_until_pool(db, svc, photos, uid)
    with session_scope(db) as s:
        row = repo.get_vector(s, uid)
        assert row is not None and row.model == embed.name and len(row.self_vec) == 16
        before = (row.self_sha256, row.want_sha256, row.created_at)
    n = len(changed.calls)
    assert n > 0 and set(changed.calls) == {uid}
    later = NOW + timedelta(hours=1)
    with session_scope(db) as s:
        svc.send(s, uid, "我养了一只猫", later)
    with session_scope(db) as s:
        assert repo.load_profile(repo.get_user(s, uid)).facts["has_pet"].value is True
        row = repo.get_vector(s, uid)
        assert (row.self_sha256, row.want_sha256, row.created_at) == before      # 文字没变：不重算
    assert len(changed.calls) == n + 1


def _questions(*items):
    return [OwnerQuestion(id=qid, user_id="w1", item_id="i1", kind=kind, field=field, text=text)
            for qid, kind, field, text in items]


def test_owner_questions_are_asked_one_at_a_time_and_notified_once(db, photos):
    svc, _, _ = service(photos, [ops_json(fact("has_pet", True, "养了一只猫"))])
    seed_users(db, [make_profile("w1")])
    with session_scope(db) as s:
        mid = _match(s)
        added = svc.enqueue_owner_questions(s, mid, _questions(
            ("i1-fact", "fact", "has_pet", "TA 平时养小动物吗？"),
            ("i2-permission", "permission", "income_wan", "对方想了解你的年收入，可以告诉 TA 吗？"),
        ), NOW)
        again = svc.enqueue_owner_questions(s, mid, _questions(("i1-fact", "fact", "has_pet", "TA 平时养小动物吗？")),
                                            NOW)
    assert len(added) == 2 and again == []
    with session_scope(db) as s:
        msgs = repo.messages_after(s, "w1", None)
        assert [m.text for m in msgs] == [OWNER_QUESTION_PREFIX + "TA 平时养小动物吗？"]
        assert [o.kind for o in repo.outbox_for(s, "w1")] == ["question"]
        rows = {r.question_id: r.status for r in repo.owner_questions_of_match(s, mid)}
        assert rows == {"i1-fact": "asked", "i2-permission": "queued"}
    with session_scope(db) as s:
        out = svc.send(s, "w1", "养了一只猫", NOW)
    assert out[-1].text == OWNER_QUESTION_PREFIX + "对方想了解你的年收入，可以告诉 TA 吗？"
    with session_scope(db) as s:
        rows = {r.question_id: r.status for r in repo.owner_questions_of_match(s, mid)}
        assert rows == {"i1-fact": "answered", "i2-permission": "asked"}


def test_owner_answer_updates_question_row(db, photos):
    svc, _, _ = service(photos, [ops_json(sig("deny"))])
    seed_users(db, [make_profile("w1")])
    with session_scope(db) as s:
        mid = _match(s)
        svc.enqueue_owner_questions(s, mid, _questions(("i2-permission", "permission", "income_wan", "可以告诉 TA 吗？")),
                                    NOW)
        svc.send(s, "w1", "先别说", NOW)
        assert repo.get_owner_question(s, owner_question_row_id(mid, "i2-permission")).status == "declined"


def test_expired_question_is_closed_and_next_one_is_asked(db, photos):
    svc, _, _ = service(photos)
    seed_users(db, [make_profile("w1")])
    with session_scope(db) as s:
        mid = _match(s)
        svc.enqueue_owner_questions(s, mid, _questions(("q1", "fact", "has_pet", "问题一"), ("q2", "fact", "has_car", "问题二")),
                                    NOW)
        row = repo.get_owner_question(s, owner_question_row_id(mid, "q1"))
        svc.close_owner_question(s, row, "expired", NOW)
        assert repo.messages_after(s, "w1", None)[-1].text == OWNER_QUESTION_PREFIX + "问题二"
        assert repo.load_intake_state(repo.get_user(s, "w1")).owner_question.question_id.endswith("q2")


def test_custom_questions_are_never_forwarded(db, photos):
    svc, _, _ = service(photos)
    seed_users(db, [make_profile("w1")])
    with session_scope(db) as s:
        mid = _match(s)
        assert svc.enqueue_owner_questions(s, mid, _questions(("c", "custom", None, "原文")), NOW) == []
        assert repo.messages_after(s, "w1", None) == []


def test_underage_user_is_blocked(db, photos):
    blocked = Recorder()
    svc, _, _ = service(photos, [ops_json(fact("birth_year", 2012, "12年的"))], on_blocked=blocked)
    uid = new_user(db)
    with session_scope(db) as s:
        svc.send(s, uid, "我12年的", NOW)
    with session_scope(db) as s:
        assert repo.get_user(s, uid).status == "blocked"
    assert blocked.calls == [uid]


def test_photo_limits_types_and_signed_url_expiry(db, photos):
    uid = new_user(db)
    with session_scope(db) as s:
        with pytest.raises(PhotoError):
            photos.save(s, uid, b"GIF89a....", "image/gif", NOW)
        with pytest.raises(PhotoError):
            photos.save(s, uid, PNG, "image/jpeg", NOW)            # 文件头和类型对不上
        with pytest.raises(PhotoError):
            photos.save(s, uid, JPEG + b"0" * (8 * 1024 * 1024), "image/jpeg", NOW)
        rows = [photos.save(s, uid, JPEG, "image/jpeg", NOW), photos.save(s, uid, PNG, "image/png", NOW),
                photos.save(s, uid, JPEG, "image/jpeg", NOW)]
        with pytest.raises(PhotoError):
            photos.save(s, uid, JPEG, "image/jpeg", NOW)
        assert [p.position for p in repo.photos_of(s, uid)] == [0, 1, 2]
        assert photos.read(rows[1]) == PNG
    url = photos.signed_url(rows[0].id, NOW)
    exp, sig = url.split("exp=")[1].split("&sig=")
    assert photos.verify(rows[0].id, exp, sig, NOW + timedelta(minutes=59))
    assert not photos.verify(rows[0].id, exp, sig, NOW + timedelta(minutes=61))
    assert not photos.verify(rows[1].id, exp, sig, NOW)                       # 换了照片 id
    assert not photos.verify(rows[0].id, str(int(exp) + 3600), sig, NOW)      # 改了过期时间
    assert not photos.verify(rows[0].id, "abc", sig, NOW)


def test_notification_texts_contain_no_personal_data():
    for kind, text in NOTIFY_TEXTS.items():
        assert "{" not in text and "}" not in text and "%" not in text, kind
        assert "小林" not in text and "TA" not in text, kind


def test_send_rejects_empty_and_overlong_text(db, photos):
    svc, queue, _ = service(photos)
    uid = new_user(db)
    with session_scope(db) as s:
        with pytest.raises(InvalidInput):
            svc.send(s, uid, "   ", NOW)
        with pytest.raises(InvalidInput):
            svc.send(s, uid, "字" * 2001, NOW)
    assert queue.calls == 0


def _match(s) -> str:
    """给 w1 建一个配对（另一方是临时用户），只用来挂"问主人"的问题。"""
    if repo.get_user(s, "x1") is None:
        repo.create_user(s, None, NOW, user_id="x1")
    return repo.create_match(s, "w1", "x1", NOW, record={}).id
