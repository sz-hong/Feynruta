"""interfaces §4.1、§4.8、§6.3、§6.6、§6.7：Hub 以 AIRunner 執行 AI 請求（以 FakeAI 注入，不連網）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.ai.fake import FakeAI
from backend.config import Settings, get_settings
from backend.tests.test_api_ws import Player, send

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


VILLAGER = "z0-villager-0"


def talk(client, players, name="alice"):
    """登上探險島，走到村民旁邊，押 2 用自己的話解釋；回傳 (玩家, EXP_ANSWER 的回覆)。"""
    p = players(client, name)
    p.w.request("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 1})
    w = p.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
    e = next(x for x in w["encounters"] if x["encounter_id"] == VILLAGER)
    send(p.w.ws, "EXP_MOVE", {"x": e["x"], "z": e["z"] + 1, "heading": 0})
    p.w.request("EXP_INTERACT", {"encounter_id": VILLAGER})
    return p, p.w.request("EXP_ANSWER", {"encounter_id": VILLAGER, "level": 2, "answer": CONTENT["p1"]})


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
# expedition（講）over WebSocket（specs/expedition.md §8）
# ======================================================================

def test_ai_mode_judges_talk_without_self_mark(make_client, players):
    fake = FakeAI()
    client = make_client(ai="fake", ai_backend=fake)
    alice, res = talk(client, players)
    assert res == {"pending": "ai"}
    out = alice.w.wait(lambda m: m["type"] == "EXP_RESULT")["payload"]
    assert out["encounter_id"] == VILLAGER and out["verdict"] == "ok" and out["lights"] == 2 and out["completed"]
    kinds = [k for k, _ in fake.calls]
    assert kinds == ["verify_repair"]
    item = fake.calls[0][1]["items"][0]
    assert item["point_id"] == "p1" and item["text"] == CONTENT["p1"] and "alice" not in str(fake.calls[0][1])


def test_ai_failure_falls_back_to_self_check(make_client, players):
    backend = Router(FakeAI(), verify_repair=FakeAI(fail_times=3))
    client = make_client(ai="fake", ai_backend=backend)
    alice, res = talk(client, players)
    assert res == {"pending": "ai"}
    out = alice.w.wait(lambda m: m["type"] == "EXP_RESULT")["payload"]
    assert out["encounter_id"] == VILLAGER and {"name", "content", "source"} <= set(out["check"])
    st = [m["payload"] for m in alice.w.all if m["type"] == "AI_STATUS" and m["payload"]["kind"] == "verify_repair"]
    assert any(x["state"] == "fallback" for x in st)
    assert {x["attempt"] for x in st if x["state"] == "retrying"} == {2, 3}
    done = alice.w.request("EXP_SELF_MARK", {"encounter_id": VILLAGER, "verdict": "partial"})["result"]
    assert done["verdict"] == "partial" and done["lights"] == 1


def test_fake_setting_without_injection(make_client, players):
    client = make_client(ai="fake")
    alice, res = talk(client, players)
    assert res == {"pending": "ai"}
    assert alice.w.wait(lambda m: m["type"] == "EXP_RESULT")["payload"]["verdict"] == "ok"


def test_ai_off_uses_answer_card(make_client, players):
    client = make_client(ai="off")
    alice, res = talk(client, players)
    assert res["check"]["content"] == CONTENT["p1"]
    assert "AI_STATUS" not in alice.w.types()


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
