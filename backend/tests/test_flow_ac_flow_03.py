"""AC-FLOW-03 (SPEC-DELIVERY §3): the same build on the harbor-history pack, every co-op mode, compared with the
AI normal (FakeAI), timing out (every call fails and retries, the runner's fallback path) and off, with voice
refused (every answer goes in as input_mode "text"). Both W4 flag sides.

harbor-history is dev_only and pending, so the test server sets allow_pending_packs (PM-3, W4-SEC-1). The packs
directory adds the G02 archivist villager and a mutual travel link to the seasons builder (flow_acceptance.packs).
harbor-history has no fog monster (its two fogs are still review: pending, and only approved fogs are served) and
no ruin (its chain has two steps; a ruin needs three), so those two modes run on the seasons island of the same
server right after the harbor visit; the test asserts their absence on harbor so a content change shows up here.

Co-op modes on the island (four players):
  tide (solo lab)              dee runs the harbor lab alone;
  tide pair (group lab)        amy and ben run it together;
  observe                      cal joins that group and only observes;
  stuck                        dee asks for help (EXP_GUIDE help) while predicting;
  monster                      fog monsters, answered with text;            } on the seasons island of the same
  relic                        the ruin, repaired by cal and dee together;  } build: harbor-history has neither
  peer                         amy and cal question each other;
  coop hunt                    all four fight the zone boss together.

Asserted:
* every path completes for every AI mode (nobody stuck, every mode reached its end);
* the same locked question with the same answer gets the same verdict under every AI mode;
* cross-pack recall only where authorised (cross_pack_recall on, mutual link, own source facts);
* no duplicate rewards: one settlement per attempt, a resent action is a duplicate, one peer session per pair
  and zone, the ruin's reward once, XP once per visit.
"""
from __future__ import annotations

import uuid

import pytest

from backend.tests import flow_acceptance as fa
from backend.tests.flow_harness import FlowError, Oracle, fight_boss, walk_to
from backend.tests.flow_w4 import NAMES, SIDES

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
AI_MODES = ("normal", "timeout", "off")
LAB_ITEM = "hh-p1-harbor"
PICK = "a_first"                                       # the harbor lab's prediction used in test_flow_w4_e2e


def _seed_seasons_saves(srv) -> None:
    """Earlier trips on the seasons island: amy completed the builder's activity (an authorised source); ben has
    a fact under a villager no travel links (not authorised); cal and dee have no seasons save."""
    amy = {"eai_v1": {"v": 1, "npc": {fa.SEASONS: {"builder": {"facts": ["sa-p2-flagpole"]}}}}}
    ben = {"eai_v1": {"v": 1, "npc": {fa.SEASONS: {"farmer": {"facts": ["sa-p2-flagpole"]}}}}}
    srv.call(srv.hub.db.save_expedition, "amy01", fa.SEASONS, amy)
    srv.call(srv.hub.db.save_expedition, "ben02", fa.SEASONS, ben)


def _lab_enc(u) -> str:
    return next(e["encounter_id"] for e in u.world["encounters"] if e["kind"] == "villager" and e.get("lab"))


def _page_through(o, hu, lab_id) -> None:
    g = o.game(hu.name)
    from backend.tests.flow_05c import lab_snapshot
    rev = lab_snapshot(hu, lab_id)["controls"]["page"]["rev"]
    for c in ("log_a", "log_b", "drawing_c"):
        if g.labs[lab_id].phase == "revealed":
            break
        r = hu.lab("move", lab_id, control_id="page", value_id=c, rev=rev)
        if r["type"] == "RESULT":
            rev = r["payload"]["lab"]["controls"]["page"]["rev"]
    assert g.labs[lab_id].phase == "revealed"


def _finish_lab(o, u, lab_id, verdicts) -> None:
    r = u.lab_ok("evidence", lab_id, item_id="hh-p1-ev", choice_ids=["log_a", "log_b"])
    assert r["private"]["stage"] in ("done", "variant"), r["private"]
    verdicts[("evidence", u.name)] = r["private"]["stage"]
    u.lab_ok("leave", lab_id)


def _seasons_monster_relic(srv, o, users, verdicts) -> None:
    """The same build, the seasons island (extension room): fog monsters by text and the ruin by cal and dee."""
    amy, ben, cal, dee = users
    fa.land_pack(srv, users, fa.SEASONS, fresh=False)
    # ---- monsters by text (voice refused → input_mode text)
    for k, e in enumerate(fa.encounters(amy, 0, "monster")):
        u = users[k % 4]
        if e["encounter_id"] in o.player(u.name).done:
            continue
        walk_to(u, e["encounter_id"])
        u.ok("EXP_INTERACT", {"encounter_id": e["encounter_id"]})
        cur = o.current(u.name)
        q = (cur.get("public") or {}).get("question") or cur.get("key")
        ans = o.answer_for(u.name)
        res = u.ok("EXP_ANSWER", {"encounter_id": e["encounter_id"], "level": 2, "answer": ans,
                                  "input_mode": "text"}).get("result") or {}
        verdicts[("monster", e["encounter_id"], repr(q.get("sentences") if isinstance(q, dict) else q),
                  repr(ans))] = res.get("verdict")
        if o.player(u.name).talk is not None:
            u.ok("EXP_TALK", {"encounter_id": e["encounter_id"], "stage": "followup", "text": "因為紀錄的日期比較早",
                              "input_mode": "text"})
        if o.current(u.name) is not None:
            u.ok("EXP_LEAVE_ENCOUNTER", {})

    # ---- relic: cal and dee repair the ruin together; the reward once per member
    ruins = fa.encounters(cal, 0, "cliff")
    assert ruins and fa.encounters(amy, 0, "monster")
    ruin = ruins[0]["encounter_id"]
    res = fa.relic(o, [cal, dee], ruin)
    for name, r in res.items():
        verdicts[("relic", name)] = r["verdict"]
    again = cal.req("EXP_INTERACT", {"encounter_id": ruin})
    assert again["type"] == "ERROR" and again["payload"]["code"] == "ALREADY_SUBMITTED", again

    fa.nobody_stuck(o, users)
    for u in users:
        fa.leave_island(u)


def _run(tmp_path, side: str, ai: str):
    """One island; returns (verdicts, recall lines, summary)."""
    srv = fa.server(tmp_path, f"flow03-{side}-{ai}", ai=ai, allow_pending_packs=True, **SIDES[side])
    verdicts: dict = {}
    try:
        o = Oracle(srv)
        users = [srv.user(n) for n in NAMES]
        amy, ben, cal, dee = users
        _seed_seasons_saves(srv)
        for u in users:
            u.ok("HARBOR_ENTER")
        fa.land_pack(srv, users, fa.HARBOR)
        g = o.game("amy01")
        enc = _lab_enc(amy)

        # ---- recall lines when each player first meets the archivist (cross-pack, AC-EXT-06b, SYNC §12)
        recall = {}
        for u in users:
            walk_to(u, enc)
        for u in (ben, cal, dee):                          # first contact through the villager's text entry (P25)
            r = u.ok("EXP_INTERACT", {"encounter_id": enc})
            recall[u.name] = r.get("npc")
            u.ok("EXP_LEAVE_ENCOUNTER", {})

        # ---- tide pair + observe: amy and ben predict together, cal observes
        r = amy.ok("EXP_INTERACT", {"encounter_id": enc, "path": "group_lab"})
        recall["amy01"] = r.get("npc")
        lab_id = r["lab"]["lab_id"]
        for u in (ben, cal):
            u.lab_ok("join", lab_id)
        amy.lab_ok("start", lab_id)
        aid = uuid.uuid4().hex
        first = amy.lab("predict", lab_id, action_id=aid, choice_id=PICK, level=2)
        assert first["type"] == "RESULT", first
        again = amy.lab("predict", lab_id, action_id=aid, choice_id=PICK, level=2)          # resend: duplicate
        assert again["type"] == "RESULT" and again["payload"].get("duplicate") is True, again["payload"]
        ben.lab_ok("predict", lab_id, choice_id=PICK, level=2)
        cal.lab_ok("observe", lab_id)
        hu = next(u for u in users if u.name == g.labs[lab_id].holder)
        _page_through(o, hu, lab_id)
        for u in users:
            u.barrier()
        for u in (amy, ben):
            _finish_lab(o, u, lab_id, verdicts)
        cal.lab_ok("leave", lab_id)

        # ---- tide (solo) + stuck: dee alone, asks for help while predicting
        s = dee.ok("EXP_INTERACT", {"encounter_id": enc, "path": "solo_lab"})
        sid = s["lab"]["lab_id"]
        if o.player("dee04").items.get("hint", 0) <= 0:   # protocol EXP_GUIDE help: cost and cap of a hint scroll
            r = dee.req("EXP_GUIDE", {"action": "help"})
            assert r["type"] == "ERROR" and r["payload"]["code"] == "INVALID_MESSAGE", r
            o.player("dee04").items["hint"] = 1           # seed: dee found a hint scroll (a chest in real play)
        h = fa.help_request(dee)
        assert "guide" in h and (h["guide"].get("line") or {}).get("intent_id") == "help", h
        dee.lab_ok("predict", sid, choice_id=PICK, level=2)
        _page_through(o, dee, sid)
        _finish_lab(o, dee, sid, verdicts)
        for name in ("amy01", "ben02", "dee04"):
            rows = srv.rows("SELECT verdict FROM expedition_evidence WHERE username = ? AND verb = 'predicted' "
                            "AND item_id = ?", name, LAB_ITEM)
            assert len(rows) == 1, (name, rows)                                      # settled once
            verdicts[("predicted", name, PICK)] = rows[0][0]
        assert srv.rows("SELECT COUNT(*) FROM expedition_evidence WHERE username = 'cal03' AND verb = 'predicted'") \
            == [(0,)]                                                                # observing is not an answer

        # ---- monster and relic are not on the harbor island: its fogs are still pending review (only approved
        # fogs are served) and its chain has two steps (a ruin needs three). They run on the seasons island below.
        kinds = {e["kind"] for e in amy.world["encounters"]}
        assert not kinds & {"monster", "cliff"}, kinds

        # ---- peer: amy and cal; the same pair cannot repeat in this zone
        fa.peer(o, amy, cal)
        verdicts[("peer", "amy01")] = "done"
        again = amy.req("EXP_PEER_INVITE", {"user": "cal03"})
        assert again["type"] == "ERROR", again                                       # one peer session per zone

        # ---- coop hunt: all four at the zone boss
        from backend.tests.flow_harness import prepare_zone
        prepare_zone(srv, o, amy, 0)
        bosses = [e["encounter_id"] for e in amy.world["encounters"] if e["kind"] == "boss"]
        fight_boss(srv, o, users, bosses[0])
        verdicts[("boss", bosses[0])] = bosses[0] in g.opened
        fa.nobody_stuck(o, users)

        # ---- leave: one report, XP once
        for u in users:
            fa.leave_island(u)
        _seasons_monster_relic(srv, o, users, verdicts)
        for u in users:                                                              # XP at most once per visit
            per_visit = srv.rows("SELECT session_id, COUNT(*) FROM xp_ledger WHERE username = ? AND "
                                 "reason_code = 'expedition' GROUP BY session_id", u.name)
            assert per_visit and all(n == 1 for _, n in per_visit) and len(per_visit) <= 2, (u.name, per_visit)
        assert fa.dup_settlements(srv) == []
        return verdicts, recall
    finally:
        srv.close()


@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_flow_03_harbor_every_coop_mode_ai_normal_timeout_off_voice_refused(tmp_path, monkeypatch, side):
    """AC-FLOW-03: all paths complete under every AI mode; same locked answer → same verdict; only authorised
    cross-pack recall; no duplicate rewards."""
    fa.packs(tmp_path, monkeypatch, harbor=True)
    runs = {}
    for ai in AI_MODES:
        runs[ai] = _run(tmp_path, side, ai)
    base, _ = runs["normal"]
    for ai in AI_MODES:
        v, recall = runs[ai]
        shared = set(v) & set(base)
        assert {k for k in base if k[0] in ("predicted", "evidence", "relic", "boss")} <= shared, (ai, set(base) - shared)
        for k in shared:
            assert v[k] == base[k], (ai, k, v[k], base[k])                          # same locked answer, same verdict
        travel = {u: (line or {}).get("template_id") for u, line in recall.items()}
        if side == "on":
            assert travel.get("amy01") == "recall_travel", (ai, recall)             # mutual link + own source facts
        assert all(t != "recall_travel" for u, t in travel.items() if u != "amy01" or side == "off"), (ai, recall)
    if not any(k[0] == "monster" for k in set(runs["normal"][0]) & set(runs["off"][0])):
        raise FlowError("no fog monster question was shared between the AI-normal and AI-off islands")
