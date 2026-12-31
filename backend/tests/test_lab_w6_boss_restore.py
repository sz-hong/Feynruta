"""W6-1 (rulings W6-R1..R6; SPEC-EXP-SYNC §9.5): the boss battle survives a restart.

Engine side only: `boss_dirty`, `boss_snapshot`, `boss_restore`, `boss_flush`. A "restart" here is a JSON round trip
of the snapshot into a brand-new game (new clock, new room rng) whose players are loaded from their saves, as the
Hub does after `add_player`. The Hub side (same transaction, claim, purge) is backend-core's (test_core_boss_*).

Deterministic: Box (injected clock, fixed seeds, id_factory), question types pinned per test.
"""
from __future__ import annotations

import json

import pytest

import backend.game.expedition.coop as coop_mod
from backend.game.expedition.boss_modes import BossModeMixin
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from backend.tests.test_lab_w6_boss_offline import _box as _quiz_box
from shared.protocol import ErrorCode, ExpAnswerPayload, ProtocolError

BOSS = "z2-boss"


@pytest.fixture
def quiz(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    # flag boss_phases takes this path instead: pin it too, so the rule is tested on both flag sides
    monkeypatch.setattr(coop_mod, "boss_phase_round",
                        lambda pack, cids, r, last, phase, rng, exclude=None, drop=(): (cids[0], "quiz", phase))


def _answer(b, u, correct=True, level=1):
    cur = b.p(u).current
    ans = cur["key"]["answer"] if correct else (cur["key"]["answer"] + 1) % len(cur["question"]["choices"])
    res = b.g.handle(u, "EXP_ANSWER", ExpAnswerPayload(encounter_id=BOSS, level=level, answer=ans))
    if isinstance(res, LabPlan):
        return b.run(res)
    reply, out = res
    b.deliver(out)
    return reply


def _snap(b) -> dict:
    s = b.g.boss_snapshot(BOSS)
    return json.loads(json.dumps(s))                     # what backend-core stores


def _restart(b, land, snap=None, pack=None, setup=None, seed=11):
    """A new game on a new island; `land` members come back (save loaded, then boss_restore) in order."""
    snap = snap if snap is not None else _snap(b)
    saves = {u: b.p(u).save() for u in b.g.players}
    nb = Box(("zed",), seed=seed, pack=pack)
    nb.g.lab_cfg = dict(b.g.lab_cfg)
    nb.g.flags.update(b.g.flags)
    if setup:
        setup(nb)
    nb.clock.advance(5000)                               # downtime: must not count
    for u in land:
        nb.add(u, saves[u])
        nb.deliver(nb.g.boss_restore(snap, u))
    return nb, snap


def _own(nb, u):
    """The restored copies the user got (later pushes for other members' returns are left out)."""
    return [m["payload"] for r, m in nb.sent if r == u and m["type"] == "EXP_BATTLE" and m["payload"].get("restored")]


def _private(cur) -> str:
    return json.dumps({k: cur.get(k) for k in ("key", "question")}, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- interface

def test_ac_w6_1_1_snapshot_is_pure_json_and_small(quiz):
    b, bt = _quiz_box(3)
    s1, rng1 = b.g.boss_snapshot(BOSS), b.g.rng.getstate()
    s2 = b.g.boss_snapshot(BOSS)
    assert s1 == s2 and b.g.rng.getstate() == rng1 and bt["rev"] == s1["rev"]
    raw = json.dumps(s1)
    assert json.loads(raw) == s1 and len(raw.encode()) < 16_000
    assert {"v", "battle_id", "encounter_id", "pack_id", "pack_revision", "members", "rev", "over"} <= set(s1)
    assert s1["v"] == 2 and s1["over"] is False and s1["members"] == ["amy", "ben", "cal"]
    assert isinstance(s1["static"], str) and s1["static_rev"] >= 1 and {"battle", "players"} == set(s1["state"])


def test_ac_w6_1_2_dirty_tracks_changes_and_ends_with_over(quiz):
    b, bt = _quiz_box(2)
    assert b.g.boss_dirty == {BOSS}
    rev0 = b.g.boss_snapshot(BOSS)["rev"]
    b.g.boss_dirty.difference_update({BOSS})             # backend-core after its commit
    assert b.g.boss_dirty == set() and b.g.boss_snapshot(BOSS)["rev"] == rev0
    _answer(b, "amy")
    assert b.g.boss_dirty == {BOSS} and b.g.boss_snapshot(BOSS)["rev"] == rev0 + 1
    b.g.boss_dirty.clear()
    bid = bt["battle_id"]
    for u in ("amy", "ben"):
        b.leave(u)                                       # an entry point (the Hub never calls _battle_leave)
    assert b.g.boss_dirty == {BOSS}
    s = b.g.boss_snapshot(BOSS)
    assert s["over"] is True and s["battle_id"] == bid


def test_ac_w6_1_3_general_room_has_no_snapshot_state(quiz):
    b, bt = _quiz_box(2, exp_ai=0)
    assert "battle_id" not in bt and "rev" not in bt and b.g.boss_dirty == set()


# ---------------------------------------------------------------- restore in each phase

def test_ac_w6_1_4_before_answering_same_question_and_settles_once(quiz):
    b, bt = _quiz_box(2)
    before = {u: _private(b.p(u).current) for u in ("amy", "ben")}
    nb, snap = _restart(b, ("amy", "ben"))
    nbt = nb.g.battles[BOSS]
    assert nbt["battle_id"] == snap["battle_id"] and nbt["hp"] == bt["hp"] and nbt["round"] == 0
    for u in ("amy", "ben"):
        assert _private(nb.p(u).current) == before[u]
        own = _own(nb, u)[-1]
        assert own["restored"] is True and own["next_question"] == nb.p(u).current["question"]
    _answer(nb, "amy")
    _answer(nb, "ben")
    assert nbt["round"] == 1 and nbt["hp"] == bt["hp"] - 2


def test_ac_w6_1_5_answered_not_settled_keeps_first_answer_and_counts_once(quiz):
    b, bt = _quiz_box(2)
    _answer(b, "amy")
    lights = b.p("amy").lights
    nb, _ = _restart(b, ("amy", "ben"))
    nbt = nb.g.battles[BOSS]
    assert nbt["answered"]["amy"]["damage"] == 1 and nb.p("amy").lights == lights   # from the save, not re-applied
    with pytest.raises(ProtocolError) as e:
        _answer(nb, "amy")
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED
    _answer(nb, "ben")
    assert nbt["round"] == 1 and nbt["hp"] == bt["hp"] - 2 and nb.p("amy").lights == lights


def test_ac_w6_1_6_after_settlement_next_question_is_the_same(quiz):
    b, bt = _quiz_box(2)
    _answer(b, "amy")
    _answer(b, "ben")
    assert bt["round"] == 1
    q = {u: _private(b.p(u).current) for u in ("amy", "ben")}
    nb, _ = _restart(b, ("amy", "ben"))
    assert {u: _private(nb.p(u).current) for u in ("amy", "ben")} == q
    assert nb.g.battles[BOSS]["round"] == 1 and nb.g.battles[BOSS]["hp"] == bt["hp"]


def test_ac_w6_1_7_later_rounds_draw_from_the_snapshot_rng(quiz):
    b, _ = _quiz_box(2)
    snap = _snap(b)
    rounds = []
    for seed in (11, 99):                                 # different room rngs on the new islands
        nb, _ = _restart(b, ("amy", "ben"), snap=snap, seed=seed)
        _answer(nb, "amy")
        _answer(nb, "ben")
        rounds.append({u: _private(nb.p(u).current) for u in ("amy", "ben")})
    assert rounds[0] == rounds[1]


# ---------------------------------------------------------------- talk rounds with answer modes (G08)

def _modes_box():
    from backend.tests.test_lab_g08_modes import _box as g08_box
    return g08_box(("amy", "ben"))


def _g08_setup(nb):
    nb.g.flags.update(boss_explain_modes=True, boss_phases=False)


def _g08_restart(b, land):
    from backend.tests.test_lab_g08_modes import _pack
    return _restart(b, land, pack=_pack(), setup=_g08_setup)


def test_ac_w6_1_8_before_choosing_mode_offer_and_remaining_time_resume(talk_rounds):
    from backend.tests.test_lab_g08_modes import _mode
    b = _modes_box()
    b.clock.advance(12)                                   # 30 s timer + 5 s ready grace: 23 s left
    left = b.g.boss_owner_fields("amy", b.g.battles[BOSS])["mode_offer"]["left_s"]
    nb, _ = _g08_restart(b, ("amy", "ben"))
    own = _own(nb, "amy")[-1]
    assert own["restored"] is True and own["mode_offer"]["left_s"] == left
    nb.tick(left - 1)
    assert nb.g.battles[BOSS]["modes"]["amy"]["state"] == "offered"
    assert _mode(nb, "amy", "free")["my_mode"] == "free"


def test_ac_w6_1_9_after_choosing_free_and_compose_same_question(talk_rounds):
    from backend.tests.test_lab_g08_modes import _mode
    b = _modes_box()
    _mode(b, "amy", "free")
    _mode(b, "ben", "compose")
    q = {u: _private(b.p(u).current) for u in ("amy", "ben")}
    cards = b.p("ben").current["question"]
    nb, _ = _g08_restart(b, ("amy", "ben"))
    assert {u: _private(nb.p(u).current) for u in ("amy", "ben")} == q
    assert _own(nb, "amy")[-1]["my_mode"] == "free" and _own(nb, "ben")[-1]["next_question"] == cards
    assert nb.p("ben").current["boss_mode"] == "compose"


# ---------------------------------------------------------------- members who come back later, or never

def test_ac_w6_1_10_absent_member_counts_as_offline_until_grace(quiz):
    b, _bt = _quiz_box(2)
    nb, _ = _restart(b, ("amy",))
    nbt = nb.g.battles[BOSS]
    assert "ben" in nbt["alive"] and nbt["members"] == ["amy", "ben"]
    _answer(nb, "amy")
    assert nbt["round"] == 0                              # the team waits for ben (≤ 10 s)
    nb.tick(10)
    assert nbt["round"] == 1 and [r["user"] for r in nbt["unanswered_log"]] == ["ben"]
    nb.tick(60)                                           # grace from the claim
    assert "ben" in nbt["left"] and nbt["alive"] == ["amy"]


def test_ac_w6_1_11_second_member_attaches_with_his_own_copy_only(quiz):
    b, _ = _quiz_box(2)
    ben_q = _private(b.p("ben").current)
    nb, snap = _restart(b, ("amy",))
    nb.sent.clear()
    nb.add("ben", b.p("ben").save())
    nb.deliver(nb.g.boss_restore(snap, "ben"))            # the Hub passes the claim-time snapshot again
    assert _private(nb.p("ben").current) == ben_q and _own(nb, "ben")[-1]["restored"] is True
    secret = json.dumps(b.p("ben").current["key"], ensure_ascii=False)
    for r, m in nb.sent:
        if r != "ben":
            assert secret not in json.dumps(m, ensure_ascii=False)
    assert "ben" not in nb.g.battles[BOSS].get("absent", {})


# ---------------------------------------------------------------- refusals

@pytest.mark.parametrize("case", ["v", "revision", "member", "concepts", "opened", "busy"])
def test_ac_w6_1_12_refused_restore_raises_value_error(quiz, case):
    b, _ = _quiz_box(2)
    snap = _snap(b)
    nb = Box(("zed",), seed=11)
    nb.add("amy", b.p("amy").save())
    user = "amy"
    if case == "v":
        snap["v"] = 3
    elif case == "revision":
        snap["pack_revision"] = "x" * 8
    elif case == "member":
        user = "zed"
    elif case == "concepts":
        snap["state"]["battle"]["concept_ids"] = ["other"]
    elif case == "opened":
        nb.g.opened.add(BOSS)
    elif case == "busy":
        nb.g.busy[BOSS] = "zed"
    with pytest.raises(ValueError):
        nb.g.boss_restore(snap, user)
    assert BOSS not in nb.g.battles


# ---------------------------------------------------------------- flush

def test_ac_w6_1_13_flush_is_repeatable_until_applied(quiz):
    b, _ = _quiz_box(2)
    b.g.boss_flush()                                      # drain whatever the start buffered
    plan = b.g.boss_flush()
    if not plan.is_noop:
        b.run(plan)
    b.g._buffer_event(b.p("amy"), "boss_waited", encounter_id=BOSS, concept_id="solar-altitude", round=1,
                      offline_wait_ms=100)
    p1, p2 = b.g.boss_flush(), b.g.boss_flush()

    class Tx:
        def __init__(self):
            self.rows = []

        def save_expedition(self, *a):
            pass

        def add_evidence(self, row):
            self.rows.append(row["event_id"])

    t1, t2 = Tx(), Tx()
    p1.writes(t1)
    p2.writes(t2)                                         # failed commit → the next flush gives the same rows
    assert t1.rows and t1.rows == t2.rows
    p2.apply()
    assert b.g.boss_flush().is_noop


@pytest.fixture
def talk_rounds(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "talk"))


@pytest.mark.parametrize("qtype", ["quiz", "fog", "scenario", "chain", "talk"])
def test_ac_w6_1_14_every_question_type_restores_the_exact_question_and_key(monkeypatch, qtype):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], qtype))
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_phases_on", lambda self: False)    # same rounds on both flag sides
    monkeypatch.setattr(BossModeMixin, "_boss_modes_on", lambda self: False)
    b, _bt = _quiz_box(2)
    if b.p("amy").current.get("qtype") != qtype:
        pytest.skip(f"no {qtype} material for this boss in the test pack")
    keep = {u: {k: b.p(u).current.get(k) for k in ("qtype", "key", "question", "pick_reason")} for u in ("amy", "ben")}
    nb, _ = _restart(b, ("amy", "ben"))
    for u in ("amy", "ben"):
        assert {k: nb.p(u).current.get(k) for k in keep[u]} == keep[u]      # Python-equal, not only JSON-equal


# ---------------------------------------------------------------- review of e43c9e2

def test_ac_w6_1_15_departed_or_knocked_out_member_is_never_offered_or_restored(quiz):
    from backend.game.expedition.boss_restore import BossRestoreRefused
    b, bt = _quiz_box(3)
    early = _snap(b)                                      # amy still in it
    b.deliver(b.g._battle_leave("amy", bt))
    bt["alive"].remove("ben")                             # ben knocked out (HP 0 keeps him a member, not alive)
    assert b.g.boss_snapshot(BOSS)["members"] == ["cal"]  # the Hub only offers the row to cal
    nb = Box(("zed",), seed=11)
    nb.add("amy", b.p("amy").save())
    late = _snap(b)
    late["members"] = ["amy", "cal"]                      # even if a stale copy lists him
    for snap in (early, late):
        if snap is early:
            snap["state"]["battle"]["alive"] = ["cal"]
        with pytest.raises(BossRestoreRefused):           # not ValueError: the Hub releases the claim, keeps the row
            nb.g.boss_restore(snap, "amy")
        assert BOSS not in nb.g.battles and BOSS not in nb.g.busy and nb.p("amy").current is None


def test_ac_w6_1_16_busy_player_is_refused_before_anything_changes(quiz):
    from backend.game.expedition.boss_restore import BossRestoreRefused
    b, _ = _quiz_box(2)
    snap = _snap(b)
    nb = Box(("zed",), seed=11)
    nb.add("amy", b.p("amy").save())
    nb.p("amy").current = {"encounter_id": "elsewhere", "kind": "villager"}
    with pytest.raises(BossRestoreRefused):
        nb.g.boss_restore(snap, "amy")
    assert BOSS not in nb.g.battles and BOSS not in nb.g.busy and nb.g.boss_dirty == set()


def test_ac_w6_1_17_member_on_the_island_but_not_attached_counts_as_offline(quiz):
    b, _ = _quiz_box(2)
    snap = _snap(b)
    nb = Box(("zed",), seed=11)
    nb.add("ben", b.p("ben").save())                      # came back with "start over": on the island, no battle
    nb.add("amy", b.p("amy").save())
    nb.deliver(nb.g.boss_restore(snap, "amy"))
    nbt = nb.g.battles[BOSS]
    assert nb.g._boss_is_offline("ben", nbt) and nb.p("ben").current is None
    _answer(nb, "amy")
    nb.tick(10)                                           # the budget runs for ben like for any offline member
    assert nbt["round"] == 1 and [r["user"] for r in nbt["unanswered_log"]] == ["ben"]
    assert nb.p("ben").current is None and "ben" in nbt["out"]
    _answer(nb, "amy")
    nb.tick(10)
    assert nbt["round"] == 2


def test_ac_w6_1_18_unattached_member_gets_no_battle_messages(quiz):
    b, _ = _quiz_box(2)
    snap = _snap(b)
    nb = Box(("zed",), seed=11)
    nb.add("ben", b.p("ben").save())
    nb.add("amy", b.p("amy").save())
    nb.deliver(nb.g.boss_restore(snap, "amy"))
    nb.sent.clear()
    _answer(nb, "amy")
    nb.tick(10)
    assert not [m for r, m in nb.sent if r == "ben" and m["type"] == "EXP_BATTLE"]


def test_ac_w6_1_19_rows_already_written_are_dropped_from_the_next_flush(quiz):
    """A commit whose notice was lost: the Hub finds the rows in the evidence table and hands their ids back."""
    b, _ = _quiz_box(2)
    plan = b.g.boss_flush()
    if not plan.is_noop:
        b.run(plan)
    b.g._buffer_event(b.p("amy"), "boss_waited", encounter_id=BOSS, concept_id="solar-altitude", round=1,
                      offline_wait_ms=100)
    b.g._buffer_event(b.p("amy"), "boss_waited", encounter_id=BOSS, concept_id="solar-altitude", round=2,
                      offline_wait_ms=200)
    first, second = [e["event_id"] for e in b.p("amy").event_buf]
    assert b.g.boss_mark_written("amy", [first]) is True
    assert [e["event_id"] for e in b.p("amy").event_buf] == [second]
    assert b.g.boss_mark_written("amy", [first]) is False


# ---------------------------------------------------------------- W6-D2: XP of rounds settled before a restart

def _report(b, u) -> dict:
    b.deliver(b.g.remove_player(u))
    reps = [r for user, r in b.g.take_reports() if user == u]
    assert len(reps) == 1
    return reps[0]


def _round1(b):
    for u in ("amy", "ben"):
        _answer(b, u)
    return {u: b.p(u).visit_lights for u in ("amy", "ben")}


def test_ac_w6_d2_1_rounds_settled_before_the_restart_count_once(quiz):
    b, _bt = _quiz_box(2)
    gained = _round1(b)
    assert all(v > 0 for v in gained.values())
    nb, _ = _restart(b, ("amy", "ben"))
    nb.deliver(nb.g.boss_restore(_snap(b), "amy"))       # a second attach call: still set, not added
    assert nb.p("amy").visit_lights == 0 and nb.p("amy").carried_xp == gained["amy"]
    rep = _report(nb, "amy")                              # leaves without answering again
    assert rep["xp"] == gained["amy"]
    _answer(nb, "ben")
    ben = nb.p("ben")
    new = ben.visit_lights
    state = nb.g._on_exp_log("ben", None)[0]["visit"]
    assert state == {"answers": 1, "lights": new}         # carried XP is not this visit's answers or lights
    with_carry = nb.g._visit_report(ben)
    ben.carried_xp, keep = 0, ben.carried_xp
    without = nb.g._visit_report(ben)
    ben.carried_xp = keep
    assert {k: v for k, v in with_carry.items() if k != "xp"} == {k: v for k, v in without.items() if k != "xp"}
    rep = _report(nb, "ben")
    assert rep["xp"] == gained["ben"] + new


def test_ac_w6_d2_2_a_second_restart_carries_the_total(quiz):
    b, _ = _quiz_box(2)
    gained = _round1(b)
    nb, _ = _restart(b, ("amy", "ben"))
    for u in ("amy", "ben"):
        _answer(nb, u)
    total = {u: gained[u] + nb.p(u).visit_lights for u in ("amy", "ben")}
    nb2, _ = _restart(nb, ("amy", "ben"))
    assert {u: nb2.p(u).carried_xp for u in ("amy", "ben")} == total
    assert _report(nb2, "amy")["xp"] == total["amy"]


def test_ac_w6_d2_3_a_report_already_written_is_not_carried(quiz):
    b, _bt = _quiz_box(3)
    for u in ("amy", "ben", "cal"):
        _answer(b, u)
    cal = b.p("cal").visit_lights
    assert _report(b, "cal")["xp"] == cal                 # normal leave: written in the old process
    s = _snap(b)
    assert "cal" not in s["members"] and "cal" not in (s["state"]["battle"].get("xp") or {})


def test_ac_w6_d2_4_old_snapshot_without_the_field_restores_with_zero(quiz):
    b, _ = _quiz_box(2)
    _round1(b)
    s = _snap(b)
    s["state"]["battle"].pop("xp", None)
    nb, _ = _restart(b, ("amy",), snap=s)
    assert nb.p("amy").carried_xp == 0 and _report(nb, "amy")["xp"] == 0


def test_ac_w6_d2_5_a_member_not_attached_gets_nothing(quiz):
    b, _ = _quiz_box(2)
    _round1(b)
    s = _snap(b)
    saves = {u: b.p(u).save() for u in b.g.players}
    nb = Box(("zed",), seed=11)
    nb.add("amy", saves["amy"])                           # "start over" / another island: no restore call
    assert nb.p("amy").carried_xp == 0
    assert "carried_xp" not in nb.p("amy").save() and "xp" in s["state"]["battle"]


# ---------------------------------------------------------------- W6-P1: two-part snapshot, explicit marks

def test_ac_w6_p1_1_static_is_cached_within_a_round_and_bumps_with_new_questions(quiz):
    b, _bt = _quiz_box(2)
    s1, s2 = b.g.boss_snapshot(BOSS), b.g.boss_snapshot(BOSS)
    assert s1["static"] is s2["static"] and s1["static_rev"] == s2["static_rev"]
    _answer(b, "amy")                                     # same round: only the state changes
    s3 = b.g.boss_snapshot(BOSS)
    assert s3["static"] is s1["static"] and s3["state"] != s1["state"]
    _answer(b, "ben")                                     # round settled, new questions
    s4 = b.g.boss_snapshot(BOSS)
    assert s4["static_rev"] == s1["static_rev"] + 1 and s4["static"] != s1["static"]
    assert len(json.dumps(s4["state"])) < 3000 < len(s4["static"])
    assert json.loads(json.dumps(s4["state"])) == s4["state"]           # JSON-safe without a round trip
    for u in ("amy", "ben"):                              # private material only in static, never in state
        assert "key" not in s4["state"]["players"][u] and "question" not in s4["state"]["players"][u]


def test_ac_w6_p1_2_restore_takes_the_joined_form_old_v1_and_refuses_mismatched_parts(quiz):
    from backend.game.expedition.boss_restore import BossSnapshotMixin
    b, _ = _quiz_box(2)
    keep = {k: b.p("amy").current.get(k) for k in ("key", "question")}
    v2 = _snap(b)
    v1 = {**BossSnapshotMixin._boss_join(v2), "v": 1}
    for snap in (v2, v1):
        nb, _ = _restart(b, ("amy",), snap=json.loads(json.dumps(snap)))
        assert {k: nb.p("amy").current.get(k) for k in keep} == keep
    for bad in ({**v2, "static_rev": v2["static_rev"] + 1}, {**v2, "static": None}):
        nb = Box(("zed",), seed=11)
        nb.add("amy", b.p("amy").save())
        with pytest.raises(ValueError):
            nb.g.boss_restore(bad, "amy")
        assert BOSS not in nb.g.battles


def test_ac_w6_p1_3_a_restored_battle_continues_static_rev(quiz):
    b, _ = _quiz_box(2)
    _answer(b, "amy")
    _answer(b, "ben")
    s = _snap(b)
    nb, _ = _restart(b, ("amy", "ben"), snap=s)
    assert nb.g.boss_snapshot(BOSS)["static_rev"] > s["static_rev"]


def test_ac_w6_p1_4_boss_active_and_dirty_cost_nothing_when_untouched(quiz, monkeypatch):
    nb = Box(("zed",), seed=11)
    nb.g.exp_ai = 1
    assert nb.g.boss_active is False and nb.g.boss_dirty == set()
    b, _bt = _quiz_box(2)
    assert b.g.boss_active is True
    d = b.g.boss_dirty
    d.difference_update(set(d))
    calls = []
    real = type(b.g)._boss_fingerprint
    monkeypatch.setattr(type(b.g), "_boss_fingerprint", lambda self, bb: calls.append(1) or real(self, bb))
    for _ in range(50):
        assert b.g.boss_dirty == set()                    # nobody touched the battle: no fingerprint at all
    assert calls == []
    _answer(b, "amy")
    assert b.g.boss_dirty == {BOSS} and len(calls) == 1
    _ = b.g.boss_dirty
    assert len(calls) == 1                                # once per touch, not per read
    b.g.boss_dirty.clear()
    for u in ("amy", "ben"):
        b.leave(u)
    assert b.g.boss_dirty == {BOSS} and b.g.boss_snapshot(BOSS)["over"] is True and b.g.boss_active is True
    b.g.boss_dirty.difference_update({BOSS})
    assert b.g.boss_active is False


def test_ac_w6_p1_5_marks_never_miss_a_change(quiz):
    b, _bt = _quiz_box(3)
    for step in (lambda: _answer(b, "amy"), lambda: b.deliver(b.g.on_disconnect("ben")), lambda: b.tick(3),
                 lambda: b.deliver(b.g.on_reconnect("ben")), lambda: _answer(b, "ben"), lambda: _answer(b, "cal"),
                 lambda: b.leave("cal"), lambda: b.tick(60)):
        step()
        _ = b.g.boss_dirty
        assert b.g.boss_dirty_missed() == []


def test_ac_w6_p1_6_compared_objects_stay_alive_so_an_id_is_never_reused(quiz):
    """The change checks compare large objects by identity: each compared object must be kept alive until the next
    check, or a new question could get the old one's id and be taken for unchanged."""
    b, bt = _quiz_box(2)
    assert BOSS in b.g.boss_dirty
    _snap(b)
    held = {id(o) for o in b.g.__dict__["_boss_refs"][BOSS]}
    kept = {id(o) for o in bt["_static"][4]}
    for u in ("amy", "ben"):
        cur = b.p(u).current
        want = {id(cur["question"]), id(cur["key"]), id(cur["public"]), id(cur["public"]["question"])}
        assert want <= held and want <= kept
    b.g.battles.clear()
    assert BOSS in b.g.boss_dirty and BOSS not in b.g.__dict__["_boss_refs"]
