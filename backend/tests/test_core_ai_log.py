"""G01 W2b R7：AI 結果的日誌（SPEC-AI §1.1「日誌」列；AC-AI-05）。

Hub 只在遊戲接受結果時記 AI_RESULT；遊戲驗證不過（on_ai_result 走備案）時記一筆
AI_FALLBACK {reject_reason: "validation"}，不記 AI_RESULT。契約：BaseGame.take_ai_log()。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.ai.fake import FakeAI, default_output
from backend.game.base import AILogEntry, BaseGame
from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
PACKS = Path(__file__).resolve().parents[2] / "content" / "packs"


def two_wrong(data):
    r = default_output("generate_fog", data)
    m = data["misconceptions"][0]
    r["sentences"][0] = {"text": "第二個錯句", "is_error": True, "misconception": m["id"]}
    return r


@pytest.fixture
async def make(tmp_path):
    made = []

    async def build(ai):
        clock = FakeClock()
        hub = main.Hub(settings(tmp_path, PACKS), ai_backend=ai, mono_clock=clock, sleep_until=clock.sleep_until)
        await hub.db.init()
        h = Harness(hub, clock)
        made.append(hub)
        return h
    yield build
    for hub in made:
        await hub.shutdown()


async def open_island(h):
    await h.connect("alice")
    r = await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4})
    assert r["type"] == "RESULT", r
    room = h.room("alice")
    for _ in range(200):                                   # 等背景的 AI 任務跑完
        if not h.hub.ai_tasks:
            break
        await asyncio.sleep(0.005)
    assert not h.hub.ai_tasks
    return room


async def ai_events(h, room):
    return [e for e in await h.hub.db.events(room.session_id) if e["type"] in ("AI_RESULT", "AI_FALLBACK")]


async def test_ac_ai_05_rejected_fog_logs_one_validation_fallback_and_no_result(make):
    ai = FakeAI({"generate_fog": two_wrong})
    h = await make(ai)
    room = await open_island(h)
    fog_calls = [k for k, _ in ai.calls if k == "generate_fog"]
    assert fog_calls
    assert room.game.ai_fogs == {}                          # 不合格：一段都不收
    evs = await ai_events(h, room)
    assert [e["type"] for e in evs].count("AI_RESULT") == 0
    fallbacks = [e["payload"] for e in evs if e["type"] == "AI_FALLBACK"]
    assert len(fallbacks) == len(fog_calls)
    assert all(f["reject_reason"] == "validation" and f["kind"] == "generate_fog" for f in fallbacks)
    assert len({f["request_id"] for f in fallbacks}) == len(fallbacks)   # 每個請求恰好一筆
    assert all(f.get("result") is None for f in fallbacks)


async def test_accepted_fog_logs_ai_result_only(make):
    ai = FakeAI()
    h = await make(ai)
    room = await open_island(h)
    assert room.game.ai_fogs
    evs = await ai_events(h, room)
    assert evs and all(e["type"] == "AI_RESULT" for e in evs)
    assert all(e["payload"]["result"] is not None for e in evs)


# ---------------------------------------------------------------- 契約（base.py）

class Stub(BaseGame):
    mode = "stub"

    def __init__(self):
        super().__init__({"A": ["alice"]}, "alice")
        self.ok = True

    def _apply_ai(self, rid, kind, meta, result):
        return [] if self.ok else None


def test_take_ai_log_reports_accepted_rejected_and_ignores_unknown():
    g = Stub()
    a = g._request("verify_repair", {"items": []}, {})
    b = g._request("verify_repair", {"items": []}, {})
    g.on_ai_result(a, {"x": 1})
    g.ok = False
    g.on_ai_result(b, {"x": 2})
    g.on_ai_result("nope", {"x": 3})
    assert g.take_ai_log() == [AILogEntry(a, "verify_repair", "accepted", {"x": 1}),
                               AILogEntry(b, "verify_repair", "rejected", None)]
    assert g.take_ai_log() == []


def test_deferred_result_is_logged_when_applied():
    g = Stub()
    a = g._request("verify_repair", {"items": []}, {})
    g.paused = True
    g.on_ai_result(a, {"x": 1})
    assert g.take_ai_log() == []
    g.paused = False
    g._apply_deferred()
    assert g.take_ai_log() == [AILogEntry(a, "verify_repair", "accepted", {"x": 1})]
