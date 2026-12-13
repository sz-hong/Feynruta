"""防濫用與注入防護（specs/deployment.md「資安」）：限流、AI 額度、輸入限制、token 期限、訊框大小。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.ai.fake import FakeAI
from backend.auth.tokens import TokenStore
from backend.config import PRODUCTION_LIMITS, Settings, get_settings
from backend.security import AIBudget, RateLimiter, client_ip
from backend.tests.test_api_ai import CONTENT, VILLAGER
from backend.tests.test_api_ws import Player, auth, send
from shared.protocol import MAX_FRAME_BYTES

main = pytest.importorskip("backend.main")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ======================================================================
# 純邏輯
# ======================================================================

def test_rate_limiter_burst_then_refill():
    clock = Clock()
    rl = RateLimiter(rate=1, burst=3, clock=clock)
    assert [rl.allow("a") for _ in range(4)] == [True, True, True, False]
    assert rl.allow("b")                                   # 不同 key 各自計算
    assert rl.retry_after("a") == pytest.approx(1.0)
    clock.t += 1
    assert rl.allow("a") and not rl.allow("a")


def test_rate_limiter_per_and_zero_means_unlimited():
    assert RateLimiter.per(0, 60) is None
    rl = RateLimiter.per(5, 60)
    assert rl.burst == 5 and rl.rate == pytest.approx(5 / 60)


def test_rate_limiter_prunes_keys():
    clock = Clock()
    rl = RateLimiter(rate=1, burst=1, clock=clock, max_keys=10)
    for i in range(10):
        rl.allow(f"k{i}")
    clock.t += 5                                           # 全部都補滿了：可以丟掉
    rl.allow("new")
    assert len(rl._buckets) <= 10


def test_ai_budget_per_user_and_global():
    clock = Clock()
    b = AIBudget(per_user_hour=2, global_hour=3, clock=clock)
    assert b.allow("alice") and b.allow("alice")
    assert not b.allow("alice")                            # 個人額度用完
    assert b.allow("bob")                                  # 別人不受影響
    assert not b.allow("carol") and not b.allow(None)      # 全站額度用完
    assert b.denied == 3
    clock.t += 3600
    assert b.allow("alice")


def test_ai_budget_zero_is_unlimited():
    b = AIBudget(0, 0)
    assert all(b.allow("alice") for _ in range(1000))


def test_token_ttl():
    clock = Clock()
    ts = TokenStore(ttl=60, clock=clock)
    token, _ = ts.issue("alice")
    assert ts.user_for(token) == "alice"
    clock.t += 61
    assert ts.user_for(token) is None
    assert ts.user_for(token) is None
    assert TokenStore().user_for(TokenStore().issue("x")[0]) is None    # 不同 store 不通用


def test_client_ip_uses_configured_header_only():
    headers = {"x-forwarded-for": "6.6.6.6", "true-client-ip": "1.2.3.4"}
    assert client_ip(headers, "10.0.0.1", "") == "10.0.0.1"           # 沒設定：不信任任何標頭
    assert client_ip(headers, "10.0.0.1", "true-client-ip") == "1.2.3.4"
    assert client_ip({}, "10.0.0.1", "true-client-ip") == "10.0.0.1"


def test_production_settings_turn_limits_on(monkeypatch):
    for k in list(PRODUCTION_LIMITS) + ["client_ip_header"]:
        monkeypatch.delenv("FEYNRUTA_" + k.upper(), raising=False)
    s = get_settings()
    assert all(getattr(s, k) == v and v > 0 for k, v in PRODUCTION_LIMITS.items())
    monkeypatch.setenv("FEYNRUTA_AI_PER_USER_HOUR", "0")
    monkeypatch.setenv("FEYNRUTA_WS_MSGS_PER_SEC", "5.5")
    monkeypatch.setenv("FEYNRUTA_CLIENT_IP_HEADER", "True-Client-IP")
    s = get_settings()
    assert s.ai_per_user_hour == 0 and s.ws_msgs_per_sec == 5.5 and s.client_ip_header == "True-Client-IP"
    assert Settings().login_per_min == 0                   # 測試直接建 Settings：預設不限


# ======================================================================
# REST
# ======================================================================

@pytest.fixture
def make_client(tmp_path, packs_dir):
    clients = []

    def make(ai_backend=None, **kw):
        s = Settings(db_path=str(tmp_path / f"sec{len(clients)}.db"), packs_dir=str(packs_dir), **kw)
        c = TestClient(main.create_app(s, ai_backend=ai_backend))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def reg(c, name, password="password123", headers=None):
    return c.post("/auth/register", json={"username": name, "password": password}, headers=headers or {})


def login(c, name, password="password123", headers=None):
    return c.post("/auth/login", json={"username": name, "password": password}, headers=headers or {})


def test_healthz(make_client):
    assert make_client().get("/healthz").json() == {"ok": True}


@pytest.mark.parametrize("name", ["<script>", "a b c", "bob\"", "x'y--", "ab", "a" * 21, "名字<b>"])
def test_username_must_be_plain(make_client, name):
    r = reg(make_client(), name)
    assert r.status_code == 422 and r.json()["code"] == "INVALID_MESSAGE"


@pytest.mark.parametrize("name", ["alice", "Bob_2", "小明同學", "sea-dog"])
def test_username_allows_letters_digits_cjk(make_client, name):
    assert reg(make_client(), name).status_code == 201


def test_password_length_is_capped(make_client):
    c = make_client()
    assert reg(c, "alice", "x" * 129).status_code == 422
    assert reg(c, "alice", "x" * 128).status_code == 201
    assert login(c, "alice", "x" * 10_000).status_code == 422          # 不會拿超長字串去跑 PBKDF2


def test_body_too_large_is_rejected(make_client):
    r = make_client().post("/auth/login", content=b"{" + b" " * (20 * 1024) + b"}",
                           headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_sql_injection_username_is_harmless(make_client):
    c = make_client()
    reg(c, "alice")
    r = login(c, "alice' OR '1'='1")
    assert r.status_code == 401 and r.json()["code"] == "BAD_CREDENTIALS"
    assert login(c, "alice").status_code == 200


def test_register_rate_limit_per_ip(make_client):
    c = make_client(register_per_hour=2, client_ip_header="true-client-ip")
    one, two = {"true-client-ip": "1.1.1.1"}, {"true-client-ip": "2.2.2.2"}
    assert reg(c, "aaa1", headers=one).status_code == 201
    assert reg(c, "aaa2", headers=one).status_code == 201
    r = reg(c, "aaa3", headers=one)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"
    assert reg(c, "aaa4", headers=two).status_code == 201             # 別的 IP 不受影響


def test_register_global_cap(make_client):
    c = make_client(register_global_hour=1)
    assert reg(c, "aaa1").status_code == 201
    assert reg(c, "aaa2").status_code == 429


def test_login_rate_limit_per_ip(make_client):
    c = make_client(login_per_min=3)
    reg(c, "alice")
    assert [login(c, "alice").status_code for _ in range(4)] == [200, 200, 200, 429]


def test_failed_logins_lock_the_account_not_others(make_client):
    c = make_client(login_fail_per_user=3)
    reg(c, "alice")
    reg(c, "bob")
    assert [login(c, "alice", "wrong-pass").status_code for _ in range(3)] == [401, 401, 401]
    r = login(c, "alice")                                  # 猜錯太多次：連正確密碼也先擋
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"
    assert login(c, "ALICE", "wrong-pass").status_code == 429          # 大小寫不同也算同一個
    assert login(c, "bob").status_code == 200


# ======================================================================
# WebSocket
# ======================================================================

def test_oversized_frame_is_rejected(make_client):
    c = make_client()
    p = Player(c, "alice")
    try:
        p.w.ws.send_text(json.dumps({"type": "EXP_CHAT", "req_id": 9, "payload": {"text": "x" * MAX_FRAME_BYTES}}))
        err = p.w.wait(lambda m: m["type"] == "ERROR")["payload"]
        assert err["code"] == "INVALID_MESSAGE" and "too large" in err["message"]
        assert p.w.request("LIST_ROOMS", {}) is not None                  # 連線還在
    finally:
        p.close()


def test_oversized_auth_frame_closes(make_client):
    c = make_client()
    with c.websocket_connect("/ws") as ws:
        ws.send_text("[" + " " * MAX_FRAME_BYTES + "]")
        with pytest.raises(Exception):
            ws.receive_json()


def test_ws_message_rate_limit(make_client):
    c = make_client(ws_msgs_per_sec=5)
    p = Player(c, "alice")
    try:
        for i in range(30):
            send(p.w.ws, "LIST_ROOMS", {}, req_id=100 + i)
        replies = [p.w.wait(lambda m, i=i: m.get("req_id") == 100 + i) for i in range(30)]
        codes = [m["payload"].get("code") if m["type"] == "ERROR" else "OK" for m in replies]
        assert codes[:10] == ["OK"] * 10 and "RATE_LIMITED" in codes
    finally:
        p.close()


def test_ws_flood_disconnects(make_client):
    c = make_client(ws_msgs_per_sec=1)
    p = Player(c, "alice")
    try:
        for _ in range(main.WS_DROP_LIMIT + 5):            # 移動不回錯誤，被丟掉的夠多就斷線
            send(p.w.ws, "BOAT_MOVE", {"x": 0, "z": 0, "heading": 0})
        with pytest.raises(Exception):
            for _ in range(10):
                p.w.ws.receive_json()
    finally:
        p.close()


def test_ai_budget_exhausted_falls_back_to_auto_judge(make_client):
    fake = FakeAI()
    c = make_client(ai="fake", ai_per_user_hour=0, ai_global_hour=1, ai_backend=fake)
    p = Player(c, "alice")
    try:
        c.app.state.hub.ai_budget.all.allow("*")            # 先把全站額度用完
        p.w.request("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 1})
        w = p.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
        e = next(x for x in w["encounters"] if x["encounter_id"] == VILLAGER)
        send(p.w.ws, "EXP_MOVE", {"x": e["x"], "z": e["z"] + 1, "heading": 0})
        p.w.request("EXP_INTERACT", {"encounter_id": VILLAGER})
        p.w.request("EXP_ANSWER", {"encounter_id": VILLAGER, "level": 2, "answer": CONTENT["p1"]})
        out = p.w.wait(lambda m: m["type"] == "EXP_RESULT")["payload"]
        assert out["detail"]["judge"] == "auto" and fake.calls == []      # 沒有呼叫 AI
    finally:
        p.close()


def test_ai_budget_counts_the_player_who_triggered(make_client):
    fake = FakeAI()
    c = make_client(ai="fake", ai_per_user_hour=10, ai_backend=fake)
    p = Player(c, "alice")
    try:
        p.w.request("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 1})
        w = p.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
        e = next(x for x in w["encounters"] if x["encounter_id"] == VILLAGER)
        send(p.w.ws, "EXP_MOVE", {"x": e["x"], "z": e["z"] + 1, "heading": 0})
        p.w.request("EXP_INTERACT", {"encounter_id": VILLAGER})
        p.w.request("EXP_ANSWER", {"encounter_id": VILLAGER, "level": 2, "answer": CONTENT["p1"]})
        p.w.wait(lambda m: m["type"] == "EXP_RESULT")
        fogs = len(w["zones"])                    # 開島時每個區域一則 generate_fog，也算在開島的人身上
        assert [k for k, _ in fake.calls].count("verify_repair") == 1 and len(fake.calls) == 1 + fogs
        assert c.app.state.hub.ai_budget.user.retry_after("alice") == 0      # 還有額度
        assert c.app.state.hub.ai_budget.user._buckets["alice"][0] == pytest.approx(10 - 1 - fogs, abs=0.01)
    finally:
        p.close()


def test_expired_token_cannot_open_ws(make_client):
    c = make_client(token_ttl_sec=60)
    hub = c.app.state.hub
    reg(c, "alice")
    token = login(c, "alice").json()["token"]
    hub.tokens.clock = lambda: 10 ** 9                      # 一下子過了很久
    with c.websocket_connect("/ws") as ws:
        m = auth(ws, token)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "UNAUTHORIZED"
