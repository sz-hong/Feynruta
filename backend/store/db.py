"""SQLite 存取（specs/interfaces.md §2.4）。所有方法為 async，內部以 asyncio.to_thread 執行。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_code TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT
);
CREATE TABLE IF NOT EXISTS session_members (
    session_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    team TEXT NOT NULL,
    is_ai INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    ts REAL NOT NULL,
    username TEXT,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS xp_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    session_id INTEGER,
    amount INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    ts REAL NOT NULL
);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    async def _run(self, fn, *args):
        def task():
            with self._lock:
                conn = self._connect()
                out = fn(conn, *args)
                conn.commit()
                return out

        return await asyncio.to_thread(task)

    async def init(self) -> None:
        await self._run(lambda c: c.executescript(_SCHEMA))

    async def close(self) -> None:
        def task():
            with self._lock:
                if self._conn is not None:
                    self._conn.close()
                    self._conn = None

        await asyncio.to_thread(task)

    async def create_user(self, username: str, password_hash: str) -> bool:
        def fn(c: sqlite3.Connection) -> bool:
            try:
                c.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (username, password_hash, time.time()),
                )
                return True
            except sqlite3.IntegrityError:
                return False

        return await self._run(fn)

    async def get_password_hash(self, username: str) -> str | None:
        def fn(c):
            row = c.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()
            return row["password_hash"] if row else None

        return await self._run(fn)

    async def create_session(
        self, room_code: str, pack_id: str, settings: dict, members: list[tuple[str, str]]
    ) -> int:
        def fn(c):
            cur = c.execute(
                "INSERT INTO sessions (room_code, pack_id, settings_json, started_at) VALUES (?, ?, ?, ?)",
                (room_code, pack_id, json.dumps(settings, ensure_ascii=False), time.time()),
            )
            sid = cur.lastrowid
            c.executemany(
                "INSERT INTO session_members (session_id, username, team, is_ai) VALUES (?, ?, ?, 0)",
                [(sid, u, t) for u, t in members],
            )
            return sid

        return await self._run(fn)

    async def log_event(self, session_id: int, username: str | None, type: str, payload: dict) -> None:
        def fn(c):
            row = c.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events WHERE session_id = ?", (session_id,)).fetchone()
            c.execute(
                "INSERT INTO events (session_id, seq, ts, username, type, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, row["m"] + 1, time.time(), username, type, json.dumps(payload, ensure_ascii=False, default=str)),
            )

        await self._run(fn)

    async def events(self, session_id: int) -> list[dict[str, Any]]:
        def fn(c):
            rows = c.execute(
                "SELECT seq, username, type, payload_json FROM events WHERE session_id = ? ORDER BY seq", (session_id,)
            ).fetchall()
            return [
                {"seq": r["seq"], "username": r["username"], "type": r["type"], "payload": json.loads(r["payload_json"])}
                for r in rows
            ]

        return await self._run(fn)

    async def end_session(self, session_id: int, reason: str) -> None:
        await self._run(
            lambda c: c.execute(
                "UPDATE sessions SET ended_at = ?, end_reason = ? WHERE id = ?", (time.time(), reason, session_id)
            )
        )

    async def add_xp(self, username: str, session_id: int | None, amount: int, reason_code: str) -> None:
        await self._run(
            lambda c: c.execute(
                "INSERT INTO xp_ledger (username, session_id, amount, reason_code, ts) VALUES (?, ?, ?, ?, ?)",
                (username, session_id, amount, reason_code, time.time()),
            )
        )

    async def total_xp(self, username: str) -> int:
        def fn(c):
            row = c.execute("SELECT COALESCE(SUM(amount), 0) AS s FROM xp_ledger WHERE username = ?", (username,)).fetchone()
            return int(row["s"])

        return await self._run(fn)
