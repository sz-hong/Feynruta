"""冒煙測試（interfaces §3.3；client-ui §6；FR-UI-2）。"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from shared.protocol import ErrorCode  # noqa: E402


def test_main_window_shows_login(qtbot):
    from client.app import WEBENGINE, MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    assert win.screen == "login"
    if WEBENGINE:
        assert win.view is not None and win.view.url().fileName() == "index.html"


def test_error_text_team_full():
    from client.ui.common import error_text

    t = error_text("TEAM_FULL")
    assert isinstance(t, str) and t.strip() and t != "TEAM_FULL"


@pytest.mark.parametrize("code", [c.value for c in ErrorCode])
def test_error_text_all_codes(code):
    from client.ui.common import error_text

    t = error_text(code)
    assert isinstance(t, str) and t.strip() and t != code


# ======================================================================
# v8（interfaces §6.9）：各模式的遊戲畫面狀態、start_solo、規則卡
# ======================================================================

import json  # noqa: E402

from shared.protocol import server_message  # noqa: E402


def _msg(t, p=None):
    return server_message(t, p or {})


@pytest.fixture
def win(qtbot):
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    events: list[dict] = []
    w.bridge.event.connect(lambda s: events.append(json.loads(s)))
    w.events = events
    w.state.user = "alice"
    w.state.connected = True
    w.screen = "lobby"            # 單人模式由大廳直接開始
    return w


def _sent(win, monkeypatch):
    sent = []
    monkeypatch.setattr(win.ws, "send", lambda t, p=None, cb=None: sent.append((t, p)))
    return sent


MODE_FLOW = {
    "bridge": [
        ("GAME_START", {"mode": "bridge", "concepts": [{"concept_id": "c1", "title": "季節", "point_count": 3}],
                        "teams": {"A": ["alice"], "B": ["bob"]}}),
        ("ASSIGNMENT", {"concept_id": "c1", "stage": "novice", "bet_mode": "per_point", "sampled": None,
                        "primer": None, "points": [{"point_id": "p1", "name": "地軸"}]}),
        ("STEP", {"concept_id": "c1", "step": "CHALLENGE", "actors": ["alice", "bob"]}),
        ("STONES_REVEALED", {"bridges": {"A": [{"stone_id": "sa1", "kind": "text", "text": "甲", "chain": False}],
                                         "B": [{"stone_id": "sb1", "kind": "text", "text": "乙", "chain": False}]}}),
    ],
    "solo": [
        ("GAME_START", {"mode": "solo", "concepts": [{"concept_id": "c1", "title": "季節", "point_count": 3}],
                        "teams": {"A": ["alice"], "B": ["AI學徒B"]}}),
        ("ASSIGNMENT", {"concept_id": "c1", "stage": "expert", "bet_mode": "single", "sampled": None,
                        "primer": "短文", "points": [{"point_id": "p1", "name": None}]}),
        ("STEP", {"concept_id": "c1", "step": "BET", "actors": ["alice"]}),
    ],
    "hunt": [
        ("GAME_START", {"mode": "hunt", "concepts": [{"concept_id": "c1", "title": "季節", "point_count": 3}],
                        "teams": {"A": ["alice"], "B": []}}),
        ("STEP", {"concept_id": "c1", "step": "HUNT", "actors": ["alice"]}),
        ("HUNT_ROUND", {"round": 1, "total": 2, "concept_id": "c1", "difficulty": "normal",
                        "sentences": [{"sentence_id": "s1", "text": "對"}, {"sentence_id": "s2", "text": "錯"}],
                        "marked_sentence_id": None, "reason_choices": ["甲", "乙", "丙"]}),
        ("HUNT_RESULT", {"round": 1, "error_sentence_ids": ["s2"],
                         "corrections": [{"sentence_id": "s2", "correct": "正確"}], "correct_choice": 1,
                         "points": 2}),
    ],
    "daily": [
        ("GAME_START", {"mode": "daily", "concepts": [], "teams": {"A": ["alice"], "B": []}}),
        ("STEP", {"concept_id": None, "step": "DAILY", "actors": ["alice"]}),
        ("DAILY_ITEMS", {"items": [{"item_id": "d1", "kind": "concept", "concept_id": "c1", "point_id": "p1",
                                    "prompt": "用 1–2 句講清楚「地軸」。"}]}),
        ("RECALL_CHECK", {"item_id": "d1", "answer": {"name": "地軸", "content": "內容", "source": "課本"}}),
        ("RECALL_RESULT", {"item_id": "d1", "verdict": "ok", "correction": None, "points": 2}),
    ],
}


@pytest.mark.parametrize("mode", sorted(MODE_FLOW))
def test_game_screen_state_for_each_mode(win, mode):
    for t, p in MODE_FLOW[mode]:
        win._on_message(_msg(t, p))
    assert win.screen == "game"
    ev = [e for e in win.events if e["kind"] == "state"][-1]
    assert ev["screen"] == "game" and ev["state"]["mode"] == mode
    win.bridge.ready()                                   # 整頁重新整理：送一次完整狀態
    full = [e for e in win.events if e["kind"] == "state"][-1]
    st = full["state"]
    assert st["mode"] == mode
    json.dumps(st, ensure_ascii=False)
    if mode == "hunt":
        assert st["hunt_round"]["round"] == 1
        assert len(st["hunt_results"]) == 1
    if mode == "daily":
        items = st["daily_items"]["items"] if isinstance(st["daily_items"], dict) else st["daily_items"]
        assert [it["item_id"] for it in items] == ["d1"]
        assert list(st["daily_results"]) == ["d1"]
        # spec: 未規定 RECALL_RESULT 後是否保留 recall_checks；只檢查是 dict
        assert isinstance(st["recall_checks"], dict)
    if mode in ("bridge", "solo"):
        assert st["challenged"] is False


def test_hunt_and_recall_actions_go_to_websocket(win, monkeypatch):
    sent = _sent(win, monkeypatch)
    for t, p in MODE_FLOW["hunt"][:3]:
        win._on_message(_msg(t, p))
    hunt = {"round": 1, "sentence_ids": ["s2"], "reason": {"choice": 1, "text": None}}
    assert win.bridge.send("HUNT", json.dumps(hunt)) == ""
    assert sent[-1] == ("HUNT", hunt)
    # 每日一橋
    for t, p in MODE_FLOW["daily"][:3]:
        win._on_message(_msg(t, p))
    rec = {"item_id": "d1", "text": "地軸傾斜造成季節。"}
    assert win.bridge.send("RECALL", json.dumps(rec)) == ""
    assert sent[-1] == ("RECALL", rec)
    # 不在 HUNT 步驟 → 白話錯誤，不送出
    n = len(sent)
    assert win.bridge.send("HUNT", json.dumps(hunt))
    assert len(sent) == n


def test_challenge_then_challenged_blocks_second(win, monkeypatch):
    sent = _sent(win, monkeypatch)
    for t, p in MODE_FLOW["bridge"]:
        win._on_message(_msg(t, p))
    ch = {"concept_id": "c1", "target_stone_id": "sb1", "card": "why", "text": "為什麼這句是對的呢？",
          "flag_stone_id": None}
    assert win.bridge.send("CHALLENGE", json.dumps(ch)) == ""
    assert sent[-1][0] == "CHALLENGE"
    # spec: 「本人 CHALLENGE 成功後為真」——Server 的 RESULT 由 MainWindow 交給 GameState（note_sent）；
    # 這裡直接模擬成功後的狀態
    win.state.note_sent("CHALLENGE", ch)
    n = len(sent)
    assert win.bridge.send("CHALLENGE", json.dumps(ch))  # ALREADY_SUBMITTED 的白話說明
    assert len(sent) == n


@pytest.mark.parametrize("payload", [
    {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]},
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1", "c2"], "difficulty": "hard"},
    {"mode": "daily", "pack_id": "test-pack"},
])
def test_start_solo_accepts_single_player_modes(win, monkeypatch, payload):
    sent = _sent(win, monkeypatch)
    win.start_solo(dict(payload))
    assert [t for t, _ in sent] == ["CREATE_ROOM"]
    out = sent[0][1]
    assert out["mode"] == payload["mode"] and out["pack_id"] == "test-pack"
    if payload["mode"] == "hunt":
        assert out["difficulty"] == "hard" and out["concept_ids"] == ["c1", "c2"]


@pytest.mark.parametrize("payload", [
    {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]},
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"], "difficulty": "easy"},
    {"mode": "daily", "pack_id": "test-pack"},
])
def test_bridge_solo_slot_accepts_single_player_modes(win, monkeypatch, payload):
    sent = _sent(win, monkeypatch)
    win.bridge.solo(json.dumps(payload))
    assert [t for t, _ in sent] == ["CREATE_ROOM"]
    assert sent[0][1]["mode"] == payload["mode"]


def test_rules_has_three_mode_cards(win):
    text = win.bridge.rules()
    assert isinstance(text, str)
    for want in ("築橋", "抓冒牌句", "每日一橋"):
        assert want in text, want
    # game-rules v8 §1 的關鍵句
    assert "挑戰" in text and "揭曉" in text and "修復" in text
    assert "🟩" in text
