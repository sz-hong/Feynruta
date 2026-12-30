"""G01 W5.10：WAL 有上限，而且停寫很短（SPEC-EXP-SYNC §11.3：交易 p95 < 50 ms）。

0.5 CPU 的實測：拿著寫入鎖的 110–130 ms 裡，60–100 ms 是 CFS 節流、16–19 ms 是寫回剩下的頁面與截斷檔案（ftruncate
64 MB 要釋放頁快取）；fsync 本身不到 1 ms。所以大部分寫回在鎖外反覆 PASSIVE，鎖內只寫回最後幾頁，不截斷檔案：
全部寫回、沒有讀取釘住時，下一筆寫入從頭重用 WAL（檔案大小不再長）。真正的 TRUNCATE 只在啟動、關閉與超過硬上限時。

決定性的模擬：checkpoint 連線換成每寫回一頁就睡 COST 秒的替身（寫回量與時間成正比），量寫入被擋多久。"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time

import pytest

import backend.store.db as dbmod
from backend.store.db import Database

COST = 0.001            # 每寫回一頁 1 ms：模擬的 checkpoint 每秒約寫回 4 MB，比下面的寫入（每秒約 2.4 MB）快
FRAME = 4096 + 24
HELD_MAX = 64           # 停寫期間最多寫回幾頁：估計的尾巴（32）加上估計之後到拿到鎖之間的幾筆寫入


class _Rows:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [self.row]


class SlowCheckpointConn:
    """sqlite3 連線的替身：wal_checkpoint 依實際寫回的頁數睡 COST 秒（在呼叫的執行緒、拿著呼叫端已拿的鎖）。"""

    def __init__(self, path):
        self.real = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.copied_total = 0
        self.calls = []
        self.writes_stopped = False        # 停寫中（_stop_writes 到 _resume_writes）
        self.held = []                     # 每次停寫期間寫回的頁數

    def execute(self, sql, *a):
        if "wal_checkpoint" not in sql:
            return self.real.execute(sql, *a)
        before = self.real.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()   # 先寫回（量頁數）
        info = getattr(self, "_last", (0, 0, 0))
        copied = before[2] - (info[2] if before[1] >= info[1] else 0)
        time.sleep(max(0, copied) * COST)
        self.copied_total += max(0, copied)
        self.calls.append((sql, copied))
        if self.writes_stopped:
            self.held.append(max(0, copied))
        row = before if "PASSIVE" in sql else self.real.execute(sql, *a).fetchone()
        self._last = row
        return _Rows(row)

    def close(self):
        self.real.close()


@pytest.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "CHECKPOINT_EVERY", 20)
    path = str(tmp_path / "pause.db")
    d = Database(path)
    d.wal_max_bytes = 1024 * 1024
    await d.init()
    await d._run(lambda c: c.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v BLOB)"))
    d._cconn = SlowCheckpointConn(path)
    d._cconn.execute("PRAGMA busy_timeout=5000")
    slow, stop, resume = d._cconn, d._stop_writes, d._resume_writes

    def stop_writes():
        slow.writes_stopped = stop()
        return slow.writes_stopped

    def resume_writes():
        slow.writes_stopped = False
        resume()
    d._stop_writes, d._resume_writes = stop_writes, resume_writes
    yield d, path
    await d.close()


async def test_a_write_is_not_blocked_for_the_bulk_of_the_checkpoint(db, monkeypatch):
    """模擬的寫回比真的慢約 50 倍（真的約 20 µs 一頁），所以鎖內的尾巴也縮小同樣的比例：鎖內最多寫回 32 頁＝32 ms。"""
    monkeypatch.setattr(dbmod, "WAL_TAIL_FRAMES", 8, raising=False)
    monkeypatch.setattr(dbmod, "WAL_FINISH_MAX_FRAMES", 32, raising=False)
    d, path = db
    monkeypatch.setattr(dbmod, "WAL_RESTART_FRACTION", 1 / 16)   # 用到 256 KB 就停寫收尾（同 1 MB 上限的 1/4）
    d.wal_max_bytes = 4 * 1024 * 1024                     # 硬上限 16 MB：主機停頓一下也不會走到緊急截斷（那條路本來就停寫）
    blob = os.urandom(4000)
    waits = []
    stop = threading.Event()

    def reader():                                         # 不停的短讀取：沒有讀取時 WAL 自己就會從頭重用，有讀取才要停寫收尾
        while not stop.is_set():
            d._read_sync(lambda c: c.execute("SELECT COUNT(*) FROM t").fetchone())
            time.sleep(0.002)
    th = threading.Thread(target=reader)
    th.start()
    t0 = time.perf_counter()
    try:
        await _paced_writes(d, blob, waits, t0)
    finally:
        stop.set()
        th.join()
    biggest = d._wal_high
    if d._ckpt_task is not None:
        await d._ckpt_task
    copied, held = d._cconn.copied_total, d._cconn.held
    seen = (sorted(waits)[-5:], d.wal_write_waits, sorted(held)[-5:], sum(held), copied, d._cconn.calls[-12:])
    assert copied * COST > 1.0, seen                      # checkpoint 的工作量（模擬）超過 1 秒
    # 看停寫期間寫回的頁數，不看最慢的那一筆花多久：共用的 CI 主機會整個停頓幾百毫秒，和停寫無關
    held = held or [0]                                    # WAL 自己從頭重用時不必停寫（收尾重用見下一個測試）
    assert max(held) <= HELD_MAX and sum(held) < 0.1 * copied, seen
    assert d.wal_truncations == 0 and d.wal_write_waits == 0, seen
    assert sorted(waits)[int(len(waits) * 0.95)] < 0.05, seen      # §11.3：交易 p95 < 50 ms
    assert biggest < dbmod.WAL_HARD_FACTOR * d.wal_max_bytes, biggest   # WAL 有從頭重用（自己重用，或停寫收尾後重用）
    n = await d._run(lambda c: c.execute("SELECT COUNT(*) FROM t").fetchone()[0])
    assert n == 2400


async def _paced_writes(d, blob, waits, t0):
    d._wal_high = 0
    for i in range(240):                                  # 每秒約 60 筆、每筆 10 頁：WAL 每秒長約 2.4 MB
        s = time.perf_counter()
        await d._run(lambda c, i=i: c.executemany("INSERT OR REPLACE INTO t VALUES (?, ?)",
                                                 [((i * 10 + j) % 4000, blob) for j in range(10)]))
        waits.append(time.perf_counter() - s)
        d._wal_high = max(d._wal_high, d._wal_size())
        await asyncio.sleep(max(0, t0 + (i + 1) / 60 - time.perf_counter()))


async def test_the_wal_file_is_reused_not_regrown(db):
    """全部寫回後下一筆寫入從頭重用：檔案大小停在上限附近，不必截斷。"""
    d, path = db
    d._cconn = None                                       # 這個測試用真的連線
    blob = os.urandom(4000)
    for i in range(1500):
        await d._run(lambda c, i=i: c.executemany("INSERT OR REPLACE INTO t VALUES (?, ?)",
                                                 [((i * 10 + j) % 4000, blob) for j in range(4)]))
        if i % 25 == 0:
            await asyncio.sleep(0.001)
    if d._ckpt_task is not None:
        await d._ckpt_task
    # 平時是重用；這裡全速寫入，主機忙時偶爾超過 4 倍才截斷，次數和主機快慢有關，所以不看比例
    assert d.wal_restarts > d.wal_truncations
    assert d._wal_size() < dbmod.WAL_HARD_FACTOR * d.wal_max_bytes   # 重用：檔案停在用過的最高點，沒有一直長


async def test_shutdown_truncates_the_wal(tmp_path):
    path = str(tmp_path / "s.db")
    d = Database(path)
    await d.init()
    await d._run(lambda c: c.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v BLOB)"))
    for i in range(50):
        await d._run(lambda c, i=i: c.execute("INSERT INTO t VALUES (?, ?)", (i, b"x" * 3000)))
    assert d._wal_size() > 0
    await d.close()
    assert os.path.getsize(path + "-wal") == 0 if os.path.exists(path + "-wal") else True
    c = sqlite3.connect(path)
    try:
        assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 50
    finally:
        c.close()


async def test_startup_truncates_a_large_leftover_wal(tmp_path):
    path = str(tmp_path / "u.db")
    first = Database(path)
    await first.init()                                    # 先建好 schema（之後的 init 不再遷移、不寫入）
    await first.close()
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v BLOB)")
    for i in range(400):
        c.execute("INSERT INTO t VALUES (?, ?)", (i, b"y" * 4000))
    # 不關 c（最後一條連線關閉時會 checkpoint）：模擬程序當掉留下的 WAL
    assert os.path.getsize(path + "-wal") > 1024 * 1024
    d = Database(path)
    d.wal_max_bytes = 1024 * 1024
    await d.init()
    try:
        assert d._wal_size() == 0 and d.wal_truncations == 1
        assert await d._run(lambda x: x.execute("SELECT COUNT(*) FROM t").fetchone()[0]) == 400
    finally:
        await d.close()
        c.close()


async def test_debug_stats_shows_wal_numbers(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import main
    from backend.config import Settings
    s = Settings(db_path=str(tmp_path / "st.db"), stats_token="tok")
    app = main.create_app(s)
    with TestClient(app) as tc:
        hub = app.state.hub
        hub.db.wal_pause_ms.append(12.5)
        hub.db.wal_pause_at.append(hub.db.clock())
        body = tc.get("/debug/stats", headers={"Authorization": "Bearer tok"}).json()
        assert tc.get("/debug/stats", headers={"Authorization": "Bearer nope"}).status_code == 401
    w = body["wal"]
    assert set(w) >= {"bytes", "log_bytes", "pause_ms", "pause_ms_10s", "truncations", "restarts", "skips",
                      "over_hard", "write_waits"}
    assert w["pause_ms"]["max"] == 12.5 and w["pause_ms_10s"]["max"] == 12.5 and w["pause_ms_10s"]["count"] == 1


async def test_startup_does_not_wait_for_another_process_reading(tmp_path):
    """別的程序開著檔、讀取交易進行中：啟動時的 TRUNCATE 最多等 WAL_READER_WAIT_MS 就放棄，照常啟動。"""
    path = str(tmp_path / "o.db")
    first = Database(path)
    await first.init()
    await first.close()
    w = sqlite3.connect(path, isolation_level=None)
    w.execute("PRAGMA wal_autocheckpoint=0")
    w.execute("CREATE TABLE t(k INTEGER PRIMARY KEY, v BLOB)")
    for i in range(100):
        w.execute("INSERT INTO t VALUES (?, ?)", (i, b"z" * 4000))
    r = sqlite3.connect(path, isolation_level=None)
    r.execute("BEGIN")
    r.execute("SELECT COUNT(*) FROM t").fetchone()        # 讀取交易一直開著
    d = Database(path)
    t0 = time.perf_counter()
    try:
        await asyncio.wait_for(d.init(), 5)
        assert time.perf_counter() - t0 < 2
        assert d.wal_truncations == 0
        assert await d._run(lambda x: x.execute("SELECT COUNT(*) FROM t").fetchone()[0]) == 100
    finally:
        r.execute("COMMIT")
        r.close()
        await d.close()
        w.close()


async def test_a_long_catch_up_does_not_finish_under_the_lock(db, monkeypatch):
    """鎖外追了 WAL_PASSES 次還剩很多頁：這一輪不拿寫入鎖（不在鎖內寫回一大段），下一輪再追。"""
    d, path = db
    d._cconn = None
    calls = []
    monkeypatch.setattr(d, "_passive", lambda conn: (0, 10_000, 100))
    monkeypatch.setattr(d, "_finish_wal", lambda conn: calls.append(1))
    d._checkpoint()
    assert calls == []
    monkeypatch.setattr(d, "_passive", lambda conn: (0, 10_000, 10_000 - dbmod.WAL_TAIL_FRAMES))
    d._checkpoint()
    assert calls == [1]
