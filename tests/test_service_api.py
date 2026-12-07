"""阶段 3b Task 8：HTTP 接口和登录。"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from matchmaker.params import Params
from matchmaker.service import repo
from matchmaker.service.api import create_app
from matchmaker.service.clock import FakeClock
from matchmaker.service.dialogue_job import advance_dialogues
from matchmaker.service.lifecycle import MatchRecord
from matchmaker.service.settings import Settings
from tests.dialogue_helpers import extra, man, woman
from tests.matching_helpers import hard
from tests.service_helpers import NOW, seed_users

P = Params(min_pool_per_gender=1, pool_small_threshold=0)
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
TODAY = NOW.date()
PUBLIC = {"/api/auth/code", "/api/auth/login", "/api/meta", "/api/photo/{photo_id}"}


def make_client(tmp_path, *, dev=True, clock=None) -> TestClient:
    settings = Settings(database_url="sqlite+pysqlite:///:memory:", photo_dir=tmp_path / "photos",
                        signing_key=b"k" * 32, dev_login=dev)
    return TestClient(create_app(settings, clock=clock or FakeClock(NOW), params=P))


@pytest.fixture
def clock():
    return FakeClock(NOW)


@pytest.fixture
def client(tmp_path, clock):
    return make_client(tmp_path, clock=clock)


def rt(client):
    return client.app.state.runtime


def login(client, phone="13800000000") -> dict:
    r = client.post("/api/auth/login", json={"phone": phone, "code": "000000"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def seeded(client, *profiles) -> list[dict]:
    """把档案写成已入池用户，返回各自登录后的请求头（手机号按 seed_users 的编号）。"""
    start = len(_all_users(client))
    seed_users(rt(client).engine, profiles)
    return [login(client, f"139{n:08d}") for n in range(start, start + len(profiles))]


def _all_users(client):
    with rt(client).session() as s:
        return repo.all_users(s)


def ready_match(client, a: str, b: str) -> str:
    runtime = rt(client)
    with runtime.session() as s:
        lo, hi = sorted((a, b))
        mid = repo.match_id(lo, hi, TODAY)
        rec = MatchRecord.new(mid, lo, hi, NOW)
        repo.create_match(s, lo, hi, NOW, record=rec.model_dump(mode="json"), status=rec.status,
                          scores={"mutual": 0.5})
        advance_dialogues(s, runtime.deps, NOW)
    return mid


def error_code(r) -> str:
    return r.json()["error"]["code"]


# ---------------------------------------------------------------- 登录


def test_login_requires_dev_flag(tmp_path):
    c = make_client(tmp_path, dev=False)
    assert c.post("/api/auth/code", json={"phone": "13800000000"}).status_code == 503
    r = c.post("/api/auth/login", json={"phone": "13800000000", "code": "000000"})
    assert r.status_code == 503 and error_code(r) == "unavailable"


def test_login_creates_user_once_and_returns_token(client):
    assert client.post("/api/auth/code", json={"phone": "13800000000"}).status_code == 204
    first = client.post("/api/auth/login", json={"phone": "13800000000", "code": "000000"}).json()
    second = client.post("/api/auth/login", json={"phone": "13800000000", "code": "000000"}).json()
    assert first["user_id"] == second["user_id"] and first["token"] != second["token"]
    assert len(_all_users(client)) == 1
    me = client.get("/api/me", headers={"Authorization": f"Bearer {first['token']}"})
    assert me.status_code == 200 and me.json()["stage"] == "onboarding" and me.json()["pool"] == "not_ready"
    r = client.post("/api/auth/login", json={"phone": "2380000000", "code": "000000"})
    assert r.status_code == 422 and error_code(r) == "invalid"


def test_token_is_stored_only_as_hash(client):
    from matchmaker.service.tables import SessionToken
    token = client.post("/api/auth/login", json={"phone": "13800000000", "code": "000000"}).json()["token"]
    with rt(client).session() as s:
        rows = [r.token for r in s.query(SessionToken)]
    assert rows == [repo.token_hash(token)] and token not in rows


def test_wrong_code_and_rate_limits(client, clock):
    assert client.post("/api/auth/code", json={"phone": "13800000001"}).status_code == 204
    r = client.post("/api/auth/code", json={"phone": "13800000001"})
    assert r.status_code == 429 and error_code(r) == "too_many"
    clock.advance(seconds=61)
    assert client.post("/api/auth/code", json={"phone": "13800000001"}).status_code == 204
    for _ in range(5):
        r = client.post("/api/auth/login", json={"phone": "13800000001", "code": "123456"})
        assert r.status_code == 422
    r = client.post("/api/auth/login", json={"phone": "13800000001", "code": "000000"})
    assert r.status_code == 429
    clock.advance(hours=1, seconds=1)
    assert client.post("/api/auth/login", json={"phone": "13800000001", "code": "000000"}).status_code == 200


def test_every_protected_route_rejects_missing_token(client):
    def flatten(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):              # include_router 之后的路由
                yield from flatten(r.original_router.routes)
    routes = [r for r in flatten(client.app.routes) if r.path.startswith("/api/")]
    checked = 0
    for route in routes:
        if route.path in PUBLIC:
            continue
        path = route.path.replace("{match_id}", "m_x").replace("{photo_id}", "p_x")
        for method in route.methods:
            r = client.request(method, path)
            assert r.status_code == 401, (method, path, r.text)
            assert error_code(r) == "unauthorized"
            bad = client.request(method, path, headers={"Authorization": "Bearer nope"}, json={})
            assert bad.status_code in (400, 401), (method, path)
            checked += 1
    assert checked >= 17


# ---------------------------------------------------------------- 聊天、照片、档案


def test_chat_roundtrip_and_after_param(client):
    h = login(client)
    first = client.get("/api/chat", headers=h).json()["messages"]
    assert [m["role"] for m in first] == ["agent"] and first[0]["created_at"].endswith("+08:00")
    sent = client.post("/api/chat", headers=h, json={"text": "你好"}).json()["messages"]
    assert [m["role"] for m in sent] == ["user", "agent"] and sent[0]["text"] == "你好"
    after = client.get(f"/api/chat?after={first[0]['seq']}", headers=h).json()["messages"]
    assert [m["seq"] for m in after] == [m["seq"] for m in sent]
    r = client.post("/api/chat", headers=h, json={"text": "长" * 2001})
    assert r.status_code == 422 and error_code(r) == "invalid"
    assert client.post("/api/chat", headers=h, json={"txt": "x"}).status_code == 400


def test_photo_upload_limits_and_signed_link_without_auth(client):
    h = login(client)
    up = client.post("/api/photos", headers=h, files={"file": ("a.jpg", JPEG, "image/jpeg")})
    assert up.status_code == 200 and up.json()["url"].startswith(f"/api/photo/{up.json()['id']}?exp=")
    got = client.get(up.json()["url"])                                        # 不需要登录
    assert got.status_code == 200 and got.content == JPEG and got.headers["content-type"] == "image/jpeg"
    bad = client.post("/api/photos", headers=h, files={"file": ("a.gif", b"GIF89a....", "image/gif")})
    assert bad.status_code == 422
    for _ in range(2):
        client.post("/api/photos", headers=h, files={"file": ("a.jpg", JPEG, "image/jpeg")})
    r = client.post("/api/photos", headers=h, files={"file": ("a.jpg", JPEG, "image/jpeg")})
    assert r.status_code == 422 and error_code(r) == "invalid"
    assert len(client.get("/api/photos", headers=h).json()["photos"]) == 3
    assert client.delete(f"/api/photos/{up.json()['id']}", headers=h).status_code == 204
    assert client.delete(f"/api/photos/{up.json()['id']}", headers=h).status_code == 404
    other = login(client, "13800000009")
    pid = client.get("/api/photos", headers=h).json()["photos"][0]["id"]
    assert client.delete(f"/api/photos/{pid}", headers=other).status_code == 404


def test_expired_or_tampered_photo_link_is_rejected(client, clock):
    h = login(client)
    url = client.post("/api/photos", headers=h, files={"file": ("a.jpg", JPEG, "image/jpeg")}).json()["url"]
    q = parse_qs(urlparse(url).query)
    path = urlparse(url).path
    assert client.get(f"{path}?exp={q['exp'][0]}&sig={'0' * 64}").status_code == 404
    assert client.get(f"{path}?exp={int(q['exp'][0]) + 60}&sig={q['sig'][0]}").status_code == 404
    assert client.get(path).status_code == 404
    clock.advance(hours=1, minutes=1)
    assert client.get(url).status_code == 404


def test_profile_view_shape(client):
    w = woman("w1", facts={"assets_wan": {"value": 800, "visibility": "match_only", "confirmed": True}},
              preferences=[hard("p1", "height_cm", ">=", 175)], extra_facts=[extra("出差", "每月出差一周")])
    [h] = seeded(client, w)
    p = client.get("/api/profile", headers=h).json()
    assert set(p) == {"facts", "extra_facts", "preferences", "rules", "custom_checks", "texts"}
    height = next(f for f in p["facts"] if f["field"] == "height_cm")
    assert set(height) == {"field", "label", "text", "status", "visibility", "confirmed"}
    assert "165" in height["text"] and height["status"] == "known"
    assert next(f for f in p["facts"] if f["field"] == "assets_wan")["visibility"] == "match_only"
    assert p["preferences"][0]["strength"] == "hard" and "175" in p["preferences"][0]["text"]
    assert p["extra_facts"] == [{"topic": "出差", "text": "每月出差一周", "visibility": "sayable", "confirmed": True}]
    assert set(p["texts"]) == {"self_description", "ideal_partner"}


# ---------------------------------------------------------------- 配对


def test_full_flow_between_two_users_through_the_api(client, clock):
    hw, hm = seeded(client, woman("w1", nickname="小林"), man("m1", nickname="阿哲"))
    mid = ready_match(client, "w1", "m1")
    [item] = client.get("/api/matches", headers=hw).json()["matches"]
    assert (item["match_id"], item["status"], item["other_nickname"]) == (mid, "deciding", "阿哲")
    assert client.get("/api/me", headers=hw).json()["todo"] == [{"kind": "decide", "match_id": mid}]
    client.get("/api/matches", headers=hm)
    assert client.post(f"/api/matches/{mid}/decision", headers=hw, json={"decision": "yes"}).json() == \
        {"status": "waiting_other"}
    assert client.post(f"/api/matches/{mid}/decision", headers=hm, json={"decision": "yes"}).json() == \
        {"status": "availability"}
    day = str(TODAY + timedelta(days=2))
    body = {"slots": [{"date": day, "period": "afternoon"}], "districts": ["徐汇"]}
    assert client.post(f"/api/matches/{mid}/availability", headers=hw,
                       json={**body, "wechat_id": "lin_wechat"}).json()["status"] == "waiting_availability"
    assert client.post(f"/api/matches/{mid}/availability", headers=hm,
                       json={**body, "wechat_id": "zhe_wechat"}).json()["status"] == "confirm_plan"
    card = client.get(f"/api/matches/{mid}", headers=hw).json()
    assert card["plan"] == {"date": day, "period": "afternoon", "district": "徐汇", "self_arranged": False}
    assert card["wechat"] is None
    client.post(f"/api/matches/{mid}/plan", headers=hw, json={"accept": True})
    assert client.post(f"/api/matches/{mid}/plan", headers=hm, json={"accept": True}).json()["status"] == "arranged"
    assert client.get(f"/api/matches/{mid}", headers=hw).json()["wechat"] == "zhe_wechat"
    clock.set(NOW + timedelta(days=3))
    with rt(client).session() as s:
        rt(client).matches.process_due(s, clock.now())
    assert client.get("/api/me", headers=hw).json()["todo"] == [{"kind": "feedback", "match_id": mid}]
    fb = {"met": "yes", "meet_again": True, "as_described": True}
    assert client.post(f"/api/matches/{mid}/feedback", headers=hw, json=fb).json()["status"] == "arranged"
    assert client.post(f"/api/matches/{mid}/feedback", headers=hm, json=fb).json()["status"] == "ended"
    final = client.get(f"/api/matches/{mid}", headers=hw).json()
    assert final["status"] == "ended" and final["result_text"] and final["transcript"] == []


def test_wrong_state_returns_409_and_other_users_match_returns_404(client):
    hw, hm, hx = seeded(client, woman("w1"), man("m1"), woman("w2"))
    mid = ready_match(client, "w1", "m1")
    client.get("/api/matches", headers=hw)
    r = client.post(f"/api/matches/{mid}/plan", headers=hw, json={"accept": True})
    assert r.status_code == 409 and error_code(r) == "not_your_turn"
    assert client.get(f"/api/matches/{mid}", headers=hx).status_code == 404
    r = client.post(f"/api/matches/{mid}/decision", headers=hx, json={"decision": "yes"})
    assert r.status_code == 404 and error_code(r) == "not_found"
    assert client.post(f"/api/matches/{mid}/decision", headers=hw, json={"decision": "maybe"}).status_code == 400


def test_blocked_user_gets_403(client):
    [h] = seeded(client, woman("w1"))
    with rt(client).session() as s:
        repo.get_user(s, "w1").status = "blocked"
    me = client.get("/api/me", headers=h)
    assert me.status_code == 200 and me.json()["stage"] == "blocked"
    for method, path in [("GET", "/api/chat"), ("GET", "/api/matches"), ("GET", "/api/profile"),
                         ("POST", "/api/me/pause")]:
        r = client.request(method, path, headers=h)
        assert r.status_code == 403 and error_code(r) == "blocked", path


def test_delete_me_invalidates_token(client):
    hw, hm = seeded(client, woman("w1"), man("m1"))
    mid = ready_match(client, "w1", "m1")
    client.get("/api/matches", headers=hw)
    client.get("/api/matches", headers=hm)
    assert client.delete("/api/me", headers=hw).status_code == 204
    assert client.get("/api/me", headers=hw).status_code == 401
    [item] = client.get("/api/matches", headers=hm).json()["matches"]
    assert item["match_id"] == mid and item["result_text"] == "这次没有匹配成功"
    again = login(client, "13900000000")                                      # 同一手机号重新注册是新账号
    assert client.get("/api/me", headers=again).json()["user_id"] != "w1"


def test_pause_and_resume_return_me(client):
    [h] = seeded(client, woman("w1"))
    assert client.post("/api/me/pause", headers=h).json()["stage"] == "paused"
    assert client.post("/api/me/resume", headers=h).json()["stage"] == "in_pool"


def test_error_body_shape_matches_contract(client):
    r = client.get("/api/me")
    assert r.status_code == 401 and set(r.json()) == {"error"} and set(r.json()["error"]) == {"code", "message"}
    r = client.get("/api/nope")
    assert r.status_code == 404 and error_code(r) == "not_found"
    r = client.post("/api/auth/login", json={"phone": 1})
    assert r.status_code == 400 and error_code(r) == "bad_request"


def test_meta_lists_shanghai_districts(client):
    meta = client.get("/api/meta").json()
    assert "徐汇" in meta["districts"] and "黄浦" in meta["districts"] and len(meta["districts"]) == 16
    assert meta["periods"] == [{"key": "morning", "label": "上午"}, {"key": "afternoon", "label": "下午"},
                               {"key": "evening", "label": "晚上"}]
    assert meta["max_photos"] == 3
