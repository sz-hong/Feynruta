"""G01 W3：DEFECT-3 的 Hub 端（SPEC-EXP-SYNC §8；docs/security/eai-p0-review.md S-9）。

正式環境的 time.monotonic() 每次呼叫都往前。遊戲的 next_deadline() 回傳「現在」（self.clock()）時，若 Hub 先讀
now、再讓遊戲自己讀時鐘，next_deadline 永遠比 now 大一點：截止時間 task 不觸發、立刻重排、空轉。
Hub 每次觸發只讀一次時鐘，觸發期間遊戲讀到的也是這個值；另有保護：觸發時沒事可做的截止時間若不晚於
那次讀到的時間，不會立刻重排。時鐘每次呼叫加 1e-7 秒（只依呼叫次數，可重現）。"""
from __future__ import annotations

import itertools

import pytest

from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")


class NowDeadline(TimedExpedition):
    """像 lab 的 _flush_due：有待寫入的東西時 next_deadline 回傳 self.clock()（呼叫當下）。
    external：不經 game.clock、另外讀時鐘的截止時間（Hub 凍結不了它，只能靠保護）。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.flush_due = False
        self.flushed = 0
        self.external = None

    def next_deadline(self):
        if self.flush_due:
            return self.clock()
        if self.external is not None:
            return self.external()
        return super().next_deadline()

    def on_timer(self, now):
        self.calls.append(("timer", now))
        if self.flush_due:
            self.flush_due = False
            self.flushed += 1
        return []


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    made = []

    async def build(**kw):
        fake = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return NowDeadline(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)
        monkeypatch.setattr(main, "default_machine", machine)
        n = itertools.count()
        ticking = lambda: fake.t + next(n) * 1e-7               # noqa: E731  像 time.monotonic：每次呼叫都更大
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, **kw), mono_clock=ticking,
                       sleep_until=fake.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
        await hub.db.init()
        h = Harness(hub, fake)
        h.ticking = ticking
        h.fires = 0
        orig = hub._fire_room

        async def counted(room):
            h.fires += 1
            return await orig(room)
        hub._fire_room = counted
        made.append(h)
        await h.connect("alice")
        await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                              "exp_ai_v1": True})
        return h, h.room("alice")
    yield build
    for h in made:
        await h.hub.shutdown()


async def poke(h, room):
    async with h.hub._room_lock(room):
        await h.hub.dispatch(room, [])


async def test_deadline_read_as_now_fires_once_with_a_moving_clock(make):
    h, room = await make()
    g = room.game
    g.flush_due = True
    f0 = h.fires
    await poke(h, room)
    await h.clock.advance(2)
    assert g.flushed == 1
    assert h.fires - f0 <= 3, f"room timer fired {h.fires - f0} times"


async def test_game_sees_the_hubs_single_clock_read_during_a_firing(make):
    h, room = await make()
    g = room.game
    g.flush_due = True
    await poke(h, room)
    await h.clock.advance(1)
    (_, now), = [c for c in g.calls if c[0] == "timer"]
    assert g.clock is h.hub.mono_clock                          # 觸發結束後恢復成會前進的時鐘
    assert g.clock() > now


async def test_idle_firing_never_rearms_at_or_before_its_read_time(make):
    """遊戲用自己的時鐘算截止時間（Hub 凍結不了）：每次觸發都看到「還沒到」。不可空轉：退避 storage_retry_s。"""
    h, room = await make(storage_retry_s=1)
    g = room.game
    g.external = h.ticking
    f0 = h.fires
    await poke(h, room)
    await h.clock.advance(0.5)
    assert h.fires - f0 <= 2, f"room timer fired {h.fires - f0} times in 0.5 s"
    await h.clock.advance(1)
    assert h.fires - f0 <= 4
