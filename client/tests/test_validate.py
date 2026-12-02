"""interfaces §3.1、§6.9：validate()；client-ui §3（FR-UI-4）。
v9：築橋對戰與速橋移除後，只剩抓冒牌句、每日一橋、真假大考驗的步驟檢查；島嶼探險見 test_expedition_client.py。"""
from __future__ import annotations

import pytest

from client.rules.validate import STEP_ACTIONS, ValidationContext, validate

ME = "a1"

EXPECTED_STEPS = {
    "HUNT": {"HUNT"},
    "DAILY": {"RECALL", "RECALL_MARK"},
    "FIB_WRITE": {"FIB_WRITE"},
    "FIB_VOTE": {"FIB_VOTE"},
    "SUMMARY": set(),
    "AI_PENDING": set(),
}
ALL_ACTIONS = sorted(set().union(*EXPECTED_STEPS.values()))
REMOVED_ACTIONS = ["ASK", "PLACE_FLAGS", "INTERLEAVE_ANSWER", "COMPARE",                    # v7
                   "BET", "SUBMIT_STONES", "USE_HINT", "CHALLENGE", "ANSWER", "CHAT",       # v9
                   "SELF_MARK", "DISPUTE", "APPEAL", "REPAIR"]

VALID = {
    "HUNT": {"round": 1, "sentence_ids": ["s2"], "reason": {"choice": 0, "text": None}},
    "RECALL": {"item_id": "d1", "text": "地軸傾斜造成季節。"},
    "RECALL_MARK": {"item_id": "d1", "verdict": "ok"},
    "FIB_WRITE": {"round": 1, "text": "地球離太陽近就是夏天"},
    "FIB_VOTE": {"round": 1, "option_id": "o2"},
}


def ctx(step, **kw):
    base = dict(me=ME, step=step, actors=["a1", "a2"])
    base.update(kw)
    return ValidationContext(**base)


def test_step_actions_table():
    assert STEP_ACTIONS == EXPECTED_STEPS


@pytest.mark.parametrize("step,action", [(s, a) for s, acts in EXPECTED_STEPS.items() for a in sorted(acts)])
def test_allowed_actions_are_valid(step, action):
    assert validate(action, dict(VALID[action]), ctx(step)) is None


@pytest.mark.parametrize("step,action", [(s, a) for s in EXPECTED_STEPS for a in ALL_ACTIONS if a not in EXPECTED_STEPS[s]])
def test_disallowed_actions_wrong_step(step, action):
    assert validate(action, dict(VALID[action]), ctx(step)) == "WRONG_STEP"


@pytest.mark.parametrize("action", REMOVED_ACTIONS)
@pytest.mark.parametrize("step", sorted(EXPECTED_STEPS))
def test_removed_actions_never_valid(step, action):
    assert validate(action, {}, ctx(step)) == "WRONG_STEP"


@pytest.mark.parametrize("step", ["BET", "EXPLAIN", "CHALLENGE", "MARK", "REPAIR"])
def test_removed_bridge_steps_allow_nothing(step):
    for action in ALL_ACTIONS + REMOVED_ACTIONS:
        assert validate(action, {}, ctx(step)) == "WRONG_STEP"


def test_no_step_is_wrong_step():
    assert validate("HUNT", dict(VALID["HUNT"]), ctx(None)) == "WRONG_STEP"


@pytest.mark.parametrize("step,action", [("HUNT", "HUNT"), ("DAILY", "RECALL"), ("FIB_WRITE", "FIB_WRITE"), ("FIB_VOTE", "FIB_VOTE")])
def test_not_actor(step, action):
    assert validate(action, dict(VALID[action]), ctx(step, actors=["a2"])) == "NOT_YOUR_TURN"


@pytest.mark.parametrize("kw", [{"paused": True}, {"connected": False}])
@pytest.mark.parametrize("step,action", [("HUNT", "HUNT"), ("FIB_VOTE", "FIB_VOTE")])
def test_paused_or_disconnected(step, action, kw):
    assert validate(action, dict(VALID[action]), ctx(step, **kw)) == "SESSION_PAUSED"


def test_default_context_fields():
    c = ValidationContext(me="x", step="HUNT", actors=["x"])
    assert (c.paused, c.connected) == (False, True)


def test_bridge_context_fields_removed():
    names = set(ValidationContext.__dataclass_fields__)
    assert names == {"me", "step", "actors", "paused", "connected"}
