"""W5v (ruling W4-SEC-8) end to end: FR-EAI-07 fires with the unmodified reviewed pack and every flag on.

amy predicts the shadow lab (solar-altitude p2, the pack's only activity) wrong at confidence 3 → an unresolved
sure-wrong point. At the zone-2 boss (solar-altitude) she gets, in some round, a question on p2 she has not settled,
with the private tier-2 reason; team-mates see nothing (canary over every frame they received); the reason is never
in a broadcast, in a reconnect copy or in the public battle snapshot. 1 and 4 players.

Everyone answers boss questions wrong at confidence 1 (no HP loss, no damage), so the battle runs its 8 rounds.
Tier 2 is learning's pick_boss_items (SPEC-EXP-LEARN §3.6); the suggested event records the tier used.
"""
from __future__ import annotations

import json

import pytest

from backend.learning.director import BOSS_REASON_ITEM
from backend.tests.flow_harness import (
    LAB_ENC,
    PREDICT_OK,
    PREDICT_WRONG,
    FlowServer,
    Oracle,
    lab_noon,
    land,
    prepare_zone,
    to_lab_zone,
    walk_to,
)
from backend.tests.flow_w4 import NAMES

ALL_ON = {f: True for f in ("cross_pack_recall", "lab_roles", "lab_continue_solo", "strategy_registry_enabled",
                            "port_cards", "boss_explain_modes", "boss_phases", "fog_followups")}
BOSS = "z2-boss"
CID = "solar-altitude"
KEY = BOSS_REASON_ITEM


def _lab(o, users):
    amy = users[0]
    lab = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]
    lab_id = lab["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    if len(users) > 1 or lab.get("phase") != "predict":
        amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=3)          # sure and wrong
    for u in users[1:]:
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game(amy.name)
    holder = next(u for u in users if g.labs[lab_id].holder == u.name)
    lab_noon(holder, lab_id, start_rev=g.labs[lab_id].rev)
    assert g.labs[lab_id].phase == "revealed"
    for u in users:
        u.lab_ok("leave", lab_id)
        u.barrier()


def _fight(srv, o, users) -> list[dict]:
    """One battle at the zone-2 boss, everyone wrong at confidence 1. Returns amy's per-round picks."""
    g = o.game(users[0].name)
    for u in users:
        walk_to(u, BOSS, dz=1.0)
    for u in users:
        assert u.req("EXP_INTERACT", {"encounter_id": BOSS})["type"] == "RESULT"
    srv.settle()
    assert BOSS in g.battles
    picks = []
    reconnected = False
    rounds = set()
    last = None
    for _ in range(80):
        b = g.battles.get(BOSS)
        if b is None or b["over"]:
            break
        last = b
        rounds.add(b["round"])
        cur = o.current(users[0].name)
        if cur and cur.get("battle") is b and b["round"] not in [p["round"] for p in picks]:
            picks.append({"round": b["round"], "qtype": cur["qtype"], "point_id": cur["key"]["point_id"],
                          "item_id": cur["key"]["item_id"], "reason": (cur.get("pick_reason") or {}).get("reason_key")})
            if picks[-1]["reason"] == KEY and not reconnected:        # the resent snapshot carries no reason
                amy = users[0]
                m = amy.mark()                                        # JOIN_ROOM resend → boss_on_reconnect copy
                assert amy.req("JOIN_ROOM", {"code": srv.room_of(amy.name).code, "team": "A",
                                             "exp_ai_v1": True})["type"] == "RESULT"
                snap = amy.frames[m:]
                assert any(f["type"] == "EXP_BATTLE" and f["payload"].get("encounter") for f in snap)
                assert KEY not in json.dumps(snap, ensure_ascii=False), "reason in the reconnect snapshot"
                assert "pick_reason" not in json.dumps(g._battle_public(b))
                reconnected = True
        for u in users:
            c = o.current(u.name)
            if not c or c.get("battle") is not b or u.name in b["answered"] or u.name not in b["alive"]:
                continue
            m = (b.get("modes") or {}).get(u.name)
            if m is not None and m["state"] == "offered":
                u.req("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": b["round"] + 1, "mode": "skip"})
                continue
            r = u.req("EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(u.name, correct=False)})
            assert r["type"] == "RESULT", (u.name, r)
            srv.settle()
        srv.advance(2.0)                                                 # stay under the action rate limit
    assert len(rounds) == 8 and last["over"], rounds                     # nobody hurt, nobody leaves: all 8 rounds
    return picks


@pytest.mark.parametrize("n", [1, 4])
def test_ac_w5v_e2e_reviewed_pack_sure_wrong_player_gets_a_new_item_with_a_private_reason(tmp_path, monkeypatch, n):
    srv = FlowServer(tmp_path / f"w5v-{n}.db", **ALL_ON)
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
        view = g.director_view_for(g.players[amy.name], CID)
        assert view is not None and [s.point_id for s in view.sure_wrong] == ["p2"], view
        prepare_zone(srv, o, amy, 2)
        picks = []
        for _ in range(3):                                               # a retreat lets the team try again
            picks += _fight(srv, o, users)
            if any(p["reason"] == KEY for p in picks):
                break
        hit = [p for p in picks if p["reason"] == KEY]
        assert hit, picks
        assert all(p["point_id"] == "p2" and p["qtype"] == "quiz" for p in hit), hit
        for u in users:
            u.barrier()
        own = amy.frames[marks[amy.name]:]
        for f in own:                                                    # X-8: only own EXP_BATTLE / RESULT
            if KEY in f.get("_raw", ""):
                assert f["type"] in ("EXP_BATTLE", "RESULT"), f["type"]
                assert "mode_offer" not in f["_raw"]
        assert any(KEY in f.get("_raw", "") for f in own)
        for u in users[1:]:                                              # team-mates: nothing, anywhere
            raw = "".join(f.get("_raw", "") for f in u.frames[marks[u.name]:])
            assert KEY not in raw and "pick_reason" not in raw, u.name
        ev = [e for e in g.players[amy.name].events_mem if e["verb"] == "suggested" and e.get("source") == "boss"]
        assert ev and all(e["point_id"] == "p2" and e["reason_key"] == KEY for e in ev)
        for u in users[1:]:
            assert not [e for e in g.players[u.name].events_mem if e["verb"] == "suggested" and e.get("source") == "boss"]
    finally:
        srv.close()
