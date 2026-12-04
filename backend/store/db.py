"""SQLite 存取（specs/interfaces.md §2.4、§5.5）。所有方法為 async，內部以 asyncio.to_thread 執行。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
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
CREATE TABLE IF NOT EXISTS session_results (
    session_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    mode TEXT NOT NULL,
    report_json TEXT NOT NULL,
    stars INTEGER NOT NULL,
    xp INTEGER NOT NULL,
    ended_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_replays (
    session_id INTEGER PRIMARY KEY,
    replay_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_results (
    username TEXT NOT NULL,
    session_id INTEGER NOT NULL,
    pack_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    assigned INTEGER NOT NULL,
    first_ok INTEGER NOT NULL,
    played_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_mastery (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    interval_level INTEGER NOT NULL,
    next_due TEXT NOT NULL,
    PRIMARY KEY (username, pack_id, concept_id)
);
CREATE TABLE IF NOT EXISTS chapter_stage (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    probe_passed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (username, pack_id, chapter_id)
);
CREATE TABLE IF NOT EXISTS lesson_book (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    point_id TEXT NOT NULL,
    quote TEXT,
    correction TEXT,
    bet_level INTEGER,
    created_at TEXT NOT NULL,
    due_d1 TEXT NOT NULL,
    due_d7 TEXT NOT NULL,
    d1_done INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS expedition_saves (
    username TEXT NOT NULL,
    pack_id TEXT NOT NULL,
    state TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (username, pack_id)
);

CREATE TABLE IF NOT EXISTS user_badges (
    username TEXT NOT NULL,
    badge_code TEXT NOT NULL,
    tier TEXT NOT NULL,
    earned_at TEXT NOT NULL,
    PRIMARY KEY (username, badge_code)
);
"""

_LESSON_TIMES = ("created_at", "due_d1", "due_d7", "resolved_at")


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _lesson(row) -> dict:
    d = dict(row)
    for k in _LESSON_TIMES:
        d[k] = _dt(d[k])
    d["d1_done"] = bool(d["d1_done"])
    return d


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

    # ------------------------------------------------------------------ M3（interfaces §5.5）

    async def session_members(self, session_id: int) -> dict[str, str]:
        rows = await self._run(lambda c: c.execute(
            "SELECT username, team FROM session_members WHERE session_id=?", (session_id,)).fetchall())
        return {r["username"]: r["team"] for r in rows}

    async def save_session_result(self, session_id: int, username: str, mode: str, report: dict,
                                  stars: int, xp: int, ended_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT INTO session_results (session_id, username, mode, report_json, stars, xp, ended_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (session_id, username, mode, json.dumps(report, ensure_ascii=False), stars, xp, _iso(ended_at))))

    async def history(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT r.session_id, s.pack_id, r.mode, r.stars, r.xp, r.ended_at FROM session_results r "
            "JOIN sessions s ON s.id = r.session_id WHERE r.username=? ORDER BY r.ended_at DESC, r.session_id DESC",
            (username,)).fetchall())
        return [dict(r) for r in rows]

    async def reports(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT session_id, report_json, ended_at FROM session_results WHERE username=? "
            "ORDER BY ended_at, session_id", (username,)).fetchall())
        return [{**json.loads(r["report_json"]), "session_id": r["session_id"], "ended_at": r["ended_at"]}
                for r in rows]

    async def save_replay(self, session_id: int, replay: dict) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO session_replays (session_id, replay_json) VALUES (?,?)",
            (session_id, json.dumps(replay, ensure_ascii=False))))

    async def replay(self, session_id: int) -> dict | None:
        row = await self._run(lambda c: c.execute(
            "SELECT replay_json FROM session_replays WHERE session_id=?", (session_id,)).fetchone())
        return json.loads(row["replay_json"]) if row else None

    async def add_concept_result(self, username: str, session_id: int, pack_id: str, chapter_id: str,
                                 concept_id: str, assigned: int, first_ok: int, played_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT INTO concept_results VALUES (?,?,?,?,?,?,?,?)",
            (username, session_id, pack_id, chapter_id, concept_id, assigned, first_ok, _iso(played_at))))

    async def recent_concept_results(self, username: str, pack_id: str, chapter_id: str,
                                     n: int = 3) -> list[tuple[int, int]]:
        rows = await self._run(lambda c: c.execute(
            "SELECT assigned, first_ok FROM concept_results WHERE username=? AND pack_id=? AND chapter_id=? "
            "ORDER BY played_at DESC, rowid DESC LIMIT ?", (username, pack_id, chapter_id, n)).fetchall())
        return [(r["assigned"], r["first_ok"]) for r in rows]

    async def get_mastery(self, username: str, pack_id: str, concept_id: str) -> tuple[int, datetime] | None:
        row = await self._run(lambda c: c.execute(
            "SELECT interval_level, next_due FROM concept_mastery WHERE username=? AND pack_id=? AND concept_id=?",
            (username, pack_id, concept_id)).fetchone())
        return (row["interval_level"], _dt(row["next_due"])) if row else None

    async def set_mastery(self, username: str, pack_id: str, concept_id: str, level: int, next_due: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO concept_mastery VALUES (?,?,?,?,?)",
            (username, pack_id, concept_id, level, _iso(next_due))))

    async def mastery_list(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT pack_id, concept_id, interval_level, next_due FROM concept_mastery WHERE username=? "
            "ORDER BY next_due", (username,)).fetchall())
        return [{**dict(r), "next_due": _dt(r["next_due"])} for r in rows]

    async def get_stage(self, username: str, pack_id: str, chapter_id: str) -> tuple[str, bool]:
        row = await self._run(lambda c: c.execute(
            "SELECT stage, probe_passed FROM chapter_stage WHERE username=? AND pack_id=? AND chapter_id=?",
            (username, pack_id, chapter_id)).fetchone())
        return (row["stage"], bool(row["probe_passed"])) if row else ("novice", False)

    async def set_stage(self, username: str, pack_id: str, chapter_id: str, stage: str, probe_passed: bool) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO chapter_stage VALUES (?,?,?,?,?)",
            (username, pack_id, chapter_id, stage, int(probe_passed))))

    async def stages(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT pack_id, chapter_id, stage, probe_passed FROM chapter_stage WHERE username=?",
            (username,)).fetchall())
        return [{**dict(r), "probe_passed": bool(r["probe_passed"])} for r in rows]

    async def add_lesson(self, username: str, pack_id: str, concept_id: str, point_id: str, quote: str | None,
                         correction: str | None, bet_level: int | None, created_at: datetime,
                         due_d1: datetime, due_d7: datetime) -> int:
        def task(c):
            cur = c.execute(
                "INSERT INTO lesson_book (username, pack_id, concept_id, point_id, quote, correction, bet_level, "
                "created_at, due_d1, due_d7) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (username, pack_id, concept_id, point_id, quote, correction, bet_level,
                 _iso(created_at), _iso(due_d1), _iso(due_d7)))
            return cur.lastrowid
        return await self._run(task)

    async def open_lessons(self, username: str, pack_id: str, concept_id: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT * FROM lesson_book WHERE username=? AND pack_id=? AND concept_id=? AND resolved_at IS NULL "
            "ORDER BY id", (username, pack_id, concept_id)).fetchall())
        return [_lesson(r) for r in rows]

    async def update_lesson(self, lesson_id: int, fields: dict) -> None:
        allowed = {"d1_done", "due_d7", "resolved_at", "due_d1"}
        items = [(k, v) for k, v in fields.items() if k in allowed]
        if not items:
            return
        values = [(_iso(v) if isinstance(v, datetime) else int(v) if isinstance(v, bool) else v) for _, v in items]
        sql = "UPDATE lesson_book SET " + ", ".join(f"{k}=?" for k, _ in items) + " WHERE id=?"
        await self._run(lambda c: c.execute(sql, (*values, lesson_id)))

    async def lessons(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT * FROM lesson_book WHERE username=? ORDER BY id", (username,)).fetchall())
        return [_lesson(r) for r in rows]

    async def badges(self, username: str) -> dict[str, str]:
        rows = await self._run(lambda c: c.execute(
            "SELECT badge_code, tier FROM user_badges WHERE username=?", (username,)).fetchall())
        return {r["badge_code"]: r["tier"] for r in rows}

    async def set_badge(self, username: str, code: str, tier: str, earned_at: datetime) -> None:
        await self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO user_badges VALUES (?,?,?,?)", (username, code, tier, _iso(earned_at))))

    async def xp_by_reason(self, username: str) -> dict[str, int]:
        rows = await self._run(lambda c: c.execute(
            "SELECT reason_code, SUM(amount) AS total FROM xp_ledger WHERE username=? GROUP BY reason_code",
            (username,)).fetchall())
        return {r["reason_code"]: r["total"] for r in rows}

    # ------------------------------------------------------------------ 島嶼探險存檔（specs/expedition.md §10）

    async def get_expedition_save(self, username: str, pack_id: str) -> dict | None:
        row = await self._run(lambda c: c.execute(
            "SELECT state FROM expedition_saves WHERE username=? AND pack_id=?", (username, pack_id)).fetchone())
        return json.loads(row["state"]) if row else None

    async def save_expedition(self, username: str, pack_id: str, state: dict) -> None:
        text = json.dumps(state, ensure_ascii=False)
        now = datetime.now(timezone.utc).isoformat()

        def run(c):
            c.execute("INSERT INTO expedition_saves (username, pack_id, state, updated_at) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(username, pack_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
                      (username, pack_id, text, now))
            c.commit()
        await self._run(run)

    async def list_expedition_saves(self, username: str) -> list[dict]:
        rows = await self._run(lambda c: c.execute(
            "SELECT pack_id, state, updated_at FROM expedition_saves WHERE username=? ORDER BY updated_at DESC",
            (username,)).fetchall())
        return [{"pack_id": r["pack_id"], "state": json.loads(r["state"]), "updated_at": r["updated_at"]} for r in rows]

    async def delete_expedition_save(self, username: str, pack_id: str) -> None:
        def run(c):
            c.execute("DELETE FROM expedition_saves WHERE username=? AND pack_id=?", (username, pack_id))
            c.commit()
        await self._run(run)

    async def add_session_member(self, session_id: int, username: str, team: str = "A") -> None:
        """探險可以中途加入：把新成員記到場次裡（歷史與重播用）。"""
        await self._run(lambda c: c.execute(
            "INSERT OR IGNORE INTO session_members (session_id, username, team) VALUES (?, ?, ?)",
            (session_id, username, team)))
