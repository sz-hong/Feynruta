"""G01 W3：報告重試佇列有上限（SPEC-EXP-SYNC §2.3「重試佇列上限」；eai-p0-review S-3）。

最多 report_queue_max 筆；滿了丟最舊的一筆，記 ERROR（只有 visit_id、session、帳號，沒有作答文字），
reports_dropped 加一並出現在 /debug/stats。正常關閉時最後寫一次，最多等 SHUTDOWN_FLUSH_S（5 秒）。"""
from __future__ import annotations

import asyncio
import logging
import time

import pytest

from backend.tests.test_core_report_persist import hand_in, isl, updates, visit  # noqa: F401  (isl 是 fixture)

main = pytest.importorskip("backend.main")
CANARY = "CANARY-ANSWER-TEXT-91"


def secret_visit(vid):
    r = visit(vid)
    r["concepts"][0]["points"][0]["wrong_text"] = CANARY
    r["log"] = [{"answer": CANARY}]
    return r


def test_report_queue_max_defaults_to_1000():
    from backend.config import Settings
    assert Settings().report_queue_max == 1000


async def test_full_queue_drops_the_oldest_and_logs_only_ids(isl, caplog):    # noqa: F811
    room = await isl.island()
    isl.hub.settings.report_queue_max = 3
    isl.hub.db.inject_fault(100)
    with caplog.at_level(logging.DEBUG):
        for i in range(1, 6):
            await hand_in(isl, room, secret_visit(f"v-{i}"))
    assert [j.visit_id for j in isl.hub._reports] == ["v-3", "v-4", "v-5"]
    assert isl.hub.stats.reports_dropped == 2
    dropped = [r for r in caplog.records if r.levelno == logging.ERROR and "dropped" in r.getMessage()]
    assert len(dropped) == 2 and "v-1" in dropped[0].getMessage() and "v-2" in dropped[1].getMessage()
    assert CANARY not in caplog.text
    isl.hub.db._fault = 0
    await isl.clock.advance(3)
    assert len(updates(isl)) == 3


async def test_shutdown_flush_is_bounded(isl, monkeypatch):    # noqa: F811
    room = await isl.island()
    isl.hub.db.inject_fault(1)
    await hand_in(isl, room, visit("v-1"))
    assert isl.hub._reports

    async def hang():
        await asyncio.sleep(3600)
    monkeypatch.setattr(isl.hub, "_drain_reports", hang)
    monkeypatch.setattr(main, "SHUTDOWN_FLUSH_S", 0.05)
    t0 = time.perf_counter()
    await isl.hub.shutdown()
    assert time.perf_counter() - t0 < 2


async def test_shutdown_flush_writes_pending_reports(isl):    # noqa: F811
    room = await isl.island()
    isl.hub.db.inject_fault(1)
    await hand_in(isl, room, visit("v-1"))
    assert isl.hub._reports
    await isl.hub.shutdown()
    assert isl.hub._reports == []
