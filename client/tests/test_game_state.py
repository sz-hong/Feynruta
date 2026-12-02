"""interfaces §3.2、§6.9：GameState。v9：築橋對戰與速橋的欄位（石頭、提問、聊天、揭曉、修復）已移除。"""
from __future__ import annotations

import json

import pytest

from client.rules.validate import ValidationContext
from client.state.game_state import GameState
from shared.protocol import server_message


def msg(t, p=None):
    return server_message(t, p or {})


TEAMS = {"A": ["alice", "carol"], "B": ["bob", "dave"]}


@pytest.fixture
def st():
    s = GameState()
    s.user = "alice"
    return s


def started(st):
    st.apply(msg("GAME_START", {"mode": "fib",
                                "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": TEAMS}))
    st.apply(msg("STEP", {"step": "FIB_WRITE", "concept_id": None, "actors": ["alice", "bob", "carol", "dave"]}))
    return st


def test_initial(st):
    assert not st.paused
    assert not st.kicked


def test_lobby_status(st):
    p = {"teams": {"A": ["alice"], "B": []}, "capacity": 2, "missing": 1, "can_start": False}
    changed = st.apply(msg("LOBBY_STATUS", p))
    assert "lobby" in changed
    assert st.lobby["missing"] == 1 and st.lobby["can_start"] is False


def test_game_start(st):
    changed = st.apply(msg("GAME_START", {"mode": "fib",
                                          "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                          "teams": TEAMS}))
    assert {"concepts", "teams", "mode"} <= changed
    assert st.mode == "fib"
    assert st.teams == TEAMS
    assert [c["concept_id"] for c in st.concepts] == ["c1"]


def test_step(st):
    changed = st.apply(msg("STEP", {"step": "HUNT", "concept_id": "c1", "actors": ["alice"]}))
    assert {"step", "concept_id", "actors"} <= changed
    assert st.step == "HUNT" and st.concept_id == "c1" and st.actors == ["alice"]


def test_score_report_merges(st):
    st.apply(msg("SCORE_REPORT", {"brightness": 10, "max": 20, "stars": 1}))
    c = st.apply(msg("SCORE_REPORT", {"xp": 7, "calibration": 2}))
    assert "score" in c
    assert st.score["brightness"] == 10 and st.score["stars"] == 1
    assert st.score["xp"] == 7 and st.score["calibration"] == 2


def test_pause_resume_end_kicked(st):
    assert "paused" in st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    assert st.paused is True
    assert "paused" in st.apply(msg("SESSION_RESUMED"))
    assert st.paused is False
    assert "ended" in st.apply(msg("SESSION_END", {"reason": "ABANDONED"}))
    assert st.ended == "ABANDONED"
    assert "kicked" in st.apply(msg("KICKED"))
    assert st.kicked is True


def test_session_sync_overwrites(st):
    started(st)
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    sync = {"step": "FIB_VOTE", "concept_id": None, "actors": ["alice", "bob"], "paused": False, "teams": TEAMS,
            "bridges": {"A": []}, "submitted_step": "BET"}          # 舊欄位：忽略
    changed = st.apply(msg("SESSION_SYNC", sync))
    assert {"step", "actors", "paused"} <= changed
    assert st.step == "FIB_VOTE" and st.paused is False and st.actors == ["alice", "bob"]
    assert not hasattr(st, "bridges") and not hasattr(st, "submitted_steps")


def test_to_validation_context(st):
    started(st)
    c = st.to_validation_context()
    assert isinstance(c, ValidationContext)
    assert c.me == "alice" and c.step == "FIB_WRITE" and list(c.actors) == ["alice", "bob", "carol", "dave"]
    assert c.paused is False and c.connected is True
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    assert st.to_validation_context().paused is True


# ======================================================================
# interfaces §6.9：mode、hunt、daily
# ======================================================================

def test_v8_initial_fields(st):
    assert st.mode is None
    assert st.hunt_round is None
    assert st.hunt_results == {}
    assert not st.daily_items
    assert st.daily_results == {}
    assert st.recall_checks == {}


def test_removed_fields(st):
    for name in ("fog", "interleave_item", "asked_own", "must_asked", "flags_moved",       # v7
                 "bridges", "questions", "chat", "answer_card", "reveal", "repair_todo",    # v9
                 "assignment", "assignment_meta", "challenged", "hints_left", "submitted_steps"):
        assert not hasattr(st, name), name


@pytest.mark.parametrize("mode", ["fib", "hunt", "daily"])
def test_mode_from_game_start(st, mode):
    changed = st.apply(msg("GAME_START", {"mode": mode, "concepts": [{"concept_id": "c1", "title": "一",
                                                                     "point_count": 3}],
                                          "teams": {"A": ["alice"], "B": []}}))
    assert "mode" in changed
    assert st.mode == mode


HUNT_ROUND = {"round": 1, "total": 3, "concept_id": "c1", "difficulty": "easy",
              "sentences": [{"sentence_id": "s1", "text": "對"}, {"sentence_id": "s2", "text": "錯"}],
              "marked_sentence_id": "s2", "reason_choices": ["甲", "乙", "丙"]}


def test_hunt_round_and_results(st):
    st.apply(msg("GAME_START", {"mode": "hunt", "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("STEP", {"step": "HUNT", "concept_id": "c1", "actors": ["alice"]}))
    changed = st.apply(msg("HUNT_ROUND", HUNT_ROUND))
    assert "hunt_round" in changed
    assert st.hunt_round == HUNT_ROUND
    res1 = {"round": 1, "error_sentence_ids": ["s2"], "corrections": [{"sentence_id": "s2", "correct": "正確"}],
            "correct_choice": 0, "points": 2}
    changed = st.apply(msg("HUNT_RESULT", res1))
    assert "hunt_results" in changed
    assert st.hunt_results == {1: res1}
    r2 = dict(HUNT_ROUND, round=2, concept_id="c2", marked_sentence_id=None)
    st.apply(msg("HUNT_ROUND", r2))
    assert st.hunt_round["round"] == 2
    res2 = dict(res1, round=2, points=0)
    st.apply(msg("HUNT_RESULT", res2))
    assert st.hunt_results == {1: res1, 2: res2}       # 保留前面各輪的結果


DAILY_ITEMS = {"items": [
    {"item_id": "d1", "kind": "lesson", "concept_id": "c1", "point_id": "p1", "prompt": "用 1–2 句講清楚「一」。"},
    {"item_id": "d2", "kind": "practice", "concept_id": "c2", "point_id": "p3", "prompt": "用 1–2 句講清楚「三」。"},
]}


def _items(v):
    # spec: §6.9 只寫「daily_items（DAILY_ITEMS）」；接受存整個 payload 或只存 items 串列
    return v["items"] if isinstance(v, dict) else v


def test_daily_items_checks_and_results(st):
    st.apply(msg("GAME_START", {"mode": "daily", "concepts": [], "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("STEP", {"step": "DAILY", "concept_id": None, "actors": ["alice"]}))
    changed = st.apply(msg("DAILY_ITEMS", DAILY_ITEMS))
    assert "daily_items" in changed
    assert [it["item_id"] for it in _items(st.daily_items)] == ["d1", "d2"]
    answer = {"name": "一", "content": "內容", "source": "課本"}
    changed = st.apply(msg("RECALL_CHECK", {"item_id": "d1", "answer": answer}))
    assert "recall_checks" in changed
    assert st.recall_checks == {"d1": answer}
    r1 = {"item_id": "d1", "verdict": "partial", "correction": "內容", "points": 1}
    changed = st.apply(msg("RECALL_RESULT", r1))
    assert "daily_results" in changed
    assert st.daily_results == {"d1": r1}
    r2 = {"item_id": "d2", "verdict": "ok", "correction": None, "points": 2}
    st.apply(msg("RECALL_RESULT", r2))
    assert st.daily_results == {"d1": r1, "d2": r2}


def test_to_dict_has_fields_and_is_json(st):
    st.apply(msg("GAME_START", {"mode": "hunt", "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("HUNT_ROUND", HUNT_ROUND))
    st.apply(msg("HUNT_RESULT", {"round": 1, "error_sentence_ids": ["s2"], "corrections": [],
                                 "correct_choice": 0, "points": 2}))
    d = st.to_dict()
    json.dumps(d, ensure_ascii=False)
    for key in ("mode", "hunt_round", "hunt_results", "daily_items", "daily_results", "recall_checks"):
        assert key in d, key
    assert d["mode"] == "hunt" and d["hunt_round"]["round"] == 1
    for key in ("asked_own", "must_asked", "flags_moved", "fog", "interleave_item", "bridges", "challenged", "meta"):
        assert key not in d, key
