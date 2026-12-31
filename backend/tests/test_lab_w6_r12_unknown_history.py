"""W6-R12 (SPEC-EXP-AI §3.4): unknown history is not "unseen".

A save with progress but no `eai_v1.items_shown` key (played before W5v) has an unknown history: the boss picks pass
`SureWrong.known = False` for that player, so no "new" reason is claimed. The marker is saved, and a fresh start
keeps it. A genuinely new player stays known. The original question order is unchanged.
"""
from __future__ import annotations

import pytest

import backend.game.expedition.coop as coop_mod
from backend.game.expedition import port as port_mod
from backend.game.expedition.game import UNKNOWN_SHOWN_KEY
from backend.tests.test_lab_kit import Box

OLD = {"lights": 12, "log": [{"encounter_id": "z0-monster-0", "qtype": "quiz", "verdict": "ok"}], "bosses": []}


def test_ac_w6_r12_1_old_save_with_progress_is_marked_and_new_player_is_not():
    b = Box(("zed",))
    b.add("old", dict(OLD))
    b.add("new")
    assert b.p("old").eai.get(UNKNOWN_SHOWN_KEY) is True
    assert UNKNOWN_SHOWN_KEY not in b.p("new").eai
    assert b.p("old").save()["eai_v1"][UNKNOWN_SHOWN_KEY] is True


def test_ac_w6_r12_2_save_with_items_shown_is_known():
    b = Box(("zed",))
    b.add("amy", {**OLD, "eai_v1": {"v": 1, "items_shown": []}})
    assert UNKNOWN_SHOWN_KEY not in b.p("amy").eai


def test_ac_w6_r12_3_fresh_start_keeps_the_marker():
    assert port_mod.fresh_carry(dict(OLD))["eai_v1"][UNKNOWN_SHOWN_KEY] is True
    kept = port_mod.fresh_carry({**OLD, "eai_v1": {"v": 1, UNKNOWN_SHOWN_KEY: True, "items_shown": ["q1"]}})
    assert kept["eai_v1"][UNKNOWN_SHOWN_KEY] is True
    assert port_mod.fresh_carry({"lights": 0}) is None                     # nothing played: still deleted


def test_ac_w6_r12_4_boss_picks_pass_known_false(monkeypatch):
    seen = {}

    def spy(views, players, concept_id, candidates):
        seen.update({u: [sw.known for sw in v.sure_wrong] for u, v in views.items()})
        return {}
    from backend.learning import director
    monkeypatch.setattr(director, "pick_boss_items", spy)
    b = Box(("zed",))
    b.g.flags["strategy_registry_enabled"] = True
    b.add("old", dict(OLD))
    view = director.DirectorView(pack_id="p", concept_id="c",
                                 sure_wrong=(director.SureWrong("pt", ("e1",), frozenset()),))
    monkeypatch.setattr(type(b.g), "director_view_for", lambda self, p, cid: view)
    bt = {"alive": ["old"], "active": ["old"], "encounter_id": "z2-boss", "round": 0, "concept_ids": ["c"]}
    b.g._boss_picks(bt, "c", [({}, {"point_id": "pt", "item_id": "i1"})], qtype="quiz")
    assert seen == {"old": [False]}


@pytest.fixture(autouse=True)
def _no_extra(monkeypatch):
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_extra_candidates", lambda self, *a, **k: [], raising=False)
