"""G01 W3perf DEFECT-5d/e：WAL＋synchronous=NORMAL（deployment.md「資料庫的耐久性」）與只讀的第二條連線。"""
from __future__ import annotations

import asyncio
import sqlite3
import threading

import pytest

from backend.store.db import Database


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "w.db"))
    await d.init()
    yield d
    await d.close()


async def test_wal_and_normal_sync_and_incremental_vacuum_on_a_fresh_file(db):
    mode = await db._run(lambda c: c.execute("PRAGMA journal_mode").fetchone()[0])
    sync = await db._run(lambda c: c.execute("PRAGMA synchronous").fetchone()[0])
    vac = await db._run(lambda c: c.execute("PRAGMA auto_vacuum").fetchone()[0])
    assert (mode, sync, vac) == ("wal", 1, 2)          # NORMAL = 1、INCREMENTAL = 2


async def test_committed_rows_survive_without_close(tmp_path):
    """程序當掉（不 close、不 checkpoint）：已 COMMIT 的交易仍在。"""
    path = str(tmp_path / "crash.db")
    d = Database(path)
    await d.init()
    assert await d.create_user("amy", "h")
    c = sqlite3.connect(path)                          # 另一個程序的角度：直接開檔讀
    try:
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    finally:
        c.close()
    await d.close()


async def test_reads_do_not_queue_behind_a_held_write_lock(db):
    assert await db.create_user("amy", "hash")
    hold, release = threading.Event(), threading.Event()

    def writer():
        with db._lock:                                 # 模擬一筆很久的寫入交易
            hold.set()
            release.wait(5)
    t = threading.Thread(target=writer)
    t.start()
    hold.wait(2)
    try:
        assert await asyncio.wait_for(db.get_password_hash("amy"), 1.0) == "hash"
        assert await asyncio.wait_for(db.evidence("amy"), 1.0) == []
    finally:
        release.set()
        t.join()


async def test_reader_sees_each_commit_and_cannot_write(db):
    for i in range(3):
        await db.add_xp("amy", None, 1, "r")
        assert await db.total_xp("amy") == i + 1
    with pytest.raises(sqlite3.OperationalError):
        await db._read(lambda c: c.execute("INSERT INTO xp_ledger (username, amount, reason_code, ts) "
                                            "VALUES ('x', 1, 'r', 0)"))


async def test_memory_database_still_works():
    d = Database(":memory:")
    await d.init()
    assert await d.create_user("amy", "h")
    assert await d.get_password_hash("amy") == "h"
    await d.close()
