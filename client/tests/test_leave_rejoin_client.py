"""離開場次後，舊場次殘留的訊息不應影響下一場。"""
from __future__ import annotations

from client.state.game_state import GameState


def msg(t, p=None):
    return {"type": t, "req_id": None, "payload": p or {}}


def test_late_pause_after_leaving_is_ignored():
    st = GameState()
    st.user = "alice"
    st.reset()   # 離開場次（_leave_room）會呼叫 reset 並設 left_room
    st.left_room = True
    for t in ("SESSION_PAUSED", "PEER_DISCONNECTED", "SESSION_END", "SESSION_RESUMED"):
        assert st.apply(msg(t, {"user": "alice", "grace_sec": 60, "reason": "ABANDONED"})) == set()
    assert st.paused is False and st.pause is None and st.ended is None


def test_game_start_clears_stale_pause():
    st = GameState()
    st.paused, st.pause = True, {"user": "alice", "grace_sec": 60}
    st.apply(msg("GAME_START", {"mode": "daily", "concepts": [], "teams": {"A": ["alice"], "B": []}}))
    assert st.paused is False and st.pause is None


def test_pause_still_applies_inside_a_game():
    st = GameState()
    st.left_room = True
    st.apply(msg("GAME_START", {"mode": "daily", "concepts": [], "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    assert st.paused is True
