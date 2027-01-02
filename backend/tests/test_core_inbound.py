"""G01 W3perf DEFECT-5b：每條連線的收件佇列（protocol §3「訊息頻率」）。

讀取與處理分開；佇列尾端連續的 EXP_MOVE 只處理最新一則（被取代的不回覆、不計入限流）；
其他訊息照收到的順序處理，最多等前面的一則移動；斷線前收到的訊息照樣處理完。"""
from __future__ import annotations

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from backend.tests.core_hub import FakeWS

main = pytest.importorskip("backend.main")


def mv(i):
    return {"type": "EXP_MOVE", "payload": {"x": float(i), "z": 0.0, "heading": 0.0}}


def req(t, i, payload=None):
    return {"type": t, "req_id": i, "payload": payload or {}}


def drain(inbox):
    out = []
    while inbox.items:
        out.append(inbox.items.popleft())
    return out


def test_consecutive_moves_keep_only_the_latest_and_order_is_preserved():
    box = main.Inbox()
    for m in (mv(1), req("LIST_ROOMS", 1), mv(2), mv(3), mv(4), req("EXP_CHAT", 2), mv(5)):
        assert box.put(m)
    got = drain(box)
    assert got == [mv(1), req("LIST_ROOMS", 1), mv(4), req("EXP_CHAT", 2), mv(5)]
    assert box.skipped == 2


def test_requests_are_never_coalesced_and_the_queue_is_bounded():
    box = main.Inbox(maxlen=3)
    assert all(box.put(req("LIST_ROOMS", i)) for i in range(3))
    assert box.put(req("LIST_ROOMS", 9)) is False                 # 滿了：呼叫端當作限流丟掉
    assert box.put(mv(1)) is False
    assert [m["req_id"] for m in drain(box)] == [0, 1, 2]


class Recorder:
    """只記錄 handle 收到什麼；每則處理要一點時間（像 Server 忙的時候）。"""

    def __init__(self):
        self.handled = []

    async def handle(self, conn, raw):
        self.handled.append(raw)
        await asyncio.sleep(0)


def feed(messages):
    """一次把所有訊框交給讀取端（不讓出控制權），最後斷線。"""
    import json
    it = iter([json.dumps(m) for m in messages])

    async def receive():
        try:
            return next(it)
        except StopIteration:
            raise WebSocketDisconnect(1000)
    return receive


async def no_close(code):
    raise AssertionError(f"closed {code}")


async def test_a_backlog_of_moves_collapses_and_the_request_behind_it_is_handled_next():
    hub, conn = Recorder(), main.Connection(FakeWS(), "carol")
    await main.pump(hub, conn, feed([mv(i) for i in range(300)] + [req("LIST_ROOMS", 7)]), no_close)
    assert hub.handled == [mv(299), req("LIST_ROOMS", 7)]


async def test_moves_before_and_after_a_request_keep_their_place():
    hub, conn = Recorder(), main.Connection(FakeWS(), "carol")
    msgs = [mv(1), mv(2), req("EXP_INTERACT", 3, {"encounter_id": "e"}), mv(4), req("EXP_CHAT", 5, {"text": "hi"})]
    await main.pump(hub, conn, feed(msgs), no_close)
    assert hub.handled == [mv(2), req("EXP_INTERACT", 3, {"encounter_id": "e"}), mv(4), req("EXP_CHAT", 5, {"text": "hi"})]


async def test_messages_received_before_the_disconnect_are_still_handled():
    hub, conn = Recorder(), main.Connection(FakeWS(), "carol")
    await main.pump(hub, conn, feed([req("LIST_ROOMS", i) for i in range(20)] + [req("LEAVE_ROOM", 99)]), no_close)
    assert [m["req_id"] for m in hub.handled] == list(range(20)) + [99]


async def test_burst_of_moves_does_not_trip_the_connection_limit_on_a_real_hub(tmp_path, packs_dir):
    """10/s 的移動在 Server 忙的時候一次湧進來：合併後只處理一則，不會被限流、不會 1008 斷線。"""
    from backend.tests.core_hub import settings
    hub = main.Hub(settings(tmp_path, packs_dir))
    await hub.db.init()
    try:
        conn = main.Connection(FakeWS(), "carol", msgs_per_sec=30)
        await hub.on_authenticated(conn)
        await main.pump(hub, conn, feed([mv(i) for i in range(400)] + [req("LIST_ROOMS", 1)]), no_close)
        assert conn.dropped == 0
        replies = [m for m in conn.ws.sent if m.get("req_id") == 1]
        assert replies and replies[0]["type"] == "RESULT"
        assert not any(m.get("payload", {}).get("code") == "RATE_LIMITED" for m in conn.ws.sent)
    finally:
        await hub.shutdown()


async def test_a_flood_beyond_the_queue_is_rate_limited_and_closed_with_1008():
    class Slow(Recorder):
        async def handle(self, conn, raw):
            self.handled.append(raw)
            await asyncio.sleep(0.001)
    closed = []

    async def close(code):
        closed.append(code)
    hub, conn = Slow(), main.Connection(FakeWS(), "mallory")
    n = main.INBOX_MAX + main.WS_DROP_LIMIT + 50
    await main.pump(hub, conn, feed([req("LIST_ROOMS", i) for i in range(n)]), close)
    assert closed == [1008]
    assert conn.dropped >= main.WS_DROP_LIMIT
    limited = [m for m in conn.ws.sent if m["type"] == "ERROR" and m["payload"]["code"] == "RATE_LIMITED"]
    assert len(limited) == conn.dropped


# ---- R-3（protocol §2「訊息頻率」）：60 秒內被丟掉 200 則以上才 1008

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_drops_spread_over_more_than_60_seconds_do_not_close_the_connection():
    clock = Clock()
    conn = main.Connection(FakeWS(), "carol", clock=clock)
    for i in range(1000):                                  # 每 0.5 秒丟一則：任何 60 秒內最多 120 則
        assert conn.drop() is False
        clock.t += 0.5
    assert conn.dropped == 1000


def test_200_drops_within_60_seconds_close_the_connection():
    clock = Clock()
    conn = main.Connection(FakeWS(), "mallory", clock=clock)
    for i in range(main.WS_DROP_LIMIT - 1):
        assert conn.drop() is False
        clock.t += 59.0 / main.WS_DROP_LIMIT
    assert conn.drop() is True                             # 第 200 則，仍在 60 秒內


def test_old_drops_age_out_of_the_window():
    clock = Clock()
    conn = main.Connection(FakeWS(), "carol", clock=clock)
    for i in range(main.WS_DROP_LIMIT - 1):
        conn.drop()
    clock.t += 60.5                                        # 前 199 則都過了 60 秒
    assert conn.drop() is False
    for i in range(main.WS_DROP_LIMIT - 2):
        assert conn.drop() is False
    assert conn.drop() is True


async def test_the_handler_rate_limit_uses_the_window_and_the_injected_clock():
    """限流（token bucket）與丟棄視窗都用連線的注入時鐘。"""
    clock = Clock()
    conn = main.Connection(FakeWS(), "carol", msgs_per_sec=1, clock=clock)
    assert conn.bucket.clock is clock
