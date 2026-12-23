"""W5b：登島目標帶狀態（w4-rulings W5-17：`landing_goal.state ∈ {landed, swapped, free}`，`free` 時目標欄位為 null）。
Client 只讀不推；重新載入（push_all）後「自由探索」仍在。shared 的 LandingGoal 還沒有 state 時，狀態另外檢查後補回。"""
from __future__ import annotations

import pytest

from client.tests.test_lab_app import FakeWs, on_island  # noqa: F401
from client.tests.test_w5_app import GOAL, exp_events, win  # noqa: F401

FREE = {"state": "free", "goal_id": None, "kind": None, "encounter_id": None, "zone": None, "template_id": None,
        "text": None, "from_card": None}


def goal_of(w):
    return (exp_events(w, "EXP_STATE")[-1]["private"] or {}).get("landing_goal")


@pytest.mark.parametrize("state", ["landed", "swapped"])
def test_w5_17_state_kept_with_goal(win, state):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": {**GOAL, "state": state}}}})
    assert goal_of(win) == {**GOAL, "state": state}


@pytest.mark.parametrize("free", [FREE, {"state": "free"}])
def test_w5_17_free_kept_and_replayed_on_reload(win, free):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": free}}})
    assert goal_of(win) == {"state": "free"}
    win.push_all()                                    # 重新載入畫面：同一份
    assert goal_of(win) == {"state": "free"}


@pytest.mark.parametrize("bad", [{**GOAL, "state": "bonus"}, {**FREE, "text": "假裝有新內容"}, {**FREE, "goal_id": "g-1"},
                                 {**GOAL, "state": "free"}, {"state": "landed"}])
def test_w5_17_inconsistent_state_dropped(win, bad):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": bad}}})
    assert goal_of(win) is None
