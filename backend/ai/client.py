"""AI 呼叫規則：逾時、總共 3 次嘗試、重試通知（specs/ai.md §2、interfaces §4.2）。"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Optional, Protocol

TIMEOUTS: dict[str, float] = {
    "verify_bridge": 15,
    "verify_repair": 15,
    "judge_question": 10,
    "generate_fog": 30,
}
MAX_ATTEMPTS = 3


class RetryableAIError(Exception):
    """逾時、連線錯誤、429、5xx：可以重試。"""


class FatalAIError(Exception):
    """其他 4xx、拒答、輸出格式錯誤：不重試。"""


class AIUnavailable(Exception):
    """放棄呼叫，改用備案。"""


class AIBackend(Protocol):
    async def call(self, kind: str, data: dict, timeout: float) -> dict: ...


class AIRunner:
    def __init__(self, backend: AIBackend, timeouts: Optional[dict[str, float]] = None,
                 max_attempts: int = MAX_ATTEMPTS) -> None:
        self.backend = backend
        self.timeouts = dict(timeouts or TIMEOUTS)
        self.max_attempts = max_attempts

    async def run(self, kind: str, data: dict,
                  on_retry: Optional[Callable[[int], Awaitable[None]]] = None) -> dict:
        if kind not in self.timeouts:
            raise AIUnavailable(f"unknown kind {kind}")
        budget = self.timeouts[kind]
        start = time.monotonic()

        async def attempts() -> dict:
            for attempt in range(1, self.max_attempts + 1):
                remaining = max(0.001, budget - (time.monotonic() - start))
                try:
                    return await self.backend.call(kind, data, remaining)
                except FatalAIError as exc:
                    raise AIUnavailable(str(exc)) from exc
                except RetryableAIError as exc:
                    if attempt >= self.max_attempts:
                        raise AIUnavailable(str(exc)) from exc
                    if on_retry is not None:
                        await on_retry(attempt + 1)
            raise AIUnavailable("no attempts")

        try:
            return await asyncio.wait_for(attempts(), timeout=budget)
        except asyncio.TimeoutError as exc:
            raise AIUnavailable("timeout") from exc
