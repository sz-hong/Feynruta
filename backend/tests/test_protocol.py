"""shared/protocol.py（interfaces §1、§6.1；protocol 3.0 §3、§5–§7）。"""
import pytest

from shared.protocol import (
    DEEP_CARDS,
    MAX_CHAT_CHARS,
    MAX_CODE_CHARS,
    MAX_STONE_CHARS,
    MIN_QUESTION_CHARS,
    Card,
    ClientMessage,
    ErrorCode,
    ProtocolError,
    Step,
    client_message,
    error,
    parse_client_message,
    result,
    server_message,
)


def test_constants():
    assert (MAX_STONE_CHARS, MAX_CODE_CHARS, MAX_CHAT_CHARS, MIN_QUESTION_CHARS) == (80, 2000, 200, 8)


def test_error_codes_cover_protocol_table():
    # spec §6.1：移除 ALREADY_MOVED，其餘不變
    expected = {
        "INVALID_MESSAGE", "UNAUTHORIZED", "USERNAME_TAKEN", "BAD_CREDENTIALS", "ROOM_NOT_FOUND",
        "ALREADY_IN_ROOM", "TEAM_FULL", "SETTINGS_LOCKED", "NOT_READY", "NOT_CREATOR", "WRONG_STEP",
        "NOT_YOUR_TURN", "ALREADY_SUBMITTED", "TOO_MANY_STONES", "STONE_TOO_LONG",
        "HINT_LIMIT", "APPEAL_LIMIT", "SESSION_PAUSED", "AI_UNAVAILABLE",
        "TOO_CLOSE",   # spec: interfaces §7.1（真假大考驗）
        "TOO_FAR", "LOCKED", "BUSY",   # spec: expedition §11（島嶼探險）
    }
    assert {c.value for c in ErrorCode} == expected


def test_steps_v8():
    assert {s.value for s in Step} == {"BET", "EXPLAIN", "CHALLENGE", "AI_PENDING", "MARK", "REPAIR",
                                       "SUMMARY", "HUNT", "DAILY",
                                       "FIB_WRITE", "FIB_VOTE",   # spec: interfaces §7.1
                                       "EXPLORE"}                 # spec: expedition §11


def test_cards_v8():
    assert {c.value for c in Card} == {"explain", "why", "example"}
    assert set(DEEP_CARDS) == {Card.WHY}


def test_parse_valid_auth():
    msg = parse_client_message({"type": "AUTH", "req_id": 1, "payload": {"token": "t"}})
    assert isinstance(msg, ClientMessage)
    assert msg.type == "AUTH" and msg.req_id == 1 and msg.payload.token == "t"


def test_parse_submit_stones_with_paste_meta():
    msg = parse_client_message({
        "type": "SUBMIT_STONES", "req_id": 2,
        "payload": {"concept_id": "c1", "stones": [{"kind": "text", "text": "一"}, {"text": "二"}],
                    "chain": "因為甲所以乙", "input": {"pasted_stones": [0, -1], "reference_declared": None}},
    })
    assert msg.payload.input.pasted_stones == [0, -1]
    assert msg.payload.stones[1].kind == "text"


Q = "請問這一句的意思是什麼呢？"

VALID = [
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "team_size": 1}},
    {"type": "CREATE_ROOM", "payload": {"mode": "daily", "pack_id": "p"}},
    {"type": "CREATE_ROOM", "payload": {"mode": "hunt", "pack_id": "p", "concept_ids": ["a", "b", "c"],
                                        "difficulty": "hard"}},
    {"type": "CREATE_ROOM", "payload": {"mode": "solo", "pack_id": "p", "concept_ids": ["a"]}},
    {"type": "CREATE_ROOM", "payload": {"mode": "bridge", "pack_id": "p", "concept_ids": ["a"], "team_size": 2,
                                        "ai_fill": True}},
    {"type": "BET", "payload": {"concept_id": "c", "bets": [{"point_id": "p", "level": 3}]}},
    {"type": "BET", "payload": {"concept_id": "c", "bets": [{"point_id": "*", "level": 1}]}},
    {"type": "USE_HINT", "payload": {"concept_id": "c", "point_id": "p1"}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": Q}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "explain", "text": Q,
                                      "flag_stone_id": "s2"}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "example", "text": Q,
                                      "flag_stone_id": None}},
    {"type": "ANSWER", "payload": {"question_id": "q", "text": "答"}},
    {"type": "REPAIR", "payload": {"items": [{"point_id": "p1", "chain": False, "text": "修", "why_wrong": "因為"}]}},
    {"type": "REPAIR", "payload": {"items": [{"point_id": None, "chain": True, "text": "修", "why_wrong": None}]}},
    {"type": "REPAIR", "payload": {"items": []}},
    {"type": "HUNT", "payload": {"round": 1, "sentence_ids": [], "reason": None}},
    {"type": "HUNT", "payload": {"round": 2, "sentence_ids": ["s1", "s2"], "reason": {"choice": 1, "text": None}}},
    {"type": "HUNT", "payload": {"round": 1, "sentence_ids": ["s1"], "reason": {"choice": None, "text": "因為"}}},
    {"type": "RECALL", "payload": {"item_id": "d1", "text": "x"}},
    {"type": "RECALL", "payload": {"item_id": "d1", "text": "x" * 160}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "ok"}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "partial"}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "wrong"}},
    {"type": "APPEAL", "payload": {"stone_id": "s", "reason": "判錯了"}},
    {"type": "DISPUTE", "payload": {"stone_id": "s"}},
]


@pytest.mark.parametrize("raw", VALID, ids=[f"{r['type']}-{i}" for i, r in enumerate(VALID)])
def test_parse_valid_v8(raw):
    msg = parse_client_message(raw)
    assert msg.type == raw["type"]


def test_create_room_defaults():
    p = parse_client_message({"type": "CREATE_ROOM", "payload": {"pack_id": "p"}}).payload
    assert p.mode == "bridge"
    assert list(p.concept_ids) == []
    assert p.team_size == 1 and p.ai_fill is False and p.difficulty == "normal"


def test_challenge_flag_defaults_to_none():
    p = parse_client_message({"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s",
                                                               "card": "why", "text": Q}}).payload
    assert p.flag_stone_id is None


INVALID = [
    None,
    [],
    {"type": "NOPE", "payload": {}},
    {"type": "AUTH", "payload": {}},
    {"type": "AUTH", "req_id": "x", "payload": {"token": "t"}},
    {"type": "AUTH", "payload": {"token": "t", "extra": 1}},
    # BET：v8 沒有 stage（多餘欄位被禁止）
    {"type": "BET", "payload": {"concept_id": "c", "stage": "pre", "bets": [{"point_id": "p", "level": 1}]}},
    {"type": "BET", "payload": {"concept_id": "c", "bets": [{"point_id": "p", "level": 4}]}},
    {"type": "BET", "payload": {"concept_id": "c", "bets": [{"point_id": "p", "level": 0}]}},
    {"type": "BET", "payload": {"concept_id": "c", "bets": []}},
    {"type": "USE_HINT", "payload": {"concept_id": "c", "point_id": "p", "predicted_keyword": "軸"}},
    # CHALLENGE
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": "短"}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "must", "text": Q}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "cause", "text": Q}},
    {"type": "ANSWER", "payload": {"question_id": "q", "text": ""}},
    {"type": "CHAT", "payload": {"text": "x" * 201}},
    {"type": "CHAT", "payload": {"text": ""}},
    # v7 移除的訊息
    {"type": "ASK", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": Q}},
    {"type": "PLACE_FLAGS", "payload": {"concept_id": "c", "final": False, "opponent_stone_id": None}},
    {"type": "INTERLEAVE_ANSWER", "payload": {"item_id": "x", "text": "y"}},
    {"type": "COMPARE", "payload": {"text": "比較"}},
    # REPAIR：v8 沒有 flag_responses
    {"type": "REPAIR", "payload": {"items": [], "flag_responses": []}},
    # CREATE_ROOM
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "team_size": 5}},   # 上限 4（探險；fib 3 由大廳檢查）
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "team_size": 0}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a", "b", "c", "d"], "mode": "hunt"}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "group"}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "quiz"}},   # spec: §7.1 新增 fib，未知模式仍不合法
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "hunt", "difficulty": "nightmare"}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "solo", "probe": True}},
    {"type": "JOIN_ROOM", "payload": {"code": "X", "team": "C"}},
    # HUNT
    {"type": "HUNT", "payload": {"round": 0, "sentence_ids": [], "reason": None}},
    {"type": "HUNT", "payload": {"round": 1, "sentence_ids": ["a", "b", "c"], "reason": None}},
    {"type": "HUNT", "payload": {"sentence_ids": [], "reason": None}},
    # RECALL / RECALL_MARK
    {"type": "RECALL", "payload": {"item_id": "d1", "text": ""}},
    {"type": "RECALL", "payload": {"item_id": "d1", "text": "x" * 161}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "irrelevant"}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "pending"}},
]


@pytest.mark.parametrize("raw", INVALID, ids=[str(i) for i in range(len(INVALID))])
def test_parse_invalid(raw):
    with pytest.raises(ProtocolError) as ei:
        parse_client_message(raw)
    assert ei.value.code == ErrorCode.INVALID_MESSAGE


def test_empty_payload_types_accept_missing_payload():
    for t in ("LIST_ROOMS", "LEAVE_ROOM", "START_GAME", "ADVANCE"):
        assert parse_client_message({"type": t}).type == t


def test_builders():
    m = client_message("CHAT", {"text": "hi"}, req_id=3)
    assert m == {"type": "CHAT", "req_id": 3, "payload": {"text": "hi"}}
    with pytest.raises(ValueError):
        client_message("NOPE")
    s = server_message("STEP", {"step": "BET"})
    assert s == {"type": "STEP", "req_id": None, "payload": {"step": "BET"}}
    with pytest.raises(ValueError):
        server_message("NOPE")
    assert result(5, {"a": 1}) == {"type": "RESULT", "req_id": 5, "payload": {"a": 1}}
    e = error(6, ErrorCode.TEAM_FULL, "full")
    assert e["type"] == "ERROR" and e["req_id"] == 6
    assert e["payload"]["code"] == "TEAM_FULL" and e["payload"]["message"] == "full"


@pytest.mark.parametrize("t,payload", [
    ("HUNT", {"round": 1, "sentence_ids": [], "reason": None}),
    ("RECALL", {"item_id": "d1", "text": "x"}),
    ("RECALL_MARK", {"item_id": "d1", "verdict": "ok"}),
    ("CHALLENGE", {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": Q}),
])
def test_client_builder_new_types(t, payload):
    assert client_message(t, payload)["type"] == t


@pytest.mark.parametrize("t", ["ASK", "PLACE_FLAGS", "INTERLEAVE_ANSWER", "COMPARE"])
def test_client_builder_removed_types(t):
    with pytest.raises(ValueError):
        client_message(t, {})


@pytest.mark.parametrize("t", ["HUNT_ROUND", "HUNT_RESULT", "DAILY_ITEMS", "RECALL_CHECK", "RECALL_RESULT",
                               "STONES_REVEALED", "QUESTION_POSTED", "ANSWER_POSTED", "MARK_REQUEST", "REVEAL",
                               "REPAIR_TODO", "SCORE_REPORT", "LEARNING_UPDATE", "AI_STATUS", "LOBBY_STATUS"])
def test_server_types_v8(t):
    assert server_message(t, {})["type"] == t


@pytest.mark.parametrize("t", ["FOG", "FLAGS_LOCKED", "INTERLEAVE_ITEM"])
def test_server_types_removed(t):
    with pytest.raises(ValueError):
        server_message(t, {})


def test_protocol_error_fields():
    e = ProtocolError(ErrorCode.WRONG_STEP, "nope")
    assert e.code == ErrorCode.WRONG_STEP and e.message == "nope"
