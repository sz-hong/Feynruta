"""interfaces §3.3：GameBridge（Python ↔ 3D 畫面）與 GameState.to_dict()。"""
from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from client.state.game_state import GameState  # noqa: E402
from shared.protocol import server_message  # noqa: E402


def msg(t, p=None):
    return server_message(t, p or {})


# ======================================================================
# GameState.to_dict（純 Python）
# ======================================================================

def test_to_dict_is_json_serialisable_and_has_derived_fields():
    st = GameState("alice")
    st.apply(msg("GAME_START", {"concepts": [{"concept_id": "c1", "title": "季節", "point_count": 4}],
                                "teams": {"A": ["alice"], "B": ["bob"]}, "order": ["c1"]}))
    st.apply(msg("ASSIGNMENT", {"concept_id": "c1", "stage": "novice", "points": [{"point_id": "p1", "name": "地軸"}]}))
    st.apply(msg("STEP", {"concept_id": "c1", "step": "BET", "actors": ["alice", "bob"]}))
    st.note_sent("USE_HINT", {"point_id": "p1"})
    d = st.to_dict()
    text = json.dumps(d, ensure_ascii=False)          # 集合都已轉成串列
    assert "季節" in text
    assert d["my_team"] == "A" and d["step"] == "BET" and d["user"] == "alice"
    assert d["meta"]["stage"] == "novice"
    assert d["hints_left"] == 1 and d["hinted_points"] == ["p1"]
    assert isinstance(d["submitted_steps"], list)


def test_pause_payload_kept_until_resumed():
    st = GameState("alice")
    changed = st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    assert {"paused", "pause"} <= changed
    assert st.to_dict()["pause"] == {"user": "bob", "grace_sec": 60}
    st.apply(msg("SESSION_RESUMED"))
    assert st.to_dict()["pause"] is None and st.paused is False


# ======================================================================
# GameBridge（需要 PySide6）
# ======================================================================

@pytest.fixture
def win(qtbot):
    pytest.importorskip("PySide6")
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    events: list[dict] = []
    w.bridge.event.connect(lambda s: events.append(json.loads(s)))
    w.events = events
    return w


def test_ready_pushes_full_state(win):
    win.bridge.ready()
    ev = win.events[-1]
    assert ev["kind"] == "state" and ev["screen"] == "login" and "all" in ev["changed"]
    assert ev["conn"] == "disconnected" and ev["state"]["user"] is None


def test_send_returns_validation_error_text(win):
    """不合法的動作不送出，直接把白話原因回給畫面（課程 Client 4）。"""
    text = win.bridge.send("BET", json.dumps({"bets": []}))
    assert text and "BET" not in text            # 白話說明，不是錯誤碼
    win.state.connected = True
    win.state.apply(msg("STEP", {"concept_id": "c1", "step": "CHALLENGE", "actors": ["someone"]}))
    assert win.bridge.send("BET", "{}")         # 步驟不對


def test_send_valid_action_goes_to_websocket(win, monkeypatch):
    sent = []
    monkeypatch.setattr(win.ws, "send", lambda t, p=None, cb=None: sent.append((t, p)))
    win.state.user = "alice"
    win.state.connected = True
    win.state.apply(msg("GAME_START", {"concepts": [{"concept_id": "c1", "title": "x", "point_count": 4}],
                                       "teams": {"A": ["alice"], "B": ["bob"]}}))
    win.state.apply(msg("STEP", {"concept_id": "c1", "step": "CHALLENGE", "actors": ["alice", "bob"]}))
    assert win.bridge.send("CHAT", json.dumps({"text": "你好"})) == ""
    assert sent == [("CHAT", {"text": "你好"})]


def test_server_message_switches_screen_and_pushes_state(win):
    win.state.user = "alice"
    win._on_message(msg("LOBBY_STATUS", {"code": "K7Q2", "creator": "alice", "teams": {"A": ["alice"], "B": []},
                                         "capacity": 2, "missing": 1, "can_start": False, "ai_fill_slots": 0}))
    assert win.screen == "room"
    ev = win.events[-1]
    assert ev["screen"] == "room" and "lobby" in ev["changed"] and ev["state"]["lobby"]["missing"] == 1
    win._on_message(msg("STEP", {"concept_id": "c1", "step": "BET", "actors": ["alice"]}))
    assert win.screen == "game" and win.events[-1]["state"]["step"] == "BET"


def test_kicked_goes_back_to_login_with_notice(win):
    win.state.user = "alice"
    win.screen = "lobby"
    win._on_message(msg("KICKED"))
    kinds = [e["kind"] for e in win.events]
    assert "notice" in kinds and win.screen == "login"


def test_create_room_requires_one_to_three_concepts(win, monkeypatch):
    sent = []
    monkeypatch.setattr(win.ws, "send", lambda t, p=None, cb=None: sent.append(t))
    win.bridge.createRoom(json.dumps({"pack_id": "x", "concept_ids": []}))
    assert not sent and win.events[-1]["kind"] == "toast"
    win.bridge.createRoom(json.dumps({"pack_id": "x", "concept_ids": ["a"], "team_size": 1}))
    assert sent == ["CREATE_ROOM"]


def test_join_room_upper_cases_code(win, monkeypatch):
    sent = []
    monkeypatch.setattr(win.ws, "send", lambda t, p=None, cb=None: sent.append((t, p)))
    win.bridge.joinRoom(" k7q2 ", "B")
    assert sent == [("JOIN_ROOM", {"code": "K7Q2", "team": "B"})]


def test_show_screen_and_rules(win):
    win.bridge.showScreen("learning")
    assert win.screen == "learning"
    win.bridge.showScreen("game")               # 只能由 Server 狀態切到遊戲
    assert win.screen == "learning"
    assert "築橋" in win.bridge.rules()          # v8：規則卡（game-rules §1）


def test_connection_status_is_pushed(win):
    win._on_status("reconnecting")
    ev = win.events[-1]
    assert ev["conn"] == "reconnecting" and "conn" in ev["changed"]
    assert win.state.connected is False
