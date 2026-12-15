"""G01：注入時鐘、斷線寬限、擴充房的截止時間 task、伺服器端 LabPlan 的交易與重試（SPEC-EXP-SYNC §8、ADR-0001 §5.4）。

lab-engine 的實驗截止時間尚未實作；這裡用 TimedExpedition 驗 Hub 端的排程、順序、交易與重試。"""
from __future__ import annotations

import logging
import time

import pytest

from backend.game.base import ALL, Outbound
from backend.game.plan import LabPlan
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import server_message

main = pytest.importorskip("backend.main")


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    made = []

    async def build(exp_ai: int = 1, **kw):
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return TimedExpedition(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)

        monkeypatch.setattr(main, "default_machine", machine)
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, **kw), mono_clock=clock,
                       sleep_until=clock.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: bool(exp_ai))
        await hub.db.init()
        h = Harness(hub, clock)
        made.append(h)
        return h

    yield build
    for h in made:
        await h.hub.shutdown()


async def island(h, *users, exp_ai=True):
    for u in users:
        await h.connect(u)
    code = (await h.send(users[0], "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                   "exp_ai_v1": exp_ai}))["payload"]["code"]
    for u in users[1:]:
        r = await h.send(u, "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": exp_ai})
        assert r["type"] == "RESULT", r
    return h.room(users[0])


# ---------------------------------------------------------------- FakeClock

async def test_fake_clock_wakes_in_deadline_order():
    import asyncio
    clock = FakeClock(start=0)
    seen = []

    async def sleeper(name, d):
        await clock.sleep_until(d)
        seen.append((name, clock()))

    tasks = [asyncio.create_task(sleeper(n, d)) for n, d in (("b", 5), ("a", 3), ("c", 9))]
    await clock.settle()
    await clock.advance(6)
    assert seen == [("a", 3), ("b", 5)] and clock() == 6
    await clock.advance(10)
    assert seen[-1] == ("c", 9)
    await asyncio.gather(*tasks)


# ---------------------------------------------------------------- 寬限（§8「斷線寬限也走注入的時鐘」）

@pytest.mark.parametrize("exp_ai", [1, 0])
async def test_ac_sync_31a_grace_expires_on_injected_clock(make, exp_ai):
    """AC-SYNC-31a（Hub 部分）：乙斷線；advance(59) 仍在島上；advance(2) 乙離島，甲收到 EXP_PLAYER_LEFT；實際耗時 < 1 秒。"""
    started = time.monotonic()
    h = await make(exp_ai=exp_ai)
    room = await island(h, "alice", "bob")
    assert getattr(room, "exp_ai", 0) == exp_ai
    await h.disconnect("bob")
    left = lambda: [m for m in h.sent("alice") if m["type"] == "EXP_PLAYER_LEFT" and m["payload"]["user"] == "bob"]
    n_disconnect = len(left())                     # 斷線時先從畫面消失（現行 on_disconnect）
    await h.clock.advance(59)
    assert h.room("bob") is room and "bob" in room.game.players and len(left()) == n_disconnect
    await h.clock.advance(2)
    assert h.room("bob") is None and "bob" not in room.game.players
    assert len(left()) == n_disconnect + 1         # 寬限期滿正式離島
    assert time.monotonic() - started < 1


@pytest.mark.parametrize("exp_ai", [1, 0])
async def test_ac_sync_31b_reconnect_within_grace_cancels_expiry(make, exp_ai):
    """AC-SYNC-31b（Hub 部分）：乙斷線；advance(30)；乙重新 AUTH；advance(60) → 乙沒有離島。"""
    h = await make(exp_ai=exp_ai)
    room = await island(h, "alice", "bob")
    await h.disconnect("bob")
    await h.clock.advance(30)
    await h.connect("bob")
    await h.clock.advance(60)
    assert h.room("bob") is room and "bob" in room.game.players
    assert "bob" not in h.hub.grace_deadline


async def test_grace_for_other_modes_uses_injected_clock(make):
    """其他房（每日一橋）：保留每人一個 task，但等待改用 sleep_until(deadline)。"""
    h = await make()
    await h.connect("alice")
    await h.send("alice", "CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    room = h.room("alice")
    await h.disconnect("alice")
    await h.clock.advance(59)
    assert room.game.paused and not room.game.finished
    await h.clock.advance(2)
    assert room.game.finished and h.room("alice") is None


async def test_same_instant_graces_expire_in_user_order_before_lab_deadline(make):
    """§8「順序」：同一時刻多個到期 → 先寬限（依 user 字典序），再實驗截止。"""
    h = await make()
    room = await island(h, "alice", "carol", "bob")
    game = room.game
    await h.disconnect("carol")
    await h.disconnect("bob")
    game.deadline = h.clock() + 60
    await h.hub.dispatch(room, [])                 # 狀態改變後重新設定截止時間
    await h.clock.advance(60)
    assert [c[0] + ":" + str(c[1]) for c in game.calls[:2]] == ["grace:bob", "grace:carol"]
    assert game.calls[2][0] == "timer"


async def test_room_timer_follows_changed_deadline(make):
    h = await make()
    room = await island(h, "alice")
    game = room.game
    game.deadline = h.clock() + 100
    await h.hub.dispatch(room, [])
    game.deadline = h.clock() + 10                  # 變早：重新排程
    await h.hub.dispatch(room, [])
    await h.clock.advance(10)
    assert [c[0] for c in game.calls] == ["timer"]
    game.deadline = None
    await h.clock.advance(200)
    assert len(game.calls) == 1


async def test_timer_outbound_items_are_dispatched(make):
    h = await make()
    room = await island(h, "alice")
    game = room.game
    game.deadline = h.clock() + 5

    def items(now):
        game.deadline = None
        return [Outbound(ALL, server_message("EXP_SCENE", {"effects": ["noon_any"]}))]

    game.timer_items = items
    await h.hub.dispatch(room, [])
    await h.clock.advance(5)
    assert "EXP_SCENE" in h.types("alice")


# ---------------------------------------------------------------- 伺服器端 LabPlan（ADR-0001 §5.4）

def _plan(game, h, log):
    def writes(tx):
        log.append("writes")
        tx.add_xp("alice", None, 1, "lab")

    def apply():
        log.append("apply")
        game.deadline = None

    def outbound():
        log.append("outbound")
        return [Outbound(ALL, server_message("EXP_LAB", {"lab": {"phase": "operate"}}))]

    return LabPlan(reply={}, writes=writes, apply=apply, outbound=outbound)


async def test_ac_sync_31_server_plan_failure_retries_after_storage_retry_s(make):
    """AC-SYNC-31（Hub 部分）：預測窗口 30 秒到期的轉移，交易注入失敗 → 記憶體不變；1 秒後重試成功。"""
    h = await make()
    room = await island(h, "alice")
    game = room.game
    log: list = []
    game.deadline = h.clock() + 30
    game.timer_items = lambda now: [_plan(game, h, log)]
    await h.hub.dispatch(room, [])
    h.hub.db.inject_fault()
    await h.clock.advance(30)
    assert log == ["writes"] and game.deadline is not None
    assert "EXP_LAB" not in h.types("alice")
    assert await h.hub.db.total_xp("alice") == 0
    await h.clock.advance(0.5)
    assert log == ["writes"]
    await h.clock.advance(0.5)
    assert log == ["writes", "writes", "apply", "outbound"]
    assert await h.hub.db.total_xp("alice") == 1
    assert h.types("alice").count("EXP_LAB") == 1


async def test_server_plan_gives_up_after_storage_retry_max(make, caplog):
    h = await make(storage_retry_max=2)
    room = await island(h, "alice")
    game = room.game
    log: list = []
    game.deadline = h.clock() + 1
    game.timer_items = lambda now: [_plan(game, h, log)]
    await h.hub.dispatch(room, [])
    h.hub.db.inject_fault(10)
    with caplog.at_level(logging.CRITICAL):
        await h.clock.advance(1)
        await h.clock.advance(1)
        assert game.giveups == 0
        await h.clock.advance(1)
    assert game.giveups == 1 and log == ["writes"] * 3
    assert any(r.levelno == logging.CRITICAL for r in caplog.records)


async def test_noop_plan_opens_no_transaction(make):
    h = await make()
    room = await island(h, "alice")
    game = room.game
    game.deadline = h.clock() + 1

    def items(now):
        game.deadline = None
        return [LabPlan.noop()]

    game.timer_items = items
    await h.hub.dispatch(room, [])
    h.hub.db.inject_fault()          # 若開了交易就會用掉這次注入
    await h.clock.advance(1)
    with pytest.raises(Exception):
        async with h.hub.db.transaction() as tx:
            tx.add_xp("alice", None, 1, "x")


async def test_room_timer_cancelled_when_room_is_destroyed(make):
    h = await make()
    room = await island(h, "alice")
    room.game.deadline = h.clock() + 100
    await h.hub.dispatch(room, [])
    assert h.hub.room_timer_task(room) is not None
    await h.send("alice", "LEAVE_ROOM")
    assert h.hub.room_timer_task(room) is None
    assert room.game.calls == [("timer", h.clock())]     # 最後一人離開：拆房前跑一次 on_timer（W2b R5）
    await h.clock.advance(200)
    assert room.game.calls == [("timer", 1000.0)]        # 之後不再觸發


async def test_stuck_deadline_does_not_spin(make, caplog):
    """防呆：on_timer 之後 next_deadline 仍在過去（狀態機沒有處理），Hub 以 storage_retry_s 退避，不空轉。"""
    h = await make()
    room = await island(h, "alice")
    game = room.game
    game.deadline = h.clock() + 1
    game.timer_items = lambda now: [Outbound(ALL, server_message("EXP_SCENE", {}))]   # 不清截止時間
    await h.hub.dispatch(room, [])
    with caplog.at_level(logging.ERROR):
        await h.clock.advance(1)
        await h.clock.advance(0.5)
    assert len(game.calls) == 1
    await h.clock.advance(0.5)
    assert len(game.calls) == 2
    assert any("deadline" in r.getMessage() for r in caplog.records)
