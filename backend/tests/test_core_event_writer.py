"""G01 W3perf DEFECT-5a/5c：非權威 events 的批次寫入、房鎖內不等資料庫、推送只序列化一次（SPEC-EXP-SYNC §11.5）。"""
from __future__ import annotations

import asyncio
import logging
import threading

import pytest

from backend.game.base import Outbound, to_user
from backend.store.db import Database
from backend.tests.test_core_lab_wiring import island, real_lab, rows  # noqa: F401
from shared.protocol import server_message

main = pytest.importorskip("backend.main")


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "ev.db"))
    await d.init()
    yield d
    await d.close()


async def session(db):
    return await db.create_session("R1", "p", {"mode": "expedition"}, [("alice", "A")])


async def test_submit_returns_at_once_and_one_batch_writes_everything_in_order(db):
    sid = await session(db)
    for i in range(50):
        assert db.submit_event(sid, "alice", "EXP_CHAT", {"i": i}) is True
    assert db.events_queued == 50                       # 還沒寫：submit 不等資料庫
    await db.flush_events()
    ev = await db.events(sid)
    assert [e["payload"]["i"] for e in ev] == list(range(50))
    assert [e["seq"] for e in ev] == list(range(1, 51))
    assert db.event_batches == 1                        # 一筆交易寫完


async def test_seq_continues_after_transactional_events(db):
    sid = await session(db)
    async with db.transaction() as tx:
        tx.log_event(sid, "alice", "EXP_LAB", {"n": 1})
    db.submit_event(sid, "alice", "EXP_CHAT", {"n": 2})
    db.submit_event(sid, "bob", "EXP_CHAT", {"n": 3})
    assert [e["seq"] for e in await db.events(sid)] == [1, 2, 3]   # events() 先寫完排隊中的


async def test_full_queue_drops_counts_and_logs_without_blocking(db, caplog):
    sid = await session(db)
    db.event_queue_max = 5
    with caplog.at_level(logging.ERROR, logger="feynruta.db"):
        ok = [db.submit_event(sid, "alice", "EXP_CHAT", {"i": i}) for i in range(8)]
    assert ok == [True] * 5 + [False] * 3
    assert db.events_dropped == 3
    assert any("event log queue full" in r.getMessage() for r in caplog.records)
    await db.flush_events()
    assert len(await db.events(sid)) == 5


async def test_failed_batch_is_retried(db, monkeypatch):
    sid = await session(db)
    monkeypatch.setattr("backend.store.db.EVENT_RETRY_S", 0.01)
    real, calls = Database._write_events, []

    def flaky(c, batch):
        calls.append(len(batch))
        if len(calls) == 1:
            import sqlite3
            raise sqlite3.OperationalError("disk I/O error")
        real(c, batch)
    monkeypatch.setattr(Database, "_write_events", staticmethod(flaky))
    db.submit_event(sid, "alice", "EXP_CHAT", {"i": 1})
    await db.flush_events(2)
    assert calls[0] == 1 and len(calls) >= 2
    assert [e["payload"] for e in await db.events(sid)] == [{"i": 1}]


async def test_close_flushes_pending_events(tmp_path):
    d = Database(str(tmp_path / "c.db"))
    await d.init()
    sid = await session(d)
    d.submit_event(sid, "alice", "EXP_CHAT", {"i": 1})
    await d.close()
    d2 = Database(str(tmp_path / "c.db"))
    await d2.init()
    assert len(await d2.events(sid)) == 1
    await d2.close()


async def test_chat_reply_does_not_wait_for_the_database_under_the_room_lock(real_lab):
    """資料庫被別的寫入卡住時，EXP_CHAT 照樣立即回覆（events 由背景批次寫入）。"""
    h = await real_lab()
    room, g, _ = await island(h)
    hold, release = threading.Event(), threading.Event()

    def blocker():
        with h.hub.db._lock:
            hold.set()
            release.wait(5)
    t = threading.Thread(target=blocker)
    t.start()
    hold.wait(2)
    try:
        r = await asyncio.wait_for(h.send("alice", "EXP_CHAT", {"text": "hi"}), 1.0)
        assert r["type"] == "RESULT", r
    finally:
        release.set()
        t.join()
    await h.hub.db.flush_events()
    got = await rows(h, "SELECT type FROM events WHERE session_id=? AND type='EXP_CHAT'", room.session_id)
    assert len(got) == 1


async def test_debug_stats_reports_the_event_queue(real_lab):
    h = await real_lab()
    h.hub.db.events_dropped = 4
    assert {"queued", "dropped"} <= set(main._event_stats(h.hub))
    assert main._event_stats(h.hub)["dropped"] == 4


async def test_each_push_is_encoded_once_for_all_recipients(real_lab, monkeypatch):
    h = await real_lab()
    room, g, _ = await island(h, users=("alice", "bob", "carol"))
    calls = []
    real = main.encode

    def counting(message):
        calls.append(message["type"])
        return real(message)
    monkeypatch.setattr(main, "encode", counting)
    ob = Outbound(to_user("alice"), server_message("EXP_CHAT", {"from": "x", "text": "t"}))
    ob_all = [Outbound(o.audience, o.message) for o in [ob]]
    msg = server_message("EXP_CHAT", {"from": "x", "text": "all"})
    from backend.game.base import ALL
    await h.hub.dispatch(room, [Outbound(ALL, msg)] + ob_all)
    assert calls == ["EXP_CHAT", "EXP_CHAT"]          # 兩則推送各序列化一次，不是每位收件人一次
    for u in ("alice", "bob", "carol"):
        assert h.sent(u)[-1 if u != "alice" else -2]["payload"]["text"] == "all"
