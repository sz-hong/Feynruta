"""W5-17／AC-JNY-07 端對端：真的 Server（uvicorn＋port_cards）＋PySide6 Client。
玩 → 離島收到回港卡 → 接受 → 再登島但原任務不可行（第 3 區沒開）→ landing_goal.state == "free" →
畫面重新載入（push_all）與斷線重連後仍是同一個「自由探索」目標。§3.5 的下一步以假的 history_view 注入（G03 驗規則）。"""
from __future__ import annotations

import time

import pytest

from backend.tests.test_lab_port_card import SA, FakeHistory
from client.tests.test_e2e import _WINDOWS, PACK, _close_windows, _exp_events, _helpers, _login, _replies  # noqa: F401
from shared import protocol as SP

uvicorn = pytest.importorskip("uvicorn")


@pytest.fixture
def port_server(tmp_path):
    import threading

    from backend.config import Settings
    from backend.main import create_app
    from client.tests.test_e2e import _free_port

    port = _free_port()
    app = create_app(Settings(db_path=str(tmp_path / "e2e.db"), grace_sec=30, discuss_sec=30,
                              exp_ai_enabled=True, port_cards=True))
    hub = app.state.hub
    real = hub._load_learning_ctx

    async def ctx(user, pack_id):                      # 下一步：講〈太陽高度〉的 z2 村民（第 3 區，新島上沒開）
        out = await real(user, pack_id)
        out["history_view"] = FakeHistory({SA: ("next.try_yourself", "p2")})
        return out
    hub._load_learning_ctx = ctx
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)


def _cards(w):
    return [e["card"] for e in w.bridge.sent if e["kind"] == "port"]


def _goal(w):
    states = _exp_events(w, "EXP_STATE")
    return (states[-1].get("private") or {}).get("landing_goal") if states else "no EXP_STATE"


def test_w5_17_free_goal_from_real_server_survives_reload_and_reconnect(qapp, port_server):
    until, send = _helpers(qapp)
    a = _login(until, port_server, ("amy",))["amy"]
    a.start_expedition({"pack_id": PACK, "team_size": 1})
    until(lambda: a.screen == "explore" and "EXP_STATE" in a.exp)
    assert _goal(a) is None                            # 第一趟沒有目標
    time.sleep(0.06)
    a.exp_move(1.0, 2.0, 0.0)                          # 在島上玩
    send(a, "EXP_LOG", {})
    until(lambda: _replies(a, "EXP_LOG"))
    a._leave_room()
    until(lambda: a.screen == "lobby" and _cards(a))
    card = _cards(a)[-1]
    assert card["kind"] != "none" and card["target"]["concept_id"] == SA, card
    send(a, "EXP_PORT_CHOICE", {"card_id": card["card_id"], "action": "accept"})
    until(lambda: _replies(a, "EXP_PORT_CHOICE"))
    assert _replies(a, "EXP_PORT_CHOICE")[-1]["ok"], _replies(a, "EXP_PORT_CHOICE")[-1]

    a.bridge.sent.clear()
    a.start_expedition({"pack_id": PACK, "team_size": 1})                  # 再登島：第 3 區沒開 → 自由探索
    until(lambda: a.screen == "explore" and _exp_events(a, "EXP_STATE"))
    goal = _goal(a)
    assert goal and goal["state"] == "free", goal
    assert goal["encounter_id"] is None and goal["zone"] is None and goal["text"], goal
    assert SP.LandingGoal.model_validate(goal).model_dump(mode="json", exclude_unset=True) == goal

    a.bridge.sent.clear()
    a.push_all()                                       # 畫面重新載入：同一個目標
    assert _goal(a) == goal

    a.bridge.sent.clear()
    a.ws._sock.abort()                                 # 網路斷線（寬限期內）→ 自動重連 → Server 補快照
    until(lambda: _exp_events(a, "EXP_STATE") and a.state.connected, sec=20)
    assert _goal(a) == goal
