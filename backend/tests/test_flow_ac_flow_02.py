"""AC-FLOW-02 (SPEC-DELIVERY §3): four players split up, pair up, gather at the gate, go home, come back when due.

Journey on the real FlowServer (real Hub, real WebSocket, FakeClock, injected date clock), both W4 flag sides:

1. Harbour → one extension room on the seasons pack (with the G02 villager table, see flow_acceptance.packs).
2. Split up in zone 0: amy talks to a villager, ben fights a fog monster, cal and dee repair the ruin together.
3. Pair up: amy↔ben and cal↔dee question each other (expedition §7).
4. Gather: everyone passes the zone 0 gate (boss), then zone 1, then the shadow lab in zone 2 with four different
   roles: amy independent ok, ben wrong then corrected, cal only observes, dee ok at level 3.
5. Each opens the voyage log (rule recap), leaves for the harbour (port card), accepts it.
6. A day later (review due) everyone logs in again and lands on the same pack (fresh: false).

Asserted (each line cites its rule):
* gate and shared results identical for everyone (expedition §3: gates are shared; EXP_SHARED one island total);
* four recaps, each only from that player's own evidence ids (SPEC-EXP-LEARN §3.5, W5-16/18 recap facts);
* apprentice demonstration, villager memory and the next step trace back to the player's own evidence ids
  (SPEC-EXP-AI §3.1/§3.2, port.py basis); the only ids a player shares with teammates are the group lab's own
  events (lab_*:revealed …); nobody inherits a teammate's mastery or memory (AC-EAI-01, AC-EAI-04). On the same
  island the villager recalls from the player's own done record; eai_v1.npc facts are copied only when another
  island is landed (lab.lab_on_join), so the observer's save is checked for no inherited fact;
* nobody stuck, no attempt settled twice (SYNC §2.3).
"""
from __future__ import annotations

import pytest

from backend.tests import flow_acceptance as fa
from backend.tests.flow_harness import (EV_OK, LAB_ENC, PREDICT_OK, PREDICT_WRONG, VARIANT_OK, Oracle, fight_boss,
                                        lab_noon, prepare_zone, walk_to)
from backend.tests.flow_w4 import NAMES, SIDES

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
SA = "solar-altitude"
ROLES = {"amy01": "ok", "ben02": "wrong", "cal03": "observe", "dee04": "ok3"}


def _only_group_events(ids: set) -> bool:
    """Ids a player shares with teammates may only be the group lab's own events (lab_*:revealed, :skipped …,
    written once into every member's stream); a teammate's attempt (att_*) or visit (v_*) event never is."""
    return all(i.startswith("lab_") for i in ids)


def _gate_and_shared(o, users) -> None:
    """Every player sees the same opened gates and the same island-wide shared total."""
    g = o.game(users[0].name)
    bosses = {u.name: u.last_state()["bosses"] for u in users}
    assert all(b == sorted(g.opened) for b in bosses.values()), bosses
    shared = {}
    for u in users:
        got = u.of_type("EXP_SHARED")
        shared[u.name] = {k: v for k, v in got[-1]["payload"].items() if k not in ("milestone", "reward")} if got else None
    want = g.shared_public()
    assert all(s == want for s in shared.values()), (shared, want)


def _lab(o, users) -> str:
    for u in users:
        walk_to(u, LAB_ENC)
    host = users[0]
    lab_id = host.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    host.lab_ok("start", lab_id)
    for u in users:
        role = ROLES[u.name]
        if role == "observe":
            u.lab_ok("observe", lab_id)
        else:
            u.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG if role == "wrong" else PREDICT_OK,
                     level=3 if role == "ok3" else 2)
    g = o.game(host.name)
    holder = next(u for u in users if u.name == g.labs[lab_id].holder)
    lab_noon(holder, lab_id)
    for u in users:
        u.barrier()
    for u in users:
        if ROLES[u.name] == "observe":
            continue
        ev = u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
        if ev["private"]["stage"] == "variant":
            vid = ev["private"]["variant"]["item_id"]
            u.lab_ok("transfer", lab_id, item_id=vid, choice_ids=VARIANT_OK[vid])
    for u in users:
        u.lab_ok("leave", lab_id)
    return lab_id


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_flow_02_split_pair_gate_harbour_and_due_return(tmp_path, monkeypatch, side):
    """AC-FLOW-02: gate/shared consistent; four own-evidence recaps; demo, villager memory and next step trace to
    own evidence ids; no teammate inherits mastery."""
    fa.packs(tmp_path, monkeypatch)
    wall = fa.Wall()
    srv = fa.server(tmp_path, f"flow02-{side}", wall=wall, port_cards=True, **SIDES[side])
    try:
        o = Oracle(srv)
        users = [srv.user(n) for n in NAMES]
        amy, ben, cal, dee = users
        for u in users:
            u.ok("HARBOR_ENTER")
        fa.land_pack(srv, users, fa.SEASONS)

        # ------------------------------------------------------------ 2. split up in zone 0
        vil = next(e["encounter_id"] for e in fa.encounters(amy, 0, "villager") if not e.get("lab"))
        mon = fa.encounters(ben, 0, "monster")[0]["encounter_id"]
        ruin = fa.encounters(cal, 0, "cliff")[0]["encounter_id"]
        fa.villager_talk(o, amy, vil)
        fa.fog_monster(o, ben, mon)
        jig = fa.relic(o, [cal, dee], ruin)
        assert {r["verdict"] for r in jig.values()} == {"ok"}, jig              # §4.1: one verdict for all members
        assert vil in o.player("amy01").done and mon in o.player("ben02").done
        assert ruin in o.player("cal03").done and ruin in o.player("dee04").done
        assert ruin not in o.player("amy01").done and vil not in o.player("ben02").done   # nobody else's completion
        fa.nobody_stuck(o, users)

        # ------------------------------------------------------------ 3. pairs question each other
        fa.peer(o, amy, ben)
        fa.peer(o, cal, dee)
        fa.nobody_stuck(o, users)

        # ------------------------------------------------------------ 4. gather and pass the gates, then the lab
        prepare_zone(srv, o, amy, 0)
        fight_boss(srv, o, users, "z0-boss")
        _gate_and_shared(o, users)
        prepare_zone(srv, o, amy, 1)
        fight_boss(srv, o, users, "z1-boss")
        _gate_and_shared(o, users)
        _lab(o, users)
        fa.nobody_stuck(o, users)
        _gate_and_shared(o, users)

        # ------------------------------------------------------------ 5. recaps, harbour, port cards
        ids = {u.name: {e["event_id"] for e in o.player(u.name).events_mem} | fa.own_event_ids(srv, u.name)
               for u in users}
        recaps = {}
        for u in users:
            recap = u.ok("EXP_LOG", {})["recap"]
            facts = [f["fact_id"] for f in recap["facts"]]
            others = set().union(*(ids[x.name] for x in users if x is not u))
            assert set(facts) <= ids[u.name] and _only_group_events(set(facts) & others), (u.name, facts)
            recaps[u.name] = recap
        assert recaps["amy01"]["facts"] and recaps["ben02"]["facts"] and recaps["dee04"]["facts"], recaps
        assert any(f["kind"] == "repair" for f in recaps["ben02"]["facts"]), recaps["ben02"]   # ben corrected
        assert not any(f["kind"] == "repair" for f in recaps["amy01"]["facts"]), recaps["amy01"]
        cards = {}
        for u in users:
            out = fa.leave_island(u)
            assert out["update"] is not None, u.name
            cards[u.name] = out["port_card"]
        for u in users:
            eid = fa.own_event_ids(srv, u.name)
            others = set().union(*(fa.own_event_ids(srv, x.name) for x in users if x is not u))
            card = fa.save_of(srv, u.name)["eai_v1"]["port"]["card"]
            assert set(card["basis"]) <= eid and _only_group_events(set(card["basis"]) & others), (u.name, card)
            pub = cards[u.name]
            if pub is not None and pub["kind"] != "none":
                assert pub["card_id"] == card["card_id"] and "basis" not in pub
                r = u.ok("EXP_PORT_CHOICE", {"card_id": pub["card_id"], "action": "accept"})
                assert r["state"] == "chosen", r
        assert any(c and c["kind"] != "none" for c in cards.values()), cards      # someone has a next step
        assert fa.dup_settlements(srv) == []

        # ------------------------------------------------------------ 6. a day later: review due, log in, land again
        wall.advance(fa.DAY + fa.timedelta(hours=1))
        due = srv.rows("SELECT username, concept_id, point_id FROM lesson_book WHERE resolved_at IS NULL")
        assert any(u == "ben02" for u, _, _ in due), due                       # ben's level-2 miss is a lesson
        for u in users:
            fa.relogin(srv, u)
            u.ok("HARBOR_ENTER")
        marks = {u.name: u.mark() for u in users}
        fa.land_pack(srv, users, fa.SEASONS, fresh=False)
        g = o.game("amy01")
        for u in users:
            mem = fa.save_of(srv, u.name)["eai_v1"].get("companion", {}).get("memory", {})
            entry = (mem or {}).get(f"{SA}/p2")
            if ROLES[u.name] == "observe":
                assert entry is None or entry.get("state") == "new", (u.name, entry)   # PM-6: observing teaches nothing
            else:
                assert entry and entry["state"] in ("ready", "practicing"), (u.name, entry)
                assert set(entry["basis"]) <= fa.own_event_ids(srv, u.name), (u.name, entry)
            npc = fa.save_of(srv, u.name)["eai_v1"].get("npc", {}).get(fa.SEASONS, {}).get("builder", {})
            # Same island again: the villager recalls from the player's own pending "done" record (lab.py
            # _npc_line done_here); facts are copied into eai_v1.npc only when a different island is landed.
            assert "sa-p2-flagpole" not in npc.get("facts", []) or ROLES[u.name] != "observe", npc   # no inheritance
            if ROLES[u.name] != "observe":
                rows = srv.rows("SELECT event_id FROM expedition_evidence WHERE username = ? AND encounter_id = ? "
                                "AND verb = 'provided_evidence' AND verdict = 'ok'", u.name, LAB_ENC)
                assert rows, u.name                                    # the recall below has the player's evidence
            st = [f["payload"] for f in u.frames[marks[u.name]:] if f.get("type") == "EXP_STATE"][-1]
            goal = (st.get("private") or {}).get("landing_goal")
            if cards[u.name] and cards[u.name]["kind"] != "none":
                assert goal is not None and goal.get("from_card") is True, (u.name, goal, cards[u.name])
        assert {"z0-boss", "z1-boss"} <= set(g.opened)                                # gates kept across trips

        # villager memory on the lab villager's text entry: own completion → recall_self; observer → never
        for u in users:
            walk_to(u, LAB_ENC)
        lines = {}
        for u in users:
            r = u.ok("EXP_INTERACT", {"encounter_id": LAB_ENC})          # the villager's text entry (P25)
            lines[u.name] = r.get("npc")
            u.ok("EXP_LEAVE_ENCOUNTER", {})
        for name, line in lines.items():
            if ROLES[name] == "observe":
                assert not line or line["template_id"] != "recall_self", (name, line)
            else:
                assert line and line["template_id"] == "recall_self" and line["npc_id"] == "builder", (name, line)
        for u in users:                                       # nobody else's line reached a teammate
            others = [lines[x] for x in lines if x != u.name and lines[x]]
            for f in u.frames[marks[u.name]:]:
                if f.get("type") == "RESULT":
                    continue
                for line in others:
                    assert line["text"] not in f.get("_raw", ""), (u.name, f.get("type"))

        # apprentice demonstration after an exploration answer in the same concept (I-13/H-8), own players only
        flowers = [e["encounter_id"] for e in fa.encounters(amy, 2, "flower")]
        demos = {}
        for u, enc in zip((amy, cal), flowers):
            m = u.mark()
            walk_to(u, enc)
            u.ok("EXP_INTERACT", {"encounter_id": enc})
            u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": o.answer_for(u.name)})
            if o.current(u.name) is not None:
                u.ok("EXP_LEAVE_ENCOUNTER", {})
            u.barrier()
            demos[u.name] = [f["payload"]["line"] for f in u.frames[m:] if f.get("type") == "EXP_GUIDE"
                             and (f["payload"].get("line") or {}).get("intent_id") == "demo"]
        amy_mem = fa.save_of(srv, "amy01")["eai_v1"]["companion"]["memory"][f"{SA}/p2"]
        assert amy_mem["state"] == "ready" and len(flowers) >= 2, (amy_mem, flowers)
        assert demos["amy01"], "a ready apprentice demonstrates after an exploration answer"
        seen = srv.rows("SELECT event_id FROM expedition_evidence WHERE username = 'amy01' AND verb = 'answer_seen'")
        assert seen, "the demonstration is recorded as answer_seen {apprentice_demo}"
        assert demos["cal03"] == [], demos["cal03"]                                # cal taught nothing
        for u in users:
            raw = "\n".join(f.get("_raw", "") for f in u.frames)
            for x in users:
                if x is u:
                    continue
                for eid in fa.own_event_ids(srv, x.name) - fa.own_event_ids(srv, u.name):
                    assert eid not in raw, (u.name, x.name, eid)                       # no teammate-only event ids
        fa.nobody_stuck(o, users)
        assert fa.dup_settlements(srv) == []
    finally:
        srv.close()
