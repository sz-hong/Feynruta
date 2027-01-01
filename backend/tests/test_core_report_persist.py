"""G01 W2：Hub 寫入學習報告（learning.record_report 單一交易；SPEC-EXP-SYNC §2.3、ADR-0001 §5.4、§10）。

探險每一趟：探險 XP 與學習紀錄同一筆交易（extra(tx)）；同一趟重送 → record_report 回 None → 不送
LEARNING_UPDATE、不重複加 XP。交易失敗（StorageError／二次 Conflict）→ 報告留在佇列，storage_retry_s
後重試，不會遺失。其他模式（遊戲結束時的 record_report）同樣處理。時間一律注入。"""
from __future__ import annotations

import json

from backend.store.db import _unpack_json  # R-2：BLOB 或舊的 TEXT
import sqlite3
from types import SimpleNamespace

import pytest

from backend.learning import service as learning_service
from backend.store.db import Conflict
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from backend.tests.learning_builders import Visit

main = pytest.importorskip("backend.main")


@pytest.fixture
async def isl(tmp_path, packs_dir, monkeypatch):
    clock = FakeClock()
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return TimedExpedition(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
        return real(pack, room, judge=judge, items=items, **mkw)

    monkeypatch.setattr(main, "default_machine", machine)
    hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, storage_retry_s=2),
                   mono_clock=clock, sleep_until=clock.sleep_until)
    flag = {"lab": True}
    monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: flag["lab"])
    await hub.db.init()
    h = Harness(hub, clock)

    async def island(exp_ai=True):
        flag["lab"] = exp_ai
        await h.connect("alice")
        await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                              "exp_ai_v1": True})
        return h.room("alice")

    h.island = island
    yield h
    await hub.shutdown()


def visit(visit_id="v-1", xp=3, **kw):
    r = {"mode": "expedition", "stars": 0, "xp": xp, "visit_id": visit_id,
         "concepts": [{"concept_id": "c1", "chapter_id": "ch1",
                       "points": [{"point_id": "p1", "bet": 3, "success": False,
                                   "wrong_text": "w", "correction": "c"}]}],
         "calibration": [3], "flags": [], "counts": {}}
    r.update(kw)
    return r


async def hand_in(h, room, *reports, user="alice"):
    """狀態機交出報告後 Hub 照常 dispatch（_after_dispatch → _expedition_persist）。"""
    for r in reports:
        room.game._reports.append((user, r))
    async with h.hub._room_lock(room):
        await h.hub.dispatch(room, [])
    await h.hub.flush_reports()                # 報告在房鎖外由背景 task 寫（SYNC §11.5）


def rows(h, sql, params=()):
    con = sqlite3.connect(h.hub.db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def expedition_xp(h, user="alice"):
    return rows(h, "SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE username=? AND reason_code='expedition'",
                (user,))[0][0]


def updates(h, user="alice"):
    return [m for m in h.sent(user) if m["type"] == "LEARNING_UPDATE"]


# ---------------------------------------------------------------- 重送：不送第二則、XP 只加一次

async def test_resent_visit_sends_no_second_update_and_awards_xp_once(isl):
    room = await isl.island()
    await hand_in(isl, room, visit())
    assert len(updates(isl)) == 1 and updates(isl)[0]["payload"] is not None
    await hand_in(isl, room, visit())                     # 同一趟（同一 visit_id）再交一次
    assert len(updates(isl)) == 1                          # 回 None：不送 null 的 LEARNING_UPDATE
    assert all(m["payload"] is not None for m in updates(isl))
    assert expedition_xp(isl) == 3
    assert rows(isl, "SELECT COUNT(*) FROM session_results WHERE username='alice'")[0][0] == 1


async def test_expedition_xp_is_written_in_the_record_report_transaction(isl, monkeypatch):
    """XP 不在 record_report 之外另寫：交易被放棄時 XP 也不在。"""
    room = await isl.island()
    calls = []
    real = learning_service.record_report

    async def spy(*a, **kw):
        calls.append(kw)
        return await real(*a, **kw)
    monkeypatch.setattr(learning_service, "record_report", spy)
    isl.hub.db.inject_fault(1)
    await hand_in(isl, room, visit())
    assert expedition_xp(isl) == 0
    assert rows(isl, "SELECT COUNT(*) FROM session_results")[0][0] == 0
    assert calls and callable(calls[0]["extra"])


async def test_hub_passes_visit_id_lock_expansion_and_evidence(isl, monkeypatch):
    room = await isl.island(exp_ai=True)
    calls = []
    real = learning_service.record_report

    async def spy(db, pack, user, report, session_id, now, **kw):
        calls.append((report, kw))
        return await real(db, pack, user, report, session_id, now, **kw)
    monkeypatch.setattr(learning_service, "record_report", spy)
    v = Visit("alice", 1, pack_id="test-pack")
    v.answered(1.0, 1, "ok", 3)
    ev = v.events
    await hand_in(isl, room, visit(events=ev))
    report, kw = calls[0]
    assert kw["visit_id"] == "v-1"
    assert kw["lock"] is isl.hub.user_lock("alice")
    assert kw["expansion"] is True
    assert kw["evidence"] == ev
    assert "events" not in report                            # 事件不寫進 report_json
    stored = _unpack_json(rows(isl, "SELECT report_json FROM session_results")[0][0])
    assert "events" not in stored


async def test_regular_room_is_not_expansion_and_no_events_means_no_evidence(isl, monkeypatch):
    room = await isl.island(exp_ai=False)
    calls = []
    real = learning_service.record_report

    async def spy(*a, **kw):
        calls.append(kw)
        return await real(*a, **kw)
    monkeypatch.setattr(learning_service, "record_report", spy)
    await hand_in(isl, room, visit())
    assert calls[0]["expansion"] is False and calls[0]["evidence"] is None


# ---------------------------------------------------------------- 失敗不遺失：storage_retry_s 後重試

async def test_storage_error_keeps_report_queued_and_retries(isl):
    room = await isl.island()
    isl.hub.db.inject_fault(1)
    await hand_in(isl, room, visit())
    assert updates(isl) == [] and expedition_xp(isl) == 0
    assert isl.hub.stats.storage_retry >= 1
    await isl.clock.advance(1)                               # 還沒到 storage_retry_s
    assert updates(isl) == []
    await isl.clock.advance(1.5)
    assert len(updates(isl)) == 1 and expedition_xp(isl) == 3
    await isl.clock.advance(10)                              # 成功後不再重試
    assert len(updates(isl)) == 1 and expedition_xp(isl) == 3


async def test_retry_survives_repeated_failures_and_the_room_closing(isl):
    room = await isl.island()
    isl.hub.db.inject_fault(3)
    await hand_in(isl, room, visit())
    isl.hub.lobby.close_room(room)
    for _ in range(3):
        await isl.clock.advance(2)
    assert len(updates(isl)) == 1 and expedition_xp(isl) == 3


async def test_conflict_on_retry_inside_record_report_is_retried_later(isl, monkeypatch):
    room = await isl.island()
    real = learning_service.record_report
    left = {"n": 1}

    async def flaky(*a, **kw):
        if left["n"]:
            left["n"] -= 1
            raise Conflict("lesson_attempts")
        return await real(*a, **kw)
    monkeypatch.setattr(learning_service, "record_report", flaky)
    await hand_in(isl, room, visit())
    assert updates(isl) == []
    await isl.clock.advance(2)
    assert len(updates(isl)) == 1


async def test_later_visit_of_same_user_waits_for_the_failed_one(isl):
    """同一人的報告照順序寫（間隔複習看先後）：前一趟失敗時，後一趟也等。"""
    room = await isl.island()
    isl.hub.db.inject_fault(1)
    await hand_in(isl, room, visit("v-1", xp=1), visit("v-2", xp=2))
    assert updates(isl) == []
    await isl.clock.advance(2)
    vids = [r[0] for r in rows(isl, "SELECT visit_id FROM session_results ORDER BY rowid")]
    assert vids == ["v-1", "v-2"] and expedition_xp(isl) == 3


# ---------------------------------------------------------------- 其他模式（遊戲結束時一次寫入）

class EndGame:
    def __init__(self, reports):
        self._r = reports
        self.active = set(reports)

    def learning_report(self):
        return self._r

    def replay_data(self):
        return {"events": []}


async def _session(h, mode="naval"):
    return await h.hub.db.create_session(f"R{mode}", "test-pack", {"mode": mode}, [("alice", "A")])


async def test_end_of_game_resend_sends_no_null_update(isl):
    await isl.connect("alice")
    sid = await _session(isl)
    room = SimpleNamespace(pack_id="test-pack", session_id=sid, exp_ai=0, code="R")
    rep = {"alice": visit(visit_id=None, mode="naval", xp=0)}
    await isl.hub._record_learning(room, EndGame(rep))
    await isl.hub.flush_reports()
    await isl.hub._record_learning(room, EndGame(rep))
    await isl.hub.flush_reports()
    assert len(updates(isl)) == 1 and updates(isl)[0]["payload"] is not None


async def test_end_of_game_storage_error_is_retried(isl, monkeypatch):
    await isl.connect("alice")
    sid = await _session(isl)
    room = SimpleNamespace(pack_id="test-pack", session_id=sid, exp_ai=0, code="R")
    calls = []
    real = learning_service.record_report

    async def spy(*a, **kw):
        calls.append(kw)
        return await real(*a, **kw)
    monkeypatch.setattr(learning_service, "record_report", spy)
    await isl.connect("bob")
    isl.hub.db.inject_fault(2)                              # 兩人的報告第一次都寫不進去
    await isl.hub._record_learning(room, EndGame({"alice": visit(visit_id=None, mode="naval", xp=0),
                                                  "bob": visit(visit_id=None, mode="naval", xp=0)}))
    await isl.hub.flush_reports()
    assert updates(isl) == [] and updates(isl, "bob") == []
    await isl.clock.advance(2)
    assert len(updates(isl)) == 1 and len(updates(isl, "bob")) == 1
    assert calls[0]["lock"] is isl.hub.user_lock("alice") and calls[0]["expansion"] is False
    assert rows(isl, "SELECT COUNT(*) FROM session_results")[0][0] == 2


# ---------------------------------------------------------------- GET /me/profile：帶 packs，只含本人資料

def test_me_profile_passes_packs_and_returns_only_the_callers_data(tmp_path, packs_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.tests.test_api_ws import token_for

    app = main.create_app(settings(tmp_path, packs_dir))
    seen = {}
    real = learning_service.profile

    async def spy(db, user, now, packs=None):
        seen[user] = packs
        return await real(db, user, now, packs=packs)
    monkeypatch.setattr(learning_service, "profile", spy)
    canary = "CANARY-bob-answer-7f3a"
    with TestClient(app) as client:
        hub = app.state.hub
        ta, tb = token_for(client, "alice"), token_for(client, "bob")

        async def seed():
            sid = await hub.db.create_session("RP", "test-pack", {"mode": "naval"}, [("bob", "A")])
            rep = visit(visit_id=None, mode="naval", xp=0)
            rep["concepts"][0]["points"][0]["wrong_text"] = canary
            rep["log"] = [{"answer": canary}]
            await learning_service.record_report(hub.db, hub.packs["test-pack"], "bob", rep, sid, hub.clock())
        client.portal.call(seed)
        alice = client.get("/me/profile", headers={"Authorization": f"Bearer {ta}"})
        bob = client.get("/me/profile", headers={"Authorization": f"Bearer {tb}"})
    assert alice.status_code == 200 and bob.status_code == 200
    assert seen["alice"] is hub.packs
    assert canary not in alice.text
    assert bob.json()["mode_counts"].get("naval") == 1 and alice.json()["mode_counts"] == {}
