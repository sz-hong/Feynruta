"""W5v leak check with `pick_reason` actually firing (W4-SEC-8: this check used to pass vacuously).

FR-EAI-07 / X-8 (SPEC-EXP-AI; specs/protocol.md "pick_reason"): the boss pick reason is private to the player it was
picked for. It is sent only in that player's own EXP_BATTLE / RESULT, after the mode is chosen in a mode round (G08
G.2), never in a broadcast, a mode_offer, the public battle snapshot or a reconnect copy. `eai_v1.items_shown` is
server state (SPEC-EXP-AI §3.4): it is saved, but no frame or REST response carries it.

amy predicts the shadow lab wrong at confidence 3 (an unresolved sure-wrong point, SPEC-EXP-LEARN §3.6). The team
then fights the zone-2 boss with the unmodified reviewed pack and every flag on. In the round where amy gets a
tier-2 pick, amy reconnects (grace reconnect) and resends JOIN_ROOM; with 4 players a team-mate reconnects too.
After the battle every place a team-mate or an outsider can read is searched for the canaries:
- every frame each team-mate received, from landing to the end;
- amy's own frames: the reason only in EXP_BATTLE / RESULT, never next to a mode_offer, never in a reconnect copy;
- REST: each team-mate's /me/history, /me/profile, /me/review and the session replay, after the session ended
  (the boss report needs the stats token: a player gets 404);
- the server log (every logger, DEBUG) and the `events` table rows of every player;
- `expedition_evidence`: suggested {source: boss} only for amy.
items_shown: in no frame and no REST body of anyone, amy included.
"""
from __future__ import annotations

import json
import logging

import pytest

from backend.learning.director import BOSS_REASON_ITEM, REASON_TEMPLATES
from backend.tests import flow_w4 as w
from backend.tests.flow_harness import FlowServer, Oracle, prepare_zone, to_lab_zone, walk_to, land, LAB_ENC
from backend.tests.flow_w4 import NAMES
from backend.tests.test_flow_w5v_boss_pick import ALL_ON, BOSS, CID, _lab

KEY = BOSS_REASON_ITEM
CANARIES = (KEY, "pick_reason", REASON_TEMPLATES[KEY])
SHOWN = "items_shown"


def _raw(frames) -> str:
    return "".join(f.get("_raw", "") or json.dumps(f, ensure_ascii=False) for f in frames)


def _fight(srv, o, users) -> dict:
    """One battle, everyone wrong at confidence 1 (no damage, all 8 rounds). In amy's first pick round: amy
    reconnects inside grace, then resends JOIN_ROOM; with a team, ben reconnects too. Returns what happened."""
    g = o.game(users[0].name)
    amy = users[0]
    for u in users:
        walk_to(u, BOSS, dz=1.0)
    for u in users:
        assert u.req("EXP_INTERACT", {"encounter_id": BOSS})["type"] == "RESULT"
    srv.settle()
    out = {"picks": [], "copies": [], "rounds": set()}
    for _ in range(80):
        b = g.battles.get(BOSS)
        if b is None or b["over"]:
            break
        out["rounds"].add(b["round"])
        cur = o.current(amy.name)
        if cur and cur.get("battle") is b and b["round"] not in [p["round"] for p in out["picks"]]:
            reason = (cur.get("pick_reason") or {}).get("reason_key")
            out["picks"].append({"round": b["round"], "reason": reason, "qtype": cur["qtype"]})
            if reason == KEY and not out["copies"]:
                out["copies"].append(w.reconnect(srv, amy, gap=0.5))                  # grace reconnect copy
                m = amy.mark()                                                       # JOIN_ROOM resend copy
                assert amy.req("JOIN_ROOM", {"code": srv.room_of(amy.name).code, "team": "A",
                                             "exp_ai_v1": True})["type"] == "RESULT"
                out["copies"].append(amy.frames[m:])
                if len(users) > 1:
                    out["copies"].append(w.reconnect(srv, users[1], gap=0.5))
                out["public"] = json.dumps(g._battle_public(b), ensure_ascii=False)
        for u in users:
            c = o.current(u.name)
            if not c or c.get("battle") is not b or u.name in b["answered"] or u.name not in b["alive"]:
                continue
            md = (b.get("modes") or {}).get(u.name)
            if md is not None and md["state"] == "offered":
                u.req("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": b["round"] + 1, "mode": "skip"})
                continue
            r = u.req("EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(u.name, correct=False)})
            assert r["type"] == "RESULT", (u.name, r)
            srv.settle()
        srv.advance(2.0)
    return out


@pytest.mark.parametrize("n", [1, 4])
def test_w5v_pick_reason_reaches_only_its_player_and_items_shown_never_leaves(tmp_path, caplog, n):
    caplog.set_level(logging.DEBUG)
    srv = FlowServer(tmp_path / f"leak-{n}.db", **ALL_ON)
    try:
        o = Oracle(srv)
        users = [srv.user(x) for x in NAMES[:n]]
        marks = {u.name: u.mark() for u in users}
        land(srv, users)
        to_lab_zone(srv, o, users)
        for u in users:
            walk_to(u, LAB_ENC)
        _lab(o, users)
        amy = users[0]
        g = o.game(amy.name)
        prepare_zone(srv, o, amy, 2)
        fought = None
        for _ in range(3):                                                 # a retreat lets the team try again
            fought = _fight(srv, o, users)
            if fought["copies"]:
                break
        assert fought and fought["copies"], fought                         # not vacuous: a tier-2 pick happened
        for u in users:
            u.barrier()
        assert g.players[amy.name].eai.get(SHOWN), "items_shown is kept on the server"

        # amy's own frames: the reason only in EXP_BATTLE / RESULT, never next to a mode_offer (G08 G.2)
        own = amy.frames[marks[amy.name]:]
        assert any(KEY in f.get("_raw", "") for f in own)
        for f in own:
            if KEY in f.get("_raw", ""):
                assert f["type"] in ("EXP_BATTLE", "RESULT"), f["type"]
                assert "mode_offer" not in f["_raw"], f["_raw"][:300]
        # reconnect copies (grace reconnect, JOIN_ROOM resend, a team-mate's reconnect) and the public snapshot
        for snap in fought["copies"]:
            assert not any(c in _raw(snap) for c in CANARIES), _raw(snap)[:300]
        assert not any(c in fought["public"] for c in CANARIES)
        # every frame every team-mate received
        for u in users[1:]:
            raw = _raw(u.frames[marks[u.name]:])
            for c in CANARIES:
                assert c not in raw, (u.name, c)
        # items_shown never leaves the server: no frame of anyone
        for u in users:
            assert SHOWN not in _raw(u.frames), u.name

        # REST: every team-mate's own views and the shared session views; items_shown in no body of anyone.
        # Everyone leaves first, so the session ends and its history, replay and boss report exist.
        sid = g.session_id
        for u in users:
            assert u.req("LEAVE_ROOM", {})["type"] == "RESULT"
        srv.settle()
        srv.call(srv.hub.flush_reports)                      # reports are written in the background (SYNC §11.5)
        for u in users:
            assert sid is not None
            resp = [srv.get(u.name, p) for p in ("/me/history", "/me/profile", "/me/review",
                                                  f"/sessions/{sid}/replay", f"/sessions/{sid}/boss_report")]
            print("REST", u.name, [(r.status_code, len(r.text)) for r in resp])
            assert [r.status_code for r in resp] == [200, 200, 200, 200, 404], [(r.status_code, r.text[:80]) for r in resp]
            # the boss report is operator-only (stats token, SPEC-EXP-LEARN §7.8): a player's token gets 404
            assert resp[0].json(), "history lists the finished session"
            text = "".join(r.text for r in resp)
            assert SHOWN not in text, u.name
            if u is not amy:
                for c in CANARIES:
                    assert c not in text, (u.name, c)
        # server log and the events table
        log = "\n".join(r.getMessage() for r in caplog.records)
        ev = srv.rows("SELECT username, payload_json FROM events")
        print("LOG records", len(caplog.records), "events rows", len(ev), "own frames", len(own))
        for c in CANARIES + (SHOWN,):
            assert c not in log, c
        for (user, payload) in ev:
            for c in CANARIES + (SHOWN,):
                assert c not in (payload or ""), (user, c)
        # evidence: suggested {source: boss} only for amy, on the sure-wrong point, tier 2
        rows = srv.rows("SELECT username, point_id, json_extract(detail, '$.reason_key') FROM expedition_evidence "
                        "WHERE verb = 'suggested' AND json_extract(detail, '$.source') = 'boss'")
        assert rows and {r[0] for r in rows} == {amy.name}, rows
        assert all(r[1] == "p2" and r[2] == KEY for r in rows), rows
    finally:
        srv.close()
