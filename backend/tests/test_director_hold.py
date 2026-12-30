"""SPEC-JOURNEY §1 and AC-JNY-03 ("無第二個彈窗"): the director's next-step card never stacks on a correction,
an apprentice follow-up or the no-hint probe. While one of them is open for the player the server holds the card;
when it closes the card is offered once if it is still valid (recomputed from the player's current record, so the
director table order of AC-EAI-08 still decides). A reconnect does not bring a held or already-shown card back.
The page side (a correction card the server cannot see) is client/tests/web/journey_cases.js."""
from __future__ import annotations

import copy

from backend.learning.director import DirectorView
from backend.tests.test_lab_director import _box, _fallback
from backend.tests.test_lab_kit import EV_OK
from backend.tests.test_lab_w5_followup import _talk, _villager
from shared.protocol import EmptyPayload, ExpAnswerPayload, ExpInteractPayload


def _done_with_probe(b, user="amy"):
    b.interact(user, "solo_lab")
    b.lab(user, "predict", choice_id="inside", level=2)
    b.noon(user)
    b.clear_sent()
    r = b.lab(user, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert r["private"]["stage"] == "done" and r["private"].get("probe"), r["private"]
    return r


def _suggested(b, user="amy"):
    return [e for e in b.p(user).events_mem if e["verb"] == "suggested"]


def test_probe_open_holds_the_director_card_then_it_is_offered_once_on_leaving():
    b, _ = _box(users=("amy",), view=_fallback)
    _done_with_probe(b)
    assert b.got("amy", "EXP_DIRECTOR") == []                       # not next to the probe
    assert _suggested(b) == []                                      # not shown → not written
    b.leave("amy")                                                  # the probe is left (skipped)
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1 and d[0]["payload"]["reason_key"] == "director.fallback", d
    assert len(_suggested(b)) == 1
    b.clear_sent()
    reply, outs = b.g.handle("amy", "EXP_LOG", EmptyPayload())      # nothing more comes out of the hold
    b.deliver(outs)
    assert b.got("amy", "EXP_DIRECTOR") == []


def test_held_card_is_recomputed_on_release_so_the_table_order_still_decides():
    """AC-EAI-08: the card offered after the probe closes is the one the director picks from the record as it is
    then, not the one that was due when the probe opened (direct() runs again, so its table order still decides)."""
    state = {"view": _fallback}
    b, _ = _box(users=("amy",), view=lambda cid: state["view"](cid))
    _done_with_probe(b)
    state["view"] = lambda cid: DirectorView("jh-science-seasons", cid, next={
        "template_id": "next.try_yourself", "point_id": "p2", "basis": ["e10"]})
    b.leave("amy")
    d = b.got("amy", "EXP_DIRECTOR")
    assert [x["payload"]["point_id"] for x in d] == ["p2"], d


def test_nothing_is_offered_when_the_held_card_is_no_longer_valid():
    state = {"view": _fallback}
    b, _ = _box(users=("amy",), view=lambda cid: state["view"](cid))
    _done_with_probe(b)
    state["view"] = lambda cid: DirectorView("jh-science-seasons", cid)         # no row applies any more
    b.leave("amy")
    assert b.got("amy", "EXP_DIRECTOR") == [] and _suggested(b) == []


def test_villager_followup_open_holds_the_card_until_it_is_answered_or_skipped():
    b, _ = _box(users=("amy",), view=_fallback)
    enc = _villager(b)
    p = b.p("amy")
    p.x, p.z = enc.x, enc.z + 1
    reply, outs = b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=enc.encounter_id))
    b.deliver(outs)
    key = p.current["key"]
    b.clear_sent()
    reply, outs = b.g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(encounter_id=enc.encounter_id, level=2,
                                                                     answer=key["answer_card"]["content"]))
    b.deliver(outs)
    assert p.talk is not None and p.talk["stage"] in ("followup", "retell"), p.talk
    assert b.got("amy", "EXP_DIRECTOR") == []                       # not on top of the follow-up
    _talk(b, "amy", enc.encounter_id, stage=p.talk["stage"], skip=True)
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1, d


def test_reconnect_does_not_bring_back_a_held_or_shown_card():
    b, _ = _box(users=("amy",), view=_fallback)
    _done_with_probe(b)
    b.deliver(b.g.on_disconnect("amy"))
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    assert b.got("amy", "EXP_DIRECTOR") == []                       # still held: the probe is still open
    b.leave("amy")
    assert len(b.got("amy", "EXP_DIRECTOR")) == 1
    b.deliver(b.g.on_disconnect("amy"))
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    assert b.got("amy", "EXP_DIRECTOR") == []                       # shown once; not resent


def test_a_probe_left_open_by_a_lost_visit_does_not_hold_cards_after_landing_again():
    """Only the save survives (restart, or a grace expiry): the probe in it has no outcome, but nothing is on screen."""
    b, _ = _box(users=("amy", "ben"), view=_fallback)
    _done_with_probe(b)
    save = copy.deepcopy(b.p("amy").save())
    assert [r["probe"]["outcome"] for recs in save["eai_v1"]["pending"].values() for r in recs.values()
            if r.get("probe")] == [None]
    b.g.remove_player("amy")
    b.deliver(b.g.add_player("amy", save))
    b.clear_sent()
    b.deliver(b.g.direct_for(b.p("amy"), "zone_entered"))
    assert len(b.got("amy", "EXP_DIRECTOR")) == 1
