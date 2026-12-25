"""first_action on the real server (SPEC-EVENT §3 `first_action`, SPEC-JOURNEY §5, AC-JNY-01; SPEC-EXP-LEARN §7.4).

specs/learning-events.md: written "when the server first accepts the player's valid action or formal submission,
including flowers and ruins that only have a summary"; detail is only `action_kind` (the encounter kind villager,
monster, cliff, flower, chest, boss, or lab_control / lab_submit); at most once per visit, event id
`{visit_id}:first_action` (SPEC-EXP-SYNC §1). It feeds the first minute and effective return visits only.

Asserted per kind: opening an encounter, a rejected answer and a resend do not count; the first accepted one does,
once, with its kind and the submission time; later actions add nothing. A general room (exp_ai off) writes nothing.
Effective return visit: a return visit counts as effective only when its own first_action is inside the window.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from backend.learning.events import row_to_event
from backend.learning.metrics import return_visits
from backend.tests import flow_acceptance as fa
from backend.tests.flow_harness import (LAB_ENC, PREDICT_OK, Oracle, land, prepare_zone, walk_to)
from backend.tests.flow_w4 import NAMES, SIDES

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
AMY, BEN = NAMES[0], NAMES[1]


def _firsts(srv, o, user, all_visits=False) -> list[dict]:
    """first_action events of the user's current visit (or all visits): written rows plus the ones still buffered
    for the next transaction."""
    rows = [row_to_event(r) for r in srv.call(srv.hub.db.evidence, user)]
    p = o.game(user).players.get(user) if srv.room_of(user) else None
    mem = list(p.events_mem) if p is not None else []
    seen, out = set(), []
    for e in rows + mem:
        if not all_visits and p is not None and e["visit_id"] != p.visit_id:
            continue
        if e["verb"] == "first_action" and e["event_id"] not in seen:
            seen.add(e["event_id"])
            out.append(e)
    return out


def _enc(u, kind, zone=0):
    return next(e["encounter_id"] for e in u.world["encounters"] if e["kind"] == kind and e.get("zone") == zone)


def _open_and_leave(u, o, enc):
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})


def _answer(u, o, enc, level=2):
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    m = u.mark()
    r = u.ok("EXP_ANSWER", {"encounter_id": enc, "level": level, "answer": o.answer_for(u.name)})
    if "pending" in r:
        u.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)
    u.barrier()
    return r


def _close(u, o, enc):
    t = o.player(u.name).talk
    if t is not None:
        u.ok("EXP_TALK", {"encounter_id": enc, "stage": t["stage"], "skip": True})
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})


def _check_one(srv, o, user, kind, at):
    fs = _firsts(srv, o, user)
    assert len(fs) == 1, fs
    p = o.player(user)
    assert fs[0]["action_kind"] == kind and fs[0]["event_id"] == f"{p.visit_id}:first_action", fs[0]
    assert fs[0]["occurred_at"] == at, (fs[0]["occurred_at"], at)


def _iso(srv) -> str:
    from backend.learning.events import iso_ms
    return iso_ms(srv.wall())


@pytest.mark.parametrize("kind", ["flower", "chest", "monster", "villager"])
@pytest.mark.parametrize("side", SIDE_IDS)
def test_first_action_is_the_first_accepted_submission_of_each_encounter_kind(tmp_path, side, kind):
    """flower / chest / monster / villager: opened-and-left and a rejected answer write nothing; the first accepted
    answer writes one first_action {action_kind: kind} at the submission time; later answers and a resend add none."""
    srv = fa.server(tmp_path, f"fa-{kind}-{side}", **SIDES[side])
    try:
        o = Oracle(srv)
        amy = srv.user(AMY)
        land(srv, [amy])
        enc = _enc(amy, kind)
        _open_and_leave(amy, o, enc)                                         # merely opened
        srv.wall.advance(timedelta(seconds=5))
        walk_to(amy, enc)
        amy.ok("EXP_INTERACT", {"encounter_id": enc})
        bad = amy.req("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": {"nonsense": True}})
        assert bad["type"] == "ERROR", bad                                     # rejected
        assert _firsts(srv, o, AMY) == []
        srv.wall.advance(timedelta(seconds=5))
        at = _iso(srv)
        m = amy.mark()
        ans = o.answer_for(AMY)
        r = amy.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": ans})
        if "pending" in r:
            amy.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)
        amy.barrier()
        again = amy.req("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": ans})
        assert again["type"] == "ERROR", again                                 # resend / no question: rejected
        _close(amy, o, enc)
        srv.wall.advance(timedelta(seconds=5))
        other = next(e["encounter_id"] for e in amy.world["encounters"] if e["kind"] == "flower"
                     and e.get("zone") == 0 and e["encounter_id"] != enc)
        _answer(amy, o, other)
        _close(amy, o, other)
        _check_one(srv, o, AMY, kind, at)
        amy.ok("LEAVE_ROOM", {})
        amy.barrier()
        rows = srv.rows("SELECT event_id, verb FROM expedition_evidence WHERE username = ? AND verb = 'first_action'",
                        AMY)
        assert len(rows) == 1, rows                                            # written, once
    finally:
        srv.close()


@pytest.mark.parametrize("side", SIDE_IDS)
def test_first_action_boss_answer_and_ruin_operation(tmp_path, side):
    """boss: amy's first accepted submission is a boss round answer (ben readied the zone); cliff: on a new trip,
    walking up to and rallying at the ruin writes nothing, the first accepted stone placement or agreement does."""
    srv = fa.server(tmp_path, f"fa-boss-{side}", **SIDES[side])
    try:
        o = Oracle(srv)
        amy, ben = srv.user(AMY), srv.user(BEN)
        land(srv, [amy, ben])
        prepare_zone(srv, o, ben, 0)
        assert _firsts(srv, o, AMY) == []
        for u in (amy, ben):
            walk_to(u, "z0-boss", dz=1.0)
        for u in (amy, ben):
            assert u.req("EXP_INTERACT", {"encounter_id": "z0-boss"})["type"] == "RESULT"
        assert _firsts(srv, o, AMY) == []                                      # gathering is not an action
        cur = o.current(AMY)
        assert cur is not None and "battle" in cur, cur
        at = _iso(srv)
        amy.ok("EXP_ANSWER", {"encounter_id": "z0-boss", "level": 3, "answer": o.answer_for(AMY)})
        _check_one(srv, o, AMY, "boss", at)
        for u in (amy, ben):
            u.ok("LEAVE_ROOM", {})
            u.barrier()

        land(srv, [amy, ben], fresh=True)
        g = o.game(AMY)
        cliffs = [e for e in amy.world["encounters"] if e["kind"] == "cliff"]
        assert cliffs, "the seasons island has a ruin"
        enc = cliffs[0]["encounter_id"]
        g.opened |= {f"z{z}-boss" for z in range(cliffs[0]["zone"])}           # setup: the ruin's zone is open
        for u in (amy, ben):
            walk_to(u, enc)
            u.ok("EXP_INTERACT", {"encounter_id": enc})
        if enc not in g.jigsaws:                                               # two at the ruin start it
            amy.ok("EXP_RALLY_START", {"encounter_id": enc})
        assert _firsts(srv, o, AMY) == [] and _firsts(srv, o, BEN) == []      # opening and rallying
        j = g.jigsaws[enc]
        by = {AMY: amy, BEN: ben}
        bad = amy.req("EXP_JIGSAW_PLACE", {"encounter_id": enc, "card_id": "nope", "slot": 0})
        assert bad["type"] == "ERROR"
        assert _firsts(srv, o, AMY) == []                                      # rejected
        stamps = {}
        for i, cid in enumerate(j["key"]["order"]):
            owner = j["cards"][cid]["owner"]
            stamps.setdefault(owner, _iso(srv))
            by[owner].ok("EXP_JIGSAW_PLACE", {"encounter_id": enc, "card_id": cid, "slot": i})
            srv.wall.advance(timedelta(seconds=2))
        for u in (amy, ben):
            stamps.setdefault(u.name, _iso(srv))
            r = u.ok("EXP_JIGSAW_AGREE", {"encounter_id": enc, "level": 2})
        for u in (amy, ben):
            _check_one(srv, o, u.name, "cliff", stamps[u.name])
    finally:
        srv.close()


@pytest.mark.parametrize("side", SIDE_IDS)
def test_first_action_lab_kinds_unchanged_and_once_per_visit(tmp_path, side):
    """A flower first, then the shadow lab: still one first_action (flower). A new visit has its own."""
    srv = fa.server(tmp_path, f"fa-lab-{side}", **SIDES[side])
    try:
        o = Oracle(srv)
        amy = srv.user(AMY)
        land(srv, [amy])
        g = o.game(AMY)
        g.opened |= {"z0-boss", "z1-boss"}
        fl = _enc(amy, "flower")
        at = _iso(srv)
        _answer(amy, o, fl)
        _close(amy, o, fl)
        walk_to(amy, LAB_ENC)
        sid = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]["lab_id"]
        amy.lab_ok("predict", sid, choice_id=PREDICT_OK, level=2)
        _check_one(srv, o, AMY, "flower", at)
        amy.lab_ok("leave", sid)
        amy.ok("LEAVE_ROOM", {})
        amy.barrier()
        land(srv, [amy], fresh=False)
        g = o.game(AMY)
        g.opened |= {"z0-boss", "z1-boss"}
        at2 = _iso(srv)
        walk_to(amy, LAB_ENC)
        sid = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]["lab_id"]
        amy.lab_ok("predict", sid, choice_id=PREDICT_OK, level=2)
        fs = {f["visit_id"]: f for f in _firsts(srv, o, AMY, all_visits=True)}
        assert len(fs) == 2, fs                                               # one per visit
        now = fs[o.player(AMY).visit_id]
        assert now["action_kind"] == "lab_submit" and now["occurred_at"] == at2, now
    finally:
        srv.close()


def test_general_room_writes_no_first_action(tmp_path):
    """exp_ai off (a general room): nothing changes — no evidence row at all."""
    srv = fa.server(tmp_path, "fa-general")
    try:
        o = Oracle(srv)
        amy = srv.user(AMY)
        fa.land_pack(srv, [amy], fa.SEASONS, exp_ai=False)
        fl = _enc(amy, "flower")
        _answer(amy, o, fl)
        _close(amy, o, fl)
        assert o.player(AMY).first_action_done is True
        amy.ok("LEAVE_ROOM", {})
        amy.barrier()
        assert srv.rows("SELECT COUNT(*) FROM expedition_evidence WHERE username = ?", AMY) == [(0,)]
    finally:
        srv.close()


@pytest.mark.parametrize("side", SIDE_IDS)
def test_effective_return_visit_counts_a_flower_on_the_return_trip(tmp_path, side):
    """SPEC-EXP-LEARN §7.4: amy and ben land at hour 0 and leave; at hour 25 both land again; amy hands in a flower,
    ben only opens one. Next-day return: 2/2 returned, 1/2 effective (amy)."""
    wall = fa.Wall()
    srv = fa.server(tmp_path, f"fa-return-{side}", wall=wall, **SIDES[side])
    try:
        o = Oracle(srv)
        amy, ben = srv.user(AMY), srv.user(BEN)
        land(srv, [amy, ben])
        for u in (amy, ben):
            u.ok("LEAVE_ROOM", {})
            u.barrier()
        wall.advance(timedelta(hours=25))
        for u in (amy, ben):
            fa.relogin(srv, u)
        land(srv, [amy, ben], fresh=False)
        fl = _enc(amy, "flower")
        _answer(amy, o, fl)
        _close(amy, o, fl)
        _open_and_leave(ben, o, next(e["encounter_id"] for e in ben.world["encounters"] if e["kind"] == "flower"
                                     and e.get("zone") == 0 and e["encounter_id"] != fl))
        for u in (amy, ben):
            u.ok("LEAVE_ROOM", {})
            u.barrier()
        wall.advance(timedelta(hours=24))
        ev = [row_to_event(r) for u in (AMY, BEN) for r in srv.call(srv.hub.db.evidence, u)]
        r = return_visits(ev, now=wall())
        assert r["den"] == 2 and r["returned"]["num"] == 2, r
        assert r["effective"]["num"] == 1, r
    finally:
        srv.close()
