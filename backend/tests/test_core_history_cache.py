"""G01 W3perf DEFECT-6 接線：Hub 用 learning.aggregate.LearningHistory（ADR-0001 §10）。

同一位玩家連續兩趟：只讀一次 db.evidence（不是每次登島、每份報告各讀一次），結果與不用快取時相同。"""
from __future__ import annotations

import itertools
import json

from backend.store.db import _unpack_json  # R-2：BLOB 或舊的 TEXT
import random
import re
import uuid

import pytest

from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock
from backend.tests.test_core_lab_wiring import DATE, PACKS, DateClock, group_to_predict, island, real_lab, settle  # noqa: F401

main = pytest.importorskip("backend.main")


async def two_visits(h, monkeypatch):
    random.seed(20261216)                                 # 兩次執行用同樣的島、題目與 id（比較快取與不快取）
    n = itertools.count(1)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(n)))
    updates = []
    for _ in range(2):
        room, g, enc_id = await island(h)
        await settle(h, await group_to_predict(h, enc_id))
        for u in ("alice", "bob"):
            await h.send(u, "LEAVE_ROOM")
        await h.hub.flush_reports()
        updates += [m["payload"] for m in h.sent("alice") if m["type"] == "LEARNING_UPDATE"]
    got = await h.hub.db._run(lambda c: c.execute(
        "SELECT report_json FROM session_results WHERE username='alice' ORDER BY rowid").fetchall())
    analyses = [_unpack_json(r[0])["expedition"]["analysis"] for r in got]
    assert len(analyses) >= 2
    return {"updates": updates, "analysis": analyses}


def count_evidence_reads(h, monkeypatch):
    calls = []
    real = h.hub.db.evidence

    async def spy(user):
        calls.append(user)
        return await real(user)
    monkeypatch.setattr(h.hub.db, "evidence", spy)
    return calls


def normal(payloads):
    """隨機的 attempt／visit id 換成佔位字串（兩次執行的 id 不同），字串清單排序後比較。"""
    text = re.sub(r"\b(att|v)_[0-9a-f]{32}", r"\1_ID", json.dumps(payloads, sort_keys=True, default=str))

    def fix(x):
        if isinstance(x, dict):
            return {k: fix(v) for k, v in x.items()}
        if isinstance(x, list):
            items = [fix(v) for v in x]
            return sorted(items) if all(isinstance(v, str) for v in items) else items
        return x
    return fix(json.loads(text))


async def separate_hub(folder):
    """與 real_lab 相同，但用另一個資料庫（比較用，不能共用同一個檔案）。"""
    folder.mkdir()
    clock = FakeClock()
    hub = main.Hub(settings(folder, PACKS, exp_ai_enabled=True), clock=DateClock(DATE),
                   mono_clock=clock, sleep_until=clock.sleep_until)
    await hub.db.init()
    return Harness(hub, clock)


async def test_two_visits_read_the_evidence_once_and_match_the_uncached_result(real_lab, monkeypatch, tmp_path):
    cached = await real_lab()
    reads = count_evidence_reads(cached, monkeypatch)
    got = await two_visits(cached, monkeypatch)
    assert len(got["updates"]) == 2 and all(p is not None for p in got["updates"])
    assert reads.count("alice") == 1                      # 第一次登島讀一次，之後全靠增量

    plain = await separate_hub(tmp_path / "plain")
    reads2 = count_evidence_reads(plain, monkeypatch)
    hist = plain.hub.learning_history
    real_handle = hist.handle

    async def uncached(db, user):
        hist.invalidate(user)                              # 每次都重讀：等同沒有快取
        return await real_handle(db, user)
    monkeypatch.setattr(hist, "handle", uncached)
    try:
        want = await two_visits(plain, monkeypatch)
    finally:
        await plain.hub.shutdown()
    assert reads2.count("alice") > 1
    assert normal(got) == normal(want)


async def test_failed_transaction_is_not_folded_into_the_history(real_lab, monkeypatch):
    h = await real_lab()
    called = []
    real = h.hub.learning_history.committed
    monkeypatch.setattr(h.hub.learning_history, "committed", lambda rec: (called.append(rec), real(rec)))
    room, g, enc_id = await island(h)
    lab_id = await group_to_predict(h, enc_id)
    n = len(called)
    h.hub.db.inject_fault(1)
    r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "p-x", "action": "predict",
                                          "choice_id": "inside", "level": 2})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY", r
    assert len(called) == n                                # StorageError：不呼叫 committed
    r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "p-x", "action": "predict",
                                          "choice_id": "inside", "level": 2})
    assert r["type"] == "RESULT" and len(called) == n + 1


async def test_purge_invalidates_the_history(real_lab, monkeypatch):
    h = await real_lab()
    seen = []
    monkeypatch.setattr(h.hub.learning_history, "invalidate", lambda user=None: seen.append(user))
    await h.hub.maintenance_once()
    assert seen == [None]
