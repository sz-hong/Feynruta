"""tools/loadtest.py 的錯誤分類（W3 R-5；SPEC-EXP-SYNC §11.2 注入故障、§11.3「非注入錯誤或斷線 0」）。

§11.2 的全場 REST 重新登入（被踢）是注入的故障：舊連線收到 close 4000。踢除落在一輪實驗中間時，
那一輪會因 ConnectionClosedError 4000 中斷；這不得算進 §11.3 的非注入錯誤。真的非預期 4000（沒有注入）
仍要算。同一輪裡注入之外的關閉（1008／1009／1011、code 對不上、沒有 code 又不是被注入的那條連線）
也仍要算，不能被注入掩蓋。不連 Server：假連線＋直接跑 Room.loop／Room._probe。
"""
from __future__ import annotations

import asyncio
import collections
import types

import pytest
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK
from websockets.frames import Close

from tools import loadtest


def _closed_4000() -> ConnectionClosedError:
    return ConnectionClosedError(Close(4000, ""), Close(4000, ""), True)


def _closed(rcvd: int | None, sent: int | None) -> ConnectionClosedError:
    both = rcvd is not None and sent is not None
    return ConnectionClosedError(Close(rcvd, "") if rcvd else None, Close(sent, "") if sent else None,
                                 True if both else None)


@pytest.fixture(autouse=True)
def _short_reconnect_wait(monkeypatch):
    """Sockets these tests drop never come back; do not wait the real 15 s for each."""
    monkeypatch.setattr(loadtest, "RECONNECT_WAIT_S", 0.3)


class FakeWS:
    """drop() 關掉自己的連線：讀取迴圈隨之結束。"""

    def __init__(self, client: "FakeClient") -> None:
        self.client = client

    async def close(self, code: int = 1000) -> None:
        if not self.client.task.done():
            self.client.task.set_result(None)


class FakeClient(loadtest.LabClient):
    """不連網：login／open 只更新狀態；open 與真的一樣會清掉 expect_close。"""

    def __init__(self, name: str, st: loadtest.LabStats) -> None:
        super().__init__(name, st, None, "ws://unused", "pw")
        self.task = None
        self.logins = 0
        self.opens = 0
        self._reopen()

    def _reopen(self) -> None:
        self.task = asyncio.get_event_loop().create_future()      # 未完成 → alive

    async def login(self) -> None:
        self.logins += 1
        if self.task is not None and not self.task.done():          # Server 踢掉舊連線：讀取迴圈結束
            self.closed_code = 4000
            self.task.set_result(None)

    async def open(self) -> None:
        self.opens += 1
        self.expect_close, self.closed_code = False, None
        self._reopen()

    async def req(self, *a, **k) -> dict:
        if self.req_raises is not None:
            raise self.req_raises
        return {"type": "RESULT", "payload": {}}

    req_raises: BaseException | None = None


def _room(st: loadtest.LabStats, clients: list) -> loadtest.Room:
    args = types.SimpleNamespace(disconnect_every=120)
    return loadtest.Room(0, clients, st, args, seam=None)


def _run_one_round(room: loadtest.Room, round_fn) -> None:
    """跑 Room.loop 恰好一輪：round 結束（含丟例外）後讓 loop 的時鐘超過 until。"""
    real_clock = loadtest.time.perf_counter
    until = real_clock() + 3600
    state = {"rounds": 0, "done": False}

    async def once() -> None:
        state["rounds"] += 1
        try:
            await round_fn()
        finally:
            state["done"] = True
    room.round = once
    loadtest.time.perf_counter = lambda: until + 1 if state["done"] else real_clock()
    try:
        asyncio.get_event_loop().run_until_complete(room.loop(until))
    finally:
        loadtest.time.perf_counter = real_clock
    assert state["rounds"] == 1


def test_injected_kick_mid_round_is_not_a_non_injected_error():
    """§11.2 踢除 × §11.3：一輪中間被踢（close 4000）→ 中斷的那一輪記為注入，errors 不增加。
    踢除流程在 round 的例外被接住之前已重新連線（expect_close 被 open 清掉），分類仍要對。"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        room = _room(st, cs)

        async def kicked_round() -> None:
            await loadtest.kick_relogin(cs[2], st)                   # 注入：全場 REST 重新登入
            raise _closed_4000()                                    # 這一輪正在送的訊息撞上關閉
        _run_one_round(room, kicked_round)
        assert st.errors == {}, st.errors
        assert st.injected.get("kick_relogin") == 1
        assert st.injected.get("kicked_close_code=4000") == 1
        assert any(k.startswith("round aborted by injected close") for k in st.injected), st.injected
        assert cs[2].opens == 1 and cs[2].alive
    finally:
        loop.close()


def test_kick_announced_before_the_round_and_landing_in_it_is_injected():
    """RP2 (W5.17, --kick-every 10): the kick task announces the close (expect_injected_close) and is still in the
    REST login when the round takes its marks; the 4000 lands inside the round. That close was injected (§11.2)."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        cs[2].expect_injected_close(loadtest.KICK_CODE)              # kick in flight: socket still open
        room = _room(st, cs)

        async def kicked_round() -> None:
            await cs[2].login()                                      # the kick's login closes the old socket now
            await cs[2].open()
            raise _closed_4000()
        _run_one_round(room, kicked_round)
        assert st.errors == {}, st.errors
        assert any(k.startswith("round aborted by injected close") for k in st.injected), st.injected
    finally:
        loop.close()


def test_non_injected_round_error_records_where_everyone_is():
    """FX1 (W5.18): `round TimeoutError` had no sample. A non-injected round error now records each member's state."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        room = _room(st, cs)

        async def stuck_round() -> None:
            raise asyncio.TimeoutError()
        _run_one_round(room, stuck_round)
        smp = [x for x in st.samples if x["where"] == "round TimeoutError"]
        assert len(smp) == 1 and [w["user"] for w in smp[0]["members"]] == ["u0", "u1", "u2", "u3"], st.samples
        assert all({"alive", "room_code", "world", "server", "events"} <= set(w) for w in smp[0]["members"])
    finally:
        loop.close()


def test_leave_all_waits_for_an_injected_reconnect_before_leaving():
    """FX1 (W5.18): a member was mid-kick when the room left the island, so the tool skipped its LEAVE_ROOM. The
    server kept it on the old island (SPEC-EXP-SYNC §6.2: a kick is a disconnect with grace; reconnect restores), and
    the next JOIN_ROOM got ALREADY_IN_ROOM (protocol.md JOIN_ROOM). A real player who comes back on the island leaves
    again; the tool must too: wait for the injected reconnect, then send LEAVE_ROOM."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        sent = []
        for c in cs:
            async def req(t, p, kind=None, timeout=30, c=c):
                sent.append((c.name, t))
                return {"type": "RESULT", "payload": {}}
            c.req = req
        room = _room(st, cs)
        cs[3].expect_injected_close(loadtest.KICK_CODE)                  # kicked: old socket closed, not yet back
        cs[3].task.set_result(None)

        async def go():
            async def back():
                await asyncio.sleep(0.05)
                await cs[3].open()
            asyncio.ensure_future(back())
            await room.leave_all(collections.Counter())
        loop.run_until_complete(go())
        assert ("u3", "LEAVE_ROOM") in sent, sent
    finally:
        loop.close()


def test_unexpected_4000_without_injection_is_still_an_error():
    """§11.3：沒有注入任何關閉時的 4000 是非注入錯誤，照算。"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        room = _room(st, cs)

        async def broken_round() -> None:
            raise _closed_4000()
        _run_one_round(room, broken_round)
        assert any(k.startswith("round ConnectionClosedError") and "4000" in k for k in st.errors), st.errors
        assert not any(k.startswith("round") for k in st.injected), st.injected
    finally:
        loop.close()


def test_injected_close_in_an_earlier_round_does_not_excuse_a_later_one():
    """注入只免除同一輪：前一輪被踢過，下一輪的非預期 4000 仍算錯誤。"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        st = loadtest.LabStats()
        cs = [FakeClient(f"u{i}", st) for i in range(4)]
        loop.run_until_complete(loadtest.kick_relogin(cs[3], st))   # 兩輪之間的踢除
        room = _room(st, cs)

        async def broken_round() -> None:
            raise _closed_4000()
        _run_one_round(room, broken_round)
        assert any(k.startswith("round ConnectionClosedError") for k in st.errors), st.errors
    finally:
        loop.close()


def _fresh() -> tuple[asyncio.AbstractEventLoop, loadtest.LabStats, list, loadtest.Room]:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    st = loadtest.LabStats()
    cs = [FakeClient(f"u{i}", st) for i in range(4)]
    return loop, st, cs, _room(st, cs)


def _round_errors(st: loadtest.LabStats) -> list[str]:
    return [k for k in st.errors if k.startswith("round ")]


@pytest.mark.parametrize("genuine", [
    _closed(None, 1011),                 # keepalive ping timeout：sent 1011; no close frame received
    _closed(1011, 1011),
    _closed(1008, 1008),                 # Server 的洗訊息斷線
    _closed(1009, 1009),                 # 訊息過大
    _closed(1001, 1001),                 # 注入不會產生的其他 code
], ids=["sent1011", "1011", "1008", "1009", "1001"])
def test_kick_does_not_mask_a_genuine_close_in_the_same_round(genuine):
    """R-5 審查：同一輪裡被踢（4000）＋另一個真的 1011／1008／1009／其他 code → 那個關閉算非注入錯誤。"""
    loop, st, cs, room = _fresh()
    try:
        async def masked_round() -> None:
            await loadtest.kick_relogin(cs[2], st)
            raise genuine
        _run_one_round(room, masked_round)
        assert _round_errors(st), st.errors
        assert not any(k.startswith("round aborted by injected close") for k in st.injected), st.injected
    finally:
        loop.close()


def test_codeless_close_counts_as_injected_only_on_the_injected_socket():
    """沒有 code 的 SocketClosed：是被踢的那條連線 → 注入；是另一條連線 → 非注入錯誤。"""
    loop, st, cs, room = _fresh()
    try:
        async def kicked_socket() -> None:
            await loadtest.kick_relogin(cs[2], st)
            raise loadtest.SocketClosed(cs[2], None)
        _run_one_round(room, kicked_socket)
        assert not _round_errors(st), st.errors

        async def other_socket() -> None:
            await loadtest.kick_relogin(cs[2], st)
            raise loadtest.SocketClosed(cs[0], None)
        _run_one_round(room, other_socket)
        assert len(_round_errors(st)) == 1, st.errors
    finally:
        loop.close()


def test_kick_code_on_another_socket_is_still_an_error():
    """被踢的是丙，卻是甲的連線收到 4000 → 不是這次注入造成的，算錯誤。"""
    loop, st, cs, room = _fresh()
    try:
        async def wrong_socket() -> None:
            await loadtest.kick_relogin(cs[2], st)
            raise loadtest.SocketClosed(cs[0], 4000)
        _run_one_round(room, wrong_socket)
        assert _round_errors(st), st.errors
    finally:
        loop.close()


def test_disconnect_fault_close_code_is_injected():
    """§11.2 斷線重連：drop() 的 code（1000）造成的中斷算注入；drop 之後的 1011 不算注入。"""
    loop, st, cs, room = _fresh()
    try:
        cs[0].ws = FakeWS(cs[0])

        async def dropped() -> None:
            await cs[0].drop()
            raise ConnectionClosedOK(Close(1000, ""), Close(1000, ""), True)
        _run_one_round(room, dropped)
        assert not _round_errors(st), st.errors

        cs[0]._reopen()                                              # 重連回來，下一輪

        async def dropped_then_1011() -> None:
            await cs[0].drop()
            raise _closed(None, 1011)
        _run_one_round(room, dropped_then_1011)
        assert _round_errors(st), st.errors
    finally:
        loop.close()


def test_probe_uses_the_same_rule():
    """_probe（LIST_ROOMS／EXP_CHAT）：被踢的 4000 不算；被踢之外的 1011 算。"""
    loop, st, cs, room = _fresh()
    try:
        c = cs[2]

        async def probe(exc: BaseException) -> None:
            async def req(*a, **k):
                await loadtest.kick_relogin(c, st)
                raise exc
            c.req = req
            await room._probe(c, "LIST_ROOMS", {})
        loop.run_until_complete(probe(loadtest.SocketClosed(c, 4000)))
        assert st.errors == {}, st.errors
        loop.run_until_complete(probe(_closed(None, 1011)))
        assert st.errors == {"LIST_ROOMS ConnectionClosedError": 1}, st.errors
        loop.run_until_complete(probe(asyncio.TimeoutError()))      # 沒有 code、就是被踢的這條 → 注入
        assert st.errors == {"LIST_ROOMS ConnectionClosedError": 1}, st.errors
    finally:
        loop.close()


def test_probe_skips_a_socket_already_announced_for_an_injected_close():
    """R-5 後續（G01 30 分鐘長跑的 `LIST_ROOMS SocketClosed`）：踢除先宣告（expect_injected_close），
    REST 重新登入還在路上時，移動迴圈又對同一條舊連線送出探測；探測的 mark 已含這次踢除，Server 的
    4000 到達時就被當成非注入錯誤。被注入關閉、尚未重連的連線不該再探測：不送、不記錯。"""
    loop, st, cs, room = _fresh()
    try:
        c = cs[2]
        sent: list[str] = []

        async def req(t, *a, **k):
            sent.append(t)
            raise loadtest.SocketClosed(c, 4000)                    # 4000 在探測等待中到達
        c.req = req
        c.expect_injected_close(loadtest.KICK_CODE)                 # 踢除已宣告，舊連線還沒關
        loop.run_until_complete(room._probe(c, "LIST_ROOMS", {}))
        assert st.errors == {}, st.errors
        assert sent == []                                           # 根本不送

        loop.run_until_complete(c.open())                           # 重連之後照常探測
        loop.run_until_complete(room._probe(c, "LIST_ROOMS", {}))
        assert sent == ["LIST_ROOMS"]
        assert st.errors == {"LIST_ROOMS SocketClosed": 1}, st.errors   # 重連後、沒有新注入的 4000 照算
    finally:
        loop.close()


def test_probe_skips_a_dead_socket_and_still_counts_genuine_closes():
    """不探測已斷的連線（非注入斷線已由讀取迴圈記錯）；活著的連線上真的 1011／1008／1009 照算。"""
    loop, st, cs, room = _fresh()
    try:
        c = cs[3]
        sent: list[str] = []
        excs = iter([_closed(None, 1011), _closed(1008, 1008), _closed(1009, 1009)])

        async def req(t, *a, **k):
            sent.append(t)
            raise next(excs)
        c.req = req
        c.task.set_result(None)                                     # 已斷
        loop.run_until_complete(room._probe(c, "LIST_ROOMS", {}))
        assert sent == [] and st.errors == {}
        c._reopen()
        for _ in range(3):
            loop.run_until_complete(room._probe(c, "EXP_CHAT", {}))
        assert st.errors == {"EXP_CHAT ConnectionClosedError": 3}, st.errors
    finally:
        loop.close()
