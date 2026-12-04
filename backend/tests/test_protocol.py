"""shared/protocol.py（interfaces §1、§6.1；protocol 3.0 §3、§5–§7；v9 移除築橋對戰與速橋，specs/expedition.md §15）。"""
import pytest

from shared.protocol import (
    CLIENT_PAYLOADS,
    SERVER_TYPES,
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


def test_error_codes_cover_protocol_table():
    # spec §6.1：移除 ALREADY_MOVED，其餘不變
    expected = {
        "INVALID_MESSAGE", "UNAUTHORIZED", "USERNAME_TAKEN", "BAD_CREDENTIALS", "ROOM_NOT_FOUND",
        "ALREADY_IN_ROOM", "TEAM_FULL", "SETTINGS_LOCKED", "NOT_READY", "NOT_CREATOR", "WRONG_STEP",
        "NOT_YOUR_TURN", "ALREADY_SUBMITTED", "SESSION_PAUSED", "AI_UNAVAILABLE",
        "TOO_CLOSE",   # spec: interfaces §7.1（真假大考驗）
        "TOO_FAR", "LOCKED", "BUSY",   # spec: expedition §11（島嶼探險）
    }
    assert {c.value for c in ErrorCode} == expected


def test_steps_v9():
    assert {s.value for s in Step} == {"AI_PENDING", "SUMMARY", "HUNT", "DAILY",
                                       "FIB_WRITE", "FIB_VOTE",   # spec: interfaces §7.1
                                       "EXPLORE",                 # spec: expedition §11
                                       "NAVAL"}                   # spec: naval §7


BRIDGE_CLIENT = ["BET", "SUBMIT_STONES", "USE_HINT", "CHALLENGE", "ANSWER", "CHAT", "SELF_MARK", "DISPUTE", "APPEAL", "REPAIR"]
BRIDGE_SERVER = ["ASSIGNMENT", "STONES_REVEALED", "QUESTION_POSTED", "ANSWER_POSTED", "CHAT", "MARK_REQUEST", "REVEAL",
                 "REPAIR_TODO"]


def test_bridge_messages_removed_v9():
    """spec: expedition §15：築橋對戰與速橋的協定訊息移除。"""
    assert not set(BRIDGE_CLIENT) & set(CLIENT_PAYLOADS)
    assert not set(BRIDGE_SERVER) & SERVER_TYPES


def test_parse_valid_auth():
    msg = parse_client_message({"type": "AUTH", "req_id": 1, "payload": {"token": "t"}})
    assert isinstance(msg, ClientMessage)
    assert msg.type == "AUTH" and msg.req_id == 1 and msg.payload.token == "t"


Q = "請問這一句的意思是什麼呢？"

VALID = [
    {"type": "CREATE_ROOM", "payload": {"mode": "expedition", "pack_id": "p", "team_size": 4}},
    {"type": "CREATE_ROOM", "payload": {"mode": "fib", "pack_id": "p", "concept_ids": ["a"], "team_size": 3}},
    {"type": "CREATE_ROOM", "payload": {"mode": "daily", "pack_id": "p"}},
    {"type": "CREATE_ROOM", "payload": {"mode": "naval", "pack_id": "p", "team_size": 3}},
    {"type": "SEA_STEER", "payload": {"x": 1.5, "z": -3, "heading": 0.2}},
    {"type": "SEA_HELM", "payload": {"take": True}},
    {"type": "SEA_DRAW", "payload": {"action": "fire"}},
    {"type": "SEA_DRAW", "payload": {"action": "repair"}},
    {"type": "SEA_ANSWER", "payload": {"qid": "q1", "level": 2, "answer": 1}},
    {"type": "SEA_ANSWER", "payload": {"qid": "q1", "level": 3, "answer": ["c1", "c0"]}},
    {"type": "SEA_ANSWER", "payload": {"qid": "q1", "level": 1, "answer": {"sentence_id": "s2", "choice": 0}}},
    {"type": "SEA_CANCEL", "payload": {"qid": "q1"}},
    {"type": "CREATE_ROOM", "payload": {"mode": "hunt", "pack_id": "p", "concept_ids": ["a", "b", "c"],
                                        "difficulty": "hard"}},
    {"type": "HUNT", "payload": {"round": 1, "sentence_ids": [], "reason": None}},
    {"type": "HUNT", "payload": {"round": 2, "sentence_ids": ["s1", "s2"], "reason": {"choice": 1, "text": None}}},
    {"type": "HUNT", "payload": {"round": 1, "sentence_ids": ["s1"], "reason": {"choice": None, "text": "因為"}}},
    {"type": "RECALL", "payload": {"item_id": "d1", "text": "x"}},
    {"type": "RECALL", "payload": {"item_id": "d1", "text": "x" * 160}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "ok"}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "partial"}},
    {"type": "RECALL_MARK", "payload": {"item_id": "d1", "verdict": "wrong"}},
]


@pytest.mark.parametrize("raw", VALID, ids=[f"{r['type']}-{i}" for i, r in enumerate(VALID)])
def test_parse_valid_v9(raw):
    msg = parse_client_message(raw)
    assert msg.type == raw["type"]


def test_create_room_defaults():
    p = parse_client_message({"type": "CREATE_ROOM", "payload": {"mode": "hunt", "pack_id": "p"}}).payload
    assert list(p.concept_ids) == []
    assert p.team_size == 1 and p.difficulty == "normal"


INVALID = [
    None,
    [],
    {"type": "SEA_ANSWER", "payload": {"qid": "q1", "level": 0, "answer": 1}},
    {"type": "SEA_ANSWER", "payload": {"qid": "q1", "level": 2, "answer": "文字題不在砲戰"}},
    {"type": "SEA_DRAW", "payload": {"action": "shoot"}},
    {"type": "SEA_HELM", "payload": {}},
    {"type": "CREATE_ROOM", "payload": {"mode": "race", "pack_id": "p"}},
    {"type": "RACE_OPEN", "payload": {"chest_id": ""}},
    {"type": "NOPE", "payload": {}},
    {"type": "AUTH", "payload": {}},
    {"type": "AUTH", "req_id": "x", "payload": {"token": "t"}},
    {"type": "AUTH", "payload": {"token": "t", "extra": 1}},
    # v9 移除的築橋訊息
    {"type": "BET", "payload": {"concept_id": "c", "bets": [{"point_id": "p", "level": 3}]}},
    {"type": "CHALLENGE", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": Q}},
    {"type": "REPAIR", "payload": {"items": []}},
    {"type": "CHAT", "payload": {"text": "hi"}},
    # v7 移除的訊息
    {"type": "ASK", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "why", "text": Q}},
    {"type": "PLACE_FLAGS", "payload": {"concept_id": "c", "final": False, "opponent_stone_id": None}},
    {"type": "INTERLEAVE_ANSWER", "payload": {"item_id": "x", "text": "y"}},
    {"type": "COMPARE", "payload": {"text": "比較"}},
    # CREATE_ROOM
    {"type": "CREATE_ROOM", "payload": {"mode": "expedition", "pack_id": "p", "team_size": 5}},   # 上限 4（探險；fib 3 由大廳檢查）
    {"type": "CREATE_ROOM", "payload": {"mode": "expedition", "pack_id": "p", "team_size": 0}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"]}},                     # mode 必填
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "bridge"}},  # v9 移除
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "solo"}},    # v9 移除
    {"type": "CREATE_ROOM", "payload": {"mode": "fib", "pack_id": "p", "ai_fill": True}},          # 沒有 AI 補位
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a", "b", "c", "d"], "mode": "hunt"}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "group"}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "quiz"}},   # spec: §7.1 新增 fib，未知模式仍不合法
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "mode": "hunt", "difficulty": "nightmare"}},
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
    m = client_message("RECALL", {"item_id": "d1", "text": "hi"}, req_id=3)
    assert m == {"type": "RECALL", "req_id": 3, "payload": {"item_id": "d1", "text": "hi"}}
    with pytest.raises(ValueError):
        client_message("NOPE")
    s = server_message("STEP", {"step": "HUNT"})
    assert s == {"type": "STEP", "req_id": None, "payload": {"step": "HUNT"}}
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
    ("EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 2, "answer": 1}),
])
def test_client_builder_new_types(t, payload):
    assert client_message(t, payload)["type"] == t


@pytest.mark.parametrize("t", ["ASK", "PLACE_FLAGS", "INTERLEAVE_ANSWER", "COMPARE"] + BRIDGE_CLIENT)
def test_client_builder_removed_types(t):
    with pytest.raises(ValueError):
        client_message(t, {})


@pytest.mark.parametrize("t", ["HUNT_ROUND", "HUNT_RESULT", "DAILY_ITEMS", "RECALL_CHECK", "RECALL_RESULT",
                               "SCORE_REPORT", "LEARNING_UPDATE", "AI_STATUS", "LOBBY_STATUS", "STEP", "GAME_START",
                               "EXP_WORLD", "EXP_RESULT"])
def test_server_types_v9(t):
    assert server_message(t, {})["type"] == t


@pytest.mark.parametrize("t", ["FOG", "FLAGS_LOCKED", "INTERLEAVE_ITEM"] + BRIDGE_SERVER)
def test_server_types_removed(t):
    with pytest.raises(ValueError):
        server_message(t, {})


def test_protocol_error_fields():
    e = ProtocolError(ErrorCode.WRONG_STEP, "nope")
    assert e.code == ErrorCode.WRONG_STEP and e.message == "nope"
