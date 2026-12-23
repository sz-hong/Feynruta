"""W5b：登島目標帶狀態（w4-rulings W5-17：`landing_goal.state ∈ {landed, swapped, free}`，`free` 時 encounter_id、zone 為 null）。
Client 只讀不推；重新載入（push_all）後「自由探索」仍在。"""
from __future__ import annotations

import pytest

from client.tests.test_lab_app import FakeWs, on_island  # noqa: F401
from client.tests.test_w5_app import GOAL, exp_events, win  # noqa: F401
from shared import protocol as SP

# Server 實際送的形狀（shared.protocol.LandingGoal；port.py _port_on_add）：encounter_id、zone 為 null，text 仍必填
FREE = {**GOAL, "state": "free", "encounter_id": None, "zone": None, "template_id": "port.free",
        "text": "這座島上沒有找到上次說好的任務，自由探索看看吧。"}


def goal_of(w):
    return (exp_events(w, "EXP_STATE")[-1]["private"] or {}).get("landing_goal")


@pytest.mark.parametrize("state", ["landed", "swapped"])
def test_w5_17_state_kept_with_goal(win, state):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": {**GOAL, "state": state}}}})
    assert goal_of(win) == {**GOAL, "state": state}


def test_w5_17_free_kept_and_replayed_on_reload(win):
    free = SP.LandingGoal.model_validate(FREE).model_dump(mode="json")      # 契約：與 Server 同一個模型
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": free}}})
    assert goal_of(win) == FREE
    win.push_all()                                    # 重新載入畫面：同一份
    assert goal_of(win) == FREE


@pytest.mark.parametrize("bad", [{**GOAL, "state": "bonus"}, {**FREE, "text": None}, {**FREE, "zone": 0}, {"state": "free"}, GOAL,
                                 {**GOAL, "state": "free"}, {"state": "landed"}])
def test_w5_17_inconsistent_state_dropped(win, bad):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": bad}}})
    assert goal_of(win) is None
