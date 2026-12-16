"""tools/loadtest.py 的錯誤分類（W3 R-5；SPEC-EXP-SYNC §11.2 注入故障、§11.3「非注入錯誤或斷線 0」）。

§11.2 的全場 REST 重新登入（被踢）是注入的故障：舊連線收到 close 4000。踢除落在一輪實驗中間時，
那一輪會因 ConnectionClosedError 4000 中斷；這不得算進 §11.3 的非注入錯誤。真的非預期 4000（沒有注入）
仍要算。不連 Server：假連線＋直接跑 Room.loop。
"""
from __future__ import annotations

import asyncio
import types

from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from tools import loadtest


def _closed_4000() -> ConnectionClosedError:
    return ConnectionClosedError(Close(4000, ""), Close(4000, ""), True)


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
        return {"type": "RESULT", "payload": {}}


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
