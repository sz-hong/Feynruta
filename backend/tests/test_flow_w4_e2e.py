"""W4 acceptance, end-to-end game flow on both flag sides (qa-security).

Solo, 2, 3 and 4 players through landing → villager talk with follow-ups (text answer, skip, leave) →
two bosses (pick reasons with strategy_registry_enabled) → the shadow lab (roles, drafts, continue_solo) →
leaving the island, with a disconnect and reconnect at every stage; plus the harbor evidence_cards lab.
Assert at each step: nobody stuck, one settlement per attempt, no one else's private data in a player's frames.

Rules: SPEC-EXP-AI §4.1 steps 3–6; protocol EAI P1-A (drafts 424/439, follow-ups I-12, pick_reason X-8);
w4-rulings PM-2/PM-4/PM-6; SPEC-EXP-SYNC §2.3 (settle once) and §12 (flags); SPEC-EXP-LAB L06/L08/L12/L16.
"""
from __future__ import annotations

import json
import shutil

import pytest

from backend.tests import flow_harness as fh
from backend.tests.flow_05c import (canary, draft_text, finish_private, lab_snapshot, peer_steps, predicted,
                                    private_copy)
from backend.tests.flow_harness import (EV_OK, ITEM, LAB_ENC, PREDICT_OK, PREDICT_WRONG, FlowServer, Oracle,
                                        land, play_encounter, raw_text, to_lab_zone, walk_to)
from backend.tests.flow_w4 import NAMES, SIDES, draft_author, holder_of, reconnect

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
OWN_ONLY = {"RESULT", "EXP_BATTLE", "EXP_TALK", "EXP_RESULT", "EXP_STATE", "EXP_GUIDE", "EXP_DIRECTOR"}


def _no_pick_reason_outside_own_copies(frames, who):
    """X-8: pick_reason only in the player's own EXP_BATTLE / RESULT; never in a broadcast type."""
    for f in frames:
        if f.get("type") not in ("EXP_BATTLE", "RESULT") and "pick_reason" in json.dumps(f, ensure_ascii=False):
            raise AssertionError(f"{who}: pick_reason in {f.get('type')}")


def _talk(srv, o, u, enc, mode, secret):
    """Villager talk → follow-up; mode text|skip|leave (I-12). Returns the closing talk_result."""
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    m = u.mark()
    u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": o.answer_for(u.name)})
    u.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)
    u.barrier()
    t = o.player(u.name).talk
    assert t and t["stage"] == "followup", t
    if mode == "text":
        m = u.mark()
        r = u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "text": secret})
        if r.get("pending"):
            r = u.wait(lambda f: f.get("type") == "EXP_TALK", since=m)["payload"]
        res = r.get("talk_result", r)
    elif mode == "skip":
        res = u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})["talk_result"]
        assert res["skipped"] and res["correction"]["correction"], res        # §3.1: skip still shows it
    else:
        res = u.ok("EXP_LEAVE_ENCOUNTER", {})["talk_result"]
        assert res["left"] and res["correction"]["correction"], res
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    assert o.player(u.name).talk is None                                     # no stuck talk
    return res


@pytest.mark.parametrize("n", [1, 2, 3, 4])
@pytest.mark.parametrize("side", SIDE_IDS)
def test_w4_journey(tmp_path, side, n):
    srv = FlowServer(tmp_path / f"journey-{side}-{n}.db", **SIDES[side])
    try:
        _journey(srv, side, n)
    finally:
        srv.close()


def _journey(srv, side, n):
    o = Oracle(srv)
    users = [srv.user(x) for x in NAMES[:n]]
    marks = {u.name: u.mark() for u in users}
    land(srv, users)
    reconnect(srv, users[-1])                                           # stage 1: after landing

    # ---- villager talk with follow-ups (I-12); the text answer is a canary only its author may see
    talk_secret = canary(users[0].name, "talk")
    vils = [e["encounter_id"] for e in users[0].world["encounters"] if e["kind"] == "villager" and e.get("zone") == 0]
    for u, enc, mode in zip(users, vils, ("text", "skip", "leave")):
        _talk(srv, o, u, enc, mode, talk_secret)
    if n == 4:                                                          # stage 2: reconnect mid-talk
        d = users[3]
        walk_to(d, vils[0])
        d.ok("EXP_INTERACT", {"encounter_id": vils[0]})
        reconnect(srv, d)
        d.req("EXP_LEAVE_ENCOUNTER", {})
        assert o.player(d.name).talk is None

    # ---- bosses (AC-EAI-07 pick reasons with strategy_registry_enabled); amy first misses a zone-0 question so
    # the director has something of hers to pick for (a fresh history gets no reason)
    miss = next(e["encounter_id"] for e in users[0].world["encounters"] if e.get("zone") == 0 and e["kind"] == "flower")
    play_encounter(srv, o, users[0], miss, level=3, correct=False)           # sure-wrong (confidence 3)
    to_lab_zone(srv, o, users)
    reconnect(srv, users[0])                                            # stage 3: after the bosses
    for u in users:
        u.barrier()
        _no_pick_reason_outside_own_copies(u.frames[marks[u.name]:], u.name)
    picks = sum("pick_reason" in raw_text(u.frames[marks[u.name]:]) for u in users)
    if side == "off":
        assert picks == 0                                               # PM-2: flag off, nothing added
    # flags on: 0 pick reasons observed with jh-science-seasons (boss keys carry no context_id, so
    # pick_boss_items never finds a compatible candidate); reported in eai-p0-review.md §W4 (W4-SEC-8).

    # ---- the shadow lab
    for u in users:
        walk_to(u, LAB_ENC)
    amy, rest = users[0], users[1:]
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in rest:
        u.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    if rest:                                                           # amy goes private early (P24 / continue_solo)
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        sid = private_copy(srv, amy, lab_id, side)
        finish_private(srv, o, amy, sid, wrong=True)
        amy.lab_ok("leave", sid)
        group = rest
    else:
        group = [amy]
    for u in group:
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game(amy.name)
    assert g.labs[lab_id].phase == "operate"                           # L06: everyone decided
    lab = lab_snapshot(group[0], lab_id)
    author = draft_author(lab) if side == "on" else None
    draft_secret = canary(author or "none", "draft")
    m_lab = {u.name: u.mark() for u in users}
    if side == "on":
        assert author is not None, lab                                  # §4.1 step 4: no empty role
        next(u for u in group if u.name == author).lab_ok("draft", lab_id, text=draft_secret)
    else:
        assert all(m.get("role") is None for m in lab["members"]), lab
    if len(group) > 1:
        reconnect(srv, group[-1])                                       # stage 4: mid-operate (L12)
    for u in users:
        u.barrier()
    hu = holder_of(o, lab_id, group)
    rev = lab_snapshot(hu, lab_id)["controls"]["sun"]["rev"]
    for v in ("a45", "a60"):
        r = hu.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
        rev = r["lab"]["controls"]["sun"]["rev"]
    assert r["lab"]["phase"] == "revealed"                              # L16 joint reveal
    for u in users:                                                     # PM-4: nobody but the author before reveal
        u.barrier()
        if u.name != author:
            seen = [f for f in u.frames[m_lab[u.name]:]
                    if not (f["type"] == "RESULT" and "draft" in json.dumps(f))]  # their own later draft_view
            assert draft_secret not in raw_text(seen), u.name
    viewers = [u for u in group if u.name != author]
    for u in viewers:
        if side == "on":
            assert draft_text(u.lab("draft_view", lab_id, user=author)) == draft_secret
        assert u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    for u in group:
        if u not in viewers:
            assert u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    steps = [(u, v) for u, v, *_ in peer_steps(srv)]
    assert steps == ([(u.name, "provided_evidence") for u in viewers] if side == "on" else []), steps   # PM-4 I-3
    for u in group:
        u.lab_ok("leave", lab_id)
    assert lab_id not in g.labs or g.labs[lab_id].phase == "closed"    # nothing stuck

    # ---- settled exactly once (SYNC §2.3)
    for u in users:
        assert len(predicted(srv, u.name)) == 1, u.name
    assert srv.rows("SELECT username, attempt_id FROM expedition_evidence WHERE verb = 'predicted' "
                    "GROUP BY 1, 2 HAVING COUNT(*) > 1") == []

    # ---- no one else's private data in anyone's frames
    for u in users:
        u.barrier()
        txt = raw_text(u.frames[marks[u.name]:])
        if u is not users[0]:
            assert talk_secret not in txt, u.name                       # I-12: talk answer only to its author

    # ---- leave the island; the room and its labs are gone
    room = srv.room_of(amy.name)
    for u in users:
        u.ok("LEAVE_ROOM")
    assert srv.room_of(amy.name) is None
    assert not [lb for lb in g.labs.values() if lb.phase != "closed"]
    assert room.code not in srv.hub.lobby.rooms


# ====================================================================== harbor evidence_cards lab

@pytest.fixture
def harbor_packs(tmp_path, monkeypatch):
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(fh.PACKS / "jh-science-seasons.json", d)
    shutil.copy(fh.PACKS / "dev" / "harbor-history.json", d)        # PM-3: test island only
    monkeypatch.setattr(fh, "PACKS", d)
    return d


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W4-E2E-1 (apprentice.py _choice_followup, lab-engine/learning): the harbor evidence step "
                          "raises AttributeError (evidence_cards activities have evidence.card_ids, not "
                          "evidence.cards); the Hub answers WRONG_STEP 'server could not complete the request' "
                          "every time, so nobody can finish the harbor lab (stuck at evidence), flags off and on")
@pytest.mark.parametrize("n", [1, 2, 3, 4])
@pytest.mark.parametrize("side", SIDE_IDS)
def test_w4_harbor_evidence_cards_lab(tmp_path, harbor_packs, side, n):
    """AC-EXT-08a via the Hub: page control (all cards seen → reveal, G-1), roles reader/organizer when on."""
    srv = FlowServer(tmp_path / f"harbor-{side}-{n}.db", **SIDES[side])
    try:
        o = Oracle(srv)
        users = [srv.user(x) for x in NAMES[:n]]
        host = users[0]
        code = host.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": "harbor-history", "team_size": 4,
                                       "exp_ai_v1": True, "fresh": True})["code"]
        host.wait(lambda f: f.get("type") == "EXP_WORLD")
        for u in users[1:]:
            u.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": True})
            u.wait(lambda f: f.get("type") == "EXP_WORLD")
        enc = next(e["encounter_id"] for e in host.world["encounters"] if e["kind"] == "villager" and e.get("lab"))
        for u in users:
            u.barrier()
            walk_to(u, enc)
        lab_id = host.ok("EXP_INTERACT", {"encounter_id": enc, "path": "group_lab"})["lab"]["lab_id"]
        for u in users[1:]:
            u.lab_ok("join", lab_id)
        host.lab_ok("start", lab_id)
        reconnect(srv, users[-1])                                       # predict window keeps running (L07)
        for u in users:
            u.lab_ok("predict", lab_id, choice_id="a_first", level=2)
        lab = lab_snapshot(host, lab_id)
        assert lab["phase"] == "operate" and "page" in lab["controls"], lab
        roles = [m.get("role") for m in lab["members"]]
        if side == "on":
            # w4-lab §2.1: reader/organizer, "third and fourth verify together". Seats 3–4 come back role None;
            # whether null is the ruled shape for them is reported as an ambiguity, not asserted here.
            assert all(roles[:2]) and {"reader", "organizer"} <= {x for r in roles if r for x in r.split("+")}, roles
        else:
            assert not any(roles), roles
        if n > 1:
            reconnect(srv, users[-1])                                   # stage: mid-operate
        g = o.game(host.name)
        cards = list(g._model(g.labs[lab_id].item_id).control.values) if hasattr(
            g._model(g.labs[lab_id].item_id).control, "values") else ["log_a", "log_b", "drawing_c"]
        hu = holder_of(o, lab_id, users, control="page")
        rev = lab_snapshot(hu, lab_id)["controls"]["page"]["rev"]
        for c in cards:
            if g.labs[lab_id].phase == "revealed":
                break
            r = hu.lab("move", lab_id, control_id="page", value_id=c, rev=rev)
            if r["type"] == "RESULT":
                rev = r["payload"]["lab"]["controls"]["page"]["rev"]
        assert g.labs[lab_id].phase == "revealed", lab_snapshot(hu, lab_id)        # G-1: all pages seen
        for u in users:
            r = u.lab_ok("evidence", lab_id, item_id="hh-p1-ev", choice_ids=["log_a", "log_b"])
            assert r["private"]["stage"] in ("done", "variant"), r["private"]
            u.lab_ok("leave", lab_id)
        assert lab_id not in g.labs or g.labs[lab_id].phase == "closed"
        rows = srv.rows("SELECT username, COUNT(*) FROM expedition_evidence WHERE verb='predicted' "
                        "AND item_id='hh-p1-harbor' GROUP BY 1")
        assert sorted(rows) == sorted((u.name, 1) for u in users), rows          # settle once
        for u in users:
            u.ok("LEAVE_ROOM")
        assert srv.room_of(host.name) is None
    finally:
        srv.close()
