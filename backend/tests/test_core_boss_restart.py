"""G01 W6-1：關主戰跨重啟的 Hub 端（SPEC-EXP-SYNC §9.6；AC-SYNC-45–49、51）。

lab-engine 的 boss_dirty／boss_snapshot／boss_restore／boss_flush（§9.5）還沒接上；這裡用 BossStub 實作同一介面，
驗 Hub 的交易內容、提交先於送出、認領、還原與關閉。以同一個資料庫重建 Hub 模擬重啟（同 AC-SYNC-07）。"""
from __future__ import annotations

import copy
import json
import sqlite3

import pytest

from backend.game.base import ALL, Outbound, to_user
from backend.game.plan import LabPlan
from backend.packs.loader import pack_revision
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import ErrorCode, ProtocolError, server_message

main = pytest.importorskip("backend.main")

BOSS = "boss_1"
SECRET = "CANARY-PRIVATE-ANSWER"


class BossStub(TimedExpedition):
    """最小的關主戰：EXP_ANSWER 開戰（若還沒開）並鎖定本人的答案；全員答完即結算（+5 燈火、+7 XP）並結束。"""

    concepts = ["c1"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.boss_dirty: set = set()
        self.battle = None
        self.ev_buf: list = []
        self.restored: list = []
        self.restore_raises = None
        self.resync_dirties = False
        self.n = 0

    # ---- 介面（§9.5）
    def boss_snapshot(self, eid):
        b = self.battle
        if b is None or eid != BOSS:
            return {"v": 1, "battle_id": self._last_id, "encounter_id": eid, "over": True}
        return {"v": 1, "battle_id": b["battle_id"], "encounter_id": BOSS, "pack_id": self.pack.pack_id,
                "pack_revision": pack_revision(self.pack), "members": list(b["members"]), "rev": b["rev"],
                "over": False, "concepts": list(self.concepts), "answers": copy.deepcopy(b["answers"]),
                "round_opened": b.get("round_opened", False)}

    def boss_restore(self, snap, user):
        if self.restore_raises is not None:
            raise self.restore_raises
        if user not in snap["members"] or snap.get("concepts") != self.concepts:
            raise ValueError("not restorable")
        if self.battle is None:
            self.battle = {k: copy.deepcopy(snap[k]) for k in ("battle_id", "members", "rev", "answers")}
            self.battle["round_opened"] = snap.get("round_opened", False)
            self._last_id = snap["battle_id"]
        elif self.battle["battle_id"] != snap["battle_id"]:
            raise ValueError("busy")
        self.battle["rev"] += 1
        self.boss_dirty.add(BOSS)
        self.restored.append(user)
        mine = self.battle["answers"].get(user)
        return [Outbound(to_user(user), server_message("EXP_BATTLE", {"restored": True, "my_answer": mine}))]

    def boss_flush(self):
        rows = list(self.ev_buf)
        if not rows:
            return LabPlan.noop()
        sid = self.session_id

        def writes(tx):
            for user, verb in rows:
                tx.log_event(sid, user, "BOSS_TEST", {"verb": verb})

        def apply():
            del self.ev_buf[:len(rows)]
        return LabPlan(reply={}, writes=writes, apply=apply, outbound=lambda: [])

    def boss_on_reconnect(self, p):
        b = self.battle
        if b is None or p.user not in b["members"]:
            return []
        if self.resync_dirties:                              # W6-2 暫停的回合：重連時才開題（狀態改變）
            b["rev"] += 1
            b["round_opened"] = True
            self.boss_dirty.add(BOSS)
        return [Outbound(to_user(p.user), server_message("EXP_BATTLE", {"my_answer": b["answers"].get(p.user)}))]

    def remove_player(self, user):
        out = super().remove_player(user)
        b = self.battle
        if b is not None and user in b["members"]:
            b.setdefault("left", []).append(user)
            if set(b["left"]) >= set(b["members"]):        # 最後一位成員離開：戰鬥結束
                self.battle = None
            self.boss_dirty.add(BOSS)
        return out

    # ---- 遊戲
    def handle(self, user, msg_type, payload):
        if msg_type != "EXP_ANSWER" or payload.encounter_id != BOSS:
            return super().handle(user, msg_type, payload)
        if self.battle is None:
            self.n += 1
            self._last_id = f"bt-{id(self)}-{self.n}"
            self.battle = {"battle_id": self._last_id, "members": sorted(self.players), "rev": 0, "answers": {}}
            self.ev_buf.append((user, "boss_started"))
        b = self.battle
        if user in b["answers"]:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        b["answers"][user] = f"{SECRET}-{user}"
        b["rev"] += 1
        self.ev_buf.append((user, "answered"))
        self.boss_dirty.add(BOSS)
        others = [u for u in sorted(self.players) if u != user]
        out = [Outbound(to_user(u), server_message("EXP_BATTLE", {"answered": sorted(b["answers"])})) for u in others]
        if set(b["answers"]) >= set(b["members"]):
            for u in b["members"]:
                p = self.players.get(u)
                if p is not None:
                    p.lights += 5
                    self._saves.append((u, p.save()))
                self._xp(u, "boss", 7)
                self.ev_buf.append((u, "settled"))
            self.battle = None
            out.append(Outbound(ALL, server_message("EXP_BATTLE", {"over": True})))
        return {"ok": True}, out


def answer():
    return {"encounter_id": BOSS, "level": 1, "answer": 0}


class World:
    """可重建 Hub 的測試環境（同一個資料庫檔、同一個注入時鐘）。"""

    def __init__(self, tmp_path, packs_dir, monkeypatch):
        self.tmp_path, self.packs_dir, self.mp = tmp_path, packs_dir, monkeypatch
        self.clock = FakeClock()
        self.dbclock = [1_800_000_000.0]
        self.flag = {"lab": True}
        self.stub_cls = BossStub
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return self.stub_cls(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)

        monkeypatch.setattr(main, "default_machine", machine)
        self.h = None

    async def boot(self):
        from backend.store.db import Database
        s = settings(self.tmp_path, self.packs_dir, exp_ai_enabled=True)
        db = Database(s.db_path, clock=lambda: self.dbclock[0])
        hub = main.Hub(s, mono_clock=self.clock, sleep_until=self.clock.sleep_until, db=db)
        self.mp.setattr(hub, "pack_supports_lab", lambda pack: self.flag["lab"])
        await hub.db.init()
        self.h = Harness(hub, self.clock)
        return self.h

    async def stop(self):
        await self.h.hub.shutdown()

    async def island(self, *users, exp_ai=True):
        h = self.h
        self.flag["lab"] = exp_ai
        for u in users:
            if u not in h.conns or h.hub.connections.get(u) is not h.conns[u]:
                await h.connect(u)
        code = (await h.send(users[0], "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                      "exp_ai_v1": True}))["payload"]["code"]
        for u in users[1:]:
            await h.send(u, "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
        return h.room(users[0])

    def rows(self):
        c = sqlite3.connect(str(self.tmp_path / "hub.db"))
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute("SELECT * FROM boss_battles")]

    def q(self, sql):
        return sqlite3.connect(str(self.tmp_path / "hub.db")).execute(sql).fetchall()


@pytest.fixture
async def w(tmp_path, packs_dir, monkeypatch):
    world = World(tmp_path, packs_dir, monkeypatch)
    await world.boot()
    yield world
    await world.stop()


def battles(h, user):
    return [m for m in h.sent(user) if m["type"] == "EXP_BATTLE"]


async def test_first_answer_commits_before_result_and_teammates(w):
    """AC-SYNC-45 前半：RESULT 送出那一刻，快照、存檔、事件都已在資料庫。"""
    h = w.h
    room = await w.island("amy", "bob")
    seen = {}
    amy_ws = h.conns["amy"].ws
    real_t, real_j = amy_ws.send_text, amy_ws.send_json

    def look(msg):
        if msg.get("type") == "RESULT" and (msg.get("payload") or {}).get("ok"):
            seen["rows"] = w.rows()
            seen["events"] = w.q("SELECT username, payload_json FROM events WHERE type = 'BOSS_TEST'")

    async def spy_t(text):
        look(json.loads(text))
        await real_t(text)

    async def spy_j(msg):
        look(json.loads(json.dumps(msg, default=str)))
        await real_j(msg)
    amy_ws.send_text, amy_ws.send_json = spy_t, spy_j
    bob_before = len(battles(h, "bob"))
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["type"] == "RESULT"
    (row,) = seen["rows"]
    assert row["owner_session"] == room.session_id and f"{SECRET}-amy" in row["snapshot"]
    assert [e[0] for e in seen["events"]] == ["amy", "amy"]            # boss_started、answered 同一筆交易
    assert len(battles(h, "bob")) == bob_before + 1
    assert not room.game.boss_dirty
    assert all(SECRET not in str(m) for m in h.sent("bob"))             # W6-R5


async def test_storage_error_holds_result_and_teammate_pushes(w):
    """AC-SYNC-49：交易失敗 → STORAGE_RETRY、隊友沒有推送；重送時先補提交、送出暫存，再交給狀態機。"""
    h = w.h
    room = await w.island("amy", "bob")
    bob_before = len(battles(h, "bob"))
    h.hub.db._fault = 1
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    assert len(battles(h, "bob")) == bob_before and w.rows() == []
    assert room.game.boss_dirty == {BOSS}
    mark = len(h.sent("amy"))
    r = await h.send("amy", "EXP_ANSWER", answer())                       # 重送
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED"
    assert len(battles(h, "bob")) == bob_before + 1                      # 暫存的推送在提交後送出
    after = h.sent("amy")[mark:]                                          # 本人：先收到自己的戰鬥副本（已作答）
    kinds = [m["type"] for m in after]
    assert kinds.index("EXP_BATTLE") < kinds.index("ERROR")
    assert after[kinds.index("EXP_BATTLE")]["payload"] == {"my_answer": f"{SECRET}-amy"}
    (row,) = w.rows()
    assert f"{SECRET}-amy" in row["snapshot"]
    assert len(w.q("SELECT 1 FROM events WHERE type = 'BOSS_TEST'")) == 2


async def test_restart_restores_on_landing_and_settles_once(w):
    """AC-SYNC-45、51：重建 Hub；甲登新島得到本人副本，乙進同島被接上；結算一次並刪列。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()                                                    # 重啟
    (row,) = w.rows()
    assert row["owner_session"] is None
    room = await w.island("amy")
    assert room.game.restored == ["amy"]
    (mine,) = battles(h, "amy")
    assert mine["payload"] == {"restored": True, "my_answer": f"{SECRET}-amy"}
    assert w.rows()[0]["owner_session"] == room.session_id
    await h.connect("bob")
    await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A", "exp_ai_v1": True})
    assert room.game.restored == ["amy", "bob"]
    assert battles(h, "bob")[0]["payload"] == {"restored": True, "my_answer": None}
    assert all(f"{SECRET}-amy" not in str(m) for m in h.sent("bob"))
    r = await h.send("amy", "EXP_ANSWER", answer())                      # 跨重啟的重送
    assert r["payload"]["code"] == "ALREADY_SUBMITTED"
    r = await h.send("bob", "EXP_ANSWER", answer())                      # 結算
    assert r["type"] == "RESULT"
    assert w.rows() == []
    settled = w.q("SELECT username FROM events WHERE type = 'BOSS_TEST' AND payload_json LIKE '%settled%'")
    assert sorted(u for (u,) in settled) == ["amy", "bob"]
    xp = w.q(f"SELECT username, amount FROM xp_ledger WHERE session_id = {room.session_id} AND reason_code = 'boss'")
    assert sorted(xp) == [("amy", 7), ("bob", 7)]                         # 與結算同一筆交易
    await w.stop()
    h = await w.boot()
    room2 = await w.island("amy", "bob")
    assert room2.game.restored == [] and w.rows() == []


async def test_xp_written_with_settlement_is_not_written_again_at_room_end(w):
    h = w.h
    room = await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await h.send("bob", "EXP_ANSWER", answer())
    sid = room.session_id
    for u in ("amy", "bob"):
        await h.send(u, "LEAVE_ROOM")
    xp = w.q(f"SELECT username, SUM(amount) FROM xp_ledger WHERE session_id = {sid} AND reason_code = 'boss' "
             "GROUP BY username")
    assert sorted(xp) == [("amy", 7), ("bob", 7)]


async def test_two_islands_claim_once(w):
    """AC-SYNC-46：甲、乙各上一座新島；只有先到的那座還原，另一座什麼都沒有、可開新戰。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()
    ra = await w.island("amy")
    rb = await w.island("bob")
    assert ra.game.restored == ["amy"] and rb.game.restored == []
    assert battles(h, "bob") == []
    assert w.rows()[0]["owner_session"] == ra.session_id
    row_id = w.rows()[0]["battle_id"]
    r = await h.send("bob", "EXP_ANSWER", answer())                      # 乙在別島開新戰（一人，立即結算）
    assert r["type"] == "RESULT"
    assert [x["battle_id"] for x in w.rows()] == [row_id]
    assert w.q(f"SELECT amount FROM xp_ledger WHERE session_id = {rb.session_id} AND username = 'bob'") == [(7,)]


@pytest.mark.parametrize("case", ["expired", "revision", "value_error"])
async def test_close_without_restore(w, case):
    """AC-SYNC-48、§9.6 第 4 點：過期、版本不同、還原被拒 → 刪列，不還原。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    if case == "expired":
        w.dbclock[0] += 24 * 3600 + 1
    elif case == "revision":
        c = sqlite3.connect(str(w.tmp_path / "hub.db"))
        c.execute("UPDATE boss_battles SET pack_revision = 'other'")
        c.commit()
    else:
        class Changed(BossStub):
            concepts = ["c2"]                                             # 落地世界的概念不同
        w.stub_cls = Changed
    h = await w.boot()
    room = await w.island("amy")
    assert room.game.restored == [] and battles(h, "amy") == []
    assert w.rows() == []


async def test_other_restore_failure_releases_claim(w, caplog):
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()
    orig = w.stub_cls

    class Boom(orig):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.restore_raises = RuntimeError(SECRET)
    w.stub_cls = Boom
    await w.island("amy")
    (row,) = w.rows()
    assert row["owner_session"] is None                                   # 放回、之後可再認領
    assert not any(SECRET in r.getMessage() for r in caplog.records)
    w.stub_cls = orig
    room = await w.island("bob")
    assert room.game.restored == ["bob"]


async def test_general_room_writes_nothing(w):
    h = w.h
    await w.island("amy", "bob", exp_ai=False)
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["type"] == "RESULT"
    assert w.rows() == []


async def test_failed_write_is_retried_by_the_room_timer(w):
    """§9.6：寫入失敗、之後沒人動作 → storage_retry_s 後由房間計時器重試，成功才送出暫存的推送。"""
    h = w.h
    room = await w.island("amy", "bob")
    bob_before = len(battles(h, "bob"))
    h.hub.db._fault = 1
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["payload"]["code"] == "STORAGE_RETRY"
    await w.clock.settle()
    assert len(battles(h, "bob")) == bob_before
    await w.clock.advance(h.hub.settings.storage_retry_s + 0.1)
    assert len(battles(h, "bob")) == bob_before + 1
    assert len(w.rows()) == 1 and not room.game.boss_dirty


async def test_fresh_join_does_not_claim(w):
    """§9.6：「重新開始」登島不認領、不還原；列留給其他成員。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()
    await h.connect("amy")
    await h.send("amy", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                        "exp_ai_v1": True, "fresh": True})
    room = h.room("amy")
    assert room.game.restored == [] and battles(h, "amy") == []
    (row,) = w.rows()
    assert row["owner_session"] is None
    rb = await w.island("bob")
    assert rb.game.restored == ["bob"]


async def test_everyone_leaves_deletes_row_in_that_step(w):
    """§9.6：沒有重啟、全員離開 → 同一步刪列（不留給下次重啟復活）。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await h.send("amy", "LEAVE_ROOM")
    assert len(w.rows()) == 1
    await h.send("bob", "LEAVE_ROOM")
    assert w.rows() == []


async def test_last_write_failing_at_room_end_is_retried(w):
    """§9.6：最後一人離開時那一筆（存檔、over 刪列）寫入失敗 → 同 _final_retry 重試，不隨房間丟掉。"""
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await h.send("amy", "LEAVE_ROOM")
    h.hub.db._fault = 1
    await h.send("bob", "LEAVE_ROOM")
    assert len(w.rows()) == 1                                             # 還沒寫進去
    await w.clock.advance(h.hub.settings.storage_retry_s + 0.1)
    await w.clock.settle()
    assert w.rows() == []


async def test_rows_of_ended_sessions_do_not_come_back(w):
    """安全網：擁有者場次已結束的列，啟動與清除時刪掉（在把擁有者清成 NULL 之前）。"""
    h = w.h
    room = await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    sid = room.session_id
    await w.stop()
    c = sqlite3.connect(str(w.tmp_path / "hub.db"))
    c.execute(f"UPDATE sessions SET ended_at = 1 WHERE id = {sid}")
    c.commit()
    await w.boot()
    assert w.rows() == []


async def test_resync_that_changes_state_is_committed_before_it_is_sent(w):
    """G04 W6-2：resync 可能開出暫停的回合（狀態改變）→ 也要先提交再送。"""
    h = w.h
    room = await w.island("amy", "bob")
    room.game.resync_dirties = True
    h.hub.db._fault = 1
    await h.send("amy", "EXP_ANSWER", answer())
    seen = {}
    real = h.conns["amy"].ws.send_text

    async def spy(text):
        if '"EXP_BATTLE"' in text and "my_answer" in text:
            seen["row"] = w.rows()[0]
        await real(text)
    h.conns["amy"].ws.send_text = spy
    await h.send("amy", "EXP_ANSWER", answer())
    assert '"round_opened":true' in seen["row"]["snapshot"]
    assert not room.game.boss_dirty


async def test_restore_refused_releases_claim_at_info(w, caplog):
    """G04 BossRestoreRefused（已離開、被擊倒、在別的遭遇）：正常情況 → 放開認領、保留列、只記 info。"""
    import logging
    from backend.game.expedition.boss_restore import BossRestoreRefused
    caplog.set_level(logging.INFO)
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()
    orig = w.stub_cls

    class Refuse(orig):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.restore_raises = BossRestoreRefused("busy")
    w.stub_cls = Refuse
    room = await w.island("amy")
    (row,) = w.rows()
    assert row["owner_session"] is None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    w.stub_cls = orig
    rb = await w.island("bob")                                            # 列還在：別的成員可以認領
    assert rb.game.restored == ["bob"]
    rb.game.restore_raises = BossRestoreRefused("knocked out")            # 接回時被拒：不拋出、不記 ERROR
    await h.connect("carl")
    await h.send("amy", "LEAVE_ROOM")
    r = await h.send("amy", "JOIN_ROOM", {"code": rb.code, "team": "A", "exp_ai_v1": True})
    assert r["type"] == "RESULT"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
