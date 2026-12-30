"""G01 資料庫：交易（ADR-0001 §5.1、AC-SYNC-00b）、遷移（SPEC-EXP-SYNC §2.4、AC-SYNC-02、03、05、06a）、
保留與清除（§2.5、AC-SYNC-06）。所有時間都用注入的時鐘或明確的 now。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.store import db as dbmod
from backend.store.db import Conflict, Database, Duplicate, StorageError

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()


def raw(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def tables(path):
    return {r[0] for r in raw(path).execute("SELECT name FROM sqlite_master WHERE type='table'")}


def indexes(path):
    return {r[0] for r in raw(path).execute("SELECT name FROM sqlite_master WHERE type='index'")}


def columns(path, table):
    return [r[1] for r in raw(path).execute(f"PRAGMA table_info({table})")]


def user_version(path):
    return raw(path).execute("PRAGMA user_version").fetchone()[0]


def make_v0(path):
    """版本 0：只有現行 _SCHEMA（遷移機制之前的資料庫）。"""
    c = sqlite3.connect(path)
    c.executescript(dbmod._SCHEMA)
    c.commit()
    c.close()


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "t.db"), clock=lambda: T0)
    await d.init()
    yield d
    await d.close()


# ====================================================================== 交易（ADR-0001 §5.1）

async def test_transaction_commits_all_statements(db, tmp_path):
    async with db.transaction() as tx:
        tx.add_xp("alice", 1, 5, "expedition")
        tx.add_xp("alice", 1, 3, "expedition")
    assert await db.total_xp("alice") == 8


async def test_ac_sync_00b_failed_statement_rolls_back_whole_transaction(db):
    """AC-SYNC-00b：兩條語句，第二條違反主鍵 → StorageError；第一條也沒有寫入；之後一般方法照常可用。"""
    await db.save_expedition("alice", "p", {"lights": 1})
    with pytest.raises(StorageError):
        async with db.transaction() as tx:
            tx.add_xp("alice", 1, 5, "x")
            tx.execute("INSERT INTO expedition_saves (username, pack_id, state, updated_at) VALUES (?,?,?,?)",
                       ("alice", "p", "{}", "now"))
    assert await db.total_xp("alice") == 0
    assert await db.get_expedition_save("alice", "p") == {"lights": 1}
    await db.add_xp("alice", 1, 2, "x")
    assert await db.total_xp("alice") == 2


async def test_guard_hit_raises_duplicate_and_writes_nothing(db):
    async with db.transaction() as tx:
        tx.record_lab_action(7, "alice", "a1", "lab_1", "predict", "h" * 64, {"ok": 1})
    with pytest.raises(Duplicate):
        async with db.transaction() as tx:
            tx.add_xp("alice", 7, 5, "x")
            tx.record_lab_action(7, "alice", "a1", "lab_1", "predict", "h" * 64, {"ok": 1})
    assert await db.total_xp("alice") == 0


async def test_require_miss_raises_conflict_and_rolls_back(db):
    with pytest.raises(Conflict):
        async with db.transaction() as tx:
            tx.add_xp("alice", 1, 5, "x")
            tx.require("UPDATE lesson_book SET d1_done = 1 WHERE id = ?", (999,))
    assert await db.total_xp("alice") == 0


async def test_exception_inside_block_executes_nothing(db):
    with pytest.raises(ZeroDivisionError):
        async with db.transaction() as tx:
            tx.add_xp("alice", 1, 5, "x")
            1 / 0
    assert await db.total_xp("alice") == 0


async def test_statements_are_buffered_until_block_exits(db):
    async with db.transaction() as tx:
        tx.add_xp("alice", 1, 5, "x")
        assert await db.total_xp("alice") == 0          # 區塊內還沒寫入
    assert await db.total_xp("alice") == 5


async def test_nested_transaction_is_rejected(db):
    with pytest.raises(RuntimeError):
        async with db.transaction():
            async with db.transaction():
                pass


async def test_transactions_from_concurrent_tasks_are_not_nesting(db):
    async def one(n):
        async with db.transaction() as tx:
            tx.add_xp("alice", 1, n, "x")
            await asyncio.sleep(0)

    await asyncio.gather(*(one(n) for n in range(1, 6)))
    assert await db.total_xp("alice") == 15


async def test_fault_injection_fails_next_commit_only(tmp_path):
    """ADR-0001 §5.1「測試注入」：下一筆交易在 COMMIT 前失敗（AC-SYNC-16、30、31 使用）。"""
    d = Database(str(tmp_path / "f.db"), fault=1)
    await d.init()
    with pytest.raises(StorageError):
        async with d.transaction() as tx:
            tx.add_xp("alice", 1, 5, "x")
    assert await d.total_xp("alice") == 0
    async with d.transaction() as tx:
        tx.add_xp("alice", 1, 5, "x")
    assert await d.total_xp("alice") == 5
    d.inject_fault()
    with pytest.raises(StorageError):
        async with d.transaction() as tx:
            tx.add_xp("alice", 1, 1, "x")
    await d.close()


async def test_tx_builders_mirror_public_methods(db):
    async with db.transaction() as tx:
        tx.save_expedition("alice", "p", {"eai_v1": {"v": 1}})
        tx.log_event(3, "alice", "EXP_LAB", {"action": "join"})
        tx.log_event(3, "alice", "EXP_LAB", {"action": "start"})
    assert await db.get_expedition_save("alice", "p") == {"eai_v1": {"v": 1}}
    assert [(e["seq"], e["payload"]["action"]) for e in await db.events(3)] == [(1, "join"), (2, "start")]
    async with db.transaction() as tx:
        tx.delete_expedition_save("alice", "p")
    assert await db.get_expedition_save("alice", "p") is None


async def test_lab_action_row_roundtrip(db):
    async with db.transaction() as tx:
        tx.record_lab_action(7, "alice", "a1", "lab_1", "predict", "ab" * 32, {"lab": {"phase": "predict"}})
    row = await db.get_lab_action(7, "alice", "a1")
    assert row == {"lab_id": "lab_1", "action": "predict", "payload_hash": "ab" * 32,
                   "result": {"lab": {"phase": "predict"}}, "created_at": T0}
    assert await db.get_lab_action(7, "alice", "zz") is None


async def test_lab_action_result_is_capped_at_8kb(db):
    with pytest.raises(ValueError):
        async with db.transaction() as tx:
            tx.record_lab_action(7, "alice", "a1", "lab_1", "predict", "h", {"x": "y" * 9000})


async def test_session_result_visit_guard(db):
    """§2.3：同 (session_id, username, visit_id) 第二次 → Duplicate；整筆不寫。"""
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    async with db.transaction() as tx:
        tx.save_session_result(5, "alice", "expedition", {"xp": 3}, 1, 3, now, visit_id="v_1")
        tx.add_xp("alice", 5, 3, "expedition")
    with pytest.raises(Duplicate):
        async with db.transaction() as tx:
            tx.save_session_result(5, "alice", "expedition", {"xp": 3}, 1, 3, now, visit_id="v_1")
            tx.add_xp("alice", 5, 3, "expedition")
    async with db.transaction() as tx:     # 另一趟
        tx.save_session_result(5, "alice", "expedition", {"xp": 3}, 1, 3, now, visit_id="v_2")
    assert len(await db.reports("alice")) == 2
    assert await db.total_xp("alice") == 3


async def test_evidence_builder_validates_columns_and_group_size(db):
    base = {"username": "alice", "event_id": "v_1:visit_started", "session_id": 1, "visit_id": "v_1",
            "verb": "visit_started", "occurred_at": "2026-12-14T08:00:00.000Z", "t_ms": 0,
            "pack_id": "p", "pack_revision": "r1"}
    async with db.transaction() as tx:
        tx.add_evidence({**base, "group_size": 4, "assistance": ["hint"], "detail": {"entry_source": "map"}})
    rows = await db.evidence("alice")
    assert rows[0]["group_size"] == 4 and json.loads(rows[0]["assistance"]) == ["hint"]
    assert json.loads(rows[0]["detail"]) == {"entry_source": "map"} and rows[0]["schema_version"] == 1
    for bad in ({**base, "group_size": 5}, {**base, "group_size": 0}, {**base, "nope": 1},
                {k: v for k, v in base.items() if k != "visit_id"}):
        with pytest.raises(ValueError):
            async with db.transaction() as tx:
                tx.add_evidence(bad)
    with pytest.raises(Duplicate):        # 證據列不可更新：同 event_id 第二次是 guard
        async with db.transaction() as tx:
            tx.add_evidence(base)


async def test_lesson_attempt_builder_uses_require(db):
    lid = await db.add_lesson("alice", "p", "c1", "p1", None, None, 2, datetime(2026, 12, 1, tzinfo=timezone.utc),
                              datetime(2026, 12, 2, tzinfo=timezone.utc), datetime(2026, 12, 8, tzinfo=timezone.utc))
    at = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    async with db.transaction() as tx:
        tx.add_lesson_attempt(lid, 1, "d1", True, at, "daily", "9:alice:d2", 4, at)
    with pytest.raises(Conflict):         # 主鍵 (lesson_id, round_no, window) 撞到 → Conflict（§2.6）
        async with db.transaction() as tx:
            tx.add_lesson_attempt(lid, 1, "d1", True, at, "expedition", "att_1:predicted:1", 4, at)
    with pytest.raises(Duplicate):        # UNIQUE (source, source_key) 撞到 → 同一事件重送
        async with db.transaction() as tx:
            tx.add_lesson_attempt(lid, 1, "d7", True, at, "daily", "9:alice:d2", 4, at)
    assert [(a["round_no"], a["window"], a["source"]) for a in await db.lesson_attempts(lid)] == [(1, "d1", "daily")]


# ====================================================================== 遷移（§2.4）

async def test_fresh_database_is_at_schema_version_with_incremental_vacuum(tmp_path):
    p = str(tmp_path / "new.db")
    d = Database(p)
    await d.init()
    await d.close()
    assert user_version(p) == dbmod.SCHEMA_VERSION == 1
    assert {"exp_lab_actions", "expedition_evidence", "lesson_attempts"} <= tables(p)
    assert raw(p).execute("PRAGMA auto_vacuum").fetchone()[0] == 2        # INCREMENTAL
    assert not os.path.exists(p + ".pre-v1")                              # 新資料庫不需要備份


async def test_ac_sync_02_migrates_v0_once_and_keeps_old_reports(tmp_path, monkeypatch):
    """AC-SYNC-02：版本 0、同一探險場次兩筆 visit_id 空白的舊報告；啟動兩次。"""
    p = str(tmp_path / "old.db")
    make_v0(p)
    c = sqlite3.connect(p)
    for _ in range(2):
        c.execute("INSERT INTO session_results VALUES (1, 'alice', 'expedition', '{}', 1, 3, '2026-12-01T00:00:00+00:00')")
    c.commit()
    c.close()
    d = Database(p)
    await d.init()
    await d.close()
    assert user_version(p) == 1
    assert {"exp_lab_actions", "expedition_evidence", "lesson_attempts"} <= tables(p)
    assert {"ux_session_results_visit", "ix_session_results_user", "ix_lesson_attempts_lesson",
            "ix_exp_lab_actions_session", "ix_evidence_visit", "ix_evidence_point", "ix_evidence_item",
            "ix_evidence_time"} <= indexes(p)
    assert "d1_end" in columns(p, "lesson_book") and "visit_id" in columns(p, "session_results")
    rows = raw(p).execute("SELECT visit_id FROM session_results").fetchall()
    assert [r[0] for r in rows] == ["", ""]
    assert os.path.exists(p + ".pre-v1")                                   # 先 VACUUM INTO 備份

    def boom(c):
        raise AssertionError("migration ran twice")
    monkeypatch.setitem(dbmod.MIGRATIONS, 1, boom)
    d = Database(p)
    await d.init()                                                         # 第二次不再執行遷移
    await d.close()
    assert user_version(p) == 1


async def test_ac_sync_03_failed_migration_leaves_version_0_and_no_new_objects(tmp_path, monkeypatch):
    """AC-SYNC-03：遷移 1 的第 3 條語句失敗 → 啟動失敗、user_version 仍為 0、沒有任何新表或新欄位。"""
    p = str(tmp_path / "old.db")
    make_v0(p)
    before_tables, before_idx = tables(p), indexes(p)
    steps = list(dbmod.M1_STEPS)
    steps[2] = "THIS IS NOT SQL"
    monkeypatch.setattr(dbmod, "M1_STEPS", steps)
    d = Database(p)
    with pytest.raises(sqlite3.Error):
        await d.init()
    await d.close()
    assert user_version(p) == 0
    assert tables(p) == before_tables and indexes(p) == before_idx
    assert "visit_id" not in columns(p, "session_results") and "d1_end" not in columns(p, "lesson_book")


async def test_newer_user_version_warns_and_starts(tmp_path, caplog):
    """§2.4 第 6 點：user_version 大於 SCHEMA_VERSION → 記警告、照常啟動。"""
    p = str(tmp_path / "newer.db")
    d = Database(p)
    await d.init()
    await d.close()
    c = sqlite3.connect(p)
    c.execute("PRAGMA user_version = 9")
    c.commit()
    c.close()
    d = Database(p)
    with caplog.at_level(logging.WARNING):
        await d.init()
    await d.add_xp("alice", 1, 1, "x")
    assert await d.total_xp("alice") == 1
    await d.close()
    assert user_version(p) == 9
    assert any("user_version" in r.getMessage() for r in caplog.records)


async def test_ac_sync_05_old_save_session_result_still_writes_twice(db):
    """AC-SYNC-05：已遷移的資料庫，用舊版 save_session_result（不帶 visit_id）寫同一場次兩趟 → 兩次都成功。"""
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    await db.save_session_result(4, "alice", "expedition", {"xp": 1}, 1, 1, now)
    await db.save_session_result(4, "alice", "expedition", {"xp": 2}, 1, 2, now)
    assert len(await db.reports("alice")) == 2


async def test_ac_sync_06a_d1_end_backfill_keeps_due_d7(tmp_path):
    """AC-SYNC-06a：錯題 L created_at 12/01、due_d7 12/20 → d1_end = 12/08，due_d7 仍為 12/20，
    字串格式與 _iso() 相同；其他欄位逐位元相同；lesson_attempts 為空；再啟動一次值不變。"""
    p = str(tmp_path / "old.db")
    make_v0(p)
    created = dbmod._iso(datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc))
    due_d1 = dbmod._iso(datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc))
    due_d7 = dbmod._iso(datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc))
    c = sqlite3.connect(p)
    c.execute("INSERT INTO lesson_book (username, pack_id, concept_id, point_id, quote, correction, bet_level, "
              "created_at, due_d1, due_d7, d1_done) VALUES ('alice','p','c1','p1','q','corr',2,?,?,?,1)",
              (created, due_d1, due_d7))
    c.commit()
    before = dict(raw(p).execute("SELECT * FROM lesson_book").fetchone())
    c.close()
    for _ in range(2):
        d = Database(p)
        await d.init()
        await d.close()
        row = dict(raw(p).execute("SELECT * FROM lesson_book").fetchone())
        assert row["d1_end"] == dbmod._iso(datetime(2026, 12, 8, 9, 30, tzinfo=timezone.utc))
        assert {k: v for k, v in row.items() if k != "d1_end"} == before
        assert raw(p).execute("SELECT COUNT(*) FROM lesson_attempts").fetchone()[0] == 0


async def test_new_lessons_after_migration_get_d1_end(db):
    """新版 add_lesson 也寫 d1_end = created_at + 7 天（data-model §2.1）；舊版不寫時讀作同值（lesson_d1_end）。"""
    created = datetime(2026, 12, 1, tzinfo=timezone.utc)
    lid = await db.add_lesson("alice", "p", "c1", "p1", None, None, 2, created, created + timedelta(days=1),
                              created + timedelta(days=7))
    (lesson,) = await db.lessons("alice")
    assert lesson["id"] == lid and lesson["d1_end"] == created + timedelta(days=7)
    assert dbmod.lesson_d1_end({"created_at": created, "d1_end": None}) == created + timedelta(days=7)


async def test_lesson_attempts_constraints(db):
    for window, source in (("d3", "daily"), ("d1", "fib")):
        with pytest.raises(StorageError):
            async with db.transaction() as tx:
                tx.execute("INSERT INTO lesson_attempts VALUES (1, 1, ?, 1, 'x', ?, 'k', 0, 'x')", (window, source))
    # lesson_id 用固定值：原本 hash(source) % 1000 會隨 PYTHONHASHSEED 偶爾撞號（例如 72），觸發 UNIQUE 而偶發失敗
    for lesson_id, source in enumerate(("daily", "expedition", "naval", "bluff"), start=100):
        async with db.transaction() as tx:
            tx.execute("INSERT INTO lesson_attempts VALUES (?, 1, 'd1', 1, 'x', ?, 'k', 0, 'x')",
                       (lesson_id, source))


async def test_backup_removed_after_seven_days_on_next_successful_start(tmp_path):
    p = str(tmp_path / "old.db")
    make_v0(p)
    d = Database(p)
    await d.init()
    await d.close()
    made = os.path.getmtime(p + ".pre-v1")
    d = Database(p, clock=lambda: made + 6 * 86400)
    await d.init()
    await d.close()
    assert os.path.exists(p + ".pre-v1")
    d = Database(p, clock=lambda: made + 7 * 86400 + 1)
    await d.init()
    await d.close()
    assert not os.path.exists(p + ".pre-v1")


async def test_backup_skipped_when_disk_too_small(tmp_path, monkeypatch, caplog):
    p = str(tmp_path / "old.db")
    make_v0(p)
    monkeypatch.setattr(dbmod, "_free_bytes", lambda path: 1024)
    d = Database(p)
    with caplog.at_level(logging.WARNING):
        await d.init()
    await d.close()
    assert user_version(p) == 1 and not os.path.exists(p + ".pre-v1")
    assert any("backup" in r.getMessage() for r in caplog.records)


# ====================================================================== 保留與清除（§2.5）

async def _session(db, started, ended=None):
    sid = await db.create_session("R", "p", {}, [("alice", "A")])
    async with db.transaction() as tx:
        tx.execute("UPDATE sessions SET started_at = ?, ended_at = ? WHERE id = ?", (started, ended, sid))
    return sid


async def _actions(db, sid, n):
    async with db.transaction() as tx:
        for i in range(n):
            tx.record_lab_action(sid, "alice", f"a{i}", "lab_1", "join", "h", {})


async def _count(db, sql, params=()):
    return await db._run(lambda c: c.execute(sql, params).fetchone()[0])


async def test_ac_sync_06_action_ledger_kept_24h_after_session_end(db):
    """AC-SYNC-06：場次 ended_at = T，5 筆 exp_lab_actions；T+24h−1s 清除後仍 5 筆，T+24h+1s 後 0 筆；其他場次不變。"""
    T = T0 + 3600
    s1 = await _session(db, T - 100, T)
    s2 = await _session(db, T - 100, T + 7200)
    await _actions(db, s1, 5)
    await _actions(db, s2, 3)
    await db.purge(now=T + 24 * 3600 - 1)
    assert await _count(db, "SELECT COUNT(*) FROM exp_lab_actions WHERE session_id=?", (s1,)) == 5
    await db.purge(now=T + 24 * 3600 + 1)
    assert await _count(db, "SELECT COUNT(*) FROM exp_lab_actions WHERE session_id=?", (s1,)) == 0
    assert await _count(db, "SELECT COUNT(*) FROM exp_lab_actions WHERE session_id=?", (s2,)) == 3


async def test_unended_session_older_than_48h_is_treated_as_ended(db):
    """§2.5：未結束但 started_at 超過 48 h 視為已結束（以 started_at + 48 h 為結束時刻，再保留 24 h）。"""
    S = T0
    sid = await _session(db, S, None)
    await _actions(db, sid, 2)
    await db.purge(now=S + 72 * 3600 - 1)
    assert await _count(db, "SELECT COUNT(*) FROM exp_lab_actions") == 2
    await db.purge(now=S + 72 * 3600 + 1)
    assert await _count(db, "SELECT COUNT(*) FROM exp_lab_actions") == 0


def _ev(eid, verb, when: datetime):
    return {"username": "alice", "event_id": eid, "session_id": 1, "visit_id": "v_1", "verb": verb,
            "occurred_at": when.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "t_ms": 0, "pack_id": "p", "pack_revision": "r"}


async def test_evidence_retention_by_verb_class(db):
    """§2.5：結算證據 ≤ evidence_keep_days（365）；一般場次事件 ≤ session_event_keep_days（30）。"""
    now = datetime(2027, 12, 31, tzinfo=timezone.utc)
    async with db.transaction() as tx:
        tx.add_evidence(_ev("a:predicted:1", "predicted", now - timedelta(days=364)))
        tx.add_evidence(_ev("b:predicted:1", "predicted", now - timedelta(days=366)))
        tx.add_evidence(_ev("v_1:observed:1", "observed", now - timedelta(days=29)))
        tx.add_evidence(_ev("v_1:observed:2", "observed", now - timedelta(days=31)))
        tx.add_evidence(_ev("v_1:encounter_entered:1", "encounter_entered", now - timedelta(days=31)))
    stats = await db.purge(now=now.timestamp())
    assert sorted(r["event_id"] for r in await db.evidence("alice")) == ["a:predicted:1", "v_1:observed:1"]
    assert stats["evidence_deleted"] == 3


async def test_evidence_row_cap_deletes_old_then_pauses_participation_verbs(db, caplog):
    """§2.5：超過 evidence_max_rows 先刪 180 天以前；仍超過則停止寫入只表示參與的動詞（manipulated、observed），記警告。"""
    now = datetime(2027, 6, 1, tzinfo=timezone.utc)
    async with db.transaction() as tx:
        for i in range(3):
            tx.add_evidence(_ev(f"o{i}:predicted:1", "predicted", now - timedelta(days=200)))
        for i in range(3):
            tx.add_evidence(_ev(f"n{i}:predicted:1", "predicted", now - timedelta(days=10)))
    await db.purge(now=now.timestamp(), evidence_max_rows=4)
    assert len(await db.evidence("alice")) == 3 and not db.evidence_capped
    with caplog.at_level(logging.WARNING):
        await db.purge(now=now.timestamp(), evidence_max_rows=2)
    assert db.evidence_capped
    assert any("evidence" in r.getMessage() for r in caplog.records)
    async with db.transaction() as tx:
        tx.add_evidence(_ev("v_1:manipulated:1", "manipulated", now))      # 被略過
        tx.add_evidence(_ev("z:predicted:1", "predicted", now))            # 結算事件照常
    ids = {r["event_id"] for r in await db.evidence("alice")}
    assert "z:predicted:1" in ids and "v_1:manipulated:1" not in ids
    await db.purge(now=now.timestamp(), evidence_max_rows=100)
    assert not db.evidence_capped


async def test_purge_runs_incremental_vacuum_on_incremental_databases(db):
    stats = await db.purge(now=T0)
    assert stats["incremental_vacuum"] is True


async def test_purge_skips_incremental_vacuum_on_legacy_databases(tmp_path):
    p = str(tmp_path / "old.db")
    make_v0(p)
    d = Database(p)
    await d.init()
    stats = await d.purge(now=T0)
    await d.close()
    assert stats["incremental_vacuum"] is False
    assert raw(p).execute("PRAGMA auto_vacuum").fetchone()[0] == 0      # 既有資料庫維持原設定


async def test_low_disk_check(db, monkeypatch):
    """§2.5：可用空間低於 storage_min_free_mb → storage_low 為真（Hub 據此拒絕建立新組）。"""
    monkeypatch.setattr(dbmod, "_free_bytes", lambda path: 99 * 1024 * 1024)
    assert db.storage_low(100) is True
    monkeypatch.setattr(dbmod, "_free_bytes", lambda path: 101 * 1024 * 1024)
    assert db.storage_low(100) is False


async def test_revealed_and_visit_verbs_are_30_day_events(db):
    """§2.5（技術主管裁定 5）：只有 predicted／answered／revised／provided_evidence 保留 365 天；
    revealed、skipped、visit_started、first_action、gate_reached 等一律 30 天。"""
    now = datetime(2027, 12, 31, tzinfo=timezone.utc)
    verbs = ["revealed", "skipped", "visit_started", "visit_ended", "first_action", "gate_reached"]
    async with db.transaction() as tx:
        for v in verbs:
            tx.add_evidence(_ev(f"x:{v}", v, now - timedelta(days=31)))
            tx.add_evidence(_ev(f"y:{v}", v, now - timedelta(days=29)))
        for v in sorted(dbmod.SETTLED_VERBS):
            tx.add_evidence(_ev(f"z:{v}", v, now - timedelta(days=200)))
    await db.purge(now=now.timestamp())
    left = {r["event_id"] for r in await db.evidence("alice")}
    assert left == {f"y:{v}" for v in verbs} | {f"z:{v}" for v in dbmod.SETTLED_VERBS}
    assert dbmod.SETTLED_VERBS == {"predicted", "answered", "revised", "provided_evidence"}


# ---------------------------------------------------------------- ADR-0001 §5.1：learning 用的具名語句建構器
# 與公開方法同名、同簽名、寫出同樣的列（learning 不再自己拼 SQL）。

LEARN_T = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _dump(path, table):
    con = sqlite3.connect(path)
    try:
        return con.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    finally:
        con.close()


async def _learning_rows(d, via_tx: bool):
    calls = [
        ("add_concept_result", ("u", 1, "pk", "ch1", "c1", 3, 2, LEARN_T)),
        ("set_mastery", ("u", "pk", "c1", 2, LEARN_T + timedelta(days=3))),
        ("set_stage", ("u", "pk", "ch1", "expert", False)),
        ("set_badge", ("u", "daily", "bronze", LEARN_T)),
        ("add_lesson", ("u", "pk", "c1", "p1", "q", "c", 3, LEARN_T, LEARN_T + timedelta(days=1),
                        LEARN_T + timedelta(days=7))),
    ]
    if via_tx:
        async with d.transaction() as tx:
            for name, args in calls:
                getattr(tx, name)(*args)
        async with d.transaction() as tx:
            tx.update_lesson(1, {"d1_done": True, "due_d7": LEARN_T + timedelta(days=8), "bogus": 1})
    else:
        for name, args in calls:
            await getattr(d, name)(*args)
        await d.update_lesson(1, {"d1_done": True, "due_d7": LEARN_T + timedelta(days=8), "bogus": 1})
    return {t: _dump(d.path, t) for t in ("concept_results", "concept_mastery", "chapter_stage", "user_badges",
                                          "lesson_book")}


async def test_learning_tx_builders_write_the_same_rows_as_public_methods(tmp_path):
    a, b = Database(str(tmp_path / "a.db")), Database(str(tmp_path / "b.db"))
    await a.init()
    await b.init()
    try:
        via_tx, direct = await _learning_rows(a, True), await _learning_rows(b, False)
    finally:
        await a.close()
        await b.close()
    assert all(via_tx[t] for t in via_tx)
    assert via_tx == direct


async def test_learning_tx_update_lesson_with_no_allowed_fields_writes_nothing(db):
    async with db.transaction() as tx:
        tx.update_lesson(1, {"bogus": 1})
        assert tx.ops == []
