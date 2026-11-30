"""interfaces §4.1、§4.8：Hub 以 AIRunner 執行 AI 請求（以 FakeAI 注入，不連網）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.ai.fake import FakeAI
from backend.config import Settings, get_settings
from backend.tests.test_api_ws import auth, recv, send, token_for

main = pytest.importorskip("backend.main")


class WS:
    """記錄所有收到的訊息；wait() 取出第一則尚未取用且符合條件的訊息。"""

    def __init__(self, ws, name):
        self.ws = ws
        self.name = name
        self.all: list[dict] = []
        self.used: set[int] = set()
        self.req = 100

    def wait(self, pred, limit=300):
        i = 0
        while True:
            while i < len(self.all):
                if i not in self.used and pred(self.all[i]):
                    self.used.add(i)
                    return self.all[i]
                i += 1
            if len(self.all) >= limit:
                pytest.fail(f"{self.name}: not found; saw {[m.get('type') for m in self.all]}")
            self.all.append(recv(self.ws))

    def request(self, mtype, payload=None):
        self.req += 1
        rid = self.req
        send(self.ws, mtype, payload, req_id=rid)
        m = self.wait(lambda m: m.get("req_id") == rid)
        assert m["type"] == "RESULT", (mtype, m)
        return m["payload"]

    def step(self, name):
        return self.wait(lambda m: m["type"] == "STEP" and m["payload"]["step"] == name)

    def types(self):
        return [m["type"] for m in self.all]


class Router:
    """AIBackend：依 kind 交給不同的 FakeAI。"""

    def __init__(self, default, **per_kind):
        self.default = default
        self.per_kind = per_kind

    async def call(self, kind, data, timeout):
        return await self.per_kind.get(kind, self.default).call(kind, data, timeout)


@pytest.fixture
def make_client(tmp_path, packs_dir):
    clients = []

    def make(ai="fake", ai_backend=None):
        s = Settings(db_path=str(tmp_path / "ai.db"), packs_dir=str(packs_dir), ai=ai)
        app = main.create_app(s, ai_backend=ai_backend) if ai_backend is not None else main.create_app(s)
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def play_to_discuss_end(client):
    """1v1 走到 DISCUSS 結束（兩人都送出 final 插旗）。回傳 (alice, bob, contexts)。"""
    ta, tb = token_for(client, "alice"), token_for(client, "bob")
    cma = client.websocket_connect("/ws")
    cmb = client.websocket_connect("/ws")
    wa_raw, wb_raw = cma.__enter__(), cmb.__enter__()
    auth(wa_raw, ta)
    auth(wb_raw, tb)
    a, b = WS(wa_raw, "alice"), WS(wb_raw, "bob")
    code = a.request("CREATE_ROOM", {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})["code"]
    b.request("JOIN_ROOM", {"code": code, "team": "B"})
    a.request("START_GAME")
    for w in (a, b):
        w.wait(lambda m: m["type"] == "GAME_START")
        w.step("BET")
    pts = {}
    cid = None
    for w in (a, b):
        asg = w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
        cid = asg["concept_id"]
        pts[w.name] = [p["point_id"] for p in asg["points"]]
    for w in (a, b):
        w.request("BET", {"concept_id": cid, "stage": "pre",
                          "bets": [{"point_id": p, "level": 2} for p in pts[w.name]]})
    for w in (a, b):
        w.step("EXPLAIN")
    for w in (a, b):
        w.request("SUBMIT_STONES", {"concept_id": cid,
                                    "stones": [{"kind": "text", "text": f"{w.name}說概念一的第 1 條重點內容"},
                                               {"kind": "text", "text": f"{w.name}說概念一的第 2 條重點內容"}],
                                    "chain": "因為重點一所以重點二"})
    bridges = {}
    for w in (a, b):
        bridges[w.name] = w.wait(lambda m: m["type"] == "STONES_REVEALED")["payload"]["bridges"]
        w.step("QA")
    asked = {}
    for w, opp in ((a, "B"), (b, "A")):
        target = next(s for s in bridges[w.name][opp] if not s["chain"])["stone_id"]
        q1 = w.request("ASK", {"concept_id": cid, "target_stone_id": target, "card": "must",
                               "text": "請問這一句的意思是什麼呢？"})["question_id"]
        q2 = w.request("ASK", {"concept_id": cid, "target_stone_id": target, "card": "cause",
                               "text": "為什麼會這樣呢？請說明原因"})["question_id"]
        asked[w.name] = [q1, q2]
    for answerer, asker in ((b, "alice"), (a, "bob")):
        for qid in asked[asker]:
            answerer.request("ANSWER", {"question_id": qid, "text": "因為入射角度不同"})
    for w in (a, b):
        w.step("REBET")
    for w in (a, b):
        w.request("BET", {"concept_id": cid, "stage": "post",
                          "bets": [{"point_id": p, "level": 2} for p in pts[w.name]]})
    for w in (a, b):
        w.step("FLAG")
    for w in (a, b):
        fog = w.wait(lambda m: m["type"] == "FOG")["payload"]
        w.request("PLACE_FLAGS", {"concept_id": cid, "final": False, "opponent_stone_id": None,
                                  "fog_sentence_id": fog.get("marked_sentence_id"), "fog_reason": {"choice": 0}})
    for w in (a, b):
        w.step("DISCUSS")
    for w in (a, b):
        w.request("PLACE_FLAGS", {"concept_id": cid, "final": True, "opponent_stone_id": None})
    return a, b, (cma, cmb)


def close(ctxs):
    for c in ctxs:
        try:
            c.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


# ======================================================================
# settings
# ======================================================================

def test_settings_ai_defaults():
    s = Settings()
    assert s.ai == "off"
    assert s.ai_model == "claude-opus-5-5"


def test_get_settings_ai_env(monkeypatch):
    monkeypatch.delenv("FEYNRUTA_AI", raising=False)
    monkeypatch.delenv("FEYNRUTA_AI_MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert get_settings().ai == "off"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    assert get_settings().ai == "claude"
    monkeypatch.setenv("FEYNRUTA_AI", "fake")
    assert get_settings().ai == "fake"
    monkeypatch.setenv("FEYNRUTA_AI_MODEL", "claude-sonnet-5-5")
    assert get_settings().ai_model == "claude-sonnet-5-5"


# ======================================================================
# end to end over WebSocket
# ======================================================================

def test_ai_mode_reaches_reveal_without_mark(make_client):
    fake = FakeAI()
    client = make_client(ai="fake", ai_backend=fake)
    a, b, ctxs = play_to_discuss_end(client)
    try:
        for w in (a, b):
            w.wait(lambda m: m["type"] == "REVEAL")
            w.step("INTERLEAVE")
            assert "MARK_REQUEST" not in w.types()
            assert not any(m["type"] == "STEP" and m["payload"]["step"] == "MARK" for m in w.all)
        kinds = {k for k, _ in fake.calls}
        assert "verify_bridge" in kinds
        assert "generate_fog" in kinds
        assert "judge_question" in kinds
        # 不傳作者給 AI（石頭文字由測試寫入、含名字，所以只檢查沒有 author 欄位）
        for _, data in fake.calls:
            for s in data.get("stones", []):
                assert "author" not in s
    finally:
        close(ctxs)


def test_ai_failure_falls_back_to_mark(make_client):
    backend = Router(FakeAI(), verify_bridge=FakeAI(fail_times=3))
    client = make_client(ai="fake", ai_backend=backend)
    a, b, ctxs = play_to_discuss_end(client)
    try:
        for w in (a, b):
            w.wait(lambda m: m["type"] == "MARK_REQUEST")
            w.step("MARK")
            st = [m["payload"] for m in w.all if m["type"] == "AI_STATUS" and m["payload"]["kind"] == "verify_bridge"]
            assert any(p["state"] == "fallback" for p in st)
            assert {p["attempt"] for p in st if p["state"] == "retrying"} == {2, 3}
            assert "REVEAL" not in w.types()
    finally:
        close(ctxs)


def test_fake_setting_without_injection(make_client):
    client = make_client(ai="fake")
    a, b, ctxs = play_to_discuss_end(client)
    try:
        for w in (a, b):
            w.wait(lambda m: m["type"] == "REVEAL")
            assert "MARK_REQUEST" not in w.types()
    finally:
        close(ctxs)


def test_ai_off_uses_manual_mark(make_client):
    client = make_client(ai="off")
    a, b, ctxs = play_to_discuss_end(client)
    try:
        for w in (a, b):
            w.wait(lambda m: m["type"] == "MARK_REQUEST")
            w.step("MARK")
            assert "AI_STATUS" not in w.types()
    finally:
        close(ctxs)
