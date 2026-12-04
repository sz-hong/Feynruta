"""specs/naval.md §7–§8：海上砲戰的 Client 端（建立、轉送 SEA_*、合法性檢查、網頁）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from client.rules.validate import validate_naval

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WEB = Path(__file__).resolve().parents[1] / "web"
SHIP = {"x": 0.0, "z": 20.0, "heading": 0.0, "hp": 10, "max_hp": 10, "captain": "alice"}
START = {"me": "alice", "team": "A", "seed": 1, "arena": 45, "duration": 480, "remaining": 480, "range": 30, "arc": 40,
         "answer_sec": 30, "reload_sec": 3, "pack_title": "T", "concepts": [],
         "ships": {"A": SHIP, "B": dict(SHIP, z=-20.0, heading=3.14, captain="bob")},
         "crews": {"A": {"team": "A", "captain": "alice", "crew": []}, "B": {"team": "B", "captain": "bob", "crew": []}},
         "current": None, "loaded": None}
END = {"winner": "A", "reason": "sunk", "ships": {}, "leaderboard": [], "me": "alice", "team": "A", "xp": 0, "mistakes": [], "feedback": []}


@pytest.fixture
def win(qtbot):
    pytest.importorskip("PySide6")
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    return w


class FakeWs:
    def __init__(self):
        self.sent, self.fired = [], []

    def send(self, t, payload=None, cb=None):
        self.sent.append((t, payload, cb))
        return len(self.sent)

    def fire(self, t, payload=None):
        self.fired.append((t, payload))
        return True


def msg(t, payload):
    return {"type": t, "req_id": None, "payload": payload}


# ---------------------------------------------------------------------- 合法性檢查

@pytest.mark.parametrize("action,payload,sailing,ok", [
    ("SEA_HELM", {"take": True}, True, True),
    ("SEA_HELM", {"take": 1}, True, False),
    ("SEA_HELM", {"take": True}, False, False),
    ("SEA_DRAW", {"action": "fire"}, True, True),
    ("SEA_DRAW", {"action": "repair"}, True, True),
    ("SEA_DRAW", {"action": "shoot"}, True, False),
    ("SEA_CANCEL", {"qid": "q1"}, True, True),
    ("SEA_CANCEL", {}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 2, "answer": 0}, True, True),
    ("SEA_ANSWER", {"qid": "q1", "level": 0, "answer": 0}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": True, "answer": 0}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 2, "answer": "文字"}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 2, "answer": True}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 2, "answer": []}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 2, "answer": ["c0", None]}, True, False),
    ("SEA_ANSWER", {"qid": "q1", "level": 3, "answer": ["c1", "c0"]}, True, True),
    ("SEA_ANSWER", {"qid": "q1", "level": 1, "answer": {"sentence_id": "s2", "choice": 0}}, True, True),
    ("SEA_ANSWER", {"qid": "q1", "level": 1, "answer": {"choice": 0}}, True, False),
])
def test_validate_naval(action, payload, sailing, ok):
    assert (validate_naval(action, payload, sailing) is None) == ok


# ---------------------------------------------------------------------- 建立、轉送

def test_create_naval_room(win):
    win.ws = FakeWs()
    win.bridge.createRoom(json.dumps({"mode": "naval", "pack_id": "p", "concept_ids": ["a", "b", "c", "d"], "team_size": 2}))
    t, payload, _ = win.ws.sent[-1]
    assert t == "CREATE_ROOM" and payload == {"mode": "naval", "pack_id": "p", "concept_ids": ["a", "b", "c"], "team_size": 2}
    win.bridge.createRoom(json.dumps({"mode": "naval", "pack_id": "p", "team_size": 9}))
    assert win.ws.sent[-1][1]["team_size"] == 3                    # 超出範圍：用預設的 3 人
    win.bridge.createRoom(json.dumps({"mode": "naval", "pack_id": ""}))
    assert len(win.ws.sent) == 2 and win.bridge.sent[-1]["kind"] == "toast"


def test_naval_start_switches_screen_and_forwards(win):
    win._on_message(msg("LOBBY_STATUS", {"code": "N1", "mode": "naval", "creator": "alice", "teams": {"A": ["alice"], "B": ["bob"]},
                                         "capacity": 2, "missing": 0, "can_start": True}))
    assert win.screen == "room"
    win._on_message(msg("SEA_START", START))
    win._on_message(msg("SEA_SHIP", {"team": "B", "x": 1.0, "z": -19.0, "heading": 3.0}))
    win._on_message(msg("SEA_EVENT", {"kind": "shot", "team": "A", "user": "alice", "level": 2, "amount": 2, "volley": False,
                                      "hp": {"A": 10, "B": 8}}))
    assert win.screen == "naval"
    naval = [e for e in win.bridge.sent if e["kind"] == "naval"]
    assert [e["type"] for e in naval] == ["SEA_START", "SEA_SHIP", "SEA_EVENT"] and naval[0]["payload"] == START
    # 結算後重新載入畫面：重送開場與結算
    win._on_message(msg("SEA_END", END))
    win.bridge.sent.clear()
    win.push_all()
    assert [e["type"] for e in win.bridge.sent if e["kind"] == "naval"] == ["SEA_START", "SEA_END"]


def test_steer_only_while_sailing(win):
    win.ws = FakeWs()
    win.bridge.seaSteer(1.0, 2.0, 0.5)
    assert win.ws.fired == []
    win._on_message(msg("SEA_START", START))
    win.bridge.seaSteer(1.0, 2.0, 0.5)
    assert win.ws.fired == [("SEA_STEER", {"x": 1.0, "z": 2.0, "heading": 0.5})] and win.ws.sent == []
    win._on_message(msg("SEA_END", END))
    win.bridge.seaSteer(3.0, 2.0, 0.5)
    assert len(win.ws.fired) == 1                  # 結束後不再送船位


def test_naval_actions_validate_then_reply(win):
    win.ws = FakeWs()
    assert win.send("SEA_DRAW", {"action": "fire"})                # 還沒開始：擋下
    win._on_message(msg("SEA_START", START))
    assert win.send("SEA_ANSWER", {"qid": "q1", "level": 0, "answer": 1})
    assert win.send("SEA_DRAW", {"action": "fire"}) is None
    t, payload, cb = win.ws.sent[-1]
    assert t == "SEA_DRAW" and payload == {"action": "fire"}
    cb({"type": "RESULT", "payload": {"qid": "q1", "action": "fire", "question": {"type": "quiz"}, "seconds": 30}})
    ev = win.bridge.sent[-1]
    assert ev["kind"] == "reply" and ev["action"] == "SEA_DRAW" and ev["ok"] is True
    cb({"type": "ERROR", "payload": {"code": "BUSY"}})
    assert any(e["kind"] == "toast" and "裝填" in e["text"] for e in win.bridge.sent)
    assert win.send("SEA_HELM", {"take": False}) is None and win.ws.sent[-1][:2] == ("SEA_HELM", {"take": False})


def test_leave_room_clears_naval(win):
    win.ws = FakeWs()
    win._on_message(msg("SEA_START", START))
    win._leave_room()
    assert win.naval == {} and win.screen == "lobby"


# ---------------------------------------------------------------------- 網頁

def test_page_loads_naval_scripts_and_screen():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert index.index('src="js/mock_naval.js"') < index.index('src="js/mock.js"')
    assert index.index('src="js/screens/naval.js"') < index.index('src="js/main.js"')
    assert "race.js" not in index
    naval = (WEB / "js" / "screens" / "naval.js").read_text(encoding="utf-8")
    for name in ("SEA_HELM", "SEA_DRAW", "SEA_ANSWER", "SEA_CANCEL", "seaSteer", "SEA_START", "SEA_SHIP", "SEA_CREW",
                 "SEA_EVENT", "SEA_RESULT", "SEA_END", "APP.screens.naval"):
        assert name in naval
    main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    assert 'case "naval"' in main and "onNaval" in main
    lobby = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "砲戰海域" in lobby and 'mode: "naval"' in lobby
    bridge = (WEB / "js" / "bridge.js").read_text(encoding="utf-8")
    assert 'seaSteer: (x, z, heading) => call("seaSteer"' in bridge
    mock = (WEB / "js" / "mock.js").read_text(encoding="utf-8")
    assert "createMockNaval" in mock and "seaSteer" in mock
