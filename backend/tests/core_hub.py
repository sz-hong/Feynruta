"""G01 測試共用：不經 WebSocket 直接驅動 Hub（假連線、注入時鐘、可替換的探險狀態機）。"""
from __future__ import annotations

import itertools
import json
from typing import Optional

from backend.config import Settings
from backend.game.expedition import ExpeditionGame
from backend.tests.fake_clock import FakeClock


class FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.closed: Optional[int] = None

    async def send_json(self, message: dict) -> None:
        self.sent.append(json.loads(json.dumps(message, default=str)))

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def close(self, code: int = 1000) -> None:
        self.closed = code


class TimedExpedition(ExpeditionGame):
    """探險狀態機加上可控的截止時間（lab-engine 的 next_deadline／on_timer 尚未實作前，用來驗 Hub 端）。"""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.deadline: Optional[float] = None
        self.calls: list[tuple] = []
        self.timer_items = lambda now: []
        self.giveups = 0

    def next_deadline(self):
        return self.deadline

    def on_timer(self, now):
        self.calls.append(("timer", now))
        items = self.timer_items(now)
        if self.deadline is not None and self.deadline <= now and not items:
            self.deadline = None                    # 沒有要做的事：截止時間已處理
        return items

    def on_timer_giveup(self, now):
        self.giveups += 1
        self.deadline = None
        return []

    def on_grace_expired(self, user):
        self.calls.append(("grace", user))
        return super().on_grace_expired(user)


class Harness:
    def __init__(self, hub, clock: FakeClock) -> None:
        self.hub, self.clock = hub, clock
        clock.busy_checks.append(self._timer_busy)
        self.conns: dict = {}
        self._req = itertools.count(100)

    def _timer_busy(self) -> bool:
        """擴充房的截止時間 task 正在處理（或已到期、還沒開始）：FakeClock 等它跑完再前進。"""
        for room in list(self.hub.lobby.rooms.values()):
            rt = getattr(room, "_timer", None)
            if rt is None:
                continue
            if rt.busy:
                return True
            if rt.task is not None and not rt.task.done() and rt.at is not None and rt.at <= self.clock() \
                    and not self.clock._blocked_on_clock(rt.task):
                return True
        return False

    async def connect(self, user: str):
        from backend.main import Connection
        conn = Connection(FakeWS(), user)
        self.conns[user] = conn
        await self.hub.on_authenticated(conn)
        return conn

    def sent(self, user: str) -> list[dict]:
        return self.conns[user].ws.sent

    def types(self, user: str) -> list[str]:
        return [m["type"] for m in self.sent(user)]

    async def send(self, user: str, msg_type: str, payload: Optional[dict] = None) -> dict:
        """送一則訊息並回傳對應 req_id 的 RESULT 或 ERROR。"""
        req_id = next(self._req)
        conn = self.conns[user]
        await self.hub.handle(conn, {"type": msg_type, "req_id": req_id, "payload": payload or {}})
        for m in conn.ws.sent:
            if m.get("req_id") == req_id and m["type"] in ("RESULT", "ERROR"):
                return m
        raise AssertionError(f"no reply to {msg_type}")

    async def disconnect(self, user: str) -> None:
        await self.hub.on_disconnected(self.conns[user])

    def room(self, user: str):
        return self.hub.lobby.room_of(user)


def settings(tmp_path, packs_dir, **kw) -> Settings:
    return Settings(db_path=str(tmp_path / "hub.db"), packs_dir=str(packs_dir), **kw)
