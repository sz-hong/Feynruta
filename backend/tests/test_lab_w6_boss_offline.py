"""W6-2 (rulings W6-R7, W6-R8; SPEC-EXP-SYNC §9.4.1): boss disconnects in every exp_ai room.

A participant who goes offline stays in the battle until the island's grace ends, for every question type. Per
round the team waits at most `boss_offline_wait_s` (10 s) in total for offline participants, counted from "every
online participant has settled, only offline ones remain"; it pauses when someone comes back and resumes without
reset. When it runs out, each offline participant still unsettled gets `unanswered / disconnected` (no wrong, no
HP or lantern loss) and the round settles. Later rounds give no question to an offline participant (`sitting_out`)
until he is back. Nobody online (solo or whole team): nothing advances; grace ends the battle.

Deterministic: Box (injected clock, fixed seeds), quiz rounds pinned, G08 flags off (the rule is flag-independent).
"""
from __future__ import annotations

import pytest

import backend.game.expedition.coop as coop_mod
from backend.game.expedition.boss_modes import BossModeMixin
from backend.tests.test_lab_kit import Box
from shared.protocol import ExpAnswerPayload

BOSS = "z2-boss"
NAMES = ("amy", "ben", "cal", "dee")
WAIT = 10.0


@pytest.fixture
def quiz(monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "quiz"))
    # plain quiz rounds on both flag sides: boss_phases and boss_explain_modes (on with the flags) pick their own
    # question types and mode rounds; the explain-mode rounds have their own tests (fixture `modes` / G08 files)
    monkeypatch.setattr(coop_mod.CoopMixin, "_boss_phases_on", lambda self: False)
    monkeypatch.setattr(BossModeMixin, "_boss_modes_on", lambda self: False)


def _box(n, exp_ai=1):
    b = Box(NAMES[:n], seed=3)
    b.g.exp_ai = exp_ai
    for u in NAMES[:n]:
        b.p(u).current = None
    b.g.opened |= {"z0-boss", "z1-boss"}
    b.deliver(b.g._battle_start(b.g.world.encounters[BOSS], list(NAMES[:n]), None))
    return b, b.g.battles[BOSS]


def _answer(b, u, correct=True):
    cur = b.p(u).current
    ans = cur["key"]["answer"] if correct else (cur["key"]["answer"] + 1) % len(cur["question"]["choices"])
    reply, out = b.g.handle(u, "EXP_ANSWER", ExpAnswerPayload(encounter_id=BOSS, level=1, answer=ans))
    b.deliver(out)
    return reply


def _off(b, u):
    b.deliver(b.g.on_disconnect(u))


def _on(b, u):
    b.deliver(b.g.on_reconnect(u))


def _tick(b, s):
    b.tick(s)


def _state(b, u):
    p = b.p(u)
    return p.hp, p.lights


@pytest.mark.parametrize("n", [2, 3, 4])
def test_ac_w6_2_1_team_waits_at_most_the_budget_then_offline_is_unanswered(quiz, n):
    b, bt = _box(n)
    _off(b, "amy")
    before = _state(b, "amy")
    for u in NAMES[1:n]:
        _answer(b, u)
    assert bt["round"] == 0 and "amy" in bt["alive"]
    ow = b.g._battle_public(bt)["offline_wait"]
    assert ow["users"] == ["amy"] and ow["running"] is True and ow["left_s"] == 10
    assert b.g.boss_offline_next_deadline() == pytest.approx(b.clock.t + WAIT)
    _tick(b, WAIT - 0.1)
    assert bt["round"] == 0
    _tick(b, 0.1)
    assert bt["round"] == 1                                       # settled at exactly the budget
    assert _state(b, "amy") == before                             # no HP, no lantern change
    row = next(r for r in bt["unanswered_log"] if r["user"] == "amy")
    assert row["reason"] == "disconnected" and row["round"] == 1
    assert "amy" in bt["alive"] and "amy" in bt["out"]            # still in, sitting out round 2
    assert "amy" not in b.g._battle_public(bt)["waiting"]
    for u in NAMES[1:n]:
        _answer(b, u)
    assert bt["round"] == 2                                       # round 2 did not wait for amy at all


def test_ac_w6_2_2_solo_offline_does_not_advance_until_grace(quiz):
    b, bt = _box(1)
    _off(b, "amy")
    _tick(b, 59)
    assert bt["round"] == 0 and not bt["over"]
    hp = _state(b, "amy")
    b.deliver(b.g.on_grace_expired("amy"))
    assert bt["over"] and BOSS not in b.g.battles
    assert hp[0] > 0


def test_ac_w6_2_3_two_offline_share_one_budget(quiz):
    b, bt = _box(4)
    _off(b, "amy")
    _off(b, "ben")
    _answer(b, "cal")
    _answer(b, "dee")
    _tick(b, WAIT)
    assert bt["round"] == 1
    assert {r["user"] for r in bt["unanswered_log"]} == {"amy", "ben"}


def test_ac_w6_2_4_reconnect_at_the_exact_deadline_is_unanswered_first(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    b.clock.advance(WAIT)
    b.sent.clear()
    _on(b, "amy")                                                 # before the timer runs, at now == deadline
    assert bt["round"] == 1
    copy = [m["payload"] for u, m in b.sent if u == "amy" and m["type"] == "EXP_BATTLE" and m["payload"].get("encounter")]
    assert copy and copy[-1]["sitting_out"] is True               # round 2 was issued while he was still offline
    assert "next_question" not in copy[-1]
    assert any(r["user"] == "amy" and r["reason"] == "disconnected" for r in bt["unanswered_log"])


def test_ac_w6_2_5_disconnect_after_answering_does_not_delay_and_counts(quiz):
    b, bt = _box(3)
    _answer(b, "amy")
    _off(b, "amy")
    _answer(b, "ben")
    hp0 = bt["hp"]
    _answer(b, "cal")
    assert bt["round"] == 1 and bt["hp"] == hp0 - 3              # amy's damage counted, no wait
    assert not bt.get("unanswered_log")
    assert "amy" in bt["alive"] and "amy" in bt["out"]


def test_ac_w6_2_6_whole_team_offline_keeps_until_grace(quiz):
    b, bt = _box(3)
    for u in NAMES[:3]:
        _off(b, u)
    _tick(b, 59)
    assert bt["round"] == 0 and not bt["over"]
    for u in NAMES[:3]:
        b.deliver(b.g.on_grace_expired(u))
    assert bt["over"]


def test_ac_w6_2_7_repeated_disconnects_do_not_reset_the_budget(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    _tick(b, 4)
    _on(b, "amy")                                                 # pause at 6 s left
    assert "offline_wait" not in b.g._battle_public(bt)
    _tick(b, 30)
    assert bt["round"] == 0                                       # online and unanswered: the team waits for him
    _off(b, "amy")
    assert b.g._battle_public(bt)["offline_wait"]["left_s"] == 6
    _tick(b, 5.9)
    assert bt["round"] == 0
    _tick(b, 0.1)
    assert bt["round"] == 1


def test_ac_w6_2_8_back_in_time_answers_normally(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    _tick(b, 3)
    _on(b, "amy")
    _answer(b, "amy")
    assert bt["round"] == 1 and not bt.get("unanswered_log")


def test_ac_w6_2_9_sitting_out_player_is_back_for_the_next_round(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    _tick(b, WAIT)                                                # round 1 settled; amy sits out round 2
    b.sent.clear()
    _on(b, "amy")
    copy = [m["payload"] for u, m in b.sent if u == "amy" and m["type"] == "EXP_BATTLE" and m["payload"].get("encounter")]
    assert copy[-1]["sitting_out"] is True and "next_question" not in copy[-1]
    _answer(b, "ben")
    assert bt["round"] == 2 and "amy" not in bt["out"]            # round 3: a question for amy again
    assert b.p("amy").current.get("question")


def test_ac_w6_2_10_waited_time_is_written_for_each_waiting_member(quiz, monkeypatch):
    rows = []
    b, _ = _box(3)
    real = type(b.g)._buffer_event

    def spy(self, p, verb, **f):
        if verb == "boss_waited":
            rows.append((p.user, f))
        return real(self, p, verb, **f)

    monkeypatch.setattr(type(b.g), "_buffer_event", spy)
    _off(b, "amy")
    _answer(b, "ben")
    _answer(b, "cal")
    _tick(b, 4)
    _on(b, "amy")
    _answer(b, "amy")
    assert sorted(u for u, _ in rows) == ["ben", "cal"]
    assert all(f["offline_wait_ms"] == 4000 and f["round"] == 1 for _, f in rows)


def test_ac_w6_2_11_offline_status_is_shared_but_no_answers(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    pub = b.g._battle_public(bt)
    assert [m.get("offline") for m in pub["members"]] == [True, None]
    assert "key" not in str(pub) and "answer" not in pub


def test_ac_w6_2_12_general_room_unchanged_offline_leaves_at_once(quiz):
    b, bt = _box(2, exp_ai=0)
    _off(b, "amy")
    assert "amy" not in bt["alive"] and "amy" in bt["left"]
    assert "offline_wait" not in b.g._battle_public(bt)


# ---------------------------------------------------------------- review of 65b7f23 (coordinator probe)

def _sit_out(b, bt):
    """amy offline through round 1's budget → round 2 is issued while she is offline; she comes back sitting out."""
    _off(b, "amy")
    for u in [x for x in bt["alive"] if x != "amy"]:
        _answer(b, u)
    _tick(b, WAIT)
    _on(b, "amy")
    assert bt["round"] == 1 and "amy" in bt["out"]


def test_ac_w6_2_13_sitting_out_player_cannot_answer_hint_or_choose(quiz):
    from shared.protocol import (
        ErrorCode,
        ExpBossModePayload,
        ExpUseItemPayload,
        ProtocolError,
    )
    b, bt = _box(2)
    _sit_out(b, bt)
    b.p("amy").items["hint"] = 1
    cur, before = b.p("amy").current, _state(b, "amy")
    assert "key" not in cur and cur["question"] is None and cur["public"]["question"] is None
    for kind, pl in (("EXP_ANSWER", ExpAnswerPayload(encounter_id=BOSS, level=1, answer=0)),
                     ("EXP_USE_ITEM", ExpUseItemPayload(item="hint")),
                     ("EXP_BOSS_MODE", ExpBossModePayload(encounter_id=BOSS, round=2, mode="free"))):
        with pytest.raises(ProtocolError) as e:
            b.g.handle("amy", kind, pl)
        assert e.value.code == ErrorCode.WRONG_STEP, kind
    assert _state(b, "amy") == before and "amy" not in bt["answered"] and bt["hp"] == bt["hp_max"] - 1


def test_ac_w6_2_14_only_sitting_out_players_left_get_questions_now(quiz):
    b, bt = _box(2)
    _sit_out(b, bt)
    b.deliver(b.g._battle_leave("ben", bt))
    assert not bt["over"] and bt["round"] == 1 and b.g._boss_waiting(bt) == ["amy"] and not bt["out"]
    assert b.p("amy").current["key"] and _answer(b, "amy") is not None
    assert bt["round"] == 2


def test_ac_w6_2_15_budget_used_up_while_nobody_was_online_expires_on_return(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    b.clock.advance(WAIT + 0.5)                     # the budget timer has not run yet
    _off(b, "ben")                                  # the expiry already due is recorded first, then the budget pauses
    assert bt["round"] == 1 and [r["user"] for r in bt["unanswered_log"]] == ["amy"]
    _tick(b, 1)
    _on(b, "ben")
    assert bt["round"] == 1 and len(bt["unanswered_log"]) == 1


def test_ac_w6_2_15b_budget_left_at_zero_starts_and_expires_at_once(quiz):
    b, bt = _box(2)
    _off(b, "amy")
    _answer(b, "ben")
    bt["wait_left"], bt["wait_since"] = 0.0, None   # the state the probe reached: spent, never recorded
    _off(b, "ben")
    _on(b, "ben")
    assert bt["round"] == 1 and [r["user"] for r in bt["unanswered_log"]] == ["amy"]


def test_ac_w6_2_16_zero_budget_settles_at_once(quiz):
    b, bt = _box(2)
    b.g.lab_cfg["boss_offline_wait_s"] = 0
    _answer(b, "amy")
    _answer(b, "ben")                               # round 2 is issued with a zero budget
    _off(b, "amy")
    _answer(b, "ben")
    assert bt["round"] == 2 and [r["reason"] for r in bt["unanswered_log"]] == ["disconnected"]


def test_ac_w6_2_17_held_round_with_material_shortage_retreats(quiz, monkeypatch):
    b, bt = _box(2)
    _off(b, "amy")
    _off(b, "ben")
    bt["out"] = ["amy", "ben"]                      # a round issued with nobody online (held)
    monkeypatch.setattr(type(b.g), "_battle_questions", lambda self, bb: False)
    _on(b, "ben")
    assert bt["over"] and BOSS not in b.g.battles and b.p("ben").current is None
