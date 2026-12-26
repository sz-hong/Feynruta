"""W5v (ruling W4-SEC-8): lab-engine side of the boss pick's tier 2 (same point, an item the player has not settled).

`_boss_picks` (coop.py) offers, besides the normal per-player questions (boss_round_question by offset, the game's
random sequence untouched), extra candidates of the same (concept, qtype) on the points the round's players are
sure-wrong about, so a personalised pick is possible even for one player. Extras: reviewed content only (no AI
fogs), the island's leak exclusion (`World.excluded`), talk rounds with boss modes only on points with approved
compose items, no duplicate item in a round, built without the game's rng. Flag off, or no sure-wrong point, or no
matching extra → the round is byte-identical to today (keys, picks, rng state).

Until G03's tier 2 lands, tests run against backend/tests/boss_pick_stub.py (the agreed contract).
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, fields

import pytest

import backend.game.expedition.coop as coop_mod
from backend.learning.director import BOSS_REASON, DirectorView, SureWrong
from backend.tests import boss_pick_stub as stub
from backend.tests.test_lab_director import FakeHistory
from backend.tests.test_lab_kit import PACK, Box

BOSS = "z2-boss"
CID = "solar-altitude"
NAMES = ("amy", "ben", "cal", "dee")

if "items" in {f.name for f in fields(SureWrong)}:
    def sure_wrong(pid, items=frozenset()):
        return SureWrong(pid, ("e1",), frozenset(), items=frozenset(items))
else:
    @dataclass(frozen=True)
    class _SW(SureWrong):
        items: frozenset = frozenset()

    def sure_wrong(pid, items=frozenset()):
        return _SW(pid, ("e1",), frozenset(), frozenset(items))


@pytest.fixture(autouse=True)
def tier2(monkeypatch):
    stub.install(monkeypatch)


def _pin(monkeypatch, qtype):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], qtype))


def _box(n=1, flag=True, views=None, seed=3):
    b = Box(NAMES[:n], seed=seed)
    b.g.flags["strategy_registry_enabled"] = flag
    for u in NAMES[:n]:
        sw = (views or {}).get(u, ())
        b.g.learning_ctx[u] = {"history_view": FakeHistory(lambda cid, sw=sw: DirectorView("jh-science-seasons", cid,
                                                                                          sure_wrong=tuple(sw)))}
    return b


def _start(b):
    users = list(b.g.players)
    for u in users:
        b.p(u).current = None
    b.g.opened |= {"z0-boss", "z1-boss"}
    outs = b.g._battle_start(b.g.world.encounters[BOSS], users, None)
    b.deliver(outs)
    return outs


def _keys(b):
    return {u: b.p(u).current["key"]["item_id"] for u in b.g.players}


def _reasons(b):
    return {u: (b.p(u).current.get("pick_reason") or {}).get("reason_key") for u in b.g.players}


def _not_on(b, pid):
    """A round where no normal candidate is on pid (so only an extra can serve the pick)."""
    return all(b.p(u).current["key"]["point_id"] != pid for u in b.g.players)


# --------------------------------------------------------------------------- unchanged when nothing to personalise

@pytest.mark.parametrize("qtype", ["quiz", "fog", "scenario", "chain", "talk"])
@pytest.mark.parametrize("case", ["flag_off", "no_sure_wrong", "no_match"])
def test_ac_w5v_1_round_is_byte_identical_when_nothing_is_personalised(monkeypatch, qtype, case):
    _pin(monkeypatch, qtype)
    base = _box(2, flag=False)
    _start(base)
    views = {}
    if case == "flag_off":
        views = {"amy": [sure_wrong("p2")]}
    elif case == "no_match":
        views = {"amy": [sure_wrong("p-none")]}
    b = _box(2, flag=case != "flag_off", views=views)
    _start(b)
    assert _keys(b) == _keys(base)
    for u in b.g.players:
        assert json.dumps(b.p(u).current["question"], sort_keys=True) == json.dumps(base.p(u).current["question"],
                                                                                   sort_keys=True)
    assert b.g.rng.getstate() == base.g.rng.getstate()
    assert "pick_reason" not in json.dumps(b.sent, ensure_ascii=False)


# --------------------------------------------------------------------------- tier 2 is reachable

@pytest.mark.parametrize("n", [1, 4])
def test_ac_w5v_2_sure_wrong_player_gets_an_unseen_item_on_the_point_also_solo(monkeypatch, n):
    """Quiz round on solar-altitude; amy is sure-wrong on p2. Try seeds until no normal candidate is on p2: the
    pick must then come from an extra on p2, with the private tier-2 reason."""
    _pin(monkeypatch, "quiz")
    for seed in range(40):
        base = _box(n, flag=False, seed=seed)
        _start(base)
        if _not_on(base, "p2"):
            break
    else:
        pytest.skip("every seed puts a p2 quiz in the normal candidates")
    b = _box(n, views={"amy": [sure_wrong("p2")]}, seed=seed)
    _start(b)
    amy = b.p("amy").current
    assert amy["key"]["point_id"] == "p2" and amy["qtype"] == "quiz"
    assert amy["pick_reason"] == {"reason_key": stub.BOSS_REASON_ITEM, "point_id": "p2"}
    assert len(set(_keys(b).values())) == n                                  # no duplicate question
    others = {u: k for u, k in _keys(b).items() if u != "amy"}
    assert set(others.values()) <= set(_keys(base).values())                 # others keep normal questions
    assert b.g.rng.getstate() == base.g.rng.getstate()                       # extras did not touch the game's rng
    assert all(r is None for u, r in _reasons(b).items() if u != "amy")


def test_ac_w5v_3_settled_items_are_not_offered_again(monkeypatch):
    _pin(monkeypatch, "quiz")
    b0 = _box(1, views={"amy": [sure_wrong("p2")]})
    _start(b0)
    first = b0.p("amy").current["key"]["item_id"]
    assert first.startswith(f"quiz:{CID}:")
    b = _box(1, views={"amy": [sure_wrong("p2", items={first})]})
    _start(b)
    cur = b.p("amy").current
    assert cur.get("pick_reason", {}).get("reason_key") == stub.BOSS_REASON_ITEM     # other p2 quiz items remain
    assert cur["key"]["item_id"] != first and cur["key"]["point_id"] == "p2"


def test_ac_w5v_4_extras_respect_leak_exclusion_and_reviewed_content(monkeypatch):
    """World.excluded (the hosted lab's spoiler_refs) and pack-only fogs: no extra is ever an excluded or AI item."""
    seen = []
    real = coop_mod.CoopMixin._boss_extra_candidates

    def spy(self, *a, **k):
        out = real(self, *a, **k)
        seen.extend(out)
        return out
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_extra_candidates", spy)
    for qtype in ("fog", "quiz", "scenario"):
        _pin(monkeypatch, qtype)
        for pid in ("p1", "p2", "p3", "p4"):
            b = _box(1, views={"amy": [sure_wrong(pid)]})
            _start(b)
    ex = Box(("x",), seed=3).g.world.excluded.get(CID) or {}
    banned = {f"fog:{CID}:{i}" for i in ex.get("fog_ids", ())} | {f"quiz:{CID}:{i}" for i in ex.get("quiz_ids", ())} \
        | {f"scenario:{CID}:{i}" for i in ex.get("scenario_ids", ())}
    assert seen, "no extra candidate was ever built"
    for q, key in seen:
        assert key["item_id"] not in banned, key["item_id"]
        assert key.get("origin", "pack") == "pack"
        assert key["concept_id"] == CID


def test_ac_w5v_5_modes_talk_extras_only_on_compose_points(monkeypatch, tmp_path):
    """Boss modes on, talk round: extras only on points with approved compose items; the picked point gets its
    compose question; a point without compose is never offered."""
    from backend.tests import flow_g08 as g
    from backend.packs.loader import load_packs
    d = g.compose_packs(tmp_path, monkeypatch)
    pack = load_packs(str(d))["jh-science-seasons"]
    c = pack.concept(CID)
    for p in c.points:                                  # keep compose only on p2
        if p.point_id != "p2":
            object.__setattr__(p, "compose", None)
    _pin(monkeypatch, "talk")

    def mk(views):
        b = Box(("amy", "ben"), seed=3, pack=pack)
        b.g.flags.update(strategy_registry_enabled=True, boss_explain_modes=True)
        for u in ("amy", "ben"):
            sw = views.get(u, ())
            b.g.learning_ctx[u] = {"history_view": FakeHistory(lambda cid, sw=sw: DirectorView(
                "jh-science-seasons", cid, sure_wrong=tuple(sw)))}
        return b
    b = mk({"amy": [sure_wrong("p3")]})                # p3 has no compose: no talk on p3 at all
    _start(b)
    assert all(b.p(u).current["key"]["point_id"] == "p2" for u in ("amy", "ben"))
    assert not b.p("amy").current.get("pick_reason")
    b = mk({"amy": [sure_wrong("p2")]})
    _start(b)
    amy = b.p("amy").current
    assert amy["key"]["point_id"] == "p2" and amy.get("compose_question") is not None
    msgs = [m for u, m in b.sent if u == "amy" and m["type"] == "EXP_BATTLE"]
    assert all("pick_reason" not in m["payload"] for m in msgs if m["payload"].get("mode_offer"))


def test_ac_w5v_6_no_duplicate_items_with_four_players_over_seeds(monkeypatch):
    for qtype in ("quiz", "fog", "scenario"):
        _pin(monkeypatch, qtype)
        for seed in range(6):
            b = _box(4, views={u: [sure_wrong(p)] for u, p in zip(NAMES, ("p1", "p2", "p3", "p4"))}, seed=seed)
            base = _box(4, flag=False, seed=seed)
            _start(b)
            _start(base)
            normal = set(_keys(base).values())
            got = list(_keys(b).values())
            if len(normal) == 4:
                assert len(set(got)) == 4, (qtype, seed, got)
            assert b.g.rng.getstate() == base.g.rng.getstate()


def test_ac_w5v_7_item_id_is_stable_across_rounds_and_offsets():
    """The boss key's item_id is `{qtype}:{concept}:{native id}`, the same every time that question is built."""
    from backend.game.expedition.questions import boss_round_question, make_question
    seen: dict[str, set] = {}
    for qtype in ("fog", "quiz", "scenario", "chain", "talk"):
        for r in range(6):
            for off in range(4):
                q, key = boss_round_question(PACK, CID, qtype, r, random.Random(r * 7 + off), offset=off)
                native = key["item_id"].split(":", 2)[2]
                seen.setdefault(key["item_id"], set()).add(json.dumps(
                    {k: v for k, v in q.items() if k not in ("cards",)}, sort_keys=True, ensure_ascii=False))
                assert key["item_id"].startswith(f"{qtype}:{CID}:") and key["context_id"] is None
                field = {"fog": "fog_ids", "quiz": "quiz_ids", "scenario": "scenario_ids"}.get(qtype)
                ref = {field: [native]} if field else ({"point_id": native} if qtype == "talk" else {})
                _, again = make_question(PACK, qtype, CID, ref, 0, random.Random(0))
                assert again["item_id"] == key["item_id"] and again["point_id"] == key["point_id"]
    assert all(len(v) == 1 for v in seen.values()), {k: len(v) for k, v in seen.items() if len(v) > 1}


def test_ac_w5v_8_reason_is_not_in_shared_state(monkeypatch):
    _pin(monkeypatch, "quiz")
    b = _box(2, views={"amy": [sure_wrong("p2")]})
    _start(b)
    if not b.p("amy").current.get("pick_reason"):
        pytest.skip("p2 already normal for ben this seed")
    bt = b.g.battles[BOSS]
    assert "pick_reason" not in json.dumps(b.g._battle_public(bt))
    assert "pick_reason" not in json.dumps(b.p("amy").current["public"], ensure_ascii=False)
    assert stub.BOSS_REASON_ITEM not in json.dumps([m for u, m in b.sent if u == "ben"], ensure_ascii=False)
    assert BOSS_REASON != stub.BOSS_REASON_ITEM
