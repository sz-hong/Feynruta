"""RUN-uxredesign-005 P2：每日一橋先收到 STEP、後收到 DAILY_ITEMS 時，不能先顯示「今天沒有題目」。"""
from __future__ import annotations

import re
from pathlib import Path

from client.state.game_state import GameState

GAME = (Path(__file__).resolve().parents[1] / "web" / "js" / "screens" / "game.js").read_text(encoding="utf-8")


def msg(t, p=None):
    return {"type": t, "req_id": None, "payload": p or {}}


def _start(st: GameState) -> None:
    st.apply(msg("GAME_START", {"mode": "daily", "concepts": [], "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("STEP", {"step": "DAILY", "actors": ["alice"]}))


def test_items_unknown_until_daily_items_arrives():
    st = GameState("alice")
    _start(st)
    assert st.step == "DAILY" and st.daily_items is None          # 準備中，不是空清單
    st.apply(msg("DAILY_ITEMS", {"items": []}))
    assert st.daily_items == []                                     # Server 明確說沒有題目


def test_new_daily_session_does_not_reuse_old_items():
    st = GameState("alice")
    _start(st)
    st.apply(msg("DAILY_ITEMS", {"items": [{"item_id": "d1"}]}))
    st.apply(msg("RECALL_RESULT", {"item_id": "d1", "verdict": "ok"}))
    _start(st)
    assert st.daily_items is None and st.daily_results == {}


def test_daily_panel_waits_before_showing_empty():
    body = GAME[GAME.index("function dailyPanel("):]
    body = body[:re.search(r"\n  function \w+\(", body[10:]).start() + 10]
    assert body.index("準備今天的題目") < body.index("doneCard(\"🌤\", \"今天沒有題目\"")
    assert "Array.isArray(st.daily_items)" in body
