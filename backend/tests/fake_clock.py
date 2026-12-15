"""測試用注入時鐘（SPEC-EXP-SYNC §8「測試介面」）。G01 共用 helper，lab-engine／qa 的測試也可以用。

    clock = FakeClock()
    hub = Hub(settings, mono_clock=clock, sleep_until=clock.sleep_until)
    await clock.advance(61)     # 到期的寬限與實驗計時都已在房鎖內處理完，不需真的等待

`advance(s)` 依截止時間先後逐一喚醒等待者（醒來時 `clock()` 正好等於該截止時間），並等到每個被喚醒的
task 跑完或又在等時鐘，才喚醒下一個；最後把時間設成目標值。
"""
from __future__ import annotations

import asyncio
import heapq
import itertools
import time


class FakeClock:
    def __init__(self, start: float = 1000.0, settle_timeout: float = 5.0) -> None:
        self.t = float(start)
        self.settle_timeout = settle_timeout
        self._heap: list[tuple[float, int, asyncio.Future, asyncio.Task | None]] = []
        self._seq = itertools.count()
        self.busy_checks: list = []          # 回 True 表示還有工作在跑（例如 Hub 的截止時間 task 正在寫資料庫）

    def __call__(self) -> float:
        return self.t

    def waiting(self) -> int:
        return sum(1 for _, _, f, _ in self._heap if not f.done())

    async def sleep_until(self, deadline: float) -> None:
        if deadline <= self.t:
            await asyncio.sleep(0)
            return
        fut = asyncio.get_running_loop().create_future()
        heapq.heappush(self._heap, (deadline, next(self._seq), fut, asyncio.current_task()))
        await fut

    def _blocked_on_clock(self, task) -> bool:
        return any(t is task and not f.done() for _, _, f, t in self._heap)

    async def _settle(self, woken: list) -> None:
        """等被喚醒的 task 跑完，或再次在等時鐘（含它們觸發的資料庫執行緒）。"""
        give_up = time.monotonic() + self.settle_timeout
        for _ in range(5):
            await asyncio.sleep(0)
        while (any(t is not None and not t.done() and not self._blocked_on_clock(t) for t in woken)
               or any(check() for check in self.busy_checks)):
            if time.monotonic() > give_up:
                raise TimeoutError("FakeClock: woken task did not settle")
            await asyncio.sleep(0.001)
        for _ in range(5):
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        target = self.t + seconds
        await self._settle([])                  # 先讓剛建立的 task 開始等時鐘
        while self._heap and self._heap[0][0] <= target:
            deadline, _, fut, task = heapq.heappop(self._heap)
            if fut.done():
                continue
            self.t = max(self.t, deadline)
            fut.set_result(None)
            await self._settle([task])
        self.t = target
        await self._settle([])

    async def settle(self) -> None:
        """不前進時間，只讓排隊中的工作跑完。"""
        await self._settle([])
