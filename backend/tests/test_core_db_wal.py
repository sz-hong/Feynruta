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


async def test_writes_run_inline_on_the_loop_thread_when_the_write_lock_is_free(db):
    seen = []
    await db._run(lambda c: seen.append(threading.current_thread() is threading.main_thread()))
    async with db.transaction() as tx:
        tx.execute("INSERT INTO xp_ledger (username, amount, reason_code, ts) VALUES ('a', 1, 'r', 0)")
    assert seen == [True]                              # 不換執行緒：不在 0.5 CPU 下和事件迴圈搶 GIL
    assert len(db.tx_ms) == 1 and db.tx_ms[0] < 1000


async def test_a_held_write_lock_moves_the_write_to_a_thread_and_the_loop_keeps_running(db):
    hold, release = threading.Event(), threading.Event()

    def writer():
        with db._lock:
            hold.set()
            release.wait(5)
    t = threading.Thread(target=writer)
    t.start()
    hold.wait(2)
    ticks = 0
    try:
        job = asyncio.create_task(db.add_xp("amy", None, 1, "r"))
        for _ in range(20):                            # 寫入在等鎖，事件迴圈照樣在跑
            await asyncio.sleep(0.005)
            ticks += 1
        assert not job.done()
    finally:
        release.set()
        t.join()
    await job
    assert ticks == 20 and await db.total_xp("amy") == 1


async def test_wal_is_checkpointed_in_the_background(db, monkeypatch):
    monkeypatch.setattr("backend.store.db.CHECKPOINT_EVERY", 5)
    calls = []
    real = db._checkpoint

    def spy():
        calls.append(threading.current_thread() is threading.main_thread())
        real()
    monkeypatch.setattr(db, "_checkpoint", spy)
    for i in range(12):
        await db.add_xp("amy", None, 1, "r")
        await asyncio.sleep(0)
    if db._ckpt_task is not None:
        await db._ckpt_task
    assert calls and not any(calls)                   # 至少一次，且不在事件迴圈的執行緒
    auto = await db._run(lambda c: c.execute("PRAGMA wal_autocheckpoint").fetchone()[0])
    assert auto == 0


async def test_purge_runs_in_a_thread(db, monkeypatch):
    seen = []
    real = db._run

    async def spy(fn, *a, threaded=False):
        seen.append(threaded)
        return await real(fn, *a, threaded=threaded)
    monkeypatch.setattr(db, "_run", spy)
    await db.purge()
    assert seen and seen[0] is True


async def test_reads_run_inline_on_the_loop_thread_when_the_read_lock_is_free(db):
    seen = []
    await db._read(lambda c: seen.append(threading.current_thread() is threading.main_thread()))
    assert seen == [True]
    hold, release = threading.Event(), threading.Event()

    def reader():
        with db._rlock:
            hold.set()
            release.wait(5)
    t = threading.Thread(target=reader)
    t.start()
    hold.wait(2)
    try:
        job = asyncio.create_task(db._read(lambda c: seen.append(threading.current_thread() is threading.main_thread())))
        await asyncio.sleep(0.02)
        assert not job.done()                          # 鎖被拿著：到執行緒等，事件迴圈不卡
    finally:
        release.set()
        t.join()
    await job
    assert seen == [True, False]
