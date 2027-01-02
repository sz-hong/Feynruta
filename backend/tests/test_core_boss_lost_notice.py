"""G01 W6-1：關主戰交易「已提交、通知遺失」（SPEC-EXP-SYNC §9.6 提交標記）。

同一筆交易寫一個提交標記（exp_lab_actions，每次嘗試一個）；StorageError 時查標記：有 → 照成功處理；沒有 → 重試；
查不到（查詢失敗）→ 未核對，下一次寫入前先再查，絕不盲寫。XP、證據、存檔都只寫一次（中途與 over 那一筆都一樣）。"""
from __future__ import annotations

import pytest

from backend.store import db as dbmod
from backend.tests.test_core_boss_restart import BOSS, BossStub, World, answer, battles

main = pytest.importorskip("backend.main")


class XpStub(BossStub):
    """作答時就給 1 點 XP（戰鬥中途有待寫的 XP）；events=False 時不產生證據。"""
    events = True

    def handle(self, user, msg_type, payload):
        out = super().handle(user, msg_type, payload)
        if msg_type == "EXP_ANSWER" and payload.encounter_id == BOSS:
            self._xp(user, "answer", 1)
            p = self.players.get(user)
            if p is not None:
                self._saves.append((user, p.save()))
            if not self.events:
                self.ev_buf.clear()
        return out


class NoEvents(XpStub):
    events = False


@pytest.fixture(params=["evidence", "no_evidence"])
async def w(tmp_path, packs_dir, monkeypatch, request):
    world = World(tmp_path, packs_dir, monkeypatch)
    world.stub_cls = XpStub if request.param == "evidence" else NoEvents
    world.evidence = request.param == "evidence"
    calls: list = []
    real = dbmod.UnitOfWork.save_expedition

    def counting(self, username, pack_id, state):
        calls.append(username)
        return real(self, username, pack_id, state)
    monkeypatch.setattr(dbmod.UnitOfWork, "save_expedition", counting)
    world.save_calls = calls
    await world.boot()
    yield world
    await world.stop()


def xp(w, sid):
    return sorted(w.q(f"SELECT username, reason_code, SUM(amount) FROM xp_ledger WHERE session_id = {sid} "
                      "AND reason_code IN ('answer', 'boss') GROUP BY username, reason_code"))


def events(w):
    return sorted(w.q("SELECT username, payload_json FROM events WHERE type = 'BOSS_TEST'"))


async def test_lost_notice_mid_battle(w):
    h = w.h
    room = await w.island("amy", "bob")
    bob_before = len(battles(h, "bob"))
    h.hub.db.inject_lost_notice(1)
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["type"] == "RESULT"                                         # 標記在：照成功處理
    assert len(battles(h, "bob")) == bob_before + 1
    assert not room.game.boss_dirty and not room._boss_saves
    await h.send("bob", "EXP_ANSWER", answer())                           # 下一筆（結算、over）
    assert xp(w, room.session_id) == [("amy", "answer", 1), ("amy", "boss", 7),
                                      ("bob", "answer", 1), ("bob", "boss", 7)]
    ev = events(w)
    assert len(ev) == (5 if w.evidence else 0)                            # started、answered×2、settled×2
    assert len(set(ev)) == len(ev)
    assert w.save_calls.count("amy") == 2 and w.save_calls.count("bob") == 2   # 作答一次、結算一次
    assert w.rows() == []


async def test_lost_notice_at_the_over_write(w):
    h = w.h
    room = await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    h.hub.db.inject_lost_notice(1)
    r = await h.send("bob", "EXP_ANSWER", answer())                       # 結算＋over 那一筆
    assert r["type"] == "RESULT"
    assert w.rows() == [] and not room.game.boss_dirty
    for u in ("amy", "bob"):
        await h.send(u, "LEAVE_ROOM")                                      # 收尾：不再寫一次
    assert xp(w, room.session_id) == [("amy", "answer", 1), ("amy", "boss", 7),
                                      ("bob", "answer", 1), ("bob", "boss", 7)]
    ev = events(w)
    assert len(ev) == (5 if w.evidence else 0) and len(set(ev)) == len(ev)
    assert w.save_calls.count("bob") == 2


async def test_lookup_failing_once_stays_unreconciled_then_reconciles(w, monkeypatch, caplog):
    h = w.h
    room = await w.island("amy", "bob")
    bob_before = len(battles(h, "bob"))
    real = h.hub.db.get_lab_action
    fails = {"n": 1}

    async def flaky(*a, **kw):
        if fails["n"] > 0:
            fails["n"] -= 1
            raise dbmod.StorageError("injected lookup failure")
        return await real(*a, **kw)
    monkeypatch.setattr(h.hub.db, "get_lab_action", flaky)
    h.hub.db.inject_lost_notice(1)
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    assert len(battles(h, "bob")) == bob_before                          # 沒有核對前不送
    await w.clock.advance(h.hub.settings.storage_retry_s + 0.1)          # 計時器：先查標記（這次查得到）
    await w.clock.settle()
    assert len(battles(h, "bob")) == bob_before + 1
    assert not room.game.boss_dirty
    await h.send("bob", "EXP_ANSWER", answer())
    assert xp(w, room.session_id) == [("amy", "answer", 1), ("amy", "boss", 7),
                                      ("bob", "answer", 1), ("bob", "boss", 7)]
    ev = events(w)
    assert len(ev) == (5 if w.evidence else 0) and len(set(ev)) == len(ev)
    assert w.save_calls.count("amy") == 2


async def test_lookup_failing_blocks_blind_writes(w, monkeypatch):
    """查詢失敗後、核對前的下一次寫入：先查；仍查不到就不寫（不盲寫），STORAGE_RETRY。"""
    h = w.h
    room = await w.island("amy", "bob")

    async def broken(*a, **kw):
        raise dbmod.StorageError("injected lookup failure")
    real = h.hub.db.get_lab_action
    monkeypatch.setattr(h.hub.db, "get_lab_action", broken)
    h.hub.db.inject_lost_notice(1)
    await h.send("amy", "EXP_ANSWER", answer())
    n_xp = xp(w, room.session_id)
    r = await h.send("bob", "EXP_ANSWER", answer())
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    assert xp(w, room.session_id) == n_xp                                # 沒有寫
    monkeypatch.setattr(h.hub.db, "get_lab_action", real)
    r = await h.send("bob", "EXP_ANSWER", answer())                       # 核對成功後才寫
    assert r["type"] in ("RESULT", "ERROR")
    await w.clock.advance(h.hub.settings.storage_retry_s + 0.1)
    await w.clock.settle()
    for u in ("amy", "bob"):
        await h.send(u, "LEAVE_ROOM")
    assert xp(w, room.session_id) == [("amy", "answer", 1), ("amy", "boss", 7),
                                      ("bob", "answer", 1), ("bob", "boss", 7)]
    ev = events(w)
    assert len(set(ev)) == len(ev)


async def test_marker_rows_are_purged_with_the_session(w):
    h = w.h
    room = await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    marks = w.q(f"SELECT action FROM exp_lab_actions WHERE session_id = {room.session_id} AND lab_id = 'boss'")
    assert marks and all(a == "boss_commit" for (a,) in marks)
