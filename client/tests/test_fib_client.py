"""interfaces §7.4：真假大考驗的 Client（validate、GameState、規則卡、網頁腳本）；game-rules v8 §1。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from client.rules.validate import ValidationContext, validate
from client.state.game_state import GameState
from client.tests.test_validate import ALL_ACTIONS, VALID
from shared.protocol import server_message

WEB = Path(__file__).resolve().parents[1] / "web"

FIB_STEPS = {"FIB_WRITE": "FIB_WRITE", "FIB_VOTE": "FIB_VOTE"}
FIB_VALID = {
    "FIB_WRITE": {"round": 1, "text": "月亮其實會自己發光"},
    "FIB_VOTE": {"round": 1, "option_id": "o2"},
}


def fctx(step, **kw):
    base = dict(me="a1", step=step, actors=["a1", "a2", "b1"])
    base.update(kw)
    return ValidationContext(**base)


def msg(t, p=None):
    return server_message(t, p or {})


# ======================================================================
# validate
# ======================================================================

@pytest.mark.parametrize("step", list(FIB_STEPS))
def test_fib_action_allowed_in_its_step(step):
    action = FIB_STEPS[step]
    assert validate(action, dict(FIB_VALID[action]), fctx(step)) is None


def test_fib_actions_wrong_step_cross():
    assert validate("FIB_VOTE", dict(FIB_VALID["FIB_VOTE"]), fctx("FIB_WRITE")) == "WRONG_STEP"
    assert validate("FIB_WRITE", dict(FIB_VALID["FIB_WRITE"]), fctx("FIB_VOTE")) == "WRONG_STEP"


@pytest.mark.parametrize("step", ["DAILY", "SUMMARY", "AI_PENDING"])
@pytest.mark.parametrize("action", ["FIB_WRITE", "FIB_VOTE"])
def test_fib_actions_wrong_in_other_steps(step, action):
    assert validate(action, dict(FIB_VALID[action]), fctx(step)) == "WRONG_STEP"


@pytest.mark.parametrize("step", list(FIB_STEPS))
@pytest.mark.parametrize("action", [a for a in ALL_ACTIONS if not a.startswith("FIB_")])
def test_other_actions_wrong_in_fib_steps(step, action):
    assert validate(action, dict(VALID[action]), fctx(step)) == "WRONG_STEP"


@pytest.mark.parametrize("step", list(FIB_STEPS))
def test_fib_paused(step):
    action = FIB_STEPS[step]
    assert validate(action, dict(FIB_VALID[action]), fctx(step, paused=True)) == "SESSION_PAUSED"
    assert validate(action, dict(FIB_VALID[action]), fctx(step, connected=False)) == "SESSION_PAUSED"


# ======================================================================
# GameState
# ======================================================================

@pytest.fixture
def st():
    s = GameState()
    s.user = "alice"
    return s


TEAMS = {"A": ["alice", "carol"], "B": ["bob"]}
ROUND1 = {"round": 1, "total": 3, "concept_id": "c1", "point_id": "p2", "prompt": "關於「地軸」，哪一個說法是對的？"}
OPTIONS1 = {"round": 1, "options": [{"option_id": "o1", "text": "甲說法", "mine": False},
                                    {"option_id": "o2", "text": "乙說法", "mine": True},
                                    {"option_id": "o3", "text": "真的說法", "mine": False}]}
RESULT1 = {"round": 1, "truth_option_id": "o3",
           "options": [{"option_id": "o1", "text": "甲說法", "is_truth": False, "votes": 0},
                       {"option_id": "o2", "text": "乙說法", "is_truth": False, "votes": 1},
                       {"option_id": "o3", "text": "真的說法", "is_truth": True, "votes": 2}],
           "correction": {"name": "地軸", "content": "真的說法", "source": "課本 p.1"},
           "my_vote": "o3", "fooled": 1, "points": 3}


def _opts(v):
    # spec: §7.4 只寫「fib_options（FIB_OPTIONS）」；接受存整個 payload 或只存 options 串列
    return v["options"] if isinstance(v, dict) else v


def fib_started(st):
    st.apply(msg("GAME_START", {"mode": "fib", "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": TEAMS}))
    st.apply(msg("STEP", {"step": "FIB_WRITE", "concept_id": "c1", "actors": ["alice", "bob", "carol"]}))
    return st


def test_initial_fib_fields(st):
    assert st.fib_round is None
    assert not st.fib_options
    assert st.fib_results == {}


def test_mode_fib(st):
    fib_started(st)
    assert st.mode == "fib"


def test_fib_round_options_results(st):
    fib_started(st)
    changed = st.apply(msg("FIB_ROUND", ROUND1))
    assert "fib_round" in changed
    assert st.fib_round == ROUND1
    st.apply(msg("STEP", {"step": "FIB_VOTE", "concept_id": "c1", "actors": ["alice", "bob", "carol"]}))
    changed = st.apply(msg("FIB_OPTIONS", OPTIONS1))
    assert "fib_options" in changed
    assert [o["option_id"] for o in _opts(st.fib_options)] == ["o1", "o2", "o3"]
    assert [o["mine"] for o in _opts(st.fib_options)] == [False, True, False]
    changed = st.apply(msg("FIB_RESULT", RESULT1))
    assert "fib_results" in changed
    assert st.fib_results == {1: RESULT1}
    r2 = dict(ROUND1, round=2, point_id="p1")
    st.apply(msg("FIB_ROUND", r2))
    assert st.fib_round["round"] == 2
    res2 = dict(RESULT1, round=2, points=0, my_vote="o1", fooled=0)
    st.apply(msg("FIB_RESULT", res2))
    assert st.fib_results == {1: RESULT1, 2: res2}         # 保留前面各輪的結果


def test_validation_context_in_fib_steps(st):
    fib_started(st)
    st.apply(msg("FIB_ROUND", ROUND1))
    ctx = st.to_validation_context()
    assert validate("FIB_WRITE", {"round": 1, "text": "月亮其實會自己發光"}, ctx) is None
    assert validate("FIB_VOTE", {"round": 1, "option_id": "o1"}, ctx) == "WRONG_STEP"
    st.apply(msg("STEP", {"step": "FIB_VOTE", "concept_id": "c1", "actors": ["alice", "bob", "carol"]}))
    st.apply(msg("FIB_OPTIONS", OPTIONS1))
    ctx = st.to_validation_context()
    assert validate("FIB_VOTE", {"round": 1, "option_id": "o1"}, ctx) is None


def test_to_dict_has_fib_fields(st):
    fib_started(st)
    st.apply(msg("FIB_ROUND", ROUND1))
    st.apply(msg("FIB_OPTIONS", OPTIONS1))
    st.apply(msg("FIB_RESULT", RESULT1))
    d = st.to_dict()
    json.dumps(d, ensure_ascii=False)
    for key in ("fib_round", "fib_options", "fib_results"):
        assert key in d, key
    assert d["mode"] == "fib"
    assert d["fib_round"]["round"] == 1
    assert [o["option_id"] for o in _opts(d["fib_options"])] == ["o1", "o2", "o3"]
    assert d["fib_results"] == {"1": RESULT1}            # 鍵轉成字串
    assert all(isinstance(k, str) for k in d["fib_results"])


def test_to_dict_fib_fields_initial(st):
    d = st.to_dict()
    json.dumps(d, ensure_ascii=False)
    assert d["fib_round"] is None
    assert d["fib_results"] == {}
    assert "fib_options" in d


# ======================================================================
# 規則卡（GameBridge.rules()）
# ======================================================================

@pytest.fixture
def win(qtbot):
    pytest.importorskip("PySide6")
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    return w


def test_rules_has_fib_card(win):
    text = win.bridge.rules()
    assert isinstance(text, str)
    assert "真假大考驗" in text and "海盜酒館吹牛大會" in text
    for want in ("島嶼探險", "每日一橋"):
        assert want in text, want
    # game-rules §5.5 真假大考驗的關鍵句（v10 換成海盜酒館的包裝，計分不變）
    assert "押中航海日誌" in text and "+2" in text
    assert "騙到" in text
    assert "出處" in text


# ======================================================================
# 網頁腳本（只讀文字）
# ======================================================================

def _read(rel):
    p = WEB / rel
    assert p.exists(), rel
    return p.read_text(encoding="utf-8")


def test_game_js_handles_fib():
    src = _read("js/screens/game.js")
    for want in ("FIB_WRITE", "FIB_VOTE", "fib"):
        assert want in src, want
    assert "fib_round" in src or "FIB_ROUND" in src
    assert "fib_options" in src or "FIB_OPTIONS" in src
    assert "fib_results" in src or "FIB_RESULT" in src


def test_lobby_js_has_fib_entry():
    src = _read("js/screens/lobby.js")
    assert "fib" in src
    assert "真假大考驗" in src


def test_mock_supports_fib():
    # spec: §7.4「?mock&mode=fib 可預覽」
    src = _read("js/mock.js")
    assert "fib" in src
    assert "fib_round" in src or "FIB_ROUND" in src


def test_fib_is_packaged_as_pirate_tavern():
    """v10：真假大考驗換成「海盜酒館吹牛大會」的包裝（規則與計分不變，game-rules §5.5）。"""
    web = Path(__file__).resolve().parents[1] / "web"
    lobby = (web / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    game = (web / "js" / "screens" / "game.js").read_text(encoding="utf-8")
    models = (web / "models.js").read_text(encoding="utf-8")
    assert "🍺 海盜酒館" in lobby and "假面島" not in lobby and "F.createTavern(" in lobby
    for want in ("航海日誌", "押下金幣", "冒險傳說", "tav-truth", "tav-busted", "coin-drop"):
        assert want in game, want
    assert "function createTavern(" in models and "createTavern," in models
    # 送出的仍是原本的協定動作
    assert 'send("FIB_WRITE"' in game and 'send("FIB_VOTE"' in game


# ======================================================================
# v11：AI 船長補位與酒館室內
# ======================================================================

def test_create_room_passes_ai_fill(win, monkeypatch):
    sent = []
    monkeypatch.setattr(win.ws, "send", lambda t, p=None, cb=None: sent.append(p))
    win.bridge.createRoom(json.dumps({"mode": "fib", "pack_id": "x", "concept_ids": ["a"], "team_size": 2, "ai_fill": False}))
    win.bridge.createRoom(json.dumps({"mode": "fib", "pack_id": "x", "concept_ids": ["a"], "team_size": 2, "ai_fill": "yes"}))
    assert sent[0]["ai_fill"] is False
    assert "ai_fill" not in sent[1]                 # 不是布林值就不送，由 Server 預設補位


def test_game_state_keeps_bots(st):
    st.apply(msg("GAME_START", {"mode": "fib", "concepts": [], "teams": {"A": ["a1", "獨眼傑克"], "B": []},
                                "bots": ["獨眼傑克"]}))
    assert st.bots == ["獨眼傑克"] and st.to_dict()["bots"] == ["獨眼傑克"]
    st.apply(msg("SESSION_SYNC", {"mode": "fib", "step": "FIB_WRITE", "teams": {"A": ["a1"], "B": []}, "bots": []}))
    assert st.bots == []


def test_tavern_interior_and_ai_pirates_in_web():
    room = _read("js/screens/room.js")
    game = _read("js/screens/game.js")
    lobby = _read("js/screens/lobby.js")
    models = _read("models.js")
    world = _read("js/world.js")
    mock = _read("js/mock.js")
    assert "function createTavernInterior(" in models and "createTavernInterior," in models
    assert 'hat === "pirate"' in models
    assert "createTavernInterior(" in room and "APP.enterTavern" in room and "setIndoor" in world
    assert "setIndoor(false)" in room and "setIndoor(false)" in game
    assert "ai_fill" in lobby and "AI 船長" in lobby
    assert "ai_authors" in game and "ranking" in game
    assert "BOT_NAMES" in mock and "ai_authors" in mock
