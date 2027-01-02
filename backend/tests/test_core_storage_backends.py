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


class ReloadStub(LabStub):
    """LabStub 加上 reload_player（提議給 lab-engine 的方法名）：以存檔為準重載本人。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reloaded = []

    def reload_player(self, user, save):
        self.reloaded.append((user, save))
        stage = (((save or {}).get("eai_v1") or {}).get("pending") or {}).get("k", {}).get("stage")
        if stage == "locked":
            self.locked[user] = "from-save"
        else:
            self.locked.pop(user, None)
        return self.lab_resync(user)


@pytest.fixture(params=["sqlite", "memory"])
async def lab(request, tmp_path, packs_dir, monkeypatch):
    clock = FakeClock()
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return ReloadStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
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


async def test_ac_sync_17b_lost_notice_is_reconciled_from_the_ledger(lab):
    """AC-SYNC-17b：提交後通知遺失 → Hub 查帳本確認已提交，第一次就回一般 RESULT 並套用；
    重送同 id 得 duplicate；新的 action_id 不能再鎖一次。"""
    room, db = lab.room("alice"), lab.hub.db
    n_bob = len(lab.sent("bob"))
    db.inject_lost_notice()
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"], r
    assert room.game.locked == {"alice": "inside"}
    assert [m["type"] for m in lab.sent("bob")[n_bob:]] == ["EXP_LAB"]
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["type"] == "RESULT" and r["payload"]["duplicate"] is True
    r = await lab.send("alice", "EXP_LAB", predict("a6", choice="outside"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED"
    assert room.game.locked == {"alice": "inside"}
    assert len(await lab_events(lab)) == 1
    assert await db.get_lab_action(room.session_id, "alice", "a6") is None
    assert await db.get_expedition_save("alice", "test-pack") == SAVE
    assert lab.hub.stats.storage_retry == 0


def break_ledger_reads(db, times):
    """接下來 times 次 get_lab_action 拋 StorageError（查帳本失敗）。"""
    real = db.get_lab_action
    left = {"n": times}

    async def flaky(*a):
        if left["n"] > 0:
            left["n"] -= 1
            raise StorageError("injected: ledger read failed")
        return await real(*a)
    db.get_lab_action = flaky


async def lost_and_unchecked(lab, action_id="a5", check_failures=1):
    lab.hub.db.inject_lost_notice()
    break_ledger_reads(lab.hub.db, check_failures)
    r = await lab.send("alice", "EXP_LAB", predict(action_id))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == action_id
    assert lab.room("alice").game.locked == {}


async def test_ac_sync_17c_unreconciled_then_applied_before_next_action(lab):
    """AC-SYNC-17c：查帳本也失敗 → STORAGE_RETRY、標為未核對；下一則先補完 a5（房間沒變 → 套用 plan），a6 不能再鎖。"""
    room = lab.room("alice")
    n_bob = len(lab.sent("bob"))
    await lost_and_unchecked(lab)
    assert lab.sent("bob")[n_bob:] == []
    r = await lab.send("alice", "EXP_LAB", predict("a6", choice="outside"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED", r
    assert room.game.locked == {"alice": "inside"}
    assert [m["type"] for m in lab.sent("bob")[n_bob:]] == ["EXP_LAB"]          # a5 的 outbound 補送
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["payload"]["duplicate"] is True
    assert len(await lab_events(lab)) == 1


async def test_ac_sync_17c_still_unchecked_blocks_further_actions(lab):
    room = lab.room("alice")
    await lost_and_unchecked(lab, check_failures=2)
    r = await lab.send("alice", "EXP_LAB", predict("a6", choice="outside"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == "a6"
    assert room.game.locked == {}
    r = await lab.send("alice", "EXP_LAB", predict("a7", choice="outside"))      # 查帳本恢復
    assert r["payload"]["code"] == "ALREADY_SUBMITTED"
    assert room.game.locked == {"alice": "inside"}
    assert await lab.hub.db.get_lab_action(room.session_id, "alice", "a6") is None


async def test_ac_sync_17c_room_changed_reloads_the_save(lab):
    """房間在這期間有變動 → 不套用舊 plan（會蓋掉別人的變動），改用存檔重載本人（reload_player）。"""
    room = lab.room("alice")
    await lost_and_unchecked(lab)
    r = await lab.send("bob", "EXP_LAB", predict("b1"))                          # 房間變了
    assert r["type"] == "RESULT"
    r = await lab.send("alice", "EXP_LAB", predict("a6", choice="outside"))
    assert r["payload"]["code"] == "ALREADY_SUBMITTED", r
    assert room.game.reloaded == [("alice", SAVE)]
    assert room.game.locked == {"alice": "from-save", "bob": "inside"}


async def test_pre_commit_failure_with_failed_check_is_cleared_when_row_absent(lab):
    """提交前失敗、查帳本又失敗 → 標為未核對；下一則查到沒有列 → 解除，照常處理（不重載、不套用）。"""
    room, db = lab.room("alice"), lab.hub.db
    db.inject_fault()
    break_ledger_reads(db, 1)
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["payload"]["code"] == "STORAGE_RETRY"
    r = await lab.send("alice", "EXP_LAB", predict("a6", choice="outside"))
    assert r["type"] == "RESULT" and room.game.locked == {"alice": "outside"}
    assert room.game.reloaded == []
    assert len(await lab_events(lab)) == 1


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



async def test_unreconciled_mark_is_dropped_when_the_player_leaves(lab):
    """離開島時丟掉未核對標記（存檔已是權威，下次登島從存檔載入）。"""
    room = lab.room("alice")
    await lost_and_unchecked(lab)
    assert "alice" in room._unreconciled
    await lab.hub.leave("alice")
    assert "alice" not in room._unreconciled
