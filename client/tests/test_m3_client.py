"""interfaces §5.7、§6.9：GameState.learning_update、validate() 的 single_bet（熟練）、學習歷程畫面、大廳入口（v8）。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from client.rules.validate import ValidationContext, validate  # noqa: E402
from client.state.game_state import GameState  # noqa: E402
from shared.protocol import server_message  # noqa: E402

UPDATE = {"xp_awarded": [{"reason": "review", "amount": 4}],
          "new_badges": [{"code": "flipper", "name": "錯題翻轉", "tier": "bronze"}],
          "lesson_added": 1,
          "stage_changes": [{"pack_id": "test-pack", "chapter_id": "ch1", "from": "novice", "to": "expert"}]}


def raw(t, p=None):
    return {"type": t, "req_id": None, "payload": p or {}}


# ======================================================================
# protocol / GameState
# ======================================================================

def test_learning_update_is_server_type():
    m = server_message("LEARNING_UPDATE", UPDATE)
    assert m["type"] == "LEARNING_UPDATE" and m["payload"] == UPDATE


def test_learning_update_initially_none():
    assert GameState().learning_update is None


def test_learning_update_applied():
    st = GameState()
    st.user = "alice"
    changed = st.apply(raw("LEARNING_UPDATE", UPDATE))
    assert "learning_update" in changed
    assert st.learning_update == UPDATE


def test_single_bet_context_from_assignment():
    st = GameState()
    st.user = "alice"
    st.apply(raw("GAME_START", {"mode": "solo", "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": {"A": ["alice"], "B": ["AI學徒B"]}}))
    st.apply(raw("ASSIGNMENT", {"concept_id": "c1", "stage": "expert", "bet_mode": "single", "sampled": None,
                                "primer": None,
                                "points": [{"point_id": "p1", "name": None}, {"point_id": "p2", "name": None},
                                           {"point_id": "p3", "name": None}]}))
    st.apply(raw("STEP", {"step": "BET", "concept_id": "c1", "actors": ["alice"]}))
    ctx = st.to_validation_context()
    assert ctx.single_bet is True
    ok = {"concept_id": "c1", "bets": [{"point_id": "*", "level": 2}]}
    assert validate("BET", ok, ctx) is None


def test_per_point_context_from_assignment():
    st = GameState()
    st.user = "alice"
    st.apply(raw("ASSIGNMENT", {"concept_id": "c1", "stage": "novice", "bet_mode": "per_point", "sampled": None,
                                "primer": None, "points": [{"point_id": "p1", "name": "一"}]}))
    st.apply(raw("STEP", {"step": "BET", "concept_id": "c1", "actors": ["alice"]}))
    assert st.to_validation_context().single_bet is False


# ======================================================================
# validate: single_bet
# ======================================================================

def ctx(single_bet, step="BET", **kw):
    base = dict(me="a1", my_team="A", step=step, actors=["a1"], assigned_points=["p1", "p2", "p3"],
                point_count=3, submitted_steps=set(), hints_left=2, hinted_points=set(), stone_teams={},
                challenged=False, single_bet=single_bet)
    base.update(kw)
    return ValidationContext(**base)


def bet(bets):
    # v8：BET 不再有 stage（沒有再押）
    return {"concept_id": "c1", "bets": bets}


def test_single_bet_default_false():
    c = ValidationContext(me="a1", my_team="A", step="BET", actors=["a1"])
    assert c.single_bet is False


@pytest.mark.parametrize("level", [1, 2, 3])
def test_single_bet_star_ok(level):
    assert validate("BET", bet([{"point_id": "*", "level": level}]), ctx(True)) is None
    # v8：沒有 REBET 步驟
    assert validate("BET", bet([{"point_id": "*", "level": level}]), ctx(True, step="REBET")) == "WRONG_STEP"


@pytest.mark.parametrize("bets", [
    [],
    [{"point_id": "*", "level": 2}, {"point_id": "*", "level": 2}],
    [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 2}, {"point_id": "p3", "level": 2}],
    [{"point_id": "p1", "level": 2}],
    [{"point_id": "*", "level": 2}, {"point_id": "p1", "level": 2}],
    [{"point_id": "*", "level": 0}],
    [{"point_id": "*", "level": 4}],
])
def test_single_bet_invalid(bets):
    assert validate("BET", bet(bets), ctx(True)) == "INVALID_MESSAGE"


def test_per_point_rejects_star():
    assert validate("BET", bet([{"point_id": "*", "level": 2}]), ctx(False)) == "INVALID_MESSAGE"
    full = [{"point_id": p, "level": 2} for p in ("p1", "p2", "p3")]
    assert validate("BET", bet(full), ctx(False)) is None


def test_single_bet_still_checks_step_and_actor():
    good = bet([{"point_id": "*", "level": 2}])
    assert validate("BET", good, ctx(True, step="EXPLAIN")) == "WRONG_STEP"
    assert validate("BET", good, ctx(True, actors=["b1"])) == "NOT_YOUR_TURN"
    assert validate("BET", good, ctx(True, paused=True)) == "SESSION_PAUSED"


# ======================================================================
# 3D 畫面（學習歷程、速橋入口）
# ======================================================================

WEB = Path(__file__).resolve().parents[2] / "client" / "web"


def test_learning_screen_has_four_tabs():
    code = (WEB / "js" / "screens" / "learning.js").read_text(encoding="utf-8")
    for want in ("歷史", "歷程", "獎章", "複習"):
        assert f'"{want}"' in code


def test_lobby_has_solo_and_learning_entries():
    code = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "速橋" in code and "學習歷程" in code
    assert "APP.api.solo(" in code and 'showScreen("learning")' in code


def test_lobby_has_hunt_and_daily_entries():
    # interfaces §6.9：大廳加入「抓冒牌句」「每日一橋」的入口（經 GameBridge.solo(json) 以 mode 建立）
    code = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "抓冒牌句" in code and "每日一橋" in code
    assert '"hunt"' in code and '"daily"' in code


def _all_js():
    # spec: §6.9 沒有規定各模式面板放在哪個檔案；檢查 client/web/js 下所有腳本
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((WEB / "js").rglob("*.js")))


def test_game_screen_handles_v8_modes():
    code = _all_js()
    for want in ('"hunt"', '"daily"', '"HUNT"', '"RECALL"', '"RECALL_MARK"', '"CHALLENGE"'):
        assert want in code, want


def test_learning_screen_shows_mode_names():
    code = _all_js()
    for want in ("築橋對戰", "速橋", "抓冒牌句", "每日一橋"):
        assert want in code, want


def test_stage_change_to_expert_is_shown_as_v8_stage():
    st = GameState()
    st.user = "alice"
    st.apply(raw("LEARNING_UPDATE", UPDATE))
    assert st.to_dict()["learning_update"]["stage_changes"][0]["to"] == "expert"
