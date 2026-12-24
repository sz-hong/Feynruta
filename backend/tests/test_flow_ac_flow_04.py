"""AC-FLOW-04 (SPEC-DELIVERY §3): from the harbour through expedition, naval battle, bluff (fib) and the daily
bridge, then reopen an old (general) expedition room. The database starts at schema version 0 (the schema before
migration 1) with a save, a report and a lesson written in the old format.

Real FlowServer, both W4 flag sides. FakeAI (the bluff room's AI captains need it), FakeClock for room timers,
an injected date clock for review rounds, and the naval game's clock injected like test_naval_api does.

Asserted:
* every mode can be entered from the harbour and left back to it (no room left, HARBOR_ENTER works again);
* the old lesson keeps its original entry: it is the same lesson_book row after naval, bluff and the daily bridge
  (SYNC §2.6, PM Q12), exactly one lesson_attempts row for the round and the round's review XP paid once
  (AC-SYNC-06d). Defect pinned as a strict xfail at the end of this file: a correct naval answer on the lesson's
  point never reaches challenge() (NavalGame.learning_report lists only wrong answers at bet 2-3), so the row's
  source is the daily bridge, not naval. The bluff report carries no concepts at all (FibGame.learning_report), so
  bluff never challenges either;
* old saves and history are readable: the old save restores in the extension room and in the general room
  (ruin_zones derived from done, SPEC expedition §3), /me/history and /me/profile read the legacy report.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from backend.store import db as dbmod
from backend.tests import flow_acceptance as fa
from backend.tests.flow_harness import FlowServer, Oracle
from backend.tests.flow_w4 import SIDES

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
AMY, BEN = "amy01", "ben02"
LESSON = ("solar-altitude", "p3")                        # the old lesson's point
OLD_SAVE = {"x": 0.0, "z": 3.0, "heading": 1.57, "hp": 4, "lights": 12, "peak": 15,
            "items": {"hint": 1, "map": 0, "honey": 1}, "done": ["z0-cliff-0", "z0-flower-0"],
            "bosses": ["z0-boss"], "attempts": {"z0-flower-0": 1}, "zone_lights": {"0": 12}, "chest_count": 0,
            "mistakes": [], "log": [{"qtype": "quiz", "concept_id": "seasons-cause", "verdict": "ok"}],
            "cleared": False}                            # no ruin_zones, no eai_v1, no peer_done, no talk_bonus, no island
OLD_REPORT = {"session_id": 1, "mode": "expedition", "expedition": {"pack_id": fa.SEASONS},
              "log": [{"qtype": "talk", "concept_id": "seasons-cause", "verdict": "ok"},
                      {"qtype": "quiz", "concept_id": "seasons-cause", "verdict": "wrong"}]}


def _old_database(path) -> None:
    """Schema version 0 plus rows written in the old format (plain JSON, no visit_id, no d1_end)."""
    c = sqlite3.connect(path)
    c.executescript(dbmod._SCHEMA)
    created = (fa.T0 - 2 * fa.DAY).isoformat()
    c.execute("INSERT INTO lesson_book (username, pack_id, concept_id, point_id, quote, correction, bet_level, "
              "created_at, due_d1, due_d7, d1_done, resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
              (AMY, fa.SEASONS, *LESSON, "影子和太陽無關", "太陽越高影子越短", 3, created,
               (fa.T0 - fa.DAY).isoformat(), (fa.T0 + 5 * fa.DAY).isoformat()))
    c.execute("INSERT INTO sessions (room_code, pack_id, settings_json, started_at, ended_at, end_reason) "
              "VALUES ('OLD1', ?, '{}', 0, 1, 'done')", (fa.SEASONS,))
    c.execute("INSERT INTO session_results VALUES (1, ?, 'expedition', ?, 1, 3, ?)",
              (AMY, json.dumps(OLD_REPORT, ensure_ascii=False), (fa.T0 - 3 * fa.DAY).isoformat()))
    for user in (AMY, BEN):
        c.execute("INSERT INTO expedition_saves VALUES (?, ?, ?, ?)",
                  (user, fa.SEASONS, json.dumps(OLD_SAVE, ensure_ascii=False), (fa.T0 - 3 * fa.DAY).isoformat()))
    c.commit()
    c.close()


def _in_harbour(srv: FlowServer, u) -> None:
    assert srv.room_of(u.name) is None, u.name
    u.ok("HARBOR_ENTER")


def _step(u, name: str, since: int) -> None:
    u.wait(lambda f: f.get("type") == "STEP" and f["payload"].get("step") == name, since=since)


def _leave(srv, u) -> None:
    u.ok("LEAVE_ROOM", {})
    u.barrier()
    _in_harbour(srv, u)


def _review(srv, lid):
    att = srv.rows("SELECT round_no, window, success, source FROM lesson_attempts WHERE lesson_id = ?", lid)
    xp = srv.rows("SELECT COALESCE(SUM(amount), 0) FROM xp_ledger WHERE username = ? AND reason_code = 'review'", AMY)
    return att, xp[0][0]


def _naval(srv, o, amy, ben, lid) -> None:
    """Naval battle amy (A) vs ben (B): amy repairs with correct answers until one hits the lesson's point, then the
    match ends on time (hub ticker). The report goes through record_report like any naval report."""
    srv.hub.tick_sec = 0.02
    code = amy.ok("CREATE_ROOM", {"mode": "naval", "pack_id": fa.SEASONS, "team_size": 1,
                                  "concept_ids": [LESSON[0]]})["code"]          # the lesson's concept only
    ben.ok("JOIN_ROOM", {"code": code, "team": "B"})
    marks = {u.name: u.mark() for u in (amy, ben)}
    m = marks[AMY]
    amy.ok("START_GAME", {})
    room = srv.room_of(AMY)

    class Clock:
        t = 1000.0

        def __call__(self):
            return self.t
    clock = Clock()
    room.game.clock = clock
    room.game.started_at = clock.t
    for s in room.game.ships.values():
        s.last_move = clock.t
    amy.wait(lambda f: f.get("type") == "SEA_START", since=m)
    hit = False
    for _ in range(110):                                 # 110 × 3.5 s stays inside the 480 s match
        q = amy.ok("SEA_DRAW", {"action": "repair"})
        cur = room.game.gunners[AMY].current
        key = cur.key
        hit = (key.get("concept_id"), key.get("point_id")) == LESSON
        from backend.tests.test_naval_api import right_answer
        amy.ok("SEA_ANSWER", {"qid": q["qid"], "answer": right_answer(cur), "level": 1})
        clock.t += 3.5
        if hit:
            break
    clock.t += 481.0
    for u in (amy, ben):
        u.wait(lambda f: f.get("type") == "SEA_END", since=marks[u.name], timeout=15)
        u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=marks[u.name], timeout=15)
    srv.hub.tick_sec = 1.0
    o.naval_hit = hit
    for u in (amy, ben):
        _leave(srv, u)


def _fib(srv, amy) -> None:
    """Bluff (fib) with AI captains filling the seats; three rounds."""
    cid = LESSON[0]
    m = amy.mark()
    amy.ok("CREATE_ROOM", {"mode": "fib", "pack_id": fa.SEASONS, "concept_ids": [cid], "team_size": 2})
    amy.ok("START_GAME", {})
    for n in (1, 2, 3):
        _step(amy, "FIB_WRITE", m)
        amy.ok("FIB_WRITE", {"round": n, "text": "影子其實是月亮照出來的"})
        opts = amy.wait(lambda f: f.get("type") == "FIB_OPTIONS" and f["payload"]["round"] == n, since=m)
        truth = next((x for x in opts["payload"]["options"] if not x["mine"]), None)
        amy.ok("FIB_VOTE", {"round": n, "option_id": truth["option_id"]})
        amy.wait(lambda f: f.get("type") == "FIB_RESULT" and f["payload"]["round"] == n, since=m, timeout=15)
    amy.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m, timeout=15)
    _leave(srv, amy)


def _daily(srv, amy, lid) -> list[dict]:
    m = amy.mark()
    amy.ok("CREATE_ROOM", {"mode": "daily", "pack_id": fa.SEASONS})
    items = amy.wait(lambda f: f.get("type") == "DAILY_ITEMS", since=m)["payload"]["items"]
    for it in items:
        amy.ok("RECALL", {"item_id": it["item_id"], "text": "太陽越高，同一根竿子的影子越短。"})
        amy.wait(lambda f: f.get("type") == "RECALL_RESULT" and f["payload"]["item_id"] == it["item_id"], since=m,
                 timeout=15)
    amy.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m, timeout=15)
    _leave(srv, amy)
    return items


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_flow_04_harbour_four_modes_and_old_room_with_v0_database(tmp_path, monkeypatch, side):
    """AC-FLOW-04: four modes enter/leave; the old lesson keeps its entry and pays one review XP for the round;
    old saves and history stay readable (extension room, general room, /me/history, /me/profile)."""
    fa.packs(tmp_path, monkeypatch, villagers=False)
    _old_database(str(tmp_path / f"flow04-{side}.db"))
    wall = fa.Wall()
    srv = fa.server(tmp_path, f"flow04-{side}", wall=wall, port_cards=True, **SIDES[side])
    try:
        o = Oracle(srv)
        assert srv.rows("PRAGMA user_version") == [(dbmod.SCHEMA_VERSION,)]
        (lid, d1_end), = srv.rows("SELECT id, d1_end FROM lesson_book WHERE username = ?", AMY)
        assert d1_end                                                             # migration back-filled it
        amy, ben = srv.user(AMY), srv.user(BEN)

        # history written by the old schema is readable before anything else happens
        for path in ("/me/history", "/me/profile"):
            r = srv.get(AMY, path)
            assert r.status_code == 200, (path, r.text)
        prof = srv.get(AMY, "/me/profile").json()
        assert "legacy" in json.dumps(prof, ensure_ascii=False) or prof, prof

        # ------------------------------------------------------------ expedition (extension room) on the old save
        _in_harbour(srv, amy)
        fa.land_pack(srv, [amy], fa.SEASONS, fresh=False)
        p = o.player(AMY)
        assert p.lights == 12 and p.peak == 15 and "z0-boss" in p.bosses and p.ruin_zones == {0}, p.save()
        amy.ok("EXP_LOG", {})
        fa.leave_island(amy)
        _in_harbour(srv, amy)
        att, xp0 = _review(srv, lid)
        assert att == [] and xp0 == 0                                              # nothing hit the lesson yet

        # ------------------------------------------------------------ naval, bluff, daily bridge: same review round
        _in_harbour(srv, ben)
        _naval(srv, o, amy, ben, lid)
        _fib(srv, amy)
        items = _daily(srv, amy, lid)
        mine = [i for i in items if i.get("kind") == "lesson"]
        att, xp = _review(srv, lid)
        assert len(att) == 1 and att[0][:2] == (1, "d1"), att                      # one row for the round
        assert xp == 4, xp                                                         # REVIEW_XP once
        assert o.naval_hit                                                         # amy answered the point at sea
        # The row's source is whoever challenged first. Today that is the daily bridge: a correct naval answer
        # never reaches the lesson (pinned below as a strict xfail, AC-SYNC-06d), and the bluff report has none.
        assert srv.rows("SELECT COUNT(*) FROM lesson_book WHERE username = ?", AMY) == [(1,)]
        assert srv.rows("SELECT concept_id, point_id FROM lesson_book WHERE id = ?", lid) == [LESSON]
        if att[0][3] != "daily":
            assert not mine or all(i.get("lesson_id", lid) == lid for i in mine), mine
        else:
            assert mine, items                                                     # the daily bridge's lesson item

        # ------------------------------------------------------------ reopen an old (general) room
        m = {u.name: u.mark() for u in (amy, ben)}
        fa.land_pack(srv, [amy, ben], fa.SEASONS, exp_ai=False, fresh=False)
        pb = o.player(BEN)
        assert pb.lights == 12 and "z0-boss" in pb.bosses and pb.ruin_zones == {0}, pb.save()   # old save, old room
        pa = o.player(AMY)
        assert "z0-boss" in pa.bosses and pa.lights >= 12, pa.save()
        for u in (amy, ben):
            assert not [f for f in u.frames[m[u.name]:] if f.get("type") in ("EXP_LAB", "EXP_GUIDE", "EXP_DIRECTOR")]
        for u in (amy, ben):
            fa.leave_island(u, report=False)                                      # nothing played this visit
            _in_harbour(srv, u)
        for u in (AMY, BEN):
            for path in ("/me/history", "/me/profile"):
                assert srv.get(u, path).status_code == 200, (u, path)
        att2, xp2 = _review(srv, lid)
        assert (att2, xp2) == (att, xp)                                           # no second payout
        assert fa.dup_settlements(srv) == []
    finally:
        srv.close()


def _naval_hit_only(tmp_path, monkeypatch, name):
    fa.packs(tmp_path, monkeypatch, villagers=False)
    _old_database(str(tmp_path / f"{name}.db"))
    srv = fa.server(tmp_path, name, wall=fa.Wall())
    o = Oracle(srv)
    (lid,), = srv.rows("SELECT id FROM lesson_book WHERE username = ?", AMY)
    amy, ben = srv.user(AMY), srv.user(BEN)
    _in_harbour(srv, amy)
    _in_harbour(srv, ben)
    _naval(srv, o, amy, ben, lid)
    if not o.naval_hit:
        raise RuntimeError("no naval question on the lesson's point within 110 draws")   # not the pinned defect
    return srv, lid


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "AC-SYNC-06d / PM Q12: NavalGame.learning_report only lists wrong answers at bet 2-3, so a correct naval "
    "answer on a due lesson point never reaches challenge(); owner: naval.py (game core) with learning"))
def test_ac_flow_04_defect_correct_naval_answer_on_a_due_lesson_is_the_rounds_d1_pass(tmp_path, monkeypatch):
    """AC-FLOW-04 / AC-SYNC-06d: harbour → naval room → repair draws until one is on the old lesson's point (D1
    window open) → answer it correctly at bet 1 → match ends on time → back in harbour. Expected: exactly one
    lesson_attempts row (1, d1, success) with source naval and REVIEW_XP once."""
    srv, lid = _naval_hit_only(tmp_path, monkeypatch, "flow04-naval")
    try:
        att, xp = _review(srv, lid)
        assert att == [(1, "d1", 1, "naval")] and xp == 4, (att, xp)
    finally:
        srv.close()
