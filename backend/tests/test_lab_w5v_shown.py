"""W5v follow-up ruling: tier 2 needs an item the player has never been SHOWN in this pack (SPEC-EXP-AI §3.4).

Settled evidence misses questions that were shown but never settled (flower, chest, fog monster, non-talk boss
rounds), so the boss could hand back a question already met, labelled 「換一題新的」. lab-engine now keeps, per
player, the item_ids of the pack questions shown to them (`eai_v1.items_shown`) and folds them into
`SureWrong.items` (on a copy) before `pick_boss_items`. Tier 1's 「新情境」 gets the same not-shown guard.
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

import backend.game.expedition.coop as coop_mod
from backend.game.expedition import game as game_mod
from backend.game.expedition.game import Player
from backend.game.expedition.port import fresh_carry
from backend.game.expedition.questions import auto_quiz
from backend.learning.director import (
    BOSS_REASON,
    BOSS_REASON_ITEM,
    DirectorView,
    SureWrong,
)
from backend.tests.test_lab_director import FakeHistory
from backend.tests.test_lab_kit import PACK, Box

NAMES = ("amy", "ben", "cal", "dee")
CID = "solar-altitude"
SHOWN = "items_shown"
FLAGS = {"strategy_registry_enabled": True, "boss_phases": True, "boss_explain_modes": True, "fog_followups": True}


def sw(pid, items=frozenset(), contexts=frozenset()):
    return SureWrong(pid, ("e1",), frozenset(contexts), frozenset(items))


def _views(g, users, sure):
    """sure: user → point_ids on CID the user is sure-wrong about."""
    for u in users:
        pts = sure.get(u, ())
        g.learning_ctx[u] = {"history_view": FakeHistory(
            lambda cid, pts=pts: DirectorView("jh-science-seasons", cid,
                                              sure_wrong=tuple(sw(p) for p in pts) if cid == CID else ()))}


def _box(n, seed, sure=None, flags=FLAGS):
    b = Box(NAMES[:n], seed=seed)
    b.g.flags.update(flags)
    _views(b.g, NAMES[:n], sure if sure is not None else {"amy": ["p2"]})
    return b


def _start_boss(b, boss="z2-boss"):
    g = b.g
    for u in g.players:
        g.players[u].current = None
    g.opened |= {"z0-boss", "z1-boss"}
    enc = g.world.encounters[boss]
    b.deliver(g._battle_start(enc, list(g.players), None))
    return g.battles.get(enc.encounter_id)


def _next_round(g, bt, r):
    bt["round"] = r
    bt["answered"] = {}
    return g._battle_questions(bt)


def _got(g, u):
    cur = g.players[u].current
    return cur["key"].get("item_id"), (cur.get("pick_reason") or {}).get("reason_key")


def _flower(b, user, enc_id="z2-flower-0"):
    g = b.g
    p = g.players[user]
    enc = g.world.encounters[enc_id]
    p.current = None
    p.x, p.z = enc.x, enc.z
    g._interact(p, user, SimpleNamespace(encounter_id=enc_id))
    item = p.current["key"]["item_id"]
    g._release(p)
    p.current = None
    return item


# --------------------------------------------------------------------------- same battle: never a repeat with reason

@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_w5v2_1_same_battle_second_round_on_the_point_is_unseen_or_has_no_reason(monkeypatch, n):
    """Reviewed pack, all 8 rounds of both bosses, many seeds: a reason is only ever attached to an item the
    player was not shown before (oracle: what this test saw them get); and tier 2 does still fire."""
    fired = 0
    for seed in range(60):
        monkeypatch.setattr(game_mod, "new_seed", lambda rng=None, s=seed: 5000 + s)
        sure = {"amy": ["p2"], "cal": ["p2", "p4"]}
        b = _box(n, seed, sure)
        g = b.g
        seen = {u: set() for u in g.players}
        for boss in ("z2-boss", "summit-boss"):
            bt = _start_boss(b, boss)
            if bt is None:
                continue
            for r in range(8):
                if r and not _next_round(g, bt, r):
                    break
                for u in bt["alive"]:
                    item, reason = _got(g, u)
                    if reason is not None:
                        assert item not in seen[u], (seed, boss, r, u, item, reason)
                        fired += reason == BOSS_REASON_ITEM
                    seen[u].add(item)
            g._battle_end(bt)
    assert fired > 0


def test_ac_w5v2_1b_everything_on_the_point_shown_gives_original_order_and_no_reason(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    base = _box(1, 3, sure={})
    _start_boss(base)
    b = _box(1, 3)
    p2 = [f"quiz:{CID}:{q['quiz_id']}" for q in auto_quiz(PACK.concept(CID))]
    b.p("amy").eai[SHOWN] = list(p2)                     # every quiz of the concept already shown
    _start_boss(b)
    assert _got(b.g, "amy") == (_got(base.g, "amy")[0], None)
    assert "pick_reason" not in b.p("amy").current
    assert b.g.rng.getstate() == base.g.rng.getstate()


# --------------------------------------------------------------------------- shown outside the boss counts

def test_ac_w5v2_2_flower_quiz_then_boss_does_not_offer_it_as_new(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    hits = 0
    for seed in range(40):
        ref = _box(1, seed)
        _flower(ref, "amy")                                 # same rng use as below, history then dropped
        ref.p("amy").eai.pop(SHOWN)
        _start_boss(ref)
        target, reason = _got(ref.g, "amy")
        if reason is None:
            continue
        b = _box(1, seed)
        b.g.world.encounters["z2-flower-0"].ref["quiz_ids"] = [target.split(":")[-1]]
        shown = _flower(b, "amy")
        assert shown == target and shown in b.p("amy").eai[SHOWN]
        _start_boss(b)
        assert b.g.rng.getstate() == ref.g.rng.getstate()
        item, reason = _got(b.g, "amy")
        assert not (item == target and reason is not None)
        hits += 1
    assert hits


@pytest.mark.parametrize("kind", ["villager", "monster", "chest", "cliff", "flower"])
def test_ac_w5v2_3_encounters_record_the_shown_item_privately(kind):
    b = _box(2, 3)
    g = b.g
    enc = next(e for e in g.world.encounters.values() if e.kind == kind and e.zone == 2
               and "activity_id" not in e.ref)
    p = b.p("amy")
    p.x, p.z = enc.x, enc.z
    if kind == "cliff":
        b.deliver(g._jigsaw_start(enc, ["amy", "ben"], None))
        item = p.current["key"]["item_id"]
        assert item in b.p("ben").eai[SHOWN]
    else:
        g._interact(p, "amy", SimpleNamespace(encounter_id=enc.encounter_id))
        item = p.current["key"]["item_id"]
        assert SHOWN not in b.p("ben").eai
    assert p.eai[SHOWN] == [item]
    assert SHOWN not in json.dumps([m for _, m in b.sent], ensure_ascii=False)
    assert item not in json.dumps([m for u, m in b.sent if u != "amy"], ensure_ascii=False)


def test_ac_w5v2_3b_ai_fog_and_keys_without_item_id_are_not_recorded():
    b = _box(1, 3)
    p = b.p("amy")
    b.g.mark_shown(p, {"item_id": f"fog:{CID}:ai-1", "origin": "ai"})
    b.g.mark_shown(p, {"concept_id": CID, "point_id": "p2"})             # a follow-up key: no item_id
    b.g.mark_shown(p, None)
    assert SHOWN not in p.eai
    b.g.mark_shown(p, {"item_id": f"fog:{CID}:f1", "origin": "pack"})
    b.g.mark_shown(p, {"item_id": f"fog:{CID}:f1", "origin": "pack"})    # no duplicates
    assert p.eai[SHOWN] == [f"fog:{CID}:f1"]


def test_ac_w5v2_3c_general_room_records_nothing_and_save_is_unchanged():
    b = _box(1, 3)
    b.g.exp_ai = 0
    p = b.p("amy")
    before = p.save()
    _flower(b, "amy")
    assert SHOWN not in p.eai and "eai_v1" not in p.save()
    assert set(p.save()) == set(before)


# --------------------------------------------------------------------------- boss records after picking

def test_ac_w5v2_4_boss_records_what_each_player_got_after_the_pick(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    b = _box(3, 3)
    calls = []
    real = coop_mod.CoopMixin._boss_picks

    def spy(self, bt, cid, qs, **kw):
        calls.append({u: list(self.players[u].eai.get(SHOWN) or []) for u in bt["alive"]})
        return real(self, bt, cid, qs, **kw)

    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_picks", spy)
    _start_boss(b)
    assert calls == [{"amy": [], "ben": [], "cal": []}]                   # the round's question is not yet "shown"
    for u in ("amy", "ben", "cal"):
        assert b.p(u).eai[SHOWN] == [_got(b.g, u)[0]]


def test_ac_w5v2_4b_shared_director_view_is_not_mutated(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    b = _box(1, 3)
    view = DirectorView("jh-science-seasons", CID, sure_wrong=(sw("p2"),))
    b.g.learning_ctx["amy"] = {"history_view": FakeHistory(view)}
    b.p("amy").eai[SHOWN] = [f"quiz:{CID}:q1"]
    bt = _start_boss(b)
    _next_round(b.g, bt, 1)
    assert view.sure_wrong[0].items == frozenset()


def test_ac_w5v2_5_tier1_new_context_also_requires_not_shown(monkeypatch):
    """Pack boss questions carry no context_id today, so tier 1 cannot fire; give them one to check the guard."""
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    real_q = coop_mod.boss_round_question

    def with_ctx(*a, **kw):
        q, key = real_q(*a, **kw)
        return q, {**key, "context_id": "ctx:" + key["item_id"]}

    monkeypatch.setattr(coop_mod, "boss_round_question", with_ctx)
    for seed in range(40):
        b = _box(1, seed)
        _start_boss(b)
        item, reason = _got(b.g, "amy")
        if reason == BOSS_REASON:
            break
    else:
        pytest.skip("no seed puts a p2 quiz in amy's normal candidate")
    b = _box(1, seed)
    b.p("amy").eai[SHOWN] = [item]
    _start_boss(b)
    got, reason = _got(b.g, "amy")
    assert not (got == item and reason is not None)
    assert reason != BOSS_REASON


# --------------------------------------------------------------------------- persistence

def _shown_box():
    b = _box(1, 3)
    _flower(b, "amy")
    return b, list(b.p("amy").eai[SHOWN])


def test_ac_w5v2_6_survives_reconnect_and_relogin():
    b, shown = _shown_box()
    b.g.take_saves()
    b.deliver(b.g.on_disconnect("amy"))
    saves = b.g.take_saves()
    assert saves and saves[-1][1]["eai_v1"][SHOWN] == shown
    b.deliver(b.g.on_reconnect("amy"))
    assert b.p("amy").eai[SHOWN] == shown
    b.deliver(b.g.reload_player("amy", saves[-1][1]))
    assert b.p("amy").eai[SHOWN] == shown


def test_ac_w5v2_6b_survives_a_new_visit_and_is_used_there(monkeypatch):
    b, shown = _shown_box()
    b.deliver(b.g.remove_player("amy"))
    save = b.g.take_saves()[-1][1]
    nb = Box(("amy",), seed=5, pack=PACK)
    nb.g.remove_player("amy")
    nb.g.take_saves()
    nb.add("amy", save)
    assert nb.p("amy").eai[SHOWN] == shown
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    nb.g.flags.update(FLAGS)
    _views(nb.g, ["amy"], {"amy": ["p2"]})
    _start_boss(nb)
    item, reason = _got(nb.g, "amy")
    assert reason is None or item not in shown


def test_ac_w5v2_6c_fresh_start_keeps_it_and_old_saves_load_empty():
    b, shown = _shown_box()
    save = b.p("amy").save()
    assert fresh_carry(save)["eai_v1"][SHOWN] == shown
    old = {k: v for k, v in save.items() if k != "eai_v1"}
    assert Player.load("amy", old).eai.get(SHOWN) is None
    weird = copy.deepcopy(save)
    weird["eai_v1"]["future_key"] = {"x": 1}
    weird["top_future"] = 2
    again = Player.load("amy", weird).save()
    assert again["eai_v1"]["future_key"] == {"x": 1} and again["top_future"] == 2
    assert again["eai_v1"][SHOWN] == shown


def test_ac_w5v2_7_bounded_and_no_extra_write_per_question(monkeypatch):
    b = _box(1, 3)
    g = b.g
    p = b.p("amy")
    g.take_saves()
    for i in range(5000):
        g.mark_shown(p, {"item_id": f"quiz:{CID}:x{i}", "origin": "pack"})
    cap = g.shown_cap()
    quiz = {c.concept_id: len(auto_quiz(c)) for c in PACK.concepts}            # every item_id the pack can give
    total = sum(len(c.points) + len(c.fog) + quiz[c.concept_id] + (len(c.scenarios) or quiz[c.concept_id]) + 1
                for c in PACK.concepts)
    assert cap >= total
    assert len(p.eai[SHOWN]) == cap and p.eai[SHOWN][-1] == f"quiz:{CID}:x4999"
    assert len(json.dumps(p.save()["eai_v1"][SHOWN])) <= cap * 66
    _flower(b, "amy")
    bt = _start_boss(b)
    _next_round(g, bt, 1)
    assert g.take_saves() == []                                          # presenting questions writes no save


def test_ac_w5v2_8_flag_off_rounds_still_byte_identical_with_history(monkeypatch):
    """Flag off (and no sure-wrong match) with a shown history: questions and rng identical to no history."""
    for flags, sure in ((dict(FLAGS, strategy_registry_enabled=False), {"amy": ["p2"]}), (FLAGS, {"amy": ["p-x"]})):
        out = []
        for hist in (False, True):
            monkeypatch.setattr(game_mod, "new_seed", lambda rng=None: 5003)
            b = _box(2, 3, sure, flags=flags)
            if hist:
                b.p("amy").eai[SHOWN] = [f"quiz:{CID}:{q['quiz_id']}" for q in auto_quiz(PACK.concept(CID))]
            bt = _start_boss(b)
            rows = []
            for r in range(8):
                if r and not _next_round(b.g, bt, r):
                    break
                rows.append([json.dumps(b.p(u).current["question"], sort_keys=True, ensure_ascii=False)
                             for u in bt["alive"]])
            out.append((rows, b.g.rng.getstate()))
        assert out[0] == out[1]
