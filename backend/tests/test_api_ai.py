"""interfaces §4.1、§4.8、§6.3、§6.6、§6.7：Hub 以 AIRunner 執行 AI 請求（以 FakeAI 注入，不連網）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.ai.fake import FakeAI
from backend.config import Settings, get_settings
from backend.tests.test_api_ws import Player, play_bridge_ws

main = pytest.importorskip("backend.main")

CONTENT = {f"p{i}": f"概念一的第 {i} 條重點內容" for i in range(1, 4)}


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


@pytest.fixture
def players():
    made = []

    def make(client, name):
        p = Player(client, name)
        made.append(p)
        return p

    yield make
    for p in made:
        p.close()


def start_1v1(client, players):
    a, b = players(client, "alice"), players(client, "bob")
    code = a.w.request("CREATE_ROOM", {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})["code"]
    b.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    a.w.request("START_GAME")
    return a, b


def content_text(name, pid):
    return CONTENT[pid]


def steps_seen(p):
    return [m["payload"]["step"] for m in p.w.all if m["type"] == "STEP"]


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
# bridge end to end over WebSocket
# ======================================================================

def test_ai_mode_reveals_without_mark(make_client, players):
    fake = FakeAI()
    client = make_client(ai="fake", ai_backend=fake)
    a, b = start_1v1(client, players)
    info = play_bridge_ws([(a, "A"), (b, "B")], manual=False, point_text=content_text)
    for p in (a, b):
        assert "MARK_REQUEST" not in p.w.types()
        assert "MARK" not in steps_seen(p)
        assert info[p.name]["score"]["xp"] > 0
    kinds = {k for k, _ in fake.calls}
    assert {"verify_bridge", "judge_question"} <= kinds
    assert "generate_fog" not in kinds
    for _, data in fake.calls:
        for s in data.get("stones", []):
            assert "author" not in s


def test_ai_failure_falls_back_to_mark(make_client, players):
    backend = Router(FakeAI(), verify_bridge=FakeAI(fail_times=3))
    client = make_client(ai="fake", ai_backend=backend)
    a, b = start_1v1(client, players)
    play_bridge_ws([(a, "A"), (b, "B")], manual=True, point_text=content_text)
    for p in (a, b):
        assert "MARK_REQUEST" in p.w.types()
        st = [m["payload"] for m in p.w.all if m["type"] == "AI_STATUS" and m["payload"]["kind"] == "verify_bridge"]
        assert any(x["state"] == "fallback" for x in st)
        assert {x["attempt"] for x in st if x["state"] == "retrying"} == {2, 3}


def test_fake_setting_without_injection(make_client, players):
    client = make_client(ai="fake")
    a, b = start_1v1(client, players)
    play_bridge_ws([(a, "A"), (b, "B")], manual=False, point_text=content_text)
    for p in (a, b):
        assert "MARK_REQUEST" not in p.w.types()


def test_ai_off_uses_manual_mark(make_client, players):
    client = make_client(ai="off")
    a, b = start_1v1(client, players)
    play_bridge_ws([(a, "A"), (b, "B")], manual=True)
    for p in (a, b):
        assert "MARK" in steps_seen(p)
        assert "AI_STATUS" not in p.w.types()


def test_solo_ai_mode(make_client, players):
    fake = FakeAI()
    client = make_client(ai="fake", ai_backend=fake)
    alice = players(client, "alice")
    alice.w.request("CREATE_ROOM", {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]})
    info = play_bridge_ws([(alice, "A")], manual=False, point_text=content_text)
    assert "MARK" not in steps_seen(alice)
    vb = [d for k, d in fake.calls if k == "verify_bridge"]
    assert vb
    # spec §6.3-5：verify_bridge 只含真人的石頭（學徒的錯句不送 AI）
    wrong = "錯誤一"
    assert all(s["text"] != wrong for s in vb[-1]["stones"])
    assert {s["stone_id"] for s in vb[-1]["stones"]} == info["alice"]["mine"]


# ======================================================================
# daily over WebSocket with AI
# ======================================================================

def test_daily_ai_gives_recall_result_directly(make_client, players):
    fake = FakeAI()
    client = make_client(ai="fake", ai_backend=fake)
    alice = players(client, "alice")
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    items = alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")["payload"]["items"]
    assert items
    for it in items:
        alice.w.request("RECALL", {"item_id": it["item_id"], "text": "我記得是這樣的"})
        r = alice.w.wait(lambda m: m["type"] == "RECALL_RESULT" and m["payload"]["item_id"] == it["item_id"])
        assert r["payload"]["verdict"] == "ok" and r["payload"]["points"] == 2
    assert "RECALL_CHECK" not in alice.w.types()
    alice.w.step("SUMMARY")
    sc = alice.w.wait(lambda m: m["type"] == "SCORE_REPORT" and "grid" in m["payload"])["payload"]
    assert sc["xp"] == 2 * len(items)
    assert [k for k, _ in fake.calls].count("verify_repair") == len(items)


def test_daily_ai_failure_falls_back_to_recall_check(make_client, players):
    backend = Router(FakeAI(), verify_repair=FakeAI(fatal=True, fail_times=99))
    client = make_client(ai="fake", ai_backend=backend)
    alice = players(client, "alice")
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    items = alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")["payload"]["items"]
    first = items[0]["item_id"]
    alice.w.request("RECALL", {"item_id": first, "text": "我記得是這樣的"})
    chk = alice.w.wait(lambda m: m["type"] == "RECALL_CHECK" and m["payload"]["item_id"] == first)
    assert {"name", "content", "source"} <= set(chk["payload"]["answer"])
    alice.w.request("RECALL_MARK", {"item_id": first, "verdict": "partial"})
    r = alice.w.wait(lambda m: m["type"] == "RECALL_RESULT" and m["payload"]["item_id"] == first)
    assert r["payload"]["verdict"] == "partial" and r["payload"]["points"] == 1
