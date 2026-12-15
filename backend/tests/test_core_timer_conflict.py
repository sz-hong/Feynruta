"""G01 W2c：伺服器端轉移（on_timer 的 LabPlan）撞 Conflict（技術主管裁定；SPEC-EXP-SYNC §2.6、ADR-0001 §5.4、§10）。

預測窗口到期時結算首答、寫 lesson_attempts；若錯題快取已過期而撞 Conflict，Hub 先為 plan 影響的玩家
（plan.users；沒有就是房內所有玩家）重讀學習資料，再重新規劃一次；仍 Conflict 才走 storage_retry_s 重試。
不重讀就每次都撞、直到 storage_retry_max 後凍結（卡住的組）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.game.plan import LabPlan
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
DATE = datetime(2026, 3, 1, 9, 30, tzinfo=timezone.utc)


class SettleOnExpiry(TimedExpedition):
    """預測窗口到期：依登島時的錯題快取規劃下一輪 lesson_attempts（d1）並結算一次。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.lid = None
        self.settled = 0
        self.reloads: list[str] = []
        self.forced = 0              # 不論快取，強制前幾次規劃撞 Conflict
        self.plan_users = None       # None：plan 不說影響誰（Hub 重讀全部玩家）

    def on_timer(self, now):
        self.calls.append(("timer", now))
        if self.deadline is None or self.deadline > now:
            return []
        atts = (self.learning_ctx.get("alice") or {}).get("attempts_by_lesson", {}).get(self.lid, [])
        rnd = max((a["round_no"] for a in atts), default=0) + 1
        force = self.forced > 0
        if force:
            self.forced -= 1
        lid = self.lid

        def writes(tx):
            if force:
                tx.require("UPDATE lesson_book SET d1_done = 1 WHERE id = -1")
            tx.add_lesson_attempt(lid, rnd, "d1", True, DATE, "expedition", f"settle:{lid}:{rnd}", 0, DATE)

        def apply():
            self.settled += 1
            self.deadline = None
        kw = {} if self.plan_users is None else {"users": tuple(self.plan_users)}
        return [LabPlan(reply={}, writes=writes, apply=apply, outbound=lambda: [], **kw)]


class WithReload(SettleOnExpiry):
    async def reload_learning(self, user):
        self.reloads.append(user)
        self.learning_ctx[user] = await self.learning_loader(user)


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    hubs = []

    async def build(cls, **kw):
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return cls(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)
        monkeypatch.setattr(main, "default_machine", machine)
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, **kw), clock=lambda: DATE,
                       mono_clock=clock, sleep_until=clock.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
        await hub.db.init()
        hubs.append(hub)
        h = Harness(hub, clock)
        lid = await hub.db.add_lesson("alice", "test-pack", "c1", "p1", "q", "c", 3, DATE - timedelta(days=2),
                                      DATE - timedelta(days=1), DATE + timedelta(days=5))
        for u in ("alice", "bob"):
            await h.connect(u)
        code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                     "exp_ai_v1": True}))["payload"]["code"]
        await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
        room = h.room("alice")
        room.game.lid = lid
        # 登島之後，另一個來源（每日一橋）先寫了第 1 輪 d1：遊戲的快取因此過期
        async with hub.db.transaction() as tx:
            tx.add_lesson_attempt(lid, 1, "d1", True, DATE, "daily", f"daily:{lid}", 0, DATE)
        return h, room
    yield build
    for hub in hubs:
        await hub.shutdown()


async def expire(h, room, after=5):
    room.game.deadline = h.clock() + after
    async with h.hub._room_lock(room):
        await h.hub.dispatch(room, [])
    await h.clock.advance(after)


async def expedition_attempts(h, lid):
    return [tuple(r) for r in await h.hub.db._run(lambda c: c.execute(
        "SELECT round_no, window FROM lesson_attempts WHERE lesson_id=? AND source='expedition'", (lid,)).fetchall())]


async def test_timer_conflict_reloads_all_players_then_settles_once(make):
    h, room = await make(WithReload)
    g = room.game
    await expire(h, room)
    assert g.settled == 1
    assert sorted(g.reloads) == ["alice", "bob"]          # plan 不說影響誰：房內所有玩家
    assert await expedition_attempts(h, g.lid) == [(2, "d1")]
    assert g.giveups == 0 and h.hub._timer(room).retry_at is None
    await h.clock.advance(60)
    assert g.settled == 1 and await expedition_attempts(h, g.lid) == [(2, "d1")]


async def test_timer_conflict_reloads_only_the_users_the_plan_names(make):
    h, room = await make(WithReload)
    g = room.game
    g.plan_users = ["alice"]
    await expire(h, room)
    assert g.reloads == ["alice"] and g.settled == 1


async def test_timer_conflict_without_reload_learning_uses_hub_loader(make):
    h, room = await make(SettleOnExpiry)
    g = room.game
    await expire(h, room)
    assert g.settled == 1
    assert [a["round_no"] for a in g.learning_ctx["bob"]["attempts_by_lesson"].get(g.lid, [])] == []
    assert [a["round_no"] for a in g.learning_ctx["alice"]["attempts_by_lesson"][g.lid]] == [1]
    assert await expedition_attempts(h, g.lid) == [(2, "d1")]


async def test_second_timer_conflict_falls_back_to_storage_retry_then_settles(make):
    h, room = await make(WithReload, storage_retry_s=2)
    g = room.game
    g.forced = 2                                          # 第一次與重新規劃都撞
    await expire(h, room)
    assert g.settled == 0 and h.hub._timer(room).retry_at is not None
    assert await expedition_attempts(h, g.lid) == []
    await h.clock.advance(2)                              # storage_retry_s 後重試（快取已重讀）
    assert g.settled == 1 and g.giveups == 0
    assert await expedition_attempts(h, g.lid) == [(2, "d1")]
