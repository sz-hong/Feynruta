"""G01 W3 DEFECT-2：GET /debug/stats（SPEC-EXP-SYNC §11.4）。

FEYNRUTA_STATS_TOKEN 沒設 → 404；設了 → Bearer 驗證（錯的或沒帶 → 401）；內容：房鎖等待、交易時間 p50／p95、
AI 佇列深度、各 reject_reason 次數、STORAGE_RETRY 次數（另有報告佇列的長度與丟棄數，§2.3）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings

main = pytest.importorskip("backend.main")


def client(tmp_path, packs_dir, **kw):
    return TestClient(main.create_app(Settings(db_path=str(tmp_path / "s.db"), packs_dir=str(packs_dir), **kw)))


def test_debug_stats_is_404_without_a_configured_token(tmp_path, packs_dir, monkeypatch):
    monkeypatch.delenv("FEYNRUTA_STATS_TOKEN", raising=False)
    with client(tmp_path, packs_dir) as c:
        assert c.get("/debug/stats").status_code == 404
        assert c.get("/debug/stats", headers={"Authorization": "Bearer anything"}).status_code == 404


def test_debug_stats_requires_the_bearer_token(tmp_path, packs_dir, monkeypatch):
    monkeypatch.setenv("FEYNRUTA_STATS_TOKEN", "s3cret-token")
    with client(tmp_path, packs_dir) as c:
        assert c.get("/debug/stats").status_code == 401
        assert c.get("/debug/stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/debug/stats", headers={"Authorization": "s3cret-token"}).status_code == 401
        r = c.get("/debug/stats", headers={"Authorization": "Bearer s3cret-token"})
        assert r.status_code == 200


def test_debug_stats_reports_the_spec_metrics(tmp_path, packs_dir, monkeypatch):
    monkeypatch.setenv("FEYNRUTA_STATS_TOKEN", "s3cret-token")
    with client(tmp_path, packs_dir) as c:
        hub = c.app.state.hub
        hub.stats.storage_retry = 3
        hub.stats.reject_reason["queue_full"] = 2

        async def work():
            async with hub.db.transaction() as tx:
                tx.add_xp("x", None, 1, "t")
        c.portal.call(work)
        body = c.get("/debug/stats", headers={"Authorization": "Bearer s3cret-token"}).json()
    assert body["storage_retry"] == 3
    assert body["reject_reason"] == {"queue_full": 2}
    assert body["ai_queue"] == {"running": 0, "queued": 0}
    assert set(body["room_lock_wait_ms"]) == {"p50", "p95", "count"}
    assert set(body["tx_ms"]) == {"p50", "p95", "count"} and body["tx_ms"]["count"] >= 1
    assert body["reports"] == {"queued": 0, "dropped": 0}
