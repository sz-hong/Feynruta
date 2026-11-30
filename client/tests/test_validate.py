"""interfaces §3.1；client-ui §3（FR-UI-4）。"""
from __future__ import annotations

import pytest

from client.rules.validate import ValidationContext, validate

ME = "a1"
STONES = {"sa1": "A", "sa2": "A", "sb1": "B", "sb2": "B"}

STEP_ACTIONS = {
    "BET": {"BET"},
    "REBET": {"BET"},
    "EXPLAIN": {"SUBMIT_STONES", "USE_HINT"},
    "QA": {"ASK", "ANSWER", "USE_HINT"},
    "FLAG": {"PLACE_FLAGS"},
    "DISCUSS": {"PLACE_FLAGS", "CHAT"},
    "MARK": {"SELF_MARK", "DISPUTE"},
    "INTERLEAVE": {"INTERLEAVE_ANSWER"},
    "REPAIR": {"REPAIR"},
    "SUMMARY": {"COMPARE"},
}


def ctx(step, **kw):
    base = dict(me=ME, my_team="A", step=step, actors=["a1", "a2", "b1", "b2"],
                assigned_points=["p1", "p2"], point_count=3, submitted_steps=set(), hints_left=2,
                hinted_points=set(), stone_teams=dict(STONES), asked_own=False,
                must_asked_on_opponent=False, flags_moved=False)
    base.update(kw)
    return ValidationContext(**base)


def stones(n, text="一句話"):
    return [{"kind": "text", "text": text} for _ in range(n)]


def valid_payload(action, step):
    return {
        "BET": {"concept_id": "c1", "stage": "post" if step == "REBET" else "pre",
                "bets": [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 3}]},
        "SUBMIT_STONES": {"concept_id": "c1", "stones": stones(2), "chain": "因為甲所以乙"},
        "USE_HINT": {"concept_id": "c1", "point_id": "p1", "predicted_keyword": "地軸"},
        "ASK": {"concept_id": "c1", "target_stone_id": "sb1", "card": "example", "text": "請舉一個例子說明這句"},
        "ANSWER": {"question_id": "q1", "text": "回答"},
        "PLACE_FLAGS": {"concept_id": "c1", "final": step == "DISCUSS", "opponent_stone_id": "sb1",
                        "fog_sentence_id": "s2", "fog_reason": {"choice": 0}},
        "CHAT": {"text": "我覺得第二句怪怪的"},
        "SELF_MARK": {"concept_id": "c1", "marks": [{"stone_id": "sa1", "point_id": "p1", "verdict": "ok"}]},
        "DISPUTE": {"stone_id": "sb1"},
        "INTERLEAVE_ANSWER": {"item_id": "i1", "text": "作答"},
        "REPAIR": {"items": [{"point_id": "p1", "chain": False, "text": "修好", "why_wrong": "因為"}],
                   "flag_responses": []},
        "COMPARE": {"text": "比較"},
    }[action]


ALL_ACTIONS = sorted(set().union(*STEP_ACTIONS.values()))


# ---------------- 步驟允許的動作 ----------------

@pytest.mark.parametrize("step,action", [(s, a) for s, acts in STEP_ACTIONS.items() for a in sorted(acts)])
def test_allowed_actions_are_valid(step, action):
    assert validate(action, valid_payload(action, step), ctx(step)) is None


@pytest.mark.parametrize("step,action", [(s, a) for s in STEP_ACTIONS for a in ALL_ACTIONS
                                         if a not in STEP_ACTIONS[s]])
def test_disallowed_actions_wrong_step(step, action):
    payload = valid_payload(action, "DISCUSS" if action in ("PLACE_FLAGS", "CHAT") else step)
    if action == "BET":
        payload = valid_payload("BET", "BET")
    assert validate(action, payload, ctx(step)) == "WRONG_STEP"


def test_no_step_is_wrong_step():
    assert validate("BET", valid_payload("BET", "BET"), ctx(None)) == "WRONG_STEP"


# ---------------- 通用：暫停、連線、actors ----------------

@pytest.mark.parametrize("step,action", [("BET", "BET"), ("EXPLAIN", "SUBMIT_STONES"), ("DISCUSS", "CHAT")])
def test_paused_or_disconnected(step, action):
    assert validate(action, valid_payload(action, step), ctx(step, paused=True)) == "SESSION_PAUSED"
    assert validate(action, valid_payload(action, step), ctx(step, connected=False)) == "SESSION_PAUSED"


@pytest.mark.parametrize("step,action", [("BET", "BET"), ("EXPLAIN", "SUBMIT_STONES"), ("DISCUSS", "CHAT"),
                                         ("MARK", "SELF_MARK")])
def test_not_actor(step, action):
    assert validate(action, valid_payload(action, step), ctx(step, actors=["b1", "b2"])) == "NOT_YOUR_TURN"


# ---------------- BET ----------------

def test_bet_must_cover_all_assigned():
    p = {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": "p1", "level": 2}]}
    assert validate("BET", p, ctx("BET")) == "INVALID_MESSAGE"


@pytest.mark.parametrize("level", [0, 4, -1])
def test_bet_level_range(level):
    p = {"concept_id": "c1", "stage": "pre",
         "bets": [{"point_id": "p1", "level": level}, {"point_id": "p2", "level": 1}]}
    assert validate("BET", p, ctx("BET")) == "INVALID_MESSAGE"


@pytest.mark.parametrize("level", [1, 2, 3])
def test_bet_levels_ok(level):
    p = {"concept_id": "c1", "stage": "pre",
         "bets": [{"point_id": "p1", "level": level}, {"point_id": "p2", "level": level}]}
    assert validate("BET", p, ctx("BET")) is None


# ---------------- SUBMIT_STONES ----------------

def _sub(st, chain="因為甲所以乙"):
    return {"concept_id": "c1", "stones": st, "chain": chain}


@pytest.mark.parametrize("n,point_count,expected", [
    (1, 3, "TOO_MANY_STONES"), (0, 3, "TOO_MANY_STONES"), (2, 3, None), (5, 3, None), (6, 3, "TOO_MANY_STONES"),
    (6, 5, None), (7, 5, "TOO_MANY_STONES"), (5, 0, None),
])
def test_stone_count(n, point_count, expected):
    assert validate("SUBMIT_STONES", _sub(stones(n)), ctx("EXPLAIN", point_count=point_count)) == expected


def test_stone_length():
    ok80 = [{"kind": "text", "text": "x" * 80}, {"kind": "text", "text": "y"}]
    assert validate("SUBMIT_STONES", _sub(ok80), ctx("EXPLAIN")) is None
    bad = [{"kind": "text", "text": "x" * 81}, {"kind": "text", "text": "y"}]
    assert validate("SUBMIT_STONES", _sub(bad), ctx("EXPLAIN")) == "STONE_TOO_LONG"
    for kind in ("code", "math"):
        ok = [{"kind": kind, "text": "x" * 2000}, {"kind": "text", "text": "y"}]
        assert validate("SUBMIT_STONES", _sub(ok), ctx("EXPLAIN")) is None
        bad = [{"kind": kind, "text": "x" * 2001}, {"kind": "text", "text": "y"}]
        assert validate("SUBMIT_STONES", _sub(bad), ctx("EXPLAIN")) == "STONE_TOO_LONG"


@pytest.mark.parametrize("chain", ["", "   ", "\n"])
def test_chain_blank(chain):
    assert validate("SUBMIT_STONES", _sub(stones(2), chain), ctx("EXPLAIN")) == "INVALID_MESSAGE"


def test_explain_already_submitted():
    c = ctx("EXPLAIN", submitted_steps={"EXPLAIN"})
    assert validate("SUBMIT_STONES", _sub(stones(2)), c) == "ALREADY_SUBMITTED"


# ---------------- USE_HINT ----------------

def _hint(point="p1", kw="地軸"):
    return {"concept_id": "c1", "point_id": point, "predicted_keyword": kw}


@pytest.mark.parametrize("step", ["EXPLAIN", "QA"])
def test_hint_rules(step):
    assert validate("USE_HINT", _hint(), ctx(step)) is None
    assert validate("USE_HINT", _hint(), ctx(step, hints_left=0)) == "HINT_LIMIT"
    assert validate("USE_HINT", _hint(), ctx(step, hinted_points={"p1"})) == "HINT_LIMIT"
    assert validate("USE_HINT", _hint("p2"), ctx(step, hinted_points={"p1"})) is None
    assert validate("USE_HINT", _hint("p3"), ctx(step)) == "INVALID_MESSAGE"
    assert validate("USE_HINT", _hint(kw=""), ctx(step)) == "INVALID_MESSAGE"
    assert validate("USE_HINT", _hint(kw="  "), ctx(step)) == "INVALID_MESSAGE"


# ---------------- ASK ----------------

def _ask(target="sb1", card="example", text="請舉一個例子說明這句"):
    return {"concept_id": "c1", "target_stone_id": target, "card": card, "text": text}


def test_ask_rules():
    c = ctx("QA")
    assert validate("ASK", _ask(), c) is None
    assert validate("ASK", _ask(target="sa1"), c) == "NOT_YOUR_TURN"
    assert validate("ASK", _ask(target="nope"), c) == "NOT_YOUR_TURN"
    assert validate("ASK", _ask(text="太短了"), c) == "INVALID_MESSAGE"
    assert validate("ASK", _ask(text="一二三四五六七八"), c) is None
    assert validate("ASK", _ask(), ctx("QA", asked_own=True)) == "ALREADY_SUBMITTED"
    assert validate("ASK", _ask(card="must"), ctx("QA", asked_own=True)) is None
    assert validate("ASK", _ask(card="must"), ctx("QA", must_asked_on_opponent=True)) == "ALREADY_SUBMITTED"
    assert validate("ASK", _ask(card="cause"), ctx("QA", must_asked_on_opponent=True)) is None


def test_ask_as_team_b():
    c = ctx("QA", me="b1", my_team="B")
    assert validate("ASK", _ask(target="sa1"), c) is None
    assert validate("ASK", _ask(target="sb2"), c) == "NOT_YOUR_TURN"


# ---------------- PLACE_FLAGS ----------------

def _flag(opp="sb1", final=False):
    return {"concept_id": "c1", "final": final, "opponent_stone_id": opp,
            "fog_sentence_id": "s2", "fog_reason": {"choice": 1}}


def test_flag_rules():
    assert validate("PLACE_FLAGS", _flag(), ctx("FLAG")) is None
    assert validate("PLACE_FLAGS", _flag(opp=None), ctx("FLAG")) is None
    assert validate("PLACE_FLAGS", _flag(opp="sa1"), ctx("FLAG")) == "INVALID_MESSAGE"
    assert validate("PLACE_FLAGS", _flag(opp="nope"), ctx("FLAG")) == "INVALID_MESSAGE"
    assert validate("PLACE_FLAGS", _flag(final=True), ctx("DISCUSS")) is None
    assert validate("PLACE_FLAGS", _flag(final=True), ctx("DISCUSS", flags_moved=True)) == "ALREADY_MOVED"


# ---------------- CHAT ----------------

def test_chat_rules():
    assert validate("CHAT", {"text": "x" * 200}, ctx("DISCUSS")) is None
    assert validate("CHAT", {"text": "x" * 201}, ctx("DISCUSS")) == "INVALID_MESSAGE"
    assert validate("CHAT", {"text": ""}, ctx("DISCUSS")) == "INVALID_MESSAGE"
    assert validate("CHAT", {"text": "   "}, ctx("DISCUSS")) == "INVALID_MESSAGE"
    for step in ("FLAG", "QA", "MARK", "BET"):
        assert validate("CHAT", {"text": "hi"}, ctx(step)) == "WRONG_STEP"


def test_default_context_fields():
    c = ValidationContext(me="a1", my_team="A", step="BET", actors=["a1"])
    assert c.paused is False and c.connected is True
    assert c.hints_left == 2 and c.point_count == 0
    assert c.asked_own is False and c.must_asked_on_opponent is False and c.flags_moved is False
    assert validate("BET", {"concept_id": "c1", "stage": "pre", "bets": []}, c) is None
