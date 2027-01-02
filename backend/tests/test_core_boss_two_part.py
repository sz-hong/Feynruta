"""G01 W6-P1：關主戰寫入成本（SPEC-EXP-SYNC §9.6 兩段儲存、boss_active 閘門）。

V2Stub 依 §9.5 v2：快照的 static 是快取的字串（static_rev 變才換），state 是小 dict；boss_active 是便宜的旗標。"""
from __future__ import annotations

import json

import pytest

from backend.store import db as dbmod
from backend.tests.test_core_boss_restart import BOSS, BossStub, World, answer, battles

main = pytest.importorskip("backend.main")


class V2Stub(BossStub):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.dirty_reads = 0
        self._static: dict = {}

    @property
    def boss_active(self):
        return self.battle is not None or bool(self.__dict__.get("_bd"))

    @property
    def boss_dirty(self):
        self.dirty_reads += 1
        return self.__dict__.setdefault("_bd", set())

    @boss_dirty.setter
    def boss_dirty(self, value):
        self.__dict__["_bd"] = value

    def boss_snapshot(self, eid):
        base = super().boss_snapshot(eid)
        if base.get("over"):
            return {**base, "v": 2}
        bid = base["battle_id"]
        cached = self._static.get(bid)
        if cached is None:                                     # 開戰（或還原）時 static 定下來
            srev = int(self.battle.get("static_rev", 1))
            cached = self._static[bid] = (srev, json.dumps({"static_rev": srev, "rng": "r" * 7000}))
        head = {k: base[k] for k in ("battle_id", "encounter_id", "pack_id", "pack_revision", "members", "rev",
                                     "over", "concepts")}
        return {**head, "v": 2, "static_rev": cached[0], "static": cached[1],
                "state": {"answers": base["answers"], "round_opened": base["round_opened"]}}

    def boss_restore(self, snap, user):
        if snap.get("v") == 2:
            static = json.loads(snap["static"])
            if static["static_rev"] != snap["static_rev"]:
                raise ValueError("static mismatch")
            flat = {**snap, **snap["state"]}
            out = super().boss_restore(flat, user)
            self.battle["static_rev"] = snap["static_rev"]
            return out
        return super().boss_restore(snap, user)


@pytest.fixture
async def w(tmp_path, packs_dir, monkeypatch):
    world = World(tmp_path, packs_dir, monkeypatch)
    world.stub_cls = V2Stub
    puts: list = []
    real = dbmod.UnitOfWork.put_boss_battle

    def spy(self, snapshot, session_id, write_static=False):
        puts.append((snapshot.get("over", False), write_static))
        return real(self, snapshot, session_id, write_static=write_static)
    monkeypatch.setattr(dbmod.UnitOfWork, "put_boss_battle", spy)
    world.puts = puts
    await world.boot()
    yield world
    await world.stop()


def statics(w):
    return w.q("SELECT battle_id, static_rev, length(static) FROM boss_battle_static")


async def test_static_written_once_state_every_transition(w):
    h = w.h
    await w.island("amy", "bob", "cal")
    for u in ("amy", "bob"):
        assert (await h.send(u, "EXP_ANSWER", answer()))["type"] == "RESULT"
    assert w.puts == [(False, True), (False, False)]                   # static 只在第一次
    (row,) = w.rows()
    assert len(row["state"]) < 800 and "rrrr" not in row["state"]
    assert len(statics(w)) == 1
    await h.send("cal", "EXP_ANSWER", answer())                          # 結算＋over：兩段一起刪
    assert w.rows() == [] and statics(w) == []


async def test_static_rewritten_when_the_write_with_it_failed(w):
    h = w.h
    await w.island("amy", "bob", "cal")
    h.hub.db._fault = 1
    r = await h.send("amy", "EXP_ANSWER", answer())
    assert r["payload"]["code"] == "STORAGE_RETRY"
    await h.send("bob", "EXP_ANSWER", answer())                          # 先補上一筆（含 static），再處理
    assert w.puts[0] == (False, True) and w.puts[1] == (False, True)
    assert len(statics(w)) == 1


async def test_static_tracked_through_a_lost_notice(w):
    h = w.h
    await w.island("amy", "bob", "cal")
    h.hub.db.inject_lost_notice(1)
    assert (await h.send("amy", "EXP_ANSWER", answer()))["type"] == "RESULT"
    await h.send("bob", "EXP_ANSWER", answer())
    assert w.puts == [(False, True), (False, False)]                   # 標記查到：static 已寫，不再寫


async def test_restart_restores_from_both_parts(w):
    h = w.h
    await w.island("amy", "bob")
    await h.send("amy", "EXP_ANSWER", answer())
    await w.stop()
    h = await w.boot()
    room = await w.island("amy")
    assert room.game.restored == ["amy"]
    assert battles(h, "amy")[0]["payload"]["restored"] is True
    w.puts.clear()
    await h.connect("bob")
    await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A", "exp_ai_v1": True})
    assert (False, True) not in w.puts                                 # 認領時的 static 已在表上：不重寫


async def test_rooms_without_a_battle_do_no_boss_work(w):
    h = w.h
    room = await w.island("amy", "bob")
    g = room.game
    n = g.dirty_reads
    for _ in range(3):
        await h.send("amy", "EXP_MOVE", {"x": 1.0, "z": 1.0})
        await h.send("amy", "EXP_INTERACT", {"encounter_id": "nowhere"})
    assert g.dirty_reads == n                                          # boss_active 為假：一次都不讀 dirty


async def test_one_dirty_read_per_message(w):
    h = w.h
    room = await w.island("amy", "bob", "cal")
    await h.send("amy", "EXP_ANSWER", answer())                          # 開戰
    g = room.game
    n = g.dirty_reads
    await h.send("bob", "EXP_ANSWER", answer())
    assert g.dirty_reads - n <= 2                                       # 替身自己標記一次＋Hub 一次
    n = g.dirty_reads
    await h.send("amy", "EXP_MOVE", {"x": 1.0, "z": 1.0})
    assert g.dirty_reads - n <= 1
