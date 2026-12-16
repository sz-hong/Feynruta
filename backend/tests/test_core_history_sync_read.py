"""G01 W3perf2（R-1 後續）：UserHistory.analysis 是同步函式，需要較舊原始列重建時用 Database.evidence_sync。

evidence_sync 與 evidence 回傳完全相同；檔案資料庫走既有的 query_only 讀取連線，:memory: 走唯一的連線。
Hub 用 :memory: 時，視窗外的遲到結算逼出同步重建，結果仍等於全量重算（原本 aggregate 自己開
file:…?mode=ro，在 :memory: 上直接失敗）。"""
from __future__ import annotations

import sqlite3

import pytest

from backend.learning.analysis import build_analysis, load_history, pack_items, point_order
from backend.learning.events import event_to_row
from backend.store.db import Database
from backend.config import Settings
from backend.tests.learning_builders import Visit
from backend.tests.test_learning_aggregate import PACK, commit

main = pytest.importorskip("backend.main")


def visit(n: int, start: float) -> Visit:
    v = Visit("jia", n, start=start, pack_id="pk")
    v.predicted(start + 1, n * 10 + 1, "ok", 2, concept_id="c1", point_id="p1")
    v.answered(start + 2, n * 10 + 2, "wrong", 3, concept_id="c2", point_id="p1")
    return v


@pytest.mark.parametrize("path", [":memory:", "file"])
async def test_evidence_sync_returns_exactly_what_evidence_returns(tmp_path, path):
    d = Database(":memory:" if path == ":memory:" else str(tmp_path / "s.db"))
    await d.init()
    try:
        await d.create_user("jia", "h")
        async with d.transaction() as tx:
            for e in visit(1, 0).events + visit(2, 100).events:
                tx.add_evidence(event_to_row(e))
        want = await d.evidence("jia")
        assert len(want) == 6
        assert d.evidence_sync("jia") == want
        assert d.evidence_sync("nobody") == []
        if path == "file":                                     # 用既有的 query_only 讀取連線，不另開連線
            assert d._rconn is not None
            with pytest.raises(sqlite3.OperationalError):
                d._rconn.execute("DELETE FROM expedition_evidence")
    finally:
        await d.close()


async def test_hub_on_memory_rebuilds_synchronously_for_a_late_settlement_outside_the_window(tmp_path, packs_dir,
                                                                                                  monkeypatch):
    hub = main.Hub(Settings(db_path=":memory:", packs_dir=str(packs_dir)))
    await hub.db.init()
    try:
        await hub.db.create_user("jia", "h")
        monkeypatch.setitem(hub.packs, "pk", PACK)
        cache = hub.learning_history
        visits = [visit(n, n * 1000.0) for n in range(1, 6)]
        late = visits[0].predicted(1000.0 + 50, 999, "partial", 1, concept_id="c2", point_id="p1")
        visits[0].events.remove(late)
        for v in visits:
            await commit(hub.db, cache, v.events)
        h = await cache.handle(hub.db, "jia")
        nxt = visit(9, 9000.0)
        h.analysis(PACK, nxt.events, visit_id=nxt.visit_id)
        reads = h.stats["db_reads"]
        await commit(hub.db, cache, [late])                  # 第 1 趟早已折進彙總：視窗外的遲到結算
        got = h.analysis(PACK, nxt.events, visit_id=nxt.visit_id, due_points={("c1", "p1")})
        assert h.stats["db_reads"] == reads + 1               # 確實回資料庫同步重建
        want = build_analysis(await load_history(hub.db, "jia") + list(nxt.events), items=pack_items(PACK),
                              point_order=point_order(PACK), due_points={("c1", "p1")}, pack_id="pk",
                              visit_id=nxt.visit_id)
        assert got == want
    finally:
        await hub.shutdown()
