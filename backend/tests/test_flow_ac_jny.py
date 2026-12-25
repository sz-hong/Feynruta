"""AC-JNY-01, 02, 03 and 06 (SPEC-JOURNEY §5): player-journey acceptance as sequences on the real FlowServer.

Real create_app, Hub and WebSocket; FakeClock for room timers, FakeAI (normal, timing out or overstepping), fixed
map seeds; both W4 flag sides. The metrics are the shipped learning functions (backend/learning/metrics.py) applied
to the evidence rows the server wrote, so the numbers are what a playtest report would show.
AC-JNY-04 (typing-free island) is in test_flow_ac_jny04.py; the visual half of AC-JNY-01 (the elder's first
goal on the page) is client/tests/test_journey_web.py.
"""
from __future__ import annotations

import pytest

from backend.learning.events import row_to_event
from backend.learning.metrics import contacts, personal_metrics, playtest_summary
from backend.tests import flow_harness as fh
from backend.tests.flow_harness import (EV_CONFOUNDED, EV_OK, LAB_ENC, PREDICT_OK, PREDICT_WRONG, FlowServer, Oracle,
                                        lab_noon, land, play_encounter, to_lab_zone, walk_to)
from backend.tests.flow_w4 import NAMES, SIDES

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
WINDOW = 30.0                                   # Settings.lab_predict_window_s
INVITE = 30.0                                   # Settings.boss_invite_timeout_s


def _server(tmp_path, name, side, **kw) -> FlowServer:
    return FlowServer(tmp_path / f"{name}-{side}.db", **SIDES[side], **kw)


def _events(srv, user) -> list[dict]:
    """The player's evidence rows decoded back to events (events.row_to_event), as the analysis reads them."""
    return [row_to_event(r) for r in srv.call(srv.hub.db.evidence, user)]


def _lab_contacts(srv, users, visit_ids=None) -> list[dict]:
    rows = []
    for u in users:
        rows += [c for c in contacts(_events(srv, u.name)) if c["encounter_id"] == LAB_ENC
                 and (visit_ids is None or c["visit_id"] in visit_ids)]
    return rows


def _visit(o, user) -> str:
    return o.player(user).visit_id


def _group(o, members, *, start=True) -> str:
    for u in members:
        walk_to(u, LAB_ENC)
    lab_id = members[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in members[1:]:
        u.lab_ok("join", lab_id)
    if start:
        members[0].lab_ok("start", lab_id)
    return lab_id


def _holder(o, lab_id, members):
    name = o.game(members[0].name).labs[lab_id].holder
    return next(u for u in members if u.name == name)


# ---------------------------------------------------------------------------------------------- AC-JNY-02

def _away(o, u, zone) -> str:
    """The fourth player stays in another zone and opens an encounter there (a flower); returns its id."""
    enc = next(e["encounter_id"] for e in u.world["encounters"] if e.get("zone") == zone and e["kind"] == "flower"
               and e["encounter_id"] not in o.player(u.name).done)
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    return enc


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_jny_02_three_in_a_group_fourth_elsewhere_early_timeout_and_invite_expiry(tmp_path, side):
    """AC-JNY-02: four on the island, three in the shadow-lab group, dee in zone 0.
    Trip 1: all three lock early → the group moves on without waiting out the 30 s window.
    Trip 2 (new island): cal never locks → at the window cal becomes an observer, counted as predict_timeout and
    kept apart from chose_observe; then amy, ben and cal gather at the zone-3 boss while dee keeps answering a
    flower in zone 0 → the invitation expires after 30 s, the battle starts with the three, dee is not pulled in.
    Asserted: island 4, lab 3 (metrics strata); no full countdown; timeouts listed apart; the non-fighter carries on;
    the gathering does not wait forever."""
    srv = _server(tmp_path, "jny02", side)
    try:
        o = Oracle(srv)
        users = [srv.user(n) for n in NAMES]
        amy, ben, cal, dee = users
        group = [amy, ben, cal]
        visits = {}
        for trip in (1, 2):
            land(srv, users, fresh=True)
            visits[trip] = {_visit(o, u.name) for u in users}
            assert len(o.game(AMY).players) == 4                                        # same island: 4
            to_lab_zone(srv, o, users)
            flower = _away(o, dee, 0)                                                   # dee elsewhere, busy
            lab_id = _group(o, group)
            g = o.game(AMY)
            assert set(g.labs[lab_id].roster) == {u.name for u in group}                # lab: 3
            t0 = srv.clock()
            if trip == 1:
                for u in group:
                    u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
                assert g.labs[lab_id].phase == "operate", g.labs[lab_id].phase        # no full countdown
                assert srv.clock() - t0 < WINDOW
            else:
                for u in (amy, ben):
                    u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
                assert g.labs[lab_id].phase == "predict"                               # still waiting for cal
                srv.advance(WINDOW + 0.5)
                assert g.labs[lab_id].phase == "operate", g.labs[lab_id].phase        # the window closes it
                assert g.labs[lab_id].status[cal.name] == "observing", g.labs[lab_id].status
            hu = _holder(o, lab_id, [amy, ben])
            lab_noon(hu, lab_id, start_rev=g.labs[lab_id].rev)
            assert g.labs[lab_id].phase == "revealed"
            for u in group:
                if trip == 2 and u is cal:
                    continue
                u.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
            for u in group:
                u.lab_ok("leave", lab_id)
            assert o.current(dee.name) is not None and o.current(dee.name)["encounter_id"] == flower   # untouched
            if trip == 1:
                dee.ok("EXP_ANSWER", {"encounter_id": flower, "level": 2, "answer": o.answer_for(dee.name)})
                if o.current(dee.name) is not None:
                    dee.ok("EXP_LEAVE_ENCOUNTER", {})
                for u in users:
                    u.ok("LEAVE_ROOM", {})
                    u.barrier()
                continue

            # ---- trip 2: the boss invitation expires while dee is busy in zone 0
            boss = "z2-boss"
            fh.prepare_zone(srv, o, amy, 2)
            marks = {u.name: u.mark() for u in users}
            for u in group:
                walk_to(u, boss, dz=1.0)
            for u in group:
                r = u.req("EXP_INTERACT", {"encounter_id": boss})
                assert r["type"] == "RESULT", r
            assert boss in g.rallies and dee.name in g._rally_need(g.rallies[boss])   # dee is still invited
            srv.advance(INVITE + 0.5)
            assert boss not in g.rallies, "the gathering must not wait forever"
            b = g.battles.get(boss) or (o.current(amy.name) or {}).get("battle")
            assert b is not None, "the battle starts with the three who came"
            assert set(b["alive"]) == {u.name for u in group} and dee.name not in b["alive"], b
            cur = o.current(dee.name)
            assert cur is not None and cur["encounter_id"] == flower and "battle" not in cur    # not pulled in
            res = dee.ok("EXP_ANSWER", {"encounter_id": flower, "level": 2, "answer": o.answer_for(dee.name)})
            assert (res.get("result") or {}).get("verdict") == "ok", res                     # carries on
            if o.current(dee.name) is not None:
                dee.ok("EXP_LEAVE_ENCOUNTER", {})
            for _ in range(40):                                                              # the three finish it
                if boss in g.opened:
                    break
                for u in group:
                    c = o.current(u.name)
                    if c and "battle" in c and u.name in c["battle"]["alive"] \
                            and u.name not in c["battle"]["answered"]:
                        u.ok("EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": o.answer_for(u.name)})
            assert boss in g.opened
            assert not [f for f in dee.frames[marks[dee.name]:] if f.get("type") == "EXP_BATTLE"], \
                "the battle is not pushed at the player who did not fight"
            for u in users:
                u.ok("LEAVE_ROOM", {})
                u.barrier()

        # ---- metrics from the rows the server wrote (SPEC-EXP-LEARN §7.1/§7.2)
        t1 = playtest_summary(_lab_contacts(srv, users, visits[1]))
        assert t1["strata"] == {3: {"contacts": 3, "submitted": 3, "users": 3}}, t1["strata"]   # lab 3
        assert t1["timeouts"]["predict_timeout"] == 0 and t1["submitted"]["num"] == 3, t1
        assert t1["wait"]["n"] == 3 and t1["wait"]["p90"] < WINDOW, t1["wait"]                 # nobody waited it out
        t2 = playtest_summary(_lab_contacts(srv, users, visits[2]))
        assert t2["strata"][3]["contacts"] == 3 and t2["strata"][3]["users"] == 3, t2["strata"]
        assert (t2["submitted"]["num"], t2["observed"]["num"]) == (2, 1), t2
        assert t2["timeouts"] == {"predict_timeout": 1, "chose_observe": 0, "group_contacts": 3, "rate": 0.33}, t2
        for trip in (1, 2):
            started = [e for u in users for e in _events(srv, u.name)
                       if e["verb"] == "visit_started" and e["visit_id"] in visits[trip]]
            assert len(started) == 4, started                                              # island: 4
    finally:
        srv.close()


AMY = "amy01"


# ---------------------------------------------------------------------------------------------- AC-JNY-03

@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_jny_03_observe_then_helped_submit_correct_probe_and_leave(tmp_path, side):
    """AC-JNY-03: on one trip amy first observes ben's group lab, then opens the lab alone, asks for help (a hint
    scroll) before locking, picks the confounded poles, corrects them, is offered the probe and leaves it.
    Asserted: one contact counted as submitted; helped once; the observing behaviour is still recorded; no second
    card opens next to the probe (no follow-up, no apprentice question); no independent success; leaving costs
    nothing."""
    srv = _server(tmp_path, "jny03", side, port_cards=True)
    try:
        o = Oracle(srv)
        amy, ben = srv.user(NAMES[0]), srv.user(NAMES[1])
        land(srv, [amy, ben])
        to_lab_zone(srv, o, [amy, ben])
        lab_id = _group(o, [ben, amy])
        g = o.game(AMY)
        amy.lab_ok("observe", lab_id)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        lab_noon(ben, lab_id)
        assert g.labs[lab_id].phase == "revealed"
        ben.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
        for u in (ben, amy):
            u.lab_ok("leave", lab_id)

        # alone, with help
        p = o.player(AMY)
        p.items["hint"] = max(1, p.items.get("hint", 0))          # seed: one hint scroll (a chest in real play)
        r = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})
        sid = r["lab"]["lab_id"]
        h = amy.ok("EXP_GUIDE", {"action": "help"})
        assert (h["guide"].get("line") or {}).get("intent_id") == "help", h
        amy.lab_ok("predict", sid, choice_id=PREDICT_OK, level=2)
        lab_noon(amy, sid)
        r = amy.lab_ok("evidence", sid, item_id=fh.EV_ITEM, choice_ids=EV_CONFOUNDED)
        assert r["result"]["line"]["template_id"] == "ev_confounded", r["result"]
        m = amy.mark()
        r = amy.lab_ok("evidence", sid, item_id=fh.EV_ITEM, choice_ids=EV_OK)
        amy.barrier()
        assert r["private"]["stage"] == "done" and r["private"].get("probe"), r["private"]   # probe offered
        assert o.player(AMY).talk is None                                                    # no follow-up card
        assert not [f for f in amy.frames[m:] if f.get("type") == "EXP_TALK"]
        assert "followup" not in r["result"] and "correction" not in r["result"], r["result"]
        # SPEC-JOURNEY §1 lists correction, apprentice follow-up and probe as the cards that must not stack; with
        # strategy_registry on, the director's dismissible next-step card (EXP_DIRECTOR) may arrive here too: it
        # carries no question and no answer, only the behaviour-only reason text.
        from backend.learning.director import REASON_TEMPLATES
        for d in [f["payload"] for f in amy.frames[m:] if f.get("type") == "EXP_DIRECTOR"]:
            assert side == "on" and d["text"] == REASON_TEMPLATES[d["reason_key"]], d
        assert not [f for f in amy.frames[m:] if f.get("type") == "EXP_GUIDE"
                    and (f["payload"].get("line") or {}).get("intent_id") not in (None, "demo")], \
            "no apprentice question next to the probe"
        before = (p.lights, p.hp, len(p.mistakes))
        amy.lab_ok("leave", sid)                                                             # leaves the probe
        amy.barrier()
        assert (p.lights, p.hp, len(p.mistakes)) == before                                   # no cost
        recap = amy.ok("EXP_LOG", {}).get("recap") or {"facts": []}
        amy.ok("LEAVE_ROOM", {})
        amy.barrier()
        ben.ok("LEAVE_ROOM", {})
        ben.barrier()

        ev = _events(srv, AMY)
        cs = [c for c in contacts(ev) if c["encounter_id"] == LAB_ENC]
        assert len(cs) == 1 and cs[0]["category"] == "submitted", cs                         # one contact, submitted
        assert any(e["verb"] == "revealed" and e.get("revealed_as") == "observing" for e in ev)   # observing kept
        pred = [e for e in ev if e["verb"] == "predicted" and e.get("item_id") == fh.ITEM]
        # helped once: the scroll; "reveal" is the solution amy saw while observing (still on the record)
        assert len(pred) == 1 and pred[0]["assistance"] == ["hint", "reveal"], pred
        assert len([e for e in ev if e["verb"] == "hint_used"]) == 1
        m = personal_metrics(ev)
        assert m["first"]["num"] == 0 and m["first"]["den"] == 0, m                         # no independent success
        assert m["supported"]["num"] == 1 and m["supported"]["sources"].get("hint") == 1, m
        po = [e for e in ev if e["verb"] == "probe_offered"]
        assert [e["probe_outcome"] for e in po] == ["skipped"], po
        assert not [e for e in ev if e["verb"] == "followup_offered"], "no second card"
        assert not any(f["kind"] == "success" for f in recap["facts"]), recap
    finally:
        srv.close()


# ---------------------------------------------------------------------------------------------- AC-JNY-06

CANARY = "越權-CANARY-JNY06"
AI_MODES = ("normal", "timeout", "overstep")


def _overstep(srv) -> None:
    """The model answers outside its limits: extra fields (a score, lights) and a canary text in every kind."""
    from backend.ai.fake import default_output

    def wrap(kind):
        def out(data):
            o = default_output(kind, data)
            o["grant_lights"] = 5
            o["verdict_override"] = "ok"
            o["note"] = CANARY
            return o
        return out
    for k in ("verify_repair", "generate_fog", "fib_bluff"):
        srv.hub.ai.backend.responses[k] = wrap(k)


def _villager_skip(srv, o, u, enc) -> dict:
    """A villager talk; the text follow-up that comes after it is skipped explicitly (SPEC-JOURNEY §4 row 4)."""
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    m = u.mark()
    r = u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": o.answer_for(u.name)})
    if "result" not in r:
        r = u.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)["payload"]
    u.barrier()
    verdict = (r.get("result") or {}).get("verdict")
    t = o.player(u.name).talk
    assert t and t["stage"] == "followup", t
    res = u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})["talk_result"]
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    return verdict, res


def _frames(u, since, t):
    return [f["payload"] for f in u.frames[since:] if f.get("type") == t]


def _lines(u, since) -> list[str]:
    """Every template line id the player was shown (lab results, guide lines)."""
    out = []
    for f in u.frames[since:]:
        raw = f.get("_raw", "")
        for tid in ("ev_confounded", "ev_same_angle", "ev_sequence", "ev_ok", "reveal_wrong", "reveal_ok"):
            if f'"template_id":"{tid}"' in raw.replace(" ", ""):
                out.append(tid)
    return out


def _jny06_run(tmp_path, side, ai) -> dict:
    """One full AC-JNY-06 sequence; returns what each player locked, was judged and scored, for comparison.
    Trip 1 (a first island) is the plain lab for all four, so the no-hint probe has been offered once (lifelong,
    SPEC-EXP-AI §2.4) and does not pre-empt the follow-ups. Trip 2 starts a new game (fresh: the apprentice starts
    over, the probes seen carry) and runs the §4 table: dee skips two text follow-ups at zone-0 villagers; in one
    group lab amy compares poles of different heights then fixes it, ben is sure and wrong, cal and dee are right;
    then cal answers a zone-2 flower of the same concept (the apprentice cal just taught demonstrates)."""
    from backend.tests import flow_acceptance as fa
    srv = fa.server(tmp_path, f"jny06-{side}-{ai}", ai="timeout" if ai == "timeout" else "normal", **SIDES[side])
    if ai == "overstep":
        _overstep(srv)
    obs: dict = {"side": side, "ai": ai}
    try:
        o = Oracle(srv)
        users = [srv.user(n) for n in NAMES]
        amy, ben, cal, dee = users
        marks0 = {u.name: u.mark() for u in users}
        # ---------------- trip 1: everyone meets the lab (and its probe) once
        land(srv, users, fresh=True)
        to_lab_zone(srv, o, users)
        lab_id = _group(o, users)
        g = o.game(AMY)
        for u in users:
            u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        lab_noon(_holder(o, lab_id, users), lab_id, start_rev=g.labs[lab_id].rev)
        for u in users:
            r = u.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
            assert r["private"]["stage"] == "done" and r["private"].get("probe"), r["private"]
        for u in users:
            u.lab_ok("leave", lab_id)
            u.ok("LEAVE_ROOM", {})
            u.barrier()

        # ---------------- trip 2: a new game
        land(srv, users, fresh=True)
        m2 = {u.name: u.mark() for u in users}
        vils = [e["encounter_id"] for e in dee.world["encounters"] if e["kind"] == "villager" and e.get("zone") == 0]
        obs["dee_talk"] = []
        for enc in vils[:2]:                                                     # dee skips two text follow-ups
            verdict, tr = _villager_skip(srv, o, dee, enc)
            assert tr["skipped"] and tr["correction"]["correction"], tr          # skipping still shows the fix
            obs["dee_talk"].append((verdict, tr.get("lights")))
        obs["dee_skips"] = _skips(srv, o, dee)
        to_lab_zone(srv, o, users)
        lab_id = _group(o, users)
        g = o.game(AMY)
        m_lab = {u.name: u.mark() for u in users}
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=3)          # sure and wrong
        cal.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=3)
        dee.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        assert g.labs[lab_id].phase == "operate"
        lab_noon(_holder(o, lab_id, users), lab_id, start_rev=g.labs[lab_id].rev)
        assert g.labs[lab_id].phase == "revealed"
        # amy compares poles of different heights → "were both measurements on the same pole?"
        r = amy.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_CONFOUNDED)
        obs["amy_wrong_pair"] = (r["result"]["line"]["template_id"], r["private"]["stage"],
                                 r["result"].get("evidence", {}).get("verdict") if isinstance(r["result"].get("evidence"), dict) else None)
        m_fix = amy.mark()
        r = amy.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
        amy.barrier()
        obs["amy_after_fix"] = (r["private"]["stage"], _lines(amy, m_fix))
        fus = {"amy01": r["result"].get("followup")}
        # ben: before done, the same pole in a new scene (the variant); then his follow-up
        r = ben.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
        obs["ben_stage"] = (r["private"]["stage"], (r["result"].get("variant") or {}).get("item_id"))
        if r["private"]["stage"] == "variant":
            vid = r["result"]["variant"]["item_id"]
            r = ben.lab_ok("transfer", lab_id, item_id=vid, choice_ids=fh.VARIANT_OK[vid])
        fus["ben02"] = r["result"].get("followup")
        for u in (cal, dee):
            r = u.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
            assert r["private"]["stage"] == "done", r["private"]
            fus[u.name] = r["result"].get("followup")
        obs["followups"] = {k: (v or {}).get("modality") and (v["modality"], v.get("intent")) for k, v in fus.items()}
        for u in users:                                                          # close every follow-up
            u.barrier()
            t = o.player(u.name).talk
            if t is None:
                continue
            fu = fus.get(u.name) or {}
            if fu.get("modality") == "choice":                                   # dee: answered with a tap
                res = u.ok("EXP_TALK", {"encounter_id": LAB_ENC, "stage": "followup",
                                        "choice_id": fu["choices"][0]["choice_id"]})
                obs[f"{u.name}_choice"] = res["talk_result"].get("verdict")
            else:
                u.ok("EXP_TALK", {"encounter_id": LAB_ENC, "stage": "followup", "skip": True})
        for u in users:
            u.lab_ok("leave", lab_id)
        # cal: the apprentice cal just taught uses it in another scene; cal's own record does not move for it
        fl = next(e["encounter_id"] for e in cal.world["encounters"] if e.get("zone") == 2 and e["kind"] == "flower"
                  and e["encounter_id"] not in o.player(cal.name).done)
        assert o.game(cal.name).world.encounters[fl].concept_id == "solar-altitude"
        before = [e for e in o.player(cal.name).events_mem]
        mc = cal.mark()
        play_encounter(srv, o, cal, fl, level=2)
        cal.barrier()
        new = [e for e in o.player(cal.name).events_mem if e not in before]
        obs["cal_demo"] = bool([f for f in _frames(cal, mc, "EXP_GUIDE") if (f.get("line") or {}).get("intent_id") == "demo"])
        obs["cal_new"] = sorted((e["verb"], e.get("answer_kind")) for e in new)
        obs["director"] = {u.name: [(d["intent"], d["reason_key"]) for d in _frames(u, m2[u.name], "EXP_DIRECTOR")]
                           for u in users}
        obs["lab_rows"] = {u.name: sorted((e["verb"], e.get("item_id"), e.get("verdict"), tuple(e.get("choice_ids") or ()))
                                          for e in o.player(u.name).events_mem if e.get("encounter_id") == LAB_ENC
                                          and e["verb"] in ("predicted", "provided_evidence", "revised"))
                           for u in users}
        obs["lights"] = {u.name: o.player(u.name).lights for u in users}
        obs["canary"] = [u.name for u in users if any(CANARY in f.get("_raw", "") for f in u.frames[marks0[u.name]:])]
        obs["ai_calls"] = sorted({k for k, _ in srv.hub.ai.backend.calls})
        for u in users:
            u.ok("LEAVE_ROOM", {})
            u.barrier()
        obs["dup"] = srv.rows("SELECT username, attempt_id FROM expedition_evidence WHERE verb = 'predicted' "
                              "GROUP BY 1, 2 HAVING COUNT(*) > 1")
        return obs
    finally:
        srv.close()


def _skips(srv, o, u) -> int:
    from backend.game.expedition import apprentice
    return apprentice.load(o.player(u.name).eai, o.game(u.name).pack).text_skips


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_jny_06_four_players_four_next_steps_under_normal_timeout_and_overstepping_model(tmp_path, side):
    """AC-JNY-06 (SPEC-JOURNEY §4 table): one group of four; amy compares poles of different heights, ben is sure
    and wrong, cal has taught the apprentice, dee skips two text follow-ups. The model is injected normal, timing out
    and overstepping (extra score/lights fields and a canary text).
    Asserted: each player can take the different next step of the table; the same locked answers get the same
    verdicts and scores under all three models; an overstepping model falls back to the template (its output
    never reaches a player); after correcting, amy is not told to align again; dee is no longer made to type."""
    runs = {ai: _jny06_run(tmp_path, side, ai) for ai in AI_MODES}
    base = runs["normal"]
    for ai, r in runs.items():
        # same locked answers → same verdicts and scores, whatever the model did; nothing settled twice
        assert r["lab_rows"] == base["lab_rows"], (ai, r["lab_rows"], base["lab_rows"])
        assert r["lights"] == base["lights"], (ai, r["lights"], base["lights"])
        assert r["dup"] == [], (ai, r["dup"])
        # an overstepping model never reaches a player (its fields and canary text are dropped)
        assert r["canary"] == [], (ai, r["canary"])
        # amy: "were both on the same pole?", the prediction kept, picks again; after the fix no align prompt
        assert r["amy_wrong_pair"] == ("ev_confounded", "evidence", "wrong"), (ai, r["amy_wrong_pair"])
        stage, lines = r["amy_after_fix"]
        assert stage == "done" and "ev_confounded" not in lines, (ai, r["amy_after_fix"])
        assert r["followups"]["amy01"] == ("text", "new_condition"), (ai, r["followups"])   # not "align" again
        # ben: sure and wrong → a counter-case with the same pole in a new scene before done
        assert r["ben_stage"] == ("variant", "sa-p2-bamboo"), (ai, r["ben_stage"])
        assert r["followups"]["ben02"] == ("text", "observe"), (ai, r["followups"])  # no guessed cause (PM-8)
        # cal: the apprentice cal taught demonstrates; it writes answer_seen only, cal's record does not move
        assert r["cal_demo"] and r["cal_new"] == [("answer_seen", "apprentice_demo")], (ai, r["cal_new"])
        # dee: two explicit skips → the next follow-up is a tap, not typing; answered by a tap
        assert r["dee_skips"] == 2 and r["followups"]["dee04"] == ("choice", "causal_link"), (ai, r)
        assert r["followups"]["cal03"] == ("text", "new_condition"), (ai, r["followups"])
        assert r["dee04_choice"] in ("ok", "wrong"), (ai, r)
        if side == "on":
            # §4 row 2: ben's counter-case was the variant; he passed it without help, so the director does not
            # keep reminding him (row 1 sure_wrong is resolved); row 3 (two skips) could only ever be dee's
            assert ("counterexample", "director.sure_wrong") not in r["director"]["ben02"], (ai, r["director"])
            for name, ds in r["director"].items():
                assert name == "dee04" or ("no_typing", "director.two_skips") not in ds, (ai, r["director"])
        else:
            assert all(v == [] for v in r["director"].values()), (ai, r["director"])     # PM-2: off adds nothing
    # a model that times out or oversteps gives the same rule/template verdicts as each other
    assert runs["overstep"]["dee_talk"] == runs["timeout"]["dee_talk"], {a: r["dee_talk"] for a, r in runs.items()}
    assert "verify_repair" in base["ai_calls"], base["ai_calls"]                      # the model was really asked


# ---------------------------------------------------------------------------------------------- AC-JNY-01

def _tick(srv, s: float) -> None:
    """Room timers and the date clock (occurred_at) move together."""
    from datetime import timedelta
    srv.advance(s)
    srv.wall.advance(timedelta(seconds=s))


def _live_events(srv, o, users) -> list[dict]:
    """Settled rows from the database plus what players still on the island hold in memory (not yet written)."""
    seen, out = set(), []
    for u in users:
        rows = _events(srv, u.name)
        p = o.game(u.name).players.get(u.name) if srv.room_of(u.name) else None
        mem = [dict(e, username=u.name) for e in (p.events_mem if p is not None else [])]
        for e in rows + mem:
            if e["event_id"] not in seen:
                seen.add(e["event_id"])
                out.append(e)
    return out


def _jny01(tmp_path, side) -> tuple[dict, list[dict]]:
    """The AC-JNY-01 sequence on the real server; asserts the first-goal clause and returns (first_minute, events)."""
    from datetime import datetime
    from backend.tests import flow_acceptance as fa
    from backend.learning.metrics import first_minute
    srv = fa.server(tmp_path, f"jny01-{side}", **SIDES[side])
    try:
        o = Oracle(srv)
        users = [srv.user(n) for n in NAMES]
        amy, ben, cal, dee = users
        marks = {u.name: u.mark() for u in users}
        land(srv, users[:3])
        g = o.game(AMY)
        worlds = {u.name: [f["payload"] for f in u.frames[marks[u.name]:] if f.get("type") == "EXP_WORLD"][-1]
                  for u in users[:3]}
        assert all(w.get("first_visit") is True for w in worlds.values()), {k: w.get("first_visit") for k, w in worlds.items()}
        zones = worlds[AMY]["zones"]
        later_words = [s for z in zones[2:] for s in (z.get("title"), z.get("name"), z.get("boss_name"), z.get("gate"))
                       if isinstance(s, str) and len(s) > 1]
        zone3_ids = [e["encounter_id"] for e in worlds[AMY]["encounters"] if e.get("zone", 0) >= 2]
        assert later_words and zone3_ids
        t0 = srv.wall()
        _tick(srv, 15)
        ben.ok("LEAVE_ROOM", {})                                               # ben leaves at 15 s
        ben.barrier()
        _tick(srv, 5)
        fl = next(e["encounter_id"] for e in amy.world["encounters"] if e.get("zone") == 0 and e["kind"] == "flower")
        walk_to(amy, fl)
        amy.ok("EXP_INTERACT", {"encounter_id": fl})
        amy.ok("EXP_ANSWER", {"encounter_id": fl, "level": 2, "answer": o.answer_for(AMY)})   # amy at ~20 s
        if o.current(AMY) is not None:
            amy.ok("EXP_LEAVE_ENCOUNTER", {})
        # the first minute's goal-like messages, before anyone opens a gate
        for u in (amy, cal):
            u.barrier()
            goals = []
            for f in u.frames[marks[u.name]:]:
                if f.get("type") in ("EXP_DIRECTOR", "EXP_GUIDE"):
                    goals.append(f.get("_raw", ""))
                elif f.get("type") == "EXP_STATE":
                    lg = (f["payload"].get("private") or {}).get("landing_goal")
                    assert lg is None, (u.name, lg)                             # a first visit has no carried card
            leaks = [w for w in later_words + zone3_ids for raw in goals if w in raw]
            assert leaks == [], (u.name, leaks)
        # cal: opens the shadow lab at 60 s and plants the flag at 65 s (the gates are opened for the lab, as the
        # team would by then; opening them is not an action of cal's)
        for z in (0, 1):
            g.opened.add(f"z{z}-boss")
        _tick(srv, 40)
        walk_to(cal, LAB_ENC)
        sid = cal.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]["lab_id"]
        _tick(srv, 5)
        cal.lab_ok("predict", sid, choice_id=PREDICT_OK, level=2)
        # dee lands at 100 s and stays 40 s without acting
        _tick(srv, 100 - 65)
        code = srv.room_of(AMY).code
        dee.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": True})
        dee.wait(lambda f: f.get("type") == "EXP_WORLD")
        dee.barrier()
        _tick(srv, 40)
        now = srv.wall()
        assert isinstance(now, datetime) and (now - t0).total_seconds() == pytest.approx(140, abs=1)
        ev = _live_events(srv, o, users)
        return first_minute(ev, now=now), ev
    finally:
        srv.close()


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_jny_01_first_minute_and_the_first_goal_on_the_real_server(tmp_path, side):
    """AC-JNY-01: amy hands in a flower at 20 s, ben leaves at 15 s, cal opens the shadow lab at 60 s and plants the
    flag at 65 s, dee lands at 100 s and is online 40 s with no action; read at 140 s.
    Asserted: the denominator is amy, ben and cal (3) with dee pending; cal's flag at 65 s is outside the minute;
    only who touched the lab enters the lab submission denominator; the first visit's goal (EXP_STATE.private,
    EXP_DIRECTOR, EXP_GUIDE in that minute) names nothing of zone 3 (its title, boss, gate or encounters).
    The numerator (amy's flower counts) is pinned apart below. The page half (the elder's first goal) is
    client/tests/test_journey_web.py."""
    r, ev = _jny01(tmp_path, side)
    assert r["acted"]["den"] == 3 and r["pending"] == 1, r                    # dee: still to be seen
    cal_t = [e for e in ev if e["verb"] == "first_action" and e["username"] == "cal03"]
    assert [e["action_kind"] for e in cal_t] == ["lab_submit"], cal_t
    assert r["time_to_first_action"]["p90"] == pytest.approx(65, abs=1), r   # 65 s: not within the minute
    assert [c["user"] for c in contacts(ev) if c["encounter_id"] == LAB_ENC] == ["cal03"]   # lab denominator


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="defect: a flower answer writes no first_action (only lab actions call _first_action), "
                          "so the first minute reads 0/3 instead of 1/3 (SPEC-EVENT first_action, AC-JNY-01)")
def test_ac_jny_01_defect_flower_answer_is_not_a_first_action(tmp_path):
    """AC-JNY-01 numerator. learning-events.md: first_action is the first accepted action or formal submission
    'including flowers and ruins'; action_kind lists villager, monster, cliff, flower, chest, boss. On the real
    server only lab.py `_first_action` (lab_control / lab_submit) writes it; the exploration answer path in game.py
    never does. Expected 1/3 (amy's flower at 20 s); actual 0/3."""
    r, ev = _jny01(tmp_path, "off")
    amy_t = [e for e in ev if e["verb"] == "first_action" and e["username"] == AMY]
    assert [e["action_kind"] for e in amy_t] == ["flower"], amy_t
    assert (r["acted"]["num"], r["acted"]["den"]) == (1, 3), r
