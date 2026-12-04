"""specs/race.md §7–§8：寶藏競速島的 Client 端（建立、轉送 RACE_*、合法性檢查、網頁）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from client.rules.validate import validate_race

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WEB = Path(__file__).resolve().parents[1] / "web"
START = {"me": "alice", "seed": 1, "radius": 26, "duration": 600, "remaining": 600, "reach": 3, "answer_sec": 30,
         "pack_title": "T", "concepts": [], "players": [{"user": "alice", "x": 4, "z": 0, "heading": 0, "score": 0, "chests": 0, "online": True}],
         "chests": [], "current": None}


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

@pytest.mark.parametrize("action,payload,racing,ok", [
    ("RACE_OPEN", {"chest_id": "k1"}, True, True),
    ("RACE_OPEN", {"chest_id": "k1"}, False, False),
    ("RACE_OPEN", {}, True, False),
    ("RACE_CLOSE", {"chest_id": "k1"}, True, True),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 2, "answer": 0}, True, True),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 0, "answer": 0}, True, False),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 2, "answer": "文字"}, True, False),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 2, "answer": True}, True, False),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 2, "answer": []}, True, False),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 2, "answer": ["c0", None]}, True, False),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 3, "answer": ["c1", "c0"]}, True, True),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 1, "answer": {"sentence_id": "s2", "choice": 0}}, True, True),
    ("RACE_ANSWER", {"chest_id": "k1", "level": 1, "answer": {"choice": 0}}, True, False),
])
def test_validate_race(action, payload, racing, ok):
    assert (validate_race(action, payload, racing) is None) == ok


# ---------------------------------------------------------------------- 建立、轉送

def test_create_race_room(win):
    win.ws = FakeWs()
    win.bridge.createRoom(json.dumps({"mode": "race", "pack_id": "p", "concept_ids": ["a", "b", "c", "d"], "team_size": 9}))
    t, payload, _ = win.ws.sent[-1]
    assert t == "CREATE_ROOM" and payload == {"mode": "race", "pack_id": "p", "concept_ids": ["a", "b", "c"]}
    win.bridge.createRoom(json.dumps({"mode": "race", "pack_id": ""}))
    assert len(win.ws.sent) == 1 and win.bridge.sent[-1]["kind"] == "toast"


def test_race_start_switches_screen_and_forwards(win):
    win._on_message(msg("LOBBY_STATUS", {"code": "R1", "mode": "race", "creator": "alice", "teams": {"A": ["alice", "bob"], "B": []},
                                         "capacity": 6, "missing": 0, "can_start": True}))
    assert win.screen == "room"
    win._on_message(msg("RACE_START", START))
    win._on_message(msg("RACE_SCORES", {"players": START["players"]}))
    assert win.screen == "race"
    race = [e for e in win.bridge.sent if e["kind"] == "race"]
    assert [e["type"] for e in race] == ["RACE_START", "RACE_SCORES"] and race[0]["payload"] == START
    # 結算後重新載入畫面：重送開場與結算
    win._on_message(msg("RACE_END", {"leaderboard": [], "me": "alice", "xp": 0, "mistakes": [], "feedback": []}))
    win.bridge.sent.clear()
    win.push_all()
    assert [e["type"] for e in win.bridge.sent if e["kind"] == "race"] == ["RACE_START", "RACE_END"]


def test_race_move_only_while_racing(win):
    win.ws = FakeWs()
    win.bridge.raceMove(1.0, 2.0, 0.5)
    assert win.ws.fired == []
    win._on_message(msg("RACE_START", START))
    win.bridge.raceMove(1.0, 2.0, 0.5)
    assert win.ws.fired == [("RACE_MOVE", {"x": 1.0, "z": 2.0, "heading": 0.5})] and win.ws.sent == []
    win._on_message(msg("RACE_END", {"leaderboard": [], "me": "alice", "xp": 0, "mistakes": [], "feedback": []}))
    win.bridge.raceMove(3.0, 2.0, 0.5)
    assert len(win.ws.fired) == 1                  # 結束後不再送位置


def test_race_actions_validate_then_reply(win):
    win.ws = FakeWs()
    assert win.send("RACE_OPEN", {"chest_id": "k1"})              # 還沒開始：擋下
    win._on_message(msg("RACE_START", START))
    assert win.send("RACE_ANSWER", {"chest_id": "k1", "level": 0, "answer": 1})
    assert win.send("RACE_OPEN", {"chest_id": "k1"}) is None
    t, payload, cb = win.ws.sent[-1]
    assert t == "RACE_OPEN" and payload == {"chest_id": "k1"}
    cb({"type": "RESULT", "payload": {"chest_id": "k1", "question": {"type": "quiz"}}})
    ev = win.bridge.sent[-1]
    assert ev["kind"] == "reply" and ev["action"] == "RACE_OPEN" and ev["ok"] is True
    cb({"type": "ERROR", "payload": {"code": "LOCKED"}})
    assert any(e["kind"] == "toast" and "答過" in e["text"] for e in win.bridge.sent)


def test_leave_room_clears_race(win):
    win.ws = FakeWs()
    win._on_message(msg("RACE_START", START))
    win._leave_room()
    assert win.race == {} and win.screen == "lobby"


# ---------------------------------------------------------------------- 網頁

def test_page_loads_race_scripts_and_screen():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert index.index('src="js/mock_race.js"') < index.index('src="js/mock.js"')
    assert index.index('src="js/screens/race.js"') < index.index('src="js/main.js"')
    race = (WEB / "js" / "screens" / "race.js").read_text(encoding="utf-8")
    for name in ("RACE_OPEN", "RACE_ANSWER", "RACE_CLOSE", "raceMove", "RACE_START", "RACE_POS", "RACE_CHEST", "RACE_CHEST_GONE",
                 "RACE_RESULT", "RACE_SCORES", "RACE_END", "APP.screens.race"):
        assert name in race
    main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    assert 'case "race"' in main and "onRace" in main
    lobby = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "寶藏島" in lobby and 'mode: "race"' in lobby
    bridge = (WEB / "js" / "bridge.js").read_text(encoding="utf-8")
    assert 'raceMove: (x, z, heading) => call("raceMove"' in bridge
