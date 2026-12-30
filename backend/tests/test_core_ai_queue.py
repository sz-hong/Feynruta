"""G01：AI 背景任務上限、排隊逾時、淘汰、房間銷毀取消與 AI_STATUS 收件人（SPEC-EXP-SYNC §10、ai.md §8.4、§9.1）。"""
from __future__ import annotations

import asyncio

import pytest

from backend.game.base import BaseGame
from backend.game.lobby import Room
from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import Step

main = pytest.importorskip("backend.main")
VERIFY, FOG = "verify_repair", "generate_fog"


class GateAI:
    """call() 一直等到 gate 打開；fail_first 次先丟可重試錯誤。"""

    def __init__(self, fail_first: int = 0) -> None:
        self.gate = asyncio.Event()
        self.calls: list[str] = []
        self.fail_first = fail_first

    async def call(self, kind, data, timeout=0):
        from backend.ai.client import RetryableAIError
        from backend.ai.fake import default_output
        self.calls.append(kind)
        if self.fail_first:
            self.fail_first -= 1
            raise RetryableAIError("busy")
        await self.gate.wait()
        if kind == VERIFY:
            return {"items": []}
        return {"ok": True}


class AskGame(BaseGame):
    mode = "stub"

    def __init__(self, users):
        super().__init__({"A": list(users)}, users[0])
        self.step = Step.EXPLORE
        self.applied: list[str] = []
        self.fallbacks: list[str] = []

    def ask(self, kind, user=None):
        return self._request(kind, {"items": []}, {"user": user} if user else {})

    def _apply_ai(self, rid, kind, meta, result):
        self.applied.append(rid)
        return []

    def _ai_fallback(self, rid, kind, meta):
        self.fallbacks.append(rid)
        return []


@pytest.fixture
async def make(tmp_path, packs_dir):
    made = []

    async def build(ai=None, **kw):
        clock = FakeClock()
        ai = ai or GateAI()
        hub = main.Hub(settings(tmp_path, packs_dir, **kw), ai_backend=ai, mono_clock=clock, sleep_until=clock.sleep_until)
        await hub.db.init()
        h = Harness(hub, clock)
        h.ai = ai
        made.append(h)
        return h

    yield build
    for h in made:
        h.ai.gate.set()
        await h.hub.shutdown()


async def room_with(h, code, users, exp_ai=0, session=True):
    for u in users:
        await h.connect(u)
    room = Room(code, users[0], "test-pack", [], len(users), mode="stub", status="PLAYING")
    room.teams["A"] = list(users)
    room.game = AskGame(users)
    room.game.exp_ai = room.exp_ai = exp_ai
    if session:
        room.session_id = await h.hub.db.create_session(code, "test-pack", {}, [(u, "A") for u in users])
    h.hub.lobby.rooms[code] = room
    for u in users:
        h.hub.lobby.user_room[u] = code
    return room


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


async def fallback_events(h, room):
    return [e["payload"] for e in await h.hub.db.events(room.session_id) if e["type"] == "AI_FALLBACK"]


async def test_ac_sync_35_room_pending_cap_falls_back_with_queue_full(make):
    """AC-SYNC-35：FakeAI 暫停；A 房 9 個請求 → 第 9 個立即走備案、記 queue_full；B 房的請求在 FakeAI 恢復後以 AI 結果套用。"""
    h = await make(ai_room_pending_max=8)
    a = await room_with(h, "AAAAA", ["alice"])
    b = await room_with(h, "BBBBB", ["bob"])
    rids = [a.game.ask(VERIFY, "alice") for _ in range(9)]
    await h.hub.dispatch(a, [])
    assert a.game.fallbacks == [rids[8]]
    assert [e["reject_reason"] for e in await fallback_events(h, a)] == ["queue_full"]
    rb = b.game.ask(VERIFY, "bob")
    await h.hub.dispatch(b, [])
    assert b.game.fallbacks == []
    h.ai.gate.set()
    for _ in range(50):
        await asyncio.sleep(0.001)
        if b.game.applied:
            break
    assert b.game.applied == [rb] and h.hub.stats.reject_reason == {"queue_full": 1}


async def test_ac_sync_36_waiting_request_evicts_queued_background_request(make):
    """AC-SYNC-36：ai_queue_max = 4，已有排隊中的 generate_fog；玩家送出講解 → 淘汰一個排隊中的 generate_fog（queue_full），講解進佇列。"""
    h = await make(ai_queue_max=4, ai_concurrency=1)
    a = await room_with(h, "AAAAA", ["alice"])
    fogs = [a.game.ask(FOG) for _ in range(4)]
    await h.hub.dispatch(a, [])
    await settle()
    assert a.game.fallbacks == [] and h.hub.ai_queue_depth() == (1, 3)      # (進行中, 排隊中)
    v = a.game.ask(VERIFY, "alice")
    await h.hub.dispatch(a, [])
    assert len(a.game.fallbacks) == 1 and a.game.fallbacks[0] in fogs[1:]       # 被淘汰的是排隊中、尚未開始的
    assert v not in a.game.fallbacks and h.hub.ai_queue_depth() == (1, 3)
    assert [e["reject_reason"] for e in await fallback_events(h, a)] == ["queue_full"]


async def test_full_queue_rejects_background_request(make):
    h = await make(ai_queue_max=2, ai_concurrency=1)
    a = await room_with(h, "AAAAA", ["alice"])
    fogs = [a.game.ask(FOG) for _ in range(3)]
    await h.hub.dispatch(a, [])
    assert a.game.fallbacks == [fogs[2]]


async def test_full_queue_without_background_victim_rejects_waiting_request(make):
    h = await make(ai_queue_max=2, ai_concurrency=1)
    a = await room_with(h, "AAAAA", ["alice"])
    vs = [a.game.ask(VERIFY, "alice") for _ in range(3)]
    await h.hub.dispatch(a, [])
    assert a.game.fallbacks == [vs[2]]


async def test_ac_sync_37_room_destruction_cancels_its_ai_tasks(make):
    """AC-SYNC-37：A 房 3 個進行中的 AI 任務；最後一位玩家離開、房間被移除 → 3 個任務取消；沒有 AI_RESULT；hub.ai_tasks 不含它們。"""
    h = await make()
    a = await room_with(h, "AAAAA", ["alice"])
    for _ in range(3):
        a.game.ask(VERIFY, "alice")
    await h.hub.dispatch(a, [])
    await settle()
    tasks = set(h.hub.ai_tasks)
    assert len(tasks) == 3
    await h.hub.leave("alice")
    await settle()
    assert all(t.done() for t in tasks) and not (tasks & h.hub.ai_tasks)
    h.ai.gate.set()
    await settle()
    events = [e["type"] for e in await h.hub.db.events(a.session_id)]
    assert "AI_RESULT" not in events and h.hub.ai_queue_depth() == (0, 0)
    assert h.hub.stats.reject_reason.get("stale") == 3


async def test_ac_sync_38_waiting_request_times_out_in_queue(make):
    """AC-SYNC-38：ai_concurrency = 1、ai_queue_wait_s = 3、AI 很慢；兩位玩家先後送講解 → 第二位 3 秒時走備案（timeout），第一位照常。"""
    h = await make(ai_concurrency=1, ai_queue_wait_s=3)
    a = await room_with(h, "AAAAA", ["alice", "bob"])
    first = a.game.ask(VERIFY, "alice")
    second = a.game.ask(VERIFY, "bob")
    await h.hub.dispatch(a, [])
    await h.clock.advance(2.9)
    assert a.game.fallbacks == []
    await h.clock.advance(0.2)
    assert a.game.fallbacks == [second]
    assert [e["reject_reason"] for e in await fallback_events(h, a)] == ["timeout"]
    h.ai.gate.set()
    for _ in range(50):
        await asyncio.sleep(0.001)
        if a.game.applied:
            break
    assert a.game.applied == [first]


async def test_background_requests_do_not_time_out_in_queue(make):
    h = await make(ai_concurrency=1, ai_queue_wait_s=3)
    a = await room_with(h, "AAAAA", ["alice"])
    a.game.ask(FOG)
    a.game.ask(FOG)
    await h.hub.dispatch(a, [])
    await h.clock.advance(60)
    assert a.game.fallbacks == [] and h.hub.ai_queue_depth() == (1, 1)


async def test_ac_sync_39_ai_status_only_to_requester_in_extension_room(make):
    """AC-SYNC-39：擴充房，AI 先失敗一次再成功 → AI_STATUS {state: retrying} 只送甲；乙沒有收到任何 AI_STATUS。"""
    h = await make(ai=GateAI(fail_first=1))
    h.ai.gate.set()
    a = await room_with(h, "AAAAA", ["alice", "bob"], exp_ai=1)
    a.game.ask(VERIFY, "alice")
    await h.hub.dispatch(a, [])
    for _ in range(50):
        await asyncio.sleep(0.001)
        if a.game.applied:
            break
    assert [m["payload"]["state"] for m in h.sent("alice") if m["type"] == "AI_STATUS"] == ["retrying"]
    assert [m for m in h.sent("bob") if m["type"] == "AI_STATUS"] == []


async def test_ai_status_still_broadcast_in_regular_room(make):
    h = await make(ai=GateAI(fail_first=1))
    h.ai.gate.set()
    a = await room_with(h, "AAAAA", ["alice", "bob"], exp_ai=0)
    a.game.ask(VERIFY, "alice")
    await h.hub.dispatch(a, [])
    for _ in range(50):
        await asyncio.sleep(0.001)
        if a.game.applied:
            break
    assert [m["type"] for m in h.sent("bob")].count("AI_STATUS") == 1


def test_fallback_status_goes_to_requester_in_extension_room():
    g = AskGame(["alice", "bob"])
    g.exp_ai = 1
    rid = g.ask(VERIFY, "alice")
    (status,) = [o for o in g.on_ai_failed(rid) if o.message["type"] == "AI_STATUS"]
    assert g.recipients(status) == {"alice"}
    g2 = AskGame(["alice", "bob"])
    rid = g2.ask(VERIFY, "alice")
    (status,) = [o for o in g2.on_ai_failed(rid) if o.message["type"] == "AI_STATUS"]
    assert g2.recipients(status) == {"alice", "bob"}
