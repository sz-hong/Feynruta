"""G01 W5.16：GC 的暫停（QA 50 房、0.5 CPU：gen-2 在事件迴圈上停 297–993 ms，長度跟著追蹤的物件數）。

- 啟動完（資料庫、主題包、第一次清除之後）先 gc.collect() 再 gc.freeze()：靜態內容移到永久代，之後的全量回收不再掃它們。
  關閉時 gc.unfreeze()（同一個程序裡再開 Hub，例如測試，不會把舊的物件永遠留住）。
- /debug/stats 的 gc（同 stats token 規則）：各代回收次數、gen-2 暫停的 p50/p95/max/count、最近 10 秒、凍結的物件數。"""
from __future__ import annotations

import gc

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings

main = pytest.importorskip("backend.main")


def client(tmp_path, packs_dir, **kw):
    return TestClient(main.create_app(Settings(db_path=str(tmp_path / "g.db"), packs_dir=str(packs_dir), **kw)))


def test_static_content_is_frozen_after_startup_and_thawed_at_shutdown(tmp_path, packs_dir):
    assert gc.get_freeze_count() == 0
    with client(tmp_path, packs_dir) as c:
        hub = c.app.state.hub
        assert gc.get_freeze_count() > 1000
        assert gc.is_tracked(hub.packs) and hub.packs                # 主題包在凍結之前已載入
    assert gc.get_freeze_count() == 0


def test_debug_stats_reports_gen2_collections_and_their_pauses(tmp_path, packs_dir, monkeypatch):
    monkeypatch.setenv("FEYNRUTA_STATS_TOKEN", "s3cret-token")
    with client(tmp_path, packs_dir) as c:
        before = c.get("/debug/stats", headers={"Authorization": "Bearer s3cret-token"}).json()["gc"]
        gc.collect()
        gc.collect(1)
        body = c.get("/debug/stats", headers={"Authorization": "Bearer s3cret-token"}).json()
        assert c.get("/debug/stats", headers={"Authorization": "Bearer nope"}).status_code == 401
    g = body["gc"]
    assert g["collections"][2] >= before["collections"][2] + 1
    assert g["collections"][1] >= before["collections"][1] + 1
    assert set(g["gen2_pause_ms"]) == {"p50", "p95", "max", "count"} and g["gen2_pause_ms"]["count"] >= 1
    assert g["gen2_pause_ms_10s"]["count"] >= 1 and g["gen2_pause_ms"]["max"] >= 0
    assert g["frozen"] > 1000 and set(g) >= {"collected", "uncollectable", "thresholds"}


def test_the_gc_hook_is_removed_at_shutdown(tmp_path, packs_dir):
    n = len(gc.callbacks)
    with client(tmp_path, packs_dir):
        assert len(gc.callbacks) == n + 1
    assert len(gc.callbacks) == n
