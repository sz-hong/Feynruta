"""interfaces §3.2：GameState。"""
from __future__ import annotations

import pytest

from client.rules.validate import ValidationContext
from client.state.game_state import GameState
from shared.protocol import server_message


def msg(t, p=None):
    return server_message(t, p or {})


TEAMS = {"A": ["alice", "carol"], "B": ["bob", "dave"]}
BRIDGES = {
    "A": [{"stone_id": "sa1", "kind": "text", "text": "甲", "chain": False, "author": "alice"},
          {"stone_id": "sa2", "kind": "text", "text": "因為所以", "chain": True, "author": "alice"}],
    "B": [{"stone_id": "sb1", "kind": "text", "text": "乙", "chain": False}],
}


def point_ids(v):
    pts = v["points"] if isinstance(v, dict) else v
    return [p["point_id"] for p in pts]


@pytest.fixture
def st():
    s = GameState()
    s.user = "alice"
    return s


def started(st):
    st.apply(msg("GAME_START", {"concepts": [{"concept_id": "c1", "title": "一", "point_count": 3},
                                             {"concept_id": "c2", "title": "二", "point_count": 4}],
                                "teams": TEAMS, "order": ["c1", "c2"]}))
    st.apply(msg("ASSIGNMENT", {"concept_id": "c1", "stage": "novice",
                                "points": [{"point_id": "p1", "name": "一"}, {"point_id": "p3", "name": "三"}]}))
    st.apply(msg("ASSIGNMENT", {"concept_id": "c2", "stage": "novice",
                                "points": [{"point_id": "p2", "name": "二"}]}))
    st.apply(msg("STEP", {"step": "BET", "concept_id": "c1", "actors": ["alice", "bob", "carol", "dave"]}))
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
    changed = st.apply(msg("GAME_START", {"concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                          "teams": TEAMS, "order": ["c1"]}))
    assert {"concepts", "teams"} <= changed
    assert st.teams == TEAMS
    assert [c["concept_id"] for c in st.concepts] == ["c1"]


def test_assignment_keyed_by_concept(st):
    started(st)
    assert point_ids(st.assignment["c1"]) == ["p1", "p3"]
    assert point_ids(st.assignment["c2"]) == ["p2"]
    changed = st.apply(msg("ASSIGNMENT", {"concept_id": "c3", "stage": "novice", "points": []}))
    assert "assignment" in changed


def test_step(st):
    changed = st.apply(msg("STEP", {"step": "EXPLAIN", "concept_id": "c1", "actors": ["alice"]}))
    assert {"step", "concept_id", "actors"} <= changed
    assert st.step == "EXPLAIN" and st.concept_id == "c1" and st.actors == ["alice"]


def test_stones_revealed(st):
    started(st)
    changed = st.apply(msg("STONES_REVEALED", {"bridges": BRIDGES}))
    assert "bridges" in changed
    assert st.bridges == BRIDGES


def test_questions_and_answers(st):
    started(st)
    c = st.apply(msg("QUESTION_POSTED", {"question_id": "q1", "target_stone_id": "sb1", "card": "must",
                                         "text": "這句是什麼意思呢", "from_team": "A"}))
    assert "questions" in c
    assert st.questions["q1"]["text"] == "這句是什麼意思呢"
    c = st.apply(msg("ANSWER_POSTED", {"question_id": "q1", "text": "意思是"}))
    assert "questions" in c
    assert st.questions["q1"]["answer"] == "意思是"


def test_fog(st):
    started(st)
    p = {"concept_id": "c1", "sentences": [{"sentence_id": "s1", "text": "x"}], "marked_sentence_id": "s1",
         "reason_choices": ["a", "b", "c"]}
    assert "fog" in st.apply(msg("FOG", p))
    assert st.fog["marked_sentence_id"] == "s1"


def test_chat_appends(st):
    st.apply(msg("CHAT", {"from": "bob", "text": "一"}))
    c = st.apply(msg("CHAT", {"from": "dave", "text": "二"}))
    assert "chat" in c
    assert [m["text"] for m in st.chat] == ["一", "二"]


def test_mark_request_reveal_interleave_repair(st):
    started(st)
    card = {"points": [{"point_id": "p1", "name": "一", "content": "內容", "source": "書"}]}
    assert "answer_card" in st.apply(msg("MARK_REQUEST", {"answer_card": card}))
    assert st.answer_card == card
    rv = {"order": ["sa1"], "verdicts": [{"stone_id": "sa1", "verdict": "ok"}]}
    assert "reveal" in st.apply(msg("REVEAL", rv))
    assert st.reveal["order"] == ["sa1"]
    assert "interleave_item" in st.apply(msg("INTERLEAVE_ITEM", {"item_id": "i1", "prompt": "題"}))
    assert st.interleave_item["item_id"] == "i1"
    todo = {"items": [{"point_id": "p1", "original": "x", "needs_why": True}], "flags_on_me": []}
    assert "repair_todo" in st.apply(msg("REPAIR_TODO", todo))
    assert st.repair_todo["items"][0]["point_id"] == "p1"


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


def test_concept_switch_clears(st):
    started(st)
    st.apply(msg("STONES_REVEALED", {"bridges": BRIDGES}))
    st.apply(msg("QUESTION_POSTED", {"question_id": "q1", "target_stone_id": "sb1", "card": "must",
                                     "text": "這句是什麼意思呢", "from_team": "A"}))
    st.apply(msg("FOG", {"concept_id": "c1", "sentences": [], "marked_sentence_id": "s1"}))
    st.apply(msg("MARK_REQUEST", {"answer_card": {"points": []}}))
    st.apply(msg("REVEAL", {"order": [], "verdicts": []}))
    # 同一概念換步驟：不清空
    st.apply(msg("STEP", {"step": "MARK", "concept_id": "c1", "actors": []}))
    assert st.bridges and st.questions
    changed = st.apply(msg("STEP", {"step": "BET", "concept_id": "c2", "actors": ["alice"]}))
    assert st.concept_id == "c2"
    for f in ("bridges", "questions", "fog", "answer_card", "reveal"):
        assert not getattr(st, f), f
        assert f in changed
    # 指派保留（以概念為鍵）
    assert point_ids(st.assignment["c2"]) == ["p2"]


def test_session_sync_overwrites(st):
    started(st)
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    sync = {"step": "QA", "concept_id": "c2", "actors": ["alice", "bob"], "bridges": BRIDGES,
            "paused": False, "teams": TEAMS}
    changed = st.apply(msg("SESSION_SYNC", sync))
    assert {"step", "concept_id", "actors", "bridges", "paused"} <= changed
    assert st.step == "QA" and st.concept_id == "c2" and st.paused is False
    assert st.bridges == BRIDGES and st.actors == ["alice", "bob"]


def test_to_validation_context(st):
    started(st)
    st.apply(msg("STEP", {"step": "QA", "concept_id": "c1", "actors": ["alice", "bob"]}))
    st.apply(msg("STONES_REVEALED", {"bridges": BRIDGES}))
    c = st.to_validation_context()
    assert isinstance(c, ValidationContext)
    assert c.me == "alice" and c.my_team == "A"
    assert c.step == "QA" and list(c.actors) == ["alice", "bob"]
    assert sorted(c.assigned_points) == ["p1", "p3"]
    assert c.point_count == 3
    assert dict(c.stone_teams) == {"sa1": "A", "sa2": "A", "sb1": "B"}
    assert c.paused is False
    assert c.hints_left == 2
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    assert st.to_validation_context().paused is True


def test_validation_context_team_b():
    s = GameState()
    s.user = "dave"
    started(s)
    s.apply(msg("STEP", {"step": "BET", "concept_id": "c2", "actors": ["dave"]}))
    c = s.to_validation_context()
    assert c.my_team == "B" and c.point_count == 4
