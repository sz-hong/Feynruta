"""G01：擴充房的工作單元路徑（ADR-0001 §5.3）與動作去重（SPEC-EXP-SYNC §4）的 Hub 端。

實驗狀態機（lab-engine，W2）尚未實作；這裡用 LabStub 回傳 LabPlan，驗 Hub 的去重、交易、錯誤碼與送出順序。"""
from __future__ import annotations

import logging

import pytest

from backend.game.base import Outbound, to_user
from backend.game.plan import LabPlan
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import ErrorCode, ProtocolError, server_message

main = pytest.importorskip("backend.main")


class LabStub(TimedExpedition):
    """最小的「實驗」：predict 鎖定本人首答（存檔），take 驗控制項版次。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.locked: dict[str, str] = {}
        self.rev = 4
        self.handled = 0
        self.conflicts = 0          # 前幾次 plan 的 writes 以 require 失敗（模擬 lesson_attempts 撞鍵）
        self.apply_raises = False
        self.bad_write = False      # plan.writes 內一條語句失敗（驗證 Hub 寫的帳本與事件和 plan 同一筆交易）
        self.reply_extra: dict = {}  # W4c：併進 predict 的 RESULT（驗 Hub 的 RESULT 白名單）
        self.handle_raises = False   # W4c：狀態機拋出非 ProtocolError（驗 Hub 不讓處理迴圈結束）
        self.outbound_raises = False # W4c：交易提交後 outbound() 才失敗
        self.resync_raises: set = set()  # W4c：這些人的 lab_resync 失敗一次
        self.draft_private_extra: dict = {}  # W4c I-15：併進 draft 的 RESULT.private

    def handle(self, user, msg_type, payload):
        if msg_type == "EXP_INTERACT" and payload.path:
            return self._plan(user, {"lab": {"lab_id": "lab_1", "phase": "forming"}}, lambda: None)
        if msg_type != "EXP_LAB":
            return super().handle(user, msg_type, payload)
        if self.handle_raises:
            raise RuntimeError("CANARY-W4C-handle")
        self.handled += 1
        if payload.action == "take":
            if payload.rev != self.rev:
                raise ProtocolError(ErrorCode.STALE_REVISION, "stale", detail={"control_id": "sun", "rev": self.rev})

            def take():
                self.rev += 1
            return self._plan(user, {"lab": {"rev": self.rev + 1}}, take)
        if payload.action == "predict":
            if user in self.locked:
                raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
            choice = payload.choice_id

            def lock():
                if self.apply_raises:
                    raise RuntimeError("apply must not raise")
                self.locked[user] = choice
            return self._plan(user, {"lab": {"phase": "predict"}, "private": {"stage": "locked"}, **self.reply_extra}, lock,
                              save={"eai_v1": {"v": 1, "pending": {"k": {"stage": "locked"}}}})
        if payload.action == "draft":                                  # W4c I-15：private 只有 {draft}
            private = {"draft": {"author": user, "role": "verifier", "text": payload.text}, **self.draft_private_extra}
            return self._plan(user, {"private": private}, lambda: None)
        raise ProtocolError(ErrorCode.WRONG_STEP)

    def _plan(self, user, reply, apply, save=None):
        conflict = self.conflicts > 0
        if conflict:
            self.conflicts -= 1
        bad = self.bad_write

        def writes(tx):
            if save is not None:
                tx.save_expedition(user, self.pack.pack_id, save)
            if conflict:
                tx.require("UPDATE lesson_book SET d1_done = 1 WHERE id = -1")
            if bad:
                tx.execute("INSERT INTO no_such_table VALUES (1)")

        def outbound():
            if self.outbound_raises:
                raise ValueError("CANARY-W4C-outbound")
            members = [{"user": m, "status": "locked", "online": True} for m in sorted(self.locked)]
            return [Outbound(to_user(u), server_message("EXP_LAB", {"lab": {"members": members}}))
                    for u in sorted(self.players) if u != user]
        return LabPlan(reply=reply, writes=writes, apply=apply, outbound=outbound)

    def lab_resync(self, user):
        if user in self.resync_raises:
            self.resync_raises.discard(user)
            raise ValueError("CANARY-W4C-resync")
        members = [{"user": m, "status": "locked", "online": True} for m in sorted(self.locked)]
        return [Outbound(to_user(user), server_message("EXP_LAB", {"lab": {"rev": self.rev, "members": members}})),
                Outbound(to_user(user), server_message("EXP_STATE", {"private": {"stage": "locked" if user in self.locked else "predicting"}}))]


@pytest.fixture
async def lab(tmp_path, packs_dir, monkeypatch):
    clock = FakeClock()
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return LabStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
        return real(pack, room, judge=judge, items=items, **mkw)

    monkeypatch.setattr(main, "default_machine", machine)
    hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True), mono_clock=clock, sleep_until=clock.sleep_until)
    flag = {"lab": True}
    monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: flag["lab"])
    await hub.db.init()
    h = Harness(hub, clock)
    h.flag = flag

    async def island(exp_ai=True):
        flag["lab"] = exp_ai
        for u in ("alice", "bob"):
            await h.connect(u)
        code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                     "exp_ai_v1": True}))["payload"]["code"]
        await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
        return h.room("alice")

    h.island = island
    yield h
    await hub.shutdown()


def predict(action_id="a1", choice="inside", **extra):
    return {"lab_id": "lab_1", "action_id": action_id, "action": "predict", "choice_id": choice, "level": 2, **extra}


def take(action_id, rev):
    return {"lab_id": "lab_1", "action_id": action_id, "action": "take", "control_id": "sun", "rev": rev}


async def count(h, table):
    return await h.hub.db._run(lambda c: c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def after(h, user, n):
    return h.sent(user)[n:]


# ---------------------------------------------------------------- 房間版本（§4.1 第 2 點）

@pytest.mark.parametrize("msg_type,payload", [
    ("EXP_LAB", predict()),
    ("EXP_RALLY_SKIP", {"encounter_id": "z1-boss"}),
    ("EXP_INTERACT", {"encounter_id": "z1-v1", "path": "solo_lab"}),
])
async def test_regular_room_rejects_lab_messages_with_wrong_step(lab, msg_type, payload):
    await lab.island(exp_ai=False)
    r = await lab.send("alice", msg_type, payload)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


# ---------------------------------------------------------------- 成功路徑：交易內容與順序

async def test_success_commits_ledger_event_and_save_then_replies(lab):
    room = await lab.island()
    n_bob = len(lab.sent("bob"))
    r = await lab.send("alice", "EXP_LAB", predict())
    assert r["type"] == "RESULT" and r["payload"] == {"lab": {"phase": "predict"}, "private": {"stage": "locked"}}
    assert room.game.locked == {"alice": "inside"}
    row = await lab.hub.db.get_lab_action(room.session_id, "alice", "a1")
    assert row["action"] == "predict" and row["result"] == r["payload"] and len(row["payload_hash"]) == 64
    events = [e for e in await lab.hub.db.events(room.session_id) if e["type"] == "EXP_LAB"]
    assert len(events) == 1 and events[0]["payload"]["action_id"] == "a1"
    save = await lab.hub.db.get_expedition_save("alice", "test-pack")
    assert save["eai_v1"]["pending"]["k"]["stage"] == "locked"
    assert [m["type"] for m in after(lab, "bob", n_bob)] == ["EXP_LAB"]


# ---------------------------------------------------------------- 重送與去重（§4.2）

async def test_ac_sync_10_resend_after_lost_result_is_duplicate(lab):
    """AC-SYNC-10（Hub 部分）：a1 成功後重送（同內容、新 req_id）→ RESULT duplicate: true（其餘欄位相同）、
    EXP_LAB、EXP_STATE；三張表列數不變；乙沒有收到新訊息。"""
    room = await lab.island()
    first = await lab.send("alice", "EXP_LAB", predict())
    rows = [await count(lab, t) for t in ("exp_lab_actions", "events", "expedition_evidence")]
    assert rows[0] == 1                                       # 第一次成功已寫入已處理動作
    assert len([e for e in await lab.hub.db.events(room.session_id) if e["type"] == "EXP_LAB"]) == 1
    n_alice, n_bob = len(lab.sent("alice")), len(lab.sent("bob"))
    again = await lab.send("alice", "EXP_LAB", predict())
    assert again["payload"] == {**first["payload"], "duplicate": True} and again["req_id"] != first["req_id"]
    assert [m["type"] for m in after(lab, "alice", n_alice)] == ["RESULT", "EXP_LAB", "EXP_STATE"]
    assert [await count(lab, t) for t in ("exp_lab_actions", "events", "expedition_evidence")] == rows
    assert after(lab, "bob", n_bob) == [] and room.game.handled == 1


async def test_ac_sync_11_reused_action_id_with_other_content_is_invalid(lab):
    """AC-SYNC-11（Hub 部分）：a1 已成功，改送另一個 choice_id → INVALID_MESSAGE；狀態不變；沒有快照。"""
    room = await lab.island()
    await lab.send("alice", "EXP_LAB", predict())
    n = len(lab.sent("alice"))
    r = await lab.send("alice", "EXP_LAB", predict(choice="outside"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "INVALID_MESSAGE"
    assert room.game.locked == {"alice": "inside"} and [m["type"] for m in after(lab, "alice", n)] == ["ERROR"]


async def test_ac_sync_15_default_filled_resend_is_duplicate(lab):
    """AC-SYNC-15（Hub 部分）：重送多寫 use_charm: false、外層 req_id 不同 → duplicate: true。"""
    await lab.island()
    await lab.send("alice", "EXP_LAB", predict("a2", choice="c"))
    r = await lab.send("alice", "EXP_LAB", predict("a2", choice="c", use_charm=False))
    assert r["payload"]["duplicate"] is True


async def test_new_action_id_on_locked_item_is_already_submitted(lab):
    await lab.island()
    await lab.send("alice", "EXP_LAB", predict("a1"))
    r = await lab.send("alice", "EXP_LAB", predict("a9"))
    assert r["payload"]["code"] == "ALREADY_SUBMITTED"
    assert await count(lab, "exp_lab_actions") == 1


async def test_duplicate_detected_by_table_when_memory_ledger_missing(lab):
    """記憶體帳本沒有、但資料表有（guard 命中）→ 讀回原結果，回 duplicate；不重演 apply。"""
    room = await lab.island()
    first = await lab.send("alice", "EXP_LAB", predict())
    room.game.action_ledger._done.clear()
    room.game.locked.clear()
    r = await lab.send("alice", "EXP_LAB", predict())
    assert r["payload"] == {**first["payload"], "duplicate": True} and room.game.locked == {}


# ---------------------------------------------------------------- 版次（§4.1、§4.2）

async def test_ac_sync_12_stale_revision_error_then_snapshot(lab):
    """AC-SYNC-12（Hub 部分）：先 ERROR STALE_REVISION {control_id: sun, rev: 4}，再 EXP_LAB 快照；不寫入。"""
    await lab.island()
    n = len(lab.sent("alice"))
    r = await lab.send("alice", "EXP_LAB", take("a4", 3))
    assert r["payload"] == {"code": "STALE_REVISION", "message": "stale", "control_id": "sun", "rev": 4}
    assert [m["type"] for m in after(lab, "alice", n)][:2] == ["ERROR", "EXP_LAB"]
    assert await count(lab, "exp_lab_actions") == 0


async def test_ac_sync_18_action_id_after_stale_error_is_a_new_action(lab):
    """AC-SYNC-18（Hub 部分）：a4 得到 STALE_REVISION；以 a4、新的 rev 重送 → 視為新動作並成功。"""
    room = await lab.island()
    await lab.send("alice", "EXP_LAB", take("a4", 3))
    r = await lab.send("alice", "EXP_LAB", take("a4", 4))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"] and room.game.rev == 5


# ---------------------------------------------------------------- 交易失敗（ADR-0001 §5.4）

async def test_ac_sync_16_storage_retry_keeps_state_and_peers_silent(lab):
    """AC-SYNC-16（Hub 部分）：注入下一筆交易失敗 → ERROR STORAGE_RETRY {action_id: a3}，狀態不變、乙沒有訊息；
    移除注入後重送 a3 → 一般 RESULT（沒有 duplicate），乙收到 EXP_LAB。"""
    room = await lab.island()
    n_bob = len(lab.sent("bob"))
    lab.hub.db.inject_fault()
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == "a3"
    assert room.game.locked == {} and after(lab, "bob", n_bob) == []
    assert await count(lab, "exp_lab_actions") == 0 and await lab.hub.db.get_expedition_save("alice", "test-pack") is None
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"]
    assert [m["type"] for m in after(lab, "bob", n_bob)] == ["EXP_LAB"]
    assert lab.hub.stats.storage_retry == 1


async def test_ac_sync_16_ledger_and_event_are_atomic_with_plan_writes(lab):
    """AC-SYNC-16、ADR-0001 §5.3：已處理動作與 EXP_LAB 事件和 plan.writes 在同一筆交易；
    plan.writes 的語句失敗 → STORAGE_RETRY，帳本列、事件、存檔都沒有寫入，記憶體帳本也沒有記錄。"""
    room = await lab.island()
    events_before = await count(lab, "events")
    room.game.bad_write = True
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == "a3"
    assert await count(lab, "exp_lab_actions") == 0
    assert await count(lab, "events") == events_before
    assert await lab.hub.db.get_expedition_save("alice", "test-pack") is None
    assert len(room.game.action_ledger) == 0 and room.game.locked == {}
    room.game.bad_write = False
    r = await lab.send("alice", "EXP_LAB", predict("a3"))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"]


async def test_ac_sync_17_result_lost_after_commit_still_notifies_peers(lab):
    """AC-SYNC-17（Hub 部分）：交易成功但甲的連線在送 RESULT 時失敗 → 乙照常收到 EXP_LAB；甲重送得到 duplicate。"""
    await lab.island()
    ws = lab.conns["alice"].ws
    real = ws.send_json

    async def broken(msg):
        raise RuntimeError("socket closed")
    ws.send_json = broken
    n_bob = len(lab.sent("bob"))
    await lab.hub.handle(lab.conns["alice"], {"type": "EXP_LAB", "req_id": 1, "payload": predict("a5")})
    assert [m["type"] for m in after(lab, "bob", n_bob)] == ["EXP_LAB"]
    ws.send_json = real
    r = await lab.send("alice", "EXP_LAB", predict("a5"))
    assert r["payload"]["duplicate"] is True


async def test_conflict_is_replanned_once(lab):
    """§2.6：require 命中（Conflict）→ 整筆回滾；記憶體未改，重新規劃一次後成功。"""
    room = await lab.island()
    room.game.conflicts = 1
    r = await lab.send("alice", "EXP_LAB", predict("a6"))
    assert r["type"] == "RESULT" and room.game.handled == 2 and room.game.locked == {"alice": "inside"}
    assert await count(lab, "exp_lab_actions") == 1


async def test_conflict_twice_is_storage_retry(lab):
    room = await lab.island()
    room.game.conflicts = 2
    r = await lab.send("alice", "EXP_LAB", predict("a7"))
    assert r["payload"]["code"] == "STORAGE_RETRY" and room.game.locked == {}
    assert await count(lab, "exp_lab_actions") == 0


async def test_apply_exception_is_logged_critical(lab, caplog):
    room = await lab.island()
    room.game.apply_raises = True
    with caplog.at_level(logging.CRITICAL):
        r = await lab.send("alice", "EXP_LAB", predict("a8"))
    assert r["type"] == "RESULT" and any(rec.levelno == logging.CRITICAL for rec in caplog.records)


# ---------------------------------------------------------------- 建立新組與低水位（§2.5）

async def test_exp_interact_path_goes_through_plan(lab):
    room = await lab.island()
    r = await lab.send("alice", "EXP_INTERACT", {"encounter_id": "z1-v1", "path": "group_lab"})
    assert r["type"] == "RESULT" and r["payload"]["lab"]["phase"] == "forming"
    assert [e["type"] for e in await lab.hub.db.events(room.session_id)][-1] == "EXP_INTERACT"


async def test_low_disk_refuses_new_groups(lab, monkeypatch):
    """§2.5：可用空間低於 storage_min_free_mb → EXP_INTERACT path 回 STORAGE_RETRY；已開始的組照常（EXP_LAB 不受影響）。"""
    from backend.store import db as dbmod
    await lab.island()
    monkeypatch.setattr(dbmod, "_free_bytes", lambda path: 1)
    await lab.hub.maintenance_once()
    assert lab.hub.storage_low
    r = await lab.send("alice", "EXP_INTERACT", {"encounter_id": "z1-v1", "path": "group_lab"})
    assert r["payload"]["code"] == "STORAGE_RETRY"
    assert (await lab.send("alice", "EXP_LAB", predict()))["type"] == "RESULT"
    monkeypatch.setattr(dbmod, "_free_bytes", lambda path: 10**12)
    await lab.hub.maintenance_once()
    assert not lab.hub.storage_low


async def test_lab_message_without_lab_engine_is_wrong_step(tmp_path, packs_dir, monkeypatch):
    """lab-engine 尚未接上（ExpeditionGame 不認得 EXP_LAB）→ WRONG_STEP，而不是例外。"""
    clock = FakeClock()
    hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True), mono_clock=clock, sleep_until=clock.sleep_until)
    monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
    await hub.db.init()
    h = Harness(hub, clock)
    await h.connect("alice")
    await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "exp_ai_v1": True})
    r = await h.send("alice", "EXP_LAB", predict())
    assert r["payload"]["code"] == "WRONG_STEP"
    await hub.shutdown()


# ---------------------------------------------------------------- W4c：RESULT 的 members 白名單、private.draft

async def test_lab_reply_outside_the_whitelist_is_refused_before_commit(lab, caplog):
    room = await lab.island()
    room.game.reply_extra = {"lab": {"lab_id": "lab_1", "members": [
        {"user": "bob", "status": "locked", "online": True, "choice_id": "inside"}]}}
    with caplog.at_level(logging.ERROR):
        r = await lab.send("alice", "EXP_LAB", predict("w1"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert "choice_id" not in str(r)
    assert room.game.locked == {} and await count(lab, "exp_lab_actions") == 0
    assert any(rec.levelno == logging.ERROR for rec in caplog.records)


async def test_lab_reply_may_carry_the_requesters_draft(lab):
    room = await lab.island()
    room.game.reply_extra = {"private": {"stage": "locked",
                                         "draft": {"author": "alice", "role": "explainer", "text": "先建成"}}}
    r = await lab.send("alice", "EXP_LAB", predict("w2"))
    assert r["type"] == "RESULT" and r["payload"]["private"]["draft"]["text"] == "先建成"
    room.game.reply_extra = {"private": {"draft": {"author": "alice", "role": "explainer", "text": "x", "to": "bob"}}}
    r = await lab.send("bob", "EXP_LAB", predict("w3"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


@pytest.mark.parametrize("extra,ok", [({}, True), ({"stage": "locked"}, False), ({"can_continue_solo": "yes"}, False)])
async def test_draft_reply_private_holds_only_the_draft(lab, caplog, extra, ok):
    """I-15：draft／draft_view 的 RESULT.private 只有 {draft}；多帶任何鍵 → 交易前 WRONG_STEP、不提交。"""
    room = await lab.island()
    room.game.draft_private_extra = extra
    with caplog.at_level(logging.ERROR):
        r = await lab.send("alice", "EXP_LAB", {"lab_id": "lab_1", "action_id": "d1", "action": "draft",
                                                "text": "竿影越短太陽越高"})
    if ok:
        assert r["type"] == "RESULT" and r["payload"]["private"] == {
            "draft": {"author": "alice", "role": "verifier", "text": "竿影越短太陽越高"}}, r
        assert await count(lab, "exp_lab_actions") == 1
    else:
        assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP", r
        assert await count(lab, "exp_lab_actions") == 0
        assert any("outside the whitelist" in x.getMessage() for x in caplog.records)
