"""G01 W5.16：拿不到寫入鎖之後的寫入「車隊」（QA DG5：0.5 CPU、50 房）。

以前：寫入鎖被拿著（checkpoint 停寫最長 76.8 ms）時到的寫入改到執行緒等；之後每筆新寫入都看到鎖被執行緒裡的寫入拿著，
也改走執行緒，每筆都付 GIL 交接、執行緒池等待、回到事件迴圈的代價，直到寫入暫停為止（最長 235 筆、2.0 s）。
現在：鎖被拿著時寫入在事件迴圈上排隊（FIFO）；一個執行緒替它們等鎖，拿到後在事件迴圈上依序一次做完（有時間預算，
超過就讓出一次迴圈再繼續）。佇列不空時新到的寫入排在後面，不會只因為有人在排隊就改走執行緒。"""
from __future__ import annotations

import asyncio
import gc
import threading
import time

import pytest

from backend.store.db import Database


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "convoy.db"))
    await d.init()
    await d._run(lambda c: c.execute("CREATE TABLE w(i INTEGER)"))
    yield d
    await d.close()


def _hold(d, seconds, ended):
    def run():
        with d._lock:
            time.sleep(seconds)
        ended.append(time.perf_counter())
    t = threading.Thread(target=run)
    t.start()
    return t


async def test_after_a_hold_the_queued_writes_run_on_the_loop_in_order(db):
    loop_thread = threading.current_thread()
    off_loop, order, done_at = [], [], {}

    def write(i):
        def task():
            off_loop.append(threading.current_thread() is not loop_thread)
            order.append(i)
            db._connect().execute("INSERT INTO w VALUES (?)", (i,))
            time.sleep(0.001)                              # 一筆約 1 ms（0.5 CPU 下的小交易）
            return i
        return task

    async def one(i):
        assert await db._write(write(i)) == i
        done_at[i] = time.perf_counter()

    ended: list = []
    holder = _hold(db, 0.07, ended)
    await asyncio.sleep(0.005)
    jobs, issued_at = [], {}
    for i in range(120):                                   # 每 2 ms 一筆，持續 240 ms（hold 之後還有 170 ms）
        issued_at[i] = time.perf_counter()
        jobs.append(asyncio.create_task(one(i)))
        await asyncio.sleep(0.002)
    await asyncio.gather(*jobs)
    holder.join()
    assert order == list(range(120))                      # 嚴格依到達順序
    assert sum(off_loop) <= 2, sum(off_loop)               # 不走執行緒（以前幾乎全部）
    queued = [i for i in issued_at if issued_at[i] < ended[0]]
    drained = max(done_at[i] for i in queued) - ended[0]
    assert drained < 0.06, drained                         # hold 結束後很快排空
    n = await db._run(lambda c: c.execute("SELECT COUNT(*) FROM w").fetchone()[0])
    assert n == 120


async def test_the_loop_keeps_running_while_the_lock_is_held(db):
    ended: list = []
    holder = _hold(db, 0.2, ended)
    await asyncio.sleep(0.005)
    job = asyncio.create_task(db._write(lambda: 1))
    t0 = time.perf_counter()
    await asyncio.sleep(0.02)
    assert time.perf_counter() - t0 < 0.1 and not job.done()   # 事件迴圈沒有卡在鎖上
    assert await job == 1
    holder.join()


async def test_a_failing_queued_write_raises_for_its_caller_only(db):
    ended: list = []
    holder = _hold(db, 0.05, ended)
    await asyncio.sleep(0.005)

    def boom():
        raise ValueError("x")
    a = asyncio.create_task(db._write(lambda: "a"))
    b = asyncio.create_task(db._write(boom))
    c = asyncio.create_task(db._write(lambda: "c"))
    assert await a == "a" and await c == "c"
    with pytest.raises(ValueError):
        await b
    holder.join()
    assert db._lock.acquire(blocking=False)
    db._lock.release()


async def test_a_cancelled_queued_writer_still_has_its_write_done_as_before(db):
    """以前：取消時 to_thread 裡的寫入照樣做完（呼叫端拿到 CancelledError）。排隊之後也一樣，鎖照常放開。"""
    ended: list = []
    holder = _hold(db, 0.05, ended)
    await asyncio.sleep(0.005)
    job = asyncio.create_task(db._write(lambda: db._connect().execute("INSERT INTO w VALUES (-7)")))
    await asyncio.sleep(0.01)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    holder.join()
    assert await db._write(lambda: "after") == "after"
    n = await db._run(lambda c: c.execute("SELECT COUNT(*) FROM w WHERE i = -7").fetchone()[0])
    assert n == 1


async def test_threaded_writes_still_take_the_thread(db):
    loop_thread = threading.current_thread()
    where = []
    await db._write(lambda: where.append(threading.current_thread() is loop_thread), threaded=True)
    assert where == [False]


async def test_no_gc_starts_while_the_checkpoint_stops_writes(db, monkeypatch):
    """QA DG5：最慢的一筆（678 ms）是 checkpoint 等待裡的一次全量回收。停寫期間不開始 GC，之後照原狀恢復。"""
    seen = []
    real = db._passive

    def spy(conn):
        seen.append(gc.isenabled())
        return real(conn)
    monkeypatch.setattr(db, "_passive", spy)
    assert db._stop_writes()
    try:
        db._passive(db._connect())
    finally:
        db._resume_writes()
    assert seen == [False] and gc.isenabled()
    gc.disable()
    try:
        assert db._stop_writes()
        db._resume_writes()
        assert not gc.isenabled()                          # 原本就關著：不替別人打開
    finally:
        gc.enable()
