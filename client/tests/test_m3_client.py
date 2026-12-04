"""interfaces §5.7、§6.9：GameState.learning_update、學習歷程畫面、大廳入口。"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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


# ======================================================================
# 3D 畫面（學習歷程、各模式入口）
# ======================================================================

WEB = Path(__file__).resolve().parents[2] / "client" / "web"


def test_learning_screen_has_four_tabs():
    code = (WEB / "js" / "screens" / "learning.js").read_text(encoding="utf-8")
    for want in ("歷史", "歷程", "獎章", "複習"):
        assert f'"{want}"' in code


def test_lobby_has_expedition_and_learning_entries():
    code = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "探險港" in code and "學習歷程" in code and "速橋" not in code and "築橋島" not in code
    assert "APP.api.expedition(" in code and "APP.api.single(" in code and 'showScreen("learning")' in code


def test_lobby_has_daily_entry_and_no_hunt():
    # interfaces §6.9：大廳有「每日一橋」的入口（經 GameBridge.single(json) 以 mode 建立）；抓冒牌句在 v10 移除
    code = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "每日一橋" in code and '"daily"' in code
    assert "抓冒牌句" not in code and "迷霧島" not in code and "huntDialog" not in code


def _all_js():
    # spec: §6.9 沒有規定各模式面板放在哪個檔案；檢查 client/web/js 下所有腳本
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((WEB / "js").rglob("*.js")))


def test_game_screen_handles_v8_modes():
    code = _all_js()
    for want in ('"daily"', '"RECALL"', "🤖 AI 判定", "自動比對"):
        assert want in code, want
    assert "RECALL_MARK" not in code and "recall_checks" not in code         # v11.3：每日一橋不讓玩家自評
    for gone in ('"HUNT"', "huntPanel", "HUNT_ROUND"):
        assert gone not in code, gone


def test_learning_screen_shows_mode_names():
    code = _all_js()
    for want in ("島嶼探險", "築橋對戰（舊）", "速橋（舊）", "抓冒牌句", "每日一橋"):
        assert want in code, want


def test_stage_change_to_expert_is_shown_as_v8_stage():
    st = GameState()
    st.user = "alice"
    st.apply(raw("LEARNING_UPDATE", UPDATE))
    assert st.to_dict()["learning_update"]["stage_changes"][0]["to"] == "expert"
