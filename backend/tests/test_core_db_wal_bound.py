"""G01 W5.9：WAL 有上限（deployment.md「資料庫的耐久性」）。

只做 PASSIVE checkpoint 時，持續寫入下 WAL 永遠不會整個 checkpoint 完、也就永遠不會從頭重寫（soak：974 MB）。
W5.10 起：背景 checkpoint 在鎖外反覆 PASSIVE，WAL 用到上限的一部分時短暫拿寫入鎖與讀取鎖寫回最後幾頁，
下一筆寫入從頭重用 WAL（restarts）；真正的 TRUNCATE 只在啟動、關閉與超過硬上限時（truncations）。"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time

import pytest

import backend.store.db as dbmod
from backend.store.db import Database

ROW = 4096
ROWS = 64


async def _churn(db, path, n, sample):
    """n 筆小交易（反覆改寫同一批列，像存檔），每筆之間讓出事件迴圈給讀取。回傳看到的最大 WAL 大小。"""
    biggest = 0
    for i in range(n):
        v = bytes([i % 251]) * ROW
        await db._run(lambda c, i=i, v=v: c.execute("INSERT OR REPLACE INTO t(k, v) VALUES (?, ?)", (i % ROWS, v)))
        await db._run(lambda c, i=i: c.execute("INSERT INTO log(i) VALUES (?)", (i,)))
        if i % sample == 0:
            biggest = max(biggest, os.path.getsize(path + "-wal") if os.path.exists(path + "-wal") else 0)
            await asyncio.sleep(0)
    if db._ckpt_task is not None:
        await db._ckpt_task
    return biggest


@pytest.fixture
async def make(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "CHECKPOINT_EVERY", 20)
    made = []

    async def build(limit_bytes, slow_s=0.02):
        path = str(tmp_path / f"wal{len(made)}.db")
        db = Database(path)
        db.wal_max_bytes = limit_bytes
        await db.init()
        await db._run(lambda c: c.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v BLOB)"))
        await db._run(lambda c: c.execute("CREATE TABLE log(i INTEGER)"))
        real = db._passive

        def slow(conn):                                   # 慢的 checkpoint：PASSIVE 期間寫入照常進來
            time.sleep(slow_s)
            return real(conn)
        db._passive = slow
        made.append(db)
        return db, path
    yield build
    for db in made:
        await db.close()


async def test_wal_stays_bounded_under_continuous_writes_and_reads(make):
    limit = 512 * 1024
    db, path = await make(limit)
    stop = threading.Event()
    reads = []

    def reader():                                         # 另一個執行緒不停地讀（短的讀取交易，中間有空檔）
        while not stop.is_set():
            reads.append(db._read_sync(lambda c: c.execute("SELECT COUNT(*) FROM log").fetchone()[0]))
    t = threading.Thread(target=reader)
    t.start()
    try:
        biggest = await _churn(db, path, 3000, sample=10)
    finally:
        stop.set()
        t.join()
    # 上限：門檻 + 一個 checkpoint 週期內的寫入（CHECKPOINT_EVERY 筆 × 每筆幾頁）+ 慢 checkpoint 期間的寫入
    assert biggest < dbmod.WAL_HARD_FACTOR * limit + 128 * 1024, (biggest, db.wal_truncations, db.wal_truncate_skips, list(db.wal_pause_ms)[-5:])
    assert db.wal_restarts + db.wal_truncations > 0
    assert reads and reads == sorted(reads)               # 讀到的是遞增的已提交狀態
    n = await db._run(lambda c: c.execute("SELECT COUNT(*), COUNT(DISTINCT i) FROM log").fetchone())
    assert tuple(n) == (3000, 3000)                       # 一筆都沒丟


async def test_committed_rows_survive_a_crash_after_truncation(make, tmp_path):
    db, path = await make(256 * 1024, slow_s=0)
    await _churn(db, path, 1500, sample=50)
    assert db.wal_restarts + db.wal_truncations > 0
    c = sqlite3.connect(path)                             # 不 close：另一個程序直接開檔讀（程序當掉的角度）
    try:
        assert c.execute("SELECT COUNT(*) FROM log").fetchone()[0] == 1500
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()


async def test_below_the_limit_only_passive_runs(make):
    db, path = await make(64 * 1024 * 1024, slow_s=0)
    await _churn(db, path, 300, sample=50)
    assert db.wal_truncations == 0 and db.wal_restarts == 0


async def test_a_long_reader_delays_but_cannot_block_the_truncation_forever(make):
    """另一條連線的長讀取交易釘住 WAL：這一輪放棄（不讓寫入一直停），讀取結束後的輪次照樣截斷。"""
    now = [1000.0]
    db, path = await make(256 * 1024, slow_s=0)
    db.clock = lambda: now[0]
    await _churn(db, path, 50, sample=50)
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN")
    other.execute("SELECT COUNT(*) FROM log").fetchone()            # 讀取交易一直開著
    t0 = time.perf_counter()
    await _churn(db, path, 600, sample=50)
    assert time.perf_counter() - t0 < 5                   # 寫入沒被卡住：放棄後 WAL_RETRY_S 內不再試
    assert db.wal_truncate_skips == 1 and max(db.wal_pause_ms) < 1000
    other.execute("COMMIT")
    other.close()
    now[0] += dbmod.WAL_RETRY_S
    done = db.wal_restarts + db.wal_truncations
    await _churn(db, path, 600, sample=50)
    assert db.wal_restarts + db.wal_truncations > done


async def test_reads_are_not_blocked_while_the_wal_is_finished(make):
    db, path = await make(256 * 1024, slow_s=0)
    gate, go = threading.Event(), threading.Event()
    real = db._finish_wal

    def slow_finish(conn):                                # 拿著寫入鎖寫回最後幾頁：這段期間讀取照樣進行
        with db._lock:
            gate.set()
            go.wait(5)
        real(conn)
    db._finish_wal = slow_finish
    job = asyncio.create_task(_churn(db, path, 600, sample=50))
    while not gate.is_set():
        await asyncio.sleep(0.01)
    assert await asyncio.wait_for(db._read(lambda c: c.execute("SELECT COUNT(*) FROM log").fetchone()[0]), 1.0) > 0
    go.set()
    await job


def test_setting_and_hub_wiring(tmp_path, monkeypatch):
    from backend.config import Settings, get_settings
    assert Settings().db_wal_max_mb == 64
    monkeypatch.setenv("FEYNRUTA_DB_WAL_MAX_MB", "16")
    assert get_settings().db_wal_max_mb == 16
    from backend import main
    hub = main.Hub(Settings(db_path=str(tmp_path / "h.db"), db_wal_max_mb=16))
    assert hub.db.wal_max_bytes == 16 * 1024 * 1024


# ---------------------------------------------------------------- 清除（W5.9：伺服器映像檔的 SQLite 預設 secure_delete=1）

async def test_purge_is_chunked_so_the_wal_stays_bounded(make, monkeypatch):
    """啟動時的清除是最大的一筆寫入：一筆交易刪掉全部過期的 exp_lab_actions（secure_delete=1 時 soak 寫了 350 MB WAL）。
    一筆交易的 WAL 截不掉，所以清除分批（PURGE_CHUNK 列一筆交易），批與批之間 WAL 超過上限就先截斷。"""
    monkeypatch.setattr(dbmod, "PURGE_CHUNK", 500)
    db, path = await make(512 * 1024, slow_s=0)
    db._connect().execute("PRAGMA secure_delete=1")          # 同伺服器映像檔（Debian 的 SQLite 編譯 SECURE_DELETE）
    old = time.time() - 30 * 86400

    def seed(c):
        for s in range(40):
            sid = c.execute("INSERT INTO sessions (room_code, pack_id, settings_json, started_at, ended_at) "
                            "VALUES ('R', 'p', '{}', ?, ?)", (old, old)).lastrowid
            c.executemany("INSERT INTO exp_lab_actions VALUES (?, ?, ?, 'l', 'a', 'h', ?, ?)",
                          [(sid, f"u{i % 4}", f"a{i}", "x" * 1500, old) for i in range(250)])
    await db._run(seed)
    await db._run(lambda c: None)
    db._checkpoint()
    sizes = []
    real = db._run

    async def spy(fn, *a, threaded=False):
        out = await real(fn, *a, threaded=threaded)
        sizes.append(db._wal_size())
        return out
    monkeypatch.setattr(db, "_run", spy)
    stats = await db.purge(now=time.time())
    assert stats["actions_deleted"] == 10_000
    assert await real(lambda c: c.execute("SELECT COUNT(*) FROM exp_lab_actions").fetchone()[0]) == 0
    assert len(sizes) > 10 and max(sizes) < dbmod.WAL_HARD_FACTOR * 512 * 1024 + 2 * 1024 * 1024, max(sizes)


# ---------------------------------------------------------------- 取消、關閉、硬上限不成立時

async def test_a_cancelled_writer_waiting_for_the_checkpoint_does_not_write(make):
    db, path = await make(256 * 1024, slow_s=0)
    gate, go = threading.Event(), threading.Event()

    def stuck():
        gate.set()
        go.wait(5)
    db._ckpt_task = asyncio.get_running_loop().create_task(asyncio.to_thread(stuck))
    while not gate.is_set():
        await asyncio.sleep(0.005)
    db._wal_size = lambda: 10 * db.wal_max_bytes * dbmod.WAL_HARD_FACTOR     # WAL 在硬上限之上：寫入要等
    job = asyncio.create_task(db._run(lambda c: c.execute("INSERT INTO log(i) VALUES (-1)")))
    await asyncio.sleep(0.05)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    go.set()
    await db._ckpt_task
    del db._wal_size
    assert await db._run(lambda c: c.execute("SELECT COUNT(*) FROM log WHERE i = -1").fetchone()[0]) == 0


async def test_a_failed_checkpoint_does_not_fail_the_waiting_write(make):
    db, path = await make(256 * 1024, slow_s=0)

    async def boom():
        await asyncio.sleep(0.02)
        raise RuntimeError("checkpoint broke")
    db._ckpt_task = asyncio.create_task(boom())
    db._wal_size = lambda: 10 * db.wal_max_bytes * dbmod.WAL_HARD_FACTOR
    await db._run(lambda c: c.execute("INSERT INTO log(i) VALUES (-2)"))
    del db._wal_size
    assert await db._run(lambda c: c.execute("SELECT COUNT(*) FROM log WHERE i = -2").fetchone()[0]) == 1


async def test_close_waits_for_a_truncation_in_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "CHECKPOINT_EVERY", 10**9)
    monkeypatch.setattr(dbmod, "WAL_PROBE_EVERY", 10**9)
    path = str(tmp_path / "close.db")
    db = Database(path)
    db.wal_max_bytes = 128 * 1024
    await db.init()
    await db._run(lambda c: c.execute("CREATE TABLE log(i INTEGER, v BLOB)"))
    for i in range(200):
        await db._run(lambda c, i=i: c.execute("INSERT INTO log VALUES (?, ?)", (i, b"x" * 3000)))
    inside, go = threading.Event(), threading.Event()
    real = db._truncate_wal

    def slow(conn):
        inside.set()
        go.wait(5)
        real(conn)
    db._truncate_wal = slow
    db._ckpt_task = asyncio.get_running_loop().create_task(asyncio.to_thread(db._checkpoint))
    while not inside.is_set():
        await asyncio.sleep(0.005)
    closing = asyncio.create_task(db.close())
    await asyncio.sleep(0.05)
    assert not closing.done()                             # 關閉在等進行中的截斷
    go.set()
    await closing
    assert db._conn is None and db._cconn is None and db.wal_truncations == 1
    c = sqlite3.connect(path)
    try:
        assert c.execute("SELECT COUNT(*) FROM log").fetchone()[0] == 200
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()


async def test_when_truncation_keeps_failing_the_wal_is_over_the_hard_limit_and_it_is_counted_and_logged(make, caplog):
    """長的讀取釘住 WAL 時硬上限不成立（寫入只在 checkpoint 進行中才等）：計數並記警告。"""
    now = [1000.0]
    db, path = await make(128 * 1024, slow_s=0)
    db.clock = lambda: now[0]
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN")
    other.execute("SELECT COUNT(*) FROM log").fetchone()
    try:
        for _ in range(4):
            await _churn(db, path, 300, sample=50)
            now[0] += dbmod.WAL_RETRY_S
    finally:
        other.execute("COMMIT")
        other.close()
    assert db._wal_size() > dbmod.WAL_HARD_FACTOR * db.wal_max_bytes or db.wal_over_hard > 0
    assert db.wal_over_hard > 0 and "could not be truncated" in caplog.text
