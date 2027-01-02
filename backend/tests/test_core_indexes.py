"""G01 W3perf2：長跑時每筆動作都查的語句要走索引（SYNC §11.5「索引」）。

30 分鐘長跑的延遲隨時間上升：每筆動作交易的 `SELECT MAX(seq) FROM events WHERE session_id=?` 沒有索引，
隨 events 總列數線性變慢。"""
from __future__ import annotations

import sqlite3

import pytest

from backend.store.db import Database

HOT = [
    ("SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id = ?", "ix_events_session_seq"),
    ("SELECT seq, username, type, payload_json FROM events WHERE session_id = ? ORDER BY seq", "ix_events_session_seq"),
    ("SELECT username, team FROM session_members WHERE session_id=?", "ix_session_members_session"),
    ("SELECT COALESCE(SUM(amount), 0) AS s FROM xp_ledger WHERE username = ?", "ix_xp_ledger_user"),
]


def plan(c, sql):
    return " ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql, (1,)).fetchall())


@pytest.mark.parametrize("sql,index", HOT)
async def test_hot_queries_use_an_index(tmp_path, sql, index):
    d = Database(str(tmp_path / "i.db"))
    await d.init()
    await d.close()
    c = sqlite3.connect(d.path)
    try:
        assert index in plan(c, sql)
    finally:
        c.close()


async def test_an_existing_database_gets_the_indexes_on_startup(tmp_path):
    path = str(tmp_path / "old.db")
    d = Database(path)
    await d.init()
    await d.close()
    c = sqlite3.connect(path)                              # 本規則之前建立的資料庫：沒有這些索引
    for _, index in HOT:
        c.execute(f"DROP INDEX IF EXISTS {index}")
    c.commit()
    c.close()
    d = Database(path)
    await d.init()
    await d.close()
    c = sqlite3.connect(path)
    try:
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert {i for _, i in HOT} <= names
        assert c.execute("PRAGMA user_version").fetchone()[0] == 1   # 不改版本：只新增索引
    finally:
        c.close()
