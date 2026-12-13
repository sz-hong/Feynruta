"""防濫用：限流與 AI 呼叫額度（specs/deployment.md「資安」）。

全部只在記憶體、單一程序內有效（與 TokenStore 相同）；伺服器重啟就歸零。
"""
from __future__ import annotations

import time
from typing import Callable, Optional


class RateLimiter:
    """Token bucket：每個 key 最多累積 burst 個額度，每秒補 rate 個。

    例：RateLimiter(rate=5 / 60, burst=5) ＝ 一次最多 5 次，之後每 12 秒補 1 次。
    """

    def __init__(self, rate: float, burst: float, clock: Optional[Callable[[], float]] = None,
                 max_keys: int = 50_000) -> None:
        self.rate, self.burst = rate, burst
        self.clock = clock or time.monotonic
        self.max_keys = max_keys
        self._buckets: dict[str, tuple[float, float]] = {}     # key → (剩餘額度, 上次更新時間)

    @classmethod
    def per(cls, count: int, window_sec: float) -> Optional["RateLimiter"]:
        """window_sec 秒內最多 count 次（一次用完之後平均補回）；count 為 0 表示不限，回傳 None。"""
        return cls(count / window_sec, count) if count > 0 else None

    def _tokens(self, key: str, now: float) -> float:
        tokens, last = self._buckets.get(key, (self.burst, now))
        return min(self.burst, tokens + (now - last) * self.rate)

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = self.clock()
        tokens = self._tokens(key, now)
        if tokens < cost:
            self._buckets[key] = (tokens, now)
            return False
        if key not in self._buckets and len(self._buckets) >= self.max_keys:
            self._prune(now)
        self._buckets[key] = (tokens - cost, now)
        return True

    def retry_after(self, key: str, cost: float = 1.0) -> float:
        """還要等幾秒才夠 cost 個額度。"""
        tokens = self._tokens(key, self.clock())
        return 0.0 if tokens >= cost or self.rate <= 0 else (cost - tokens) / self.rate

    def _prune(self, now: float) -> None:
        """丟掉已經補滿的 key（等同沒用過），避免被大量不同 key 撐爆記憶體。"""
        full = [k for k, (t, last) in self._buckets.items() if t + (now - last) * self.rate >= self.burst]
        for k in full:
            del self._buckets[k]
        if len(self._buckets) >= self.max_keys:          # 還是太多：清掉最舊的一半
            for k, _ in sorted(self._buckets.items(), key=lambda kv: kv[1][1])[: self.max_keys // 2]:
                del self._buckets[k]


class AIBudget:
    """AI 呼叫額度：每位玩家每小時、整台伺服器每小時。超過就不呼叫 AI，改用備案（規則判定）。"""

    def __init__(self, per_user_hour: int, global_hour: int, clock: Optional[Callable[[], float]] = None) -> None:
        self.user = RateLimiter(per_user_hour / 3600, per_user_hour, clock) if per_user_hour > 0 else None
        self.all = RateLimiter(global_hour / 3600, global_hour, clock) if global_hour > 0 else None
        self.denied = 0

    def allow(self, user: Optional[str]) -> bool:
        """先看個人額度再扣全站額度；個人額度不足時不扣全站。"""
        if self.user is not None and user is not None and self.user.retry_after(user) > 0:
            self.denied += 1
            return False
        if self.all is not None and not self.all.allow("*"):
            self.denied += 1
            return False
        if self.user is not None and user is not None:
            self.user.allow(user)
        return True


def client_ip(headers, peer: Optional[str], header: str) -> str:
    """連線來源 IP。header 為空時用 TCP 對端位址；部署在反向代理後面時設成代理覆寫的標頭
    （例如 Render 前面的 Cloudflare 會設 True-Client-IP）。不用 X-Forwarded-For 最左邊那個：
    那是 Client 自己可以填的。"""
    if header:
        value = headers.get(header)
        if value:
            return value.split(",")[0].strip()[:64]
    return peer or "unknown"
