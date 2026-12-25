"""first_action on the text entry (SPEC-EVENT §3; specs/learning-events.md §2 qtype: talk, retell and followup are
the text entry, and "the first action and the zone's first answer still write participation events").
A follow-up or retell answer that the server accepts is a formal submission at that encounter; a skip is not."""
from __future__ import annotations

from backend.tests.test_lab_kit import Box
from backend.tests.test_lab_w5_followup import _talk, _villager_followup


def _firsts(b, user="amy"):
    return [e for e in b.p(user).events_mem if e["verb"] == "first_action"]


def test_skipping_a_followup_is_not_a_first_action():
    b = Box(("amy",))
    enc = _villager_followup(b)
    assert b.p("amy").first_action_done is False and _firsts(b) == []
    _talk(b, "amy", enc.encounter_id, skip=True)
    assert _firsts(b) == []


def test_answering_a_followup_is_the_first_action_at_the_villager():
    b = Box(("amy",))
    enc = _villager_followup(b)
    _talk(b, "amy", enc.encounter_id, text="因為正午太陽比較高")
    fs = _firsts(b)
    assert [e["action_kind"] for e in fs] == ["villager"], fs
    assert fs[0]["event_id"] == f"{b.p('amy').visit_id}:first_action"
