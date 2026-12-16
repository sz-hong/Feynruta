"""G01 W4 AC-EXT-07b：可替換的儲存。同一組 AC-SYNC-16／17 的語意，分別跑 SQLite 與記憶體測試替身（MemoryDatabase）。

- 提交前失敗：沒有部分成功，回 STORAGE_RETRY；重送是一般 RESULT。
- 提交後通知遺失：資料已寫入但 Hub 收到失敗，回 STORAGE_RETRY；重送回已提交的結果（duplicate: true）。
- 兩種都要：重試後只有一筆已處理動作、一筆 EXP_LAB 事件、一份存檔（一次進度）。"""
from __future__ import annotations

import pytest

from backend.store.db import Database, Duplicate, StorageError
from backend.tests.core_hub import Harness, settings
from backend.tests.core_memory_db import MemoryDatabase
from backend.tests.fake_clock import FakeClock
from backend.tests.test_core_lab_path import LabStub, predict

main = pytest.importorskip("backend.main")
SAVE = {"eai_v1": {"v": 1, "pending": {"k": {"stage": "locked"}}}}


def make_db(kind, tmp_path):
    return Database(str(tmp_path / "s.db")) if kind == "sqlite" else MemoryDatabase()


@pytest.fixture(params=["sqlite", "memory"])
async def lab(request, tmp_path, packs_dir, monkeypatch):
    clock = FakeClock()
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return LabStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
        return real(pack, room, judge=judge, items=items, **mkw)

    monkeypatch.setattr(main, "default_machine", machine)
    db = make_db(request.param, tmp_path)
    hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True), mono_clock=clock,
                   sleep_until=clock.sleep_until, db=db)
    assert hub.db is db
    monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
    await hub.db.init()
    h = Harness(hub, clock)
    for u in ("alice", "bob"):
        await h.connect(u)
    code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                 "exp_ai_v1": True}))["payload"]["code"]
    await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    h.kind = request.param
    yield h
    await hub.shutdown()


async def lab_events(h):
    room = h.room("alice")
    await h.hub.db.flush_events()
    return [e for e in await h.hub.db.events(room.session_id) if e["type"] == "EXP_LAB"]


async def test_ac_sync_16_pre_commit_failure(lab):
    room, db = lab.room("alice"), lab.hub.db
    n_bob = len(lab.sent("bob"))
    db.inject_fault()
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == "a3"
    assert room.game.locked == {} and lab.sent("bob")[n_bob:] == []
    assert await db.get_lab_action(room.session_id, "alice", "a3") is None
    assert await db.get_expedition_save("alice", "test-pack") is None
    assert await lab_events(lab) == []
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"]
    assert room.game.locked == {"alice": "inside"}
    assert len(await lab_events(lab)) == 1
    assert await db.get_expedition_save("alice", "test-pack") == SAVE


async def test_ac_sync_17_commit_notice_lost(lab):
    room, db = lab.room("alice"), lab.hub.db
    db.inject_lost_notice()
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    row = await db.get_lab_action(room.session_id, "alice", "a5")
    assert row is not None                                         # 其實已提交
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["type"] == "RESULT" and r["payload"]["duplicate"] is True
    assert {k: v for k, v in r["payload"].items() if k != "duplicate"} == row["result"]
    assert len(await lab_events(lab)) == 1                         # 只有一筆事件
    assert await db.get_expedition_save("alice", "test-pack") == SAVE
    r = await lab.send("alice", "EXP_LAB", predict("a5"))          # 再送一次仍是 duplicate，不重演
    assert r["payload"]["duplicate"] is True and len(await lab_events(lab)) == 1


# ---------------------------------------------------------------- 兩種後端的交易語意一致

@pytest.mark.parametrize("kind", ["sqlite", "memory"])
async def test_transaction_semantics_match(kind, tmp_path):
    db = make_db(kind, tmp_path)
    await db.init()
    try:
        sid = await db.create_session("R1", "test-pack", {}, [("alice", "A")])
        async with db.transaction() as tx:
            tx.record_lab_action(sid, "alice", "x1", "lab_1", "predict", "h", {"ok": 1})
            tx.save_expedition("alice", "p", {"v": 1})
        with pytest.raises(Duplicate):                              # guard 命中：整筆不寫
            async with db.transaction() as tx:
                tx.save_expedition("alice", "p", {"v": 2})
                tx.record_lab_action(sid, "alice", "x1", "lab_1", "predict", "h", {"ok": 2})
        assert await db.get_expedition_save("alice", "p") == {"v": 1}
        assert (await db.get_lab_action(sid, "alice", "x1"))["result"] == {"ok": 1}
        db.inject_fault()
        with pytest.raises(StorageError):
            async with db.transaction() as tx:
                tx.save_expedition("alice", "p", {"v": 3})
        assert await db.get_expedition_save("alice", "p") == {"v": 1}
        db.inject_lost_notice()
        with pytest.raises(StorageError):
            async with db.transaction() as tx:
                tx.save_expedition("alice", "p", {"v": 4})
        assert await db.get_expedition_save("alice", "p") == {"v": 4}   # 已寫入，只是通知遺失
        with pytest.raises(RuntimeError):                           # 區塊內拋例外：一條都不寫
            async with db.transaction() as tx:
                tx.save_expedition("alice", "p", {"v": 5})
                raise RuntimeError("boom")
        assert await db.get_expedition_save("alice", "p") == {"v": 4}
    finally:
        await db.close()


def test_memory_store_refuses_raw_sql():
    """記憶體替身不解讀 SQL：raw execute／guard／require 直接拋 NotImplementedError，讓依賴 SQL 的路徑一眼可見。"""
    tx = MemoryDatabase().transaction_uow()
    for fn in (tx.execute, tx.guard, tx.require):
        with pytest.raises(NotImplementedError):
            fn("SELECT 1")


@pytest.mark.xfail(strict=True, reason="待裁決：通知遺失後 DB 已提交、記憶體未套用（apply 沒跑），重送只回 duplicate，"
                                       "狀態機仍以為甲沒預測；換新的 action_id 會再鎖一次")
async def test_ac_sync_17_memory_catches_up_after_lost_notice(lab):
    room = lab.room("alice")
    lab.hub.db.inject_lost_notice()
    await lab.send("alice", "EXP_LAB", predict("a5"))
    await lab.send("alice", "EXP_LAB", predict("a5"))
    assert room.game.locked == {"alice": "inside"}
