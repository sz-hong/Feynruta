"""interfaces §3.2、§6.9：GameState（規則 v8）。"""
from __future__ import annotations

import json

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
    st.apply(msg("GAME_START", {"mode": "bridge",
                                "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3},
                                             {"concept_id": "c2", "title": "二", "point_count": 4}],
                                "teams": TEAMS}))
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
    changed = st.apply(msg("GAME_START", {"mode": "bridge",
                                          "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                          "teams": TEAMS}))
    assert {"concepts", "teams", "mode"} <= changed
    assert st.mode == "bridge"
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
    c = st.apply(msg("QUESTION_POSTED", {"question_id": "q1", "target_stone_id": "sb1", "card": "why",
                                         "text": "這句是什麼意思呢", "from_team": "A"}))
    assert "questions" in c
    assert st.questions["q1"]["text"] == "這句是什麼意思呢"
    c = st.apply(msg("ANSWER_POSTED", {"question_id": "q1", "text": "意思是"}))
    assert "questions" in c
    assert st.questions["q1"]["answer"] == "意思是"


def test_chat_appends(st):
    st.apply(msg("CHAT", {"from": "bob", "text": "一"}))
    c = st.apply(msg("CHAT", {"from": "dave", "text": "二"}))
    assert "chat" in c
    assert [m["text"] for m in st.chat] == ["一", "二"]


def test_mark_request_reveal_repair(st):
    started(st)
    card = {"points": [{"point_id": "p1", "name": "一", "content": "內容", "source": "書"}]}
    assert "answer_card" in st.apply(msg("MARK_REQUEST", {"answer_card": card}))
    assert st.answer_card == card
    rv = {"order": ["sa1"], "verdicts": [{"stone_id": "sa1", "verdict": "ok"}]}
    assert "reveal" in st.apply(msg("REVEAL", rv))
    assert st.reveal["order"] == ["sa1"]
    todo = {"items": [{"concept_id": "c1", "point_id": "p1", "chain": False, "original": "x", "needs_why": True}]}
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
    st.apply(msg("QUESTION_POSTED", {"question_id": "q1", "target_stone_id": "sb1", "card": "why",
                                     "text": "這句是什麼意思呢", "from_team": "A"}))
    st.apply(msg("MARK_REQUEST", {"answer_card": {"points": []}}))
    st.apply(msg("REVEAL", {"order": [], "verdicts": []}))
    # 同一概念換步驟：不清空
    st.apply(msg("STEP", {"step": "MARK", "concept_id": "c1", "actors": []}))
    assert st.bridges and st.questions
    changed = st.apply(msg("STEP", {"step": "BET", "concept_id": "c2", "actors": ["alice"]}))
    assert st.concept_id == "c2"
    for f in ("bridges", "questions", "answer_card", "reveal"):
        assert not getattr(st, f), f
        assert f in changed
    # 指派保留（以概念為鍵）
    assert point_ids(st.assignment["c2"]) == ["p2"]


def test_session_sync_overwrites(st):
    started(st)
    st.apply(msg("SESSION_PAUSED", {"user": "bob", "grace_sec": 60}))
    sync = {"step": "CHALLENGE", "concept_id": "c2", "actors": ["alice", "bob"], "bridges": BRIDGES,
            "paused": False, "teams": TEAMS}
    changed = st.apply(msg("SESSION_SYNC", sync))
    assert {"step", "concept_id", "actors", "bridges", "paused"} <= changed
    assert st.step == "CHALLENGE" and st.concept_id == "c2" and st.paused is False
    assert st.bridges == BRIDGES and st.actors == ["alice", "bob"]


def test_to_validation_context(st):
    started(st)
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice", "bob"]}))
    st.apply(msg("STONES_REVEALED", {"bridges": BRIDGES}))
    c = st.to_validation_context()
    assert isinstance(c, ValidationContext)
    assert c.me == "alice" and c.my_team == "A"
    assert c.step == "CHALLENGE" and list(c.actors) == ["alice", "bob"]
    assert c.challenged is False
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


# ======================================================================
# v8（interfaces §6.9）：mode、hunt、daily、challenged
# ======================================================================

CHALLENGE_PAYLOAD = {"concept_id": "c1", "target_stone_id": "sb1", "card": "why",
                     "text": "為什麼這句是對的呢？", "flag_stone_id": None}


def test_v8_initial_fields(st):
    assert st.mode is None
    assert st.hunt_round is None
    assert st.hunt_results == {}
    assert not st.daily_items
    assert st.daily_results == {}
    assert st.recall_checks == {}
    assert st.challenged is False


def test_v7_fields_removed(st):
    for name in ("fog", "interleave_item", "asked_own", "must_asked", "flags_moved"):
        assert not hasattr(st, name), name


@pytest.mark.parametrize("mode", ["bridge", "solo", "hunt", "daily"])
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


def test_challenged_after_successful_challenge(st):
    started(st)
    st.apply(msg("STONES_REVEALED", {"bridges": BRIDGES}))
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice", "bob"]}))
    assert st.challenged is False
    # spec: 「本人 CHALLENGE 成功後為真」；送出成功由呼叫端以 note_sent()（同 USE_HINT）告知 GameState
    st.note_sent("CHALLENGE", CHALLENGE_PAYLOAD)
    assert st.challenged is True
    ctx = st.to_validation_context()
    assert ctx.challenged is True
    from client.rules.validate import validate
    assert validate("CHALLENGE", CHALLENGE_PAYLOAD, ctx) == "ALREADY_SUBMITTED"
    # 同一概念換步驟：保留
    st.apply(msg("STEP", {"step": "MARK", "concept_id": "c1", "actors": ["alice"]}))
    assert st.challenged is True


def test_challenged_reset_on_concept_change(st):
    started(st)
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice"]}))
    st.note_sent("CHALLENGE", CHALLENGE_PAYLOAD)
    assert st.challenged is True
    st.apply(msg("STEP", {"step": "BET", "concept_id": "c2", "actors": ["alice"]}))
    assert st.challenged is False
    assert st.to_validation_context().challenged is False


def test_other_actions_do_not_set_challenged(st):
    started(st)
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice"]}))
    st.note_sent("ANSWER", {"question_id": "q1", "text": "回答"})
    st.note_sent("CHAT", {"text": "你好"})
    assert st.challenged is False


def test_to_dict_has_v8_fields_and_is_json(st):
    st.apply(msg("GAME_START", {"mode": "hunt", "concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": {"A": ["alice"], "B": []}}))
    st.apply(msg("HUNT_ROUND", HUNT_ROUND))
    st.apply(msg("HUNT_RESULT", {"round": 1, "error_sentence_ids": ["s2"], "corrections": [],
                                 "correct_choice": 0, "points": 2}))
    d = st.to_dict()
    json.dumps(d, ensure_ascii=False)
    for key in ("mode", "hunt_round", "hunt_results", "daily_items", "daily_results", "recall_checks", "challenged"):
        assert key in d, key
    assert d["mode"] == "hunt" and d["hunt_round"]["round"] == 1
    for key in ("asked_own", "must_asked", "flags_moved", "fog", "interleave_item"):
        assert key not in d, key
