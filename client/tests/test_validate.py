"""interfaces §3.1、§5.7、§6.9：validate()（規則 v8）；client-ui §3（FR-UI-4）。"""
from __future__ import annotations

import pytest

from client.rules.validate import ValidationContext, validate

ME = "a1"
STONES = {"sa1": "A", "sa2": "A", "sb1": "B", "sb2": "B"}

# interfaces §6.9：步驟允許的動作
STEP_ACTIONS = {
    "BET": {"BET"},
    "EXPLAIN": {"SUBMIT_STONES", "USE_HINT"},
    "CHALLENGE": {"CHALLENGE", "ANSWER", "CHAT"},
    "MARK": {"SELF_MARK", "DISPUTE", "CHAT"},
    "REPAIR": {"REPAIR"},
    "HUNT": {"HUNT"},
    "DAILY": {"RECALL", "RECALL_MARK"},
    "SUMMARY": set(),
    "AI_PENDING": set(),
}

ALL_ACTIONS = sorted(set().union(*STEP_ACTIONS.values()))
REMOVED_ACTIONS = ["ASK", "PLACE_FLAGS", "INTERLEAVE_ANSWER", "COMPARE"]


def ctx(step, **kw):
    base = dict(me=ME, my_team="A", step=step, actors=["a1", "a2", "b1", "b2"],
                assigned_points=["p1", "p2"], point_count=3, submitted_steps=set(), hints_left=2,
                hinted_points=set(), stone_teams=dict(STONES), challenged=False)
    base.update(kw)
    return ValidationContext(**base)


def stones(n, text="一句話"):
    return [{"kind": "text", "text": text} for _ in range(n)]


VALID = {
    "BET": {"concept_id": "c1", "bets": [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 3}]},
    "SUBMIT_STONES": {"concept_id": "c1", "stones": stones(2), "chain": "因為甲所以乙"},
    "USE_HINT": {"concept_id": "c1", "point_id": "p1", "predicted_keyword": "地軸"},
    "CHALLENGE": {"concept_id": "c1", "target_stone_id": "sb1", "card": "why", "text": "為什麼這句是對的呢？",
                  "flag_stone_id": "sb2"},
    "ANSWER": {"question_id": "q1", "text": "回答"},
    "CHAT": {"text": "我覺得第二句怪怪的"},
    "SELF_MARK": {"concept_id": "c1", "marks": [{"stone_id": "sa1", "point_id": "p1", "verdict": "ok"}]},
    "DISPUTE": {"stone_id": "sb1"},
    "REPAIR": {"items": [{"point_id": "p1", "chain": False, "text": "修好", "why_wrong": "因為"}]},
    "HUNT": {"round": 1, "sentence_ids": ["s2"], "reason": {"choice": 0, "text": None}},
    "RECALL": {"item_id": "d1", "text": "地軸傾斜造成季節。"},
    "RECALL_MARK": {"item_id": "d1", "verdict": "ok"},
}


def valid_payload(action):
    return dict(VALID[action])


# ---------------- 步驟允許的動作 ----------------

@pytest.mark.parametrize("step,action", [(s, a) for s, acts in STEP_ACTIONS.items() for a in sorted(acts)])
def test_allowed_actions_are_valid(step, action):
    assert validate(action, valid_payload(action), ctx(step)) is None


@pytest.mark.parametrize("step,action", [(s, a) for s in STEP_ACTIONS for a in ALL_ACTIONS
                                         if a not in STEP_ACTIONS[s]])
def test_disallowed_actions_wrong_step(step, action):
    assert validate(action, valid_payload(action), ctx(step)) == "WRONG_STEP"


@pytest.mark.parametrize("step", ["BET", "EXPLAIN", "CHALLENGE", "MARK", "REPAIR", "HUNT", "DAILY", "SUMMARY"])
@pytest.mark.parametrize("action", REMOVED_ACTIONS)
def test_removed_v7_actions_never_valid(step, action):
    assert validate(action, {"concept_id": "c1", "text": "一二三四五六七八九"}, ctx(step)) is not None


@pytest.mark.parametrize("step", ["QA", "REBET", "FLAG", "DISCUSS", "INTERLEAVE"])
def test_removed_v7_steps_allow_nothing(step):
    for action in ALL_ACTIONS:
        assert validate(action, valid_payload(action), ctx(step)) == "WRONG_STEP", action


def test_no_step_is_wrong_step():
    assert validate("BET", valid_payload("BET"), ctx(None)) == "WRONG_STEP"


# ---------------- 通用：暫停、連線、actors ----------------

@pytest.mark.parametrize("step,action", [("BET", "BET"), ("EXPLAIN", "SUBMIT_STONES"), ("CHALLENGE", "CHAT"),
                                         ("CHALLENGE", "CHALLENGE"), ("HUNT", "HUNT"), ("DAILY", "RECALL")])
def test_paused_or_disconnected(step, action):
    assert validate(action, valid_payload(action), ctx(step, paused=True)) == "SESSION_PAUSED"
    assert validate(action, valid_payload(action), ctx(step, connected=False)) == "SESSION_PAUSED"


@pytest.mark.parametrize("step,action", [("BET", "BET"), ("EXPLAIN", "SUBMIT_STONES"), ("CHALLENGE", "CHALLENGE"),
                                         ("MARK", "SELF_MARK"), ("REPAIR", "REPAIR"), ("HUNT", "HUNT"),
                                         ("DAILY", "RECALL"), ("DAILY", "RECALL_MARK")])
def test_not_actor(step, action):
    assert validate(action, valid_payload(action), ctx(step, actors=["b1", "b2"])) == "NOT_YOUR_TURN"


# ---------------- BET ----------------

def test_bet_must_cover_all_assigned():
    p = {"concept_id": "c1", "bets": [{"point_id": "p1", "level": 2}]}
    assert validate("BET", p, ctx("BET")) == "INVALID_MESSAGE"


@pytest.mark.parametrize("level", [0, 4, -1])
def test_bet_level_range(level):
    p = {"concept_id": "c1", "bets": [{"point_id": "p1", "level": level}, {"point_id": "p2", "level": 1}]}
    assert validate("BET", p, ctx("BET")) == "INVALID_MESSAGE"


@pytest.mark.parametrize("level", [1, 2, 3])
def test_bet_levels_ok(level):
    p = {"concept_id": "c1", "bets": [{"point_id": "p1", "level": level}, {"point_id": "p2", "level": level}]}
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


# ---------------- USE_HINT（只在 EXPLAIN） ----------------

def _hint(point="p1", kw="地軸"):
    return {"concept_id": "c1", "point_id": point, "predicted_keyword": kw}


def test_hint_rules():
    step = "EXPLAIN"
    assert validate("USE_HINT", _hint(), ctx(step)) is None
    assert validate("USE_HINT", _hint(), ctx(step, hints_left=0)) == "HINT_LIMIT"
    assert validate("USE_HINT", _hint(), ctx(step, hinted_points={"p1"})) == "HINT_LIMIT"
    assert validate("USE_HINT", _hint("p2"), ctx(step, hinted_points={"p1"})) is None
    assert validate("USE_HINT", _hint("p3"), ctx(step)) == "INVALID_MESSAGE"
    # spec: v8 的 UseHintPayload 只有 concept_id、point_id（§6.1），不再檢查預測關鍵詞
    assert validate("USE_HINT", {"concept_id": "c1", "point_id": "p2"}, ctx(step)) is None


def test_hint_not_in_challenge():
    assert validate("USE_HINT", _hint(), ctx("CHALLENGE")) == "WRONG_STEP"


# ---------------- CHALLENGE ----------------

def _ch(target="sb1", card="why", text="為什麼這句是對的呢？", flag="sb2"):
    return {"concept_id": "c1", "target_stone_id": target, "card": card, "text": text, "flag_stone_id": flag}


@pytest.mark.parametrize("card", ["explain", "why", "example"])
def test_challenge_cards_ok(card):
    assert validate("CHALLENGE", _ch(card=card), ctx("CHALLENGE")) is None


def test_challenge_without_flag_ok():
    assert validate("CHALLENGE", _ch(flag=None), ctx("CHALLENGE")) is None
    p = _ch()
    del p["flag_stone_id"]
    assert validate("CHALLENGE", p, ctx("CHALLENGE")) is None


def test_challenge_flag_on_same_stone_as_question_ok():
    assert validate("CHALLENGE", _ch(target="sb1", flag="sb1"), ctx("CHALLENGE")) is None


def test_challenge_already_challenged():
    assert validate("CHALLENGE", _ch(), ctx("CHALLENGE", challenged=True)) == "ALREADY_SUBMITTED"


@pytest.mark.parametrize("target", ["sa1", "sa2", "nope"])
def test_challenge_target_must_be_opponent(target):
    assert validate("CHALLENGE", _ch(target=target), ctx("CHALLENGE")) == "NOT_YOUR_TURN"


def test_challenge_question_length():
    assert validate("CHALLENGE", _ch(text="太短了"), ctx("CHALLENGE")) == "INVALID_MESSAGE"
    assert validate("CHALLENGE", _ch(text="一二三四五六七"), ctx("CHALLENGE")) == "INVALID_MESSAGE"
    assert validate("CHALLENGE", _ch(text="一二三四五六七八"), ctx("CHALLENGE")) is None


@pytest.mark.parametrize("flag", ["sa1", "sa2", "nope"])
def test_challenge_flag_must_be_opponent(flag):
    assert validate("CHALLENGE", _ch(flag=flag), ctx("CHALLENGE")) == "INVALID_MESSAGE"


def test_challenge_as_team_b():
    c = ctx("CHALLENGE", me="b1", my_team="B")
    assert validate("CHALLENGE", _ch(target="sa1", flag="sa2"), c) is None
    assert validate("CHALLENGE", _ch(target="sb2", flag=None), c) == "NOT_YOUR_TURN"
    assert validate("CHALLENGE", _ch(target="sa1", flag="sb1"), c) == "INVALID_MESSAGE"


def test_answer_allowed_after_own_challenge():
    # 已挑戰過仍可回答對方的問題
    assert validate("ANSWER", valid_payload("ANSWER"), ctx("CHALLENGE", challenged=True)) is None


# ---------------- CHAT（只在 CHALLENGE／MARK） ----------------

@pytest.mark.parametrize("step", ["CHALLENGE", "MARK"])
def test_chat_rules(step):
    assert validate("CHAT", {"text": "x" * 200}, ctx(step)) is None
    assert validate("CHAT", {"text": "x" * 201}, ctx(step)) == "INVALID_MESSAGE"
    assert validate("CHAT", {"text": ""}, ctx(step)) == "INVALID_MESSAGE"
    assert validate("CHAT", {"text": "   "}, ctx(step)) == "INVALID_MESSAGE"


@pytest.mark.parametrize("step", ["BET", "EXPLAIN", "REPAIR", "SUMMARY", "AI_PENDING", "HUNT", "DAILY"])
def test_chat_wrong_step(step):
    assert validate("CHAT", {"text": "hi"}, ctx(step)) == "WRONG_STEP"


# ---------------- HUNT／DAILY（單人模式） ----------------

def test_hunt_and_recall_single_player_context():
    solo = dict(actors=["a1"], stone_teams={}, assigned_points=[], point_count=0)
    assert validate("HUNT", {"round": 2, "sentence_ids": [], "reason": None}, ctx("HUNT", **solo)) is None
    assert validate("RECALL", valid_payload("RECALL"), ctx("DAILY", **solo)) is None
    assert validate("RECALL_MARK", {"item_id": "d1", "verdict": "partial"}, ctx("DAILY", **solo)) is None


# ---------------- ValidationContext ----------------

def test_default_context_fields():
    c = ValidationContext(me="a1", my_team="A", step="BET", actors=["a1"])
    assert c.paused is False and c.connected is True
    assert c.hints_left == 2 and c.point_count == 0
    assert c.challenged is False
    assert validate("BET", {"concept_id": "c1", "bets": []}, c) is None


def test_v7_context_fields_removed():
    c = ValidationContext(me="a1", my_team="A", step="BET", actors=["a1"])
    for name in ("asked_own", "must_asked_on_opponent", "flags_moved"):
        assert not hasattr(c, name), name
