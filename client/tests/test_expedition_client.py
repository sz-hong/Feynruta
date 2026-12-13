"""specs/expedition.md §2、§11、§14：島嶼探險的 Client 端（建立、登島、轉送 EXP_*、合法性檢查）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from client.rules.validate import validate_expedition

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WEB = Path(__file__).resolve().parents[1] / "web"
WORLD = {"pack_id": "p", "title": "T", "zones": [], "encounters": [], "me": {"user": "alice", "x": 0, "z": 28, "heading": 0}}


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


# ---------------------------------------------------------------------- 合法性檢查

@pytest.mark.parametrize("action,payload,on,ok", [
    ("EXP_INTERACT", {"encounter_id": "z0-flower-0"}, True, True),
    ("EXP_INTERACT", {"encounter_id": "z0-flower-0"}, False, False),
    ("EXP_INTERACT", {}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 2, "answer": "地軸傾斜"}, True, True),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 0, "answer": "地軸傾斜"}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 4, "answer": 1}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": "   "}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": "字" * 161}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": 0}, True, True),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": ["c0", "c1", "c2"]}, True, True),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": []}, True, False),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": {"sentence_id": "s2", "choice": 0}}, True, True),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 1, "answer": {"choice": 0}}, True, False),
    ("EXP_USE_ITEM", {"item": "honey"}, True, True),
    ("EXP_USE_ITEM", {"item": "charm"}, True, False),
    ("EXP_LEAVE_ENCOUNTER", {}, True, True),
    ("EXP_LOG", {}, True, True),
    ("EXP_CHAT", {"text": "村民在左邊"}, True, True),
    ("EXP_CHAT", {"text": "   "}, True, False),
    ("EXP_CHAT", {"text": "字" * 101}, True, False),
    ("EXP_CHAT", {"text": "嗨"}, False, False),
    ("EXP_LOG", {}, False, False),
    # 互問（expedition §7）
    ("EXP_PEER_INVITE", {"user": "bob"}, True, True),
    ("EXP_PEER_INVITE", {"user": ""}, True, False),
    ("EXP_PEER_INVITE", {"user": "bob"}, False, False),
    ("EXP_PEER_REPLY", {"peer_id": "peer1", "accept": True}, True, True),
    ("EXP_PEER_REPLY", {"peer_id": "peer1"}, True, False),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "p1", "card": "why", "text": "為什麼會有季節？請說明"}, True, True),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "p1", "card": "compare", "text": "地軸傾斜和晝長有什麼不同？"}, True, True),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "p1", "card": "whatif", "text": "如果地軸不傾斜會怎樣？為什麼？"}, True, True),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "p1", "card": "why", "text": "太短"}, True, False),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "p1", "card": "must", "text": "為什麼會有季節？請說明"}, True, False),
    ("EXP_PEER_ASK", {"peer_id": "peer1", "point_id": "", "card": "why", "text": "為什麼會有季節？請說明"}, True, False),
    ("EXP_PEER_ANSWER", {"peer_id": "peer1", "level": 2, "text": "地軸傾斜"}, True, True),
    ("EXP_PEER_ANSWER", {"peer_id": "peer1", "level": 0, "text": "地軸傾斜"}, True, False),
    ("EXP_PEER_ANSWER", {"peer_id": "peer1", "level": 2, "text": " "}, True, False),
    ("EXP_PEER_GRADE", {"peer_id": "peer1", "verdict": "ok"}, True, True),
    ("EXP_PEER_GRADE", {"peer_id": "peer1", "verdict": "maybe"}, True, False),
    ("EXP_PEER_CANCEL", {"peer_id": "peer1"}, True, True),
    ("EXP_PEER_CANCEL", {}, True, False),
    # 村民的再講一次與反問（expedition §4.2）
    ("EXP_TALK", {"encounter_id": "z0-villager-0", "stage": "retell", "text": "地軸傾斜"}, True, True),
    ("EXP_TALK", {"encounter_id": "z0-villager-0", "stage": "followup", "skip": True}, True, True),
    ("EXP_TALK", {"encounter_id": "z0-villager-0", "stage": "followup", "text": " "}, True, False),
    ("EXP_TALK", {"encounter_id": "z0-villager-0", "stage": "talk", "text": "地軸傾斜"}, True, False),
    ("EXP_TALK", {"stage": "retell", "text": "地軸傾斜"}, True, False),
    ("EXP_TALK", {"encounter_id": "z0-villager-0", "stage": "retell", "text": "地軸傾斜"}, False, False),
    # 合作（expedition §4.1、§6.1）
    ("EXP_RALLY_START", {"encounter_id": "z0-cliff-0"}, True, True),
    ("EXP_RALLY_START", {}, True, False),
    ("EXP_JIGSAW_PLACE", {"encounter_id": "z0-cliff-0", "card_id": "c1", "slot": 2}, True, True),
    ("EXP_JIGSAW_PLACE", {"encounter_id": "z0-cliff-0", "card_id": "c1", "slot": -1}, True, True),
    ("EXP_JIGSAW_PLACE", {"encounter_id": "z0-cliff-0", "card_id": "c1", "slot": 12}, True, False),
    ("EXP_JIGSAW_PLACE", {"encounter_id": "z0-cliff-0", "card_id": "", "slot": 0}, True, False),
    ("EXP_JIGSAW_PLACE", {"encounter_id": "z0-cliff-0", "card_id": "c1", "slot": True}, True, False),
    ("EXP_JIGSAW_AGREE", {"encounter_id": "z0-cliff-0", "level": 3}, True, True),
    ("EXP_JIGSAW_AGREE", {"encounter_id": "z0-cliff-0", "level": 0}, True, False),
    ("EXP_JIGSAW_AGREE", {"encounter_id": "z0-cliff-0", "level": 3}, False, False),
])
def test_validate_expedition(action, payload, on, ok):
    assert (validate_expedition(action, payload, on) is None) is ok


# ---------------------------------------------------------------------- 建立、登島

def test_start_expedition_sends_create_room_without_room_screen(win):
    win.ws = FakeWs()
    win.bridge.expedition(json.dumps({"pack_id": "jh-science-seasons", "team_size": 9}))
    t, payload, cb = win.ws.sent[-1]
    assert t == "CREATE_ROOM" and payload == {"mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4,
                                              "fresh": False}
    cb({"type": "RESULT", "payload": {"code": "AB12"}})
    assert win.screen != "room"


def test_start_expedition_fresh_and_join_by_code(win):
    """開新的一局（清除存檔）；有 code 時以開新或接續的方式登上別人的探險島。"""
    win.ws = FakeWs()
    win.bridge.expedition(json.dumps({"pack_id": "jh-science-seasons", "team_size": 1, "fresh": True}))
    assert win.ws.sent[-1][1]["fresh"] is True
    win.bridge.expedition(json.dumps({"code": "AB12", "fresh": True}))
    assert win.ws.sent[-1][:2] == ("JOIN_ROOM", {"code": "AB12", "team": "A", "fresh": True})
    win.bridge.expedition(json.dumps({"code": "AB12", "fresh": "yes"}))      # 不是布林：當作接續
    assert win.ws.sent[-1][1]["fresh"] is False


def test_join_expedition_room_from_list_uses_team_a(win):
    win.ws = FakeWs()
    win.rooms = [{"code": "AB12", "mode": "expedition"}]
    win._join_room("AB12", "B")
    assert win.ws.sent[-1][:2] == ("JOIN_ROOM", {"code": "AB12", "team": "A"})


def test_join_by_code_reply_for_expedition_waits_for_world(win):
    win._lobby_reply({"type": "RESULT", "payload": {"room": {"code": "AB12", "mode": "expedition"}}})
    assert win.screen != "room"


# ---------------------------------------------------------------------- 轉送 EXP_*

def test_exp_world_switches_screen_and_forwards(win):
    win._on_message({"type": "EXP_WORLD", "req_id": None, "payload": WORLD})
    win._on_message({"type": "EXP_STATE", "req_id": None, "payload": {"hp": 10}})
    assert win.screen == "explore"
    exp = [e for e in win.bridge.sent if e["kind"] == "exp"]
    assert [e["type"] for e in exp] == ["EXP_WORLD", "EXP_STATE"] and exp[0]["payload"] == WORLD
    # 畫面重新載入（push_all）時重送最近的島與狀態
    win.bridge.sent.clear()
    win.push_all()
    assert [e["type"] for e in win.bridge.sent if e["kind"] == "exp"] == ["EXP_WORLD", "EXP_STATE"]


def test_lobby_messages_do_not_leave_explore_screen(win):
    win._on_message({"type": "EXP_WORLD", "req_id": None, "payload": WORLD})
    win._on_message({"type": "LOBBY_STATUS", "req_id": None, "payload": {"code": "AB12", "creator": "alice", "teams": {"A": ["alice"], "B": []},
                                                                       "capacity": 4, "missing": 0, "can_start": True}})
    assert win.screen == "explore"


def test_exp_move_is_fire_and_forget_only_on_island(win):
    win.ws = FakeWs()
    win.bridge.expMove(1.0, 2.0, 0.5)
    assert win.ws.fired == []                    # 還沒登島：不送
    win._on_message({"type": "EXP_WORLD", "req_id": None, "payload": WORLD})
    win.bridge.expMove(1.0, 2.0, 0.5)
    assert win.ws.fired == [("EXP_MOVE", {"x": 1.0, "z": 2.0, "heading": 0.5})] and win.ws.sent == []


def test_exp_actions_validate_then_reply(win):
    win.ws = FakeWs()
    assert win.send("EXP_INTERACT", {"encounter_id": "z0-flower-0"})   # 不在島上：擋下
    win._on_message({"type": "EXP_WORLD", "req_id": None, "payload": WORLD})
    assert win.send("EXP_ANSWER", {"encounter_id": "e", "level": 0, "answer": 1})
    assert win.send("EXP_INTERACT", {"encounter_id": "z0-flower-0"}) is None
    t, payload, cb = win.ws.sent[-1]
    assert t == "EXP_INTERACT"
    cb({"type": "RESULT", "payload": {"encounter": {"encounter_id": "z0-flower-0"}}})
    ev = win.bridge.sent[-1]
    assert ev["kind"] == "reply" and ev["action"] == "EXP_INTERACT" and ev["ok"] is True
    cb({"type": "ERROR", "payload": {"code": "TOO_FAR"}})
    assert win.bridge.sent[-1]["ok"] is False
    assert any(e["kind"] == "toast" and "太遠" in e["text"] for e in win.bridge.sent)


def test_leave_room_clears_island(win):
    win.ws = FakeWs()
    win._on_message({"type": "EXP_WORLD", "req_id": None, "payload": WORLD})
    win._leave_room()
    assert win.exp == {} and win.screen == "lobby"
    win.bridge.expMove(1.0, 2.0, 0.5)
    assert win.ws.fired == []


# ---------------------------------------------------------------------- 網頁

def test_page_loads_explore_scripts_and_screen():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert index.index('src="js/explore/island.js"') < index.index('src="js/screens/explore.js"') < index.index('src="js/main.js"')
    assert index.index('src="js/mock_expedition.js"') < index.index('src="js/mock_explore.js"') < index.index('src="js/mock.js"')
    explore = (WEB / "js" / "screens" / "explore.js").read_text(encoding="utf-8")
    for name in ("EXP_INTERACT", "EXP_ANSWER", "EXP_LEAVE_ENCOUNTER", "EXP_USE_ITEM", "expMove",
                 "EXP_PEER_INVITE", "EXP_PEER_REPLY", "EXP_PEER_ASK", "EXP_PEER_ANSWER", "EXP_PEER_GRADE", "EXP_PEER_CANCEL", "EXP_PEER", "EXP_LOG", "EXP_CHAT",
                 "EXP_RALLY_START", "EXP_JIGSAW_PLACE", "EXP_JIGSAW_AGREE", "EXP_RALLY", "EXP_BATTLE", "EXP_JIGSAW",
                 "EXP_WORLD", "EXP_STATE", "EXP_PLAYERS", "EXP_PLAYER_LEFT", "EXP_ENCOUNTER_UPDATE", "EXP_RESULT", "EXP_CLEAR"):
        assert name in explore
    main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    assert 'case "exp"' in main and "onExp" in main
    lobby = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "探險港" in lobby and "APP.api.expedition(" in lobby
    learning = (WEB / "js" / "screens" / "learning.js").read_text(encoding="utf-8")
    assert 'data.mode === "expedition"' in learning and "showExpeditionRecord" in learning


def test_mock_fixture_matches_server_world():
    """mock_expedition.js 由 client/tools/gen_mock_expedition.py 產生，島的配置要和 Server 一致。"""
    from backend.game.expedition.world import build_world
    from backend.packs.loader import load_packs

    text = (WEB / "js" / "mock_expedition.js").read_text(encoding="utf-8")
    data = json.loads(text[text.index("=") + 1:].strip().rstrip(";"))
    from backend.game.expedition.world import MAPS

    assert {d["world"]["map"]["map_id"] for d in data["worlds"]} == {m.map_id for m in MAPS}   # 每張地圖一座
    for d in data["worlds"]:
        pack = load_packs(str(Path(__file__).resolve().parents[2] / "content" / "packs"))[d["world"]["pack_id"]]
        assert d["world"] == build_world(pack, d["world"]["map"]["seed"]).public()
        assert set(d["encounters"]) == {e["encounter_id"] for e in d["world"]["encounters"]}
        refs = [i for e in d["encounters"].values() for i in (e.get("attempts") or []) + (e.get("rounds") or [])]
        assert refs and all(0 <= i < len(data["questions"]) for i in refs)


def test_talk_has_no_self_check():
    """講給村民聽由 AI 判定（AI 連不上時自動比對），不再讓玩家看答案卡自評。"""
    from shared.protocol import CLIENT_PAYLOADS
    explore = (WEB / "js" / "screens" / "explore.js").read_text(encoding="utf-8")
    mock = (WEB / "js" / "mock_explore.js").read_text(encoding="utf-8")
    assert "EXP_SELF_MARK" not in explore + mock and "selfMark" not in explore
    assert "🤖 AI 判定" in explore and "自動比對" in explore
    assert "EXP_SELF_MARK" not in CLIENT_PAYLOADS


def test_fib_join_retries_the_other_seat_when_full(win):
    """uxredesign R9：吹牛大會不分隊，猜的那格滿了就自動改坐另一格；兩格都滿才說酒館坐滿了。"""
    win.ws = FakeWs()
    toasts = []
    win.toast = lambda text, kind="info": toasts.append(text)
    win.rooms = [{"code": "FB12", "mode": "fib"}]
    win._join_room("FB12", "A")
    t, payload, cb = win.ws.sent[-1]
    assert (t, payload) == ("JOIN_ROOM", {"code": "FB12", "team": "A"})
    cb({"type": "ERROR", "payload": {"code": "TEAM_FULL"}})
    t, payload, cb = win.ws.sent[-1]
    assert payload == {"code": "FB12", "team": "B"} and not toasts
    cb({"type": "ERROR", "payload": {"code": "TEAM_FULL"}})
    assert len(win.ws.sent) == 2 and toasts and "坐滿" in toasts[-1] and "換另一邊" not in toasts[-1]


def test_peer_cards_match_the_protocol():
    """Client 能送的問題卡要和協定一樣多（G8 加了比較、如果）。"""
    from typing import get_args

    from client.rules.validate import PEER_CARDS
    from shared.protocol import ExpPeerAskPayload
    assert PEER_CARDS == set(get_args(ExpPeerAskPayload.model_fields["card"].annotation))
