"""W6-1 end to end with the real boss (SPEC-EXP-SYNC §9.5 engine + §9.6 Hub): the battle survives a server restart.

A real create_app + real Database + the real ExpeditionGame boss (G08 talk round, FakeAI). The restart is closing
the in-process server and building a new one on the same database file (as AC-SYNC-07). Members land on a new
expansion island without "start over"; the first one claims the row.

Deterministic: FakeAI, FakeClock, fixed map seeds, round 1 pinned to a talk round.
"""
from __future__ import annotations

import json

from backend.tests import flow_g08 as g
from backend.tests.flow_harness import land

SECRET_KEYS = ("compose_answers", "answer_card")


def _srv(base, n=2):
    return g.g08_server(base, n)


def _setup(tmp_path, monkeypatch, n=2):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = _srv(tmp_path, n)
    o, users = g.users_at_boss(srv, n)
    g.start_battle(users)
    return srv, o, users


def _rows(srv):
    return srv.rows("SELECT battle_id, rev, members_json, owner_session FROM boss_battles")


def _restart(tmp_path, srv, names, n=2):
    srv.close()
    srv2 = _srv(tmp_path, n)
    users = [srv2.user(x) for x in names]
    land(srv2, users, fresh=False)                       # not "start over": the first lander claims
    for u in users:
        u.drain()
    return srv2, users


def _restored(u):
    return [f["payload"] for f in u.frames if f.get("type") == "EXP_BATTLE" and f["payload"].get("restored")]


def test_ac_w6_1_e2e_1_answered_and_chosen_survive_and_settle_once(tmp_path, monkeypatch):
    srv, o, (amy, ben) = _setup(tmp_path, monkeypatch)
    try:
        assert g.mode(amy, "free", 1)["type"] == "RESULT"
        r = amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": o.answer_for(amy.name)})
        assert r["type"] == "RESULT", r
        srv.settle()
        b = g.battle(o, amy.name)
        assert amy.name in b["answered"] and ben.name not in b["answered"]
        hp0, dmg, bid = b["hp"], b["answered"][amy.name]["damage"], b["battle_id"]
        lights = o.player(amy.name).lights
        answered = srv.rows("SELECT COUNT(*) FROM expedition_evidence WHERE username=? AND verb='answered'", amy.name)[0][0]
        assert answered >= 1 and [r[0] for r in _rows(srv)] == [bid]
    except BaseException:
        srv.close()
        raise
    srv2, (amy2, ben2) = _restart(tmp_path, srv, [amy.name, ben.name])
    try:
        from backend.tests.flow_harness import Oracle
        o2 = Oracle(srv2)
        b2 = g.battle(o2, amy2.name)
        assert b2 is not None and b2["battle_id"] == bid and b2["hp"] == hp0 and b2["round"] == 0
        assert b2["answered"][amy2.name]["damage"] == dmg and o2.player(amy2.name).lights == lights
        mine = _restored(amy2)[-1]
        assert mine["my_mode"] == "free" and mine["battle"]["members"][0]["answered"] is True
        his = _restored(ben2)[-1]
        assert "mode_offer" in his                                       # ben had not chosen yet
        for f in amy2.frames:                                            # ben's private card never reaches amy
            assert not any(k in json.dumps(f, ensure_ascii=False) for k in SECRET_KEYS) or f["type"] != "EXP_BATTLE"
        assert g.mode(ben2, "skip", 1)["type"] == "RESULT"
        assert b2["round"] == 1 and b2["hp"] == hp0 - dmg                # settled once, amy's damage counted once
        again = srv2.rows("SELECT COUNT(*) FROM expedition_evidence WHERE username=? AND verb='answered'", amy2.name)[0][0]
        assert again == answered                                         # no second answered row for amy
        rows = _rows(srv2)
        assert [r[0] for r in rows] == [bid] and rows[0][3] is not None
    finally:
        srv2.close()


def test_ac_w6_1_e2e_2_everyone_leaves_and_the_row_is_gone(tmp_path, monkeypatch):
    srv, o, (amy, ben) = _setup(tmp_path, monkeypatch)
    try:
        assert len(_rows(srv)) == 1
        for u in (amy, ben):
            u.ok("EXP_LEAVE_ENCOUNTER", {})
        assert g.battle(o, amy.name) is None
        assert _rows(srv) == []
    finally:
        srv.close()


def test_ac_w6_1_e2e_3_late_member_attaches_on_the_claiming_island(tmp_path, monkeypatch):
    srv, _o, (amy, ben) = _setup(tmp_path, monkeypatch)
    srv.close()
    srv2 = _srv(tmp_path, 2)
    try:
        a2 = srv2.user(amy.name)
        land(srv2, [a2], fresh=False)
        from backend.tests.flow_harness import Oracle
        o2 = Oracle(srv2)
        b2 = g.battle(o2, a2.name)
        assert b2 is not None and ben.name in b2["alive"] and _restored(a2)
        code = srv2.room_of(a2.name).code
        b2u = srv2.user(ben.name)
        b2u.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": False})
        b2u.wait(lambda f: f.get("type") == "EXP_WORLD")
        b2u.barrier()
        assert _restored(b2u) and "mode_offer" in _restored(b2u)[-1]
        assert o2.player(b2u.name).current["battle"] is b2
    finally:
        srv2.close()
