"""shared/protocol.py（interfaces §1、protocol §3/§5）。"""
import pytest

from shared.protocol import (
    MAX_CHAT_CHARS,
    MAX_CODE_CHARS,
    MAX_STONE_CHARS,
    MIN_QUESTION_CHARS,
    ClientMessage,
    ErrorCode,
    ProtocolError,
    client_message,
    error,
    parse_client_message,
    result,
    server_message,
)


def test_constants():
    assert (MAX_STONE_CHARS, MAX_CODE_CHARS, MAX_CHAT_CHARS, MIN_QUESTION_CHARS) == (80, 2000, 200, 8)


def test_error_codes_cover_protocol_table():
    expected = {
        "INVALID_MESSAGE", "UNAUTHORIZED", "USERNAME_TAKEN", "BAD_CREDENTIALS", "ROOM_NOT_FOUND",
        "ALREADY_IN_ROOM", "TEAM_FULL", "SETTINGS_LOCKED", "NOT_READY", "NOT_CREATOR", "WRONG_STEP",
        "NOT_YOUR_TURN", "ALREADY_SUBMITTED", "ALREADY_MOVED", "TOO_MANY_STONES", "STONE_TOO_LONG",
        "HINT_LIMIT", "APPEAL_LIMIT", "SESSION_PAUSED", "AI_UNAVAILABLE",
    }
    assert {c.value for c in ErrorCode} == expected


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


@pytest.mark.parametrize("raw", [
    None,
    [],
    {"type": "NOPE", "payload": {}},
    {"type": "AUTH", "payload": {}},
    {"type": "AUTH", "req_id": "x", "payload": {"token": "t"}},
    {"type": "AUTH", "payload": {"token": "t", "extra": 1}},
    {"type": "BET", "payload": {"concept_id": "c", "stage": "pre", "bets": [{"point_id": "p", "level": 4}]}},
    {"type": "BET", "payload": {"concept_id": "c", "stage": "mid", "bets": []}},
    {"type": "ASK", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "must", "text": "短"}},
    {"type": "ASK", "payload": {"concept_id": "c", "target_stone_id": "s", "card": "bogus", "text": "這是一個夠長的問題"}},
    {"type": "CHAT", "payload": {"text": "x" * 201}},
    {"type": "CHAT", "payload": {"text": ""}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": [], "team_size": 1}},
    {"type": "CREATE_ROOM", "payload": {"pack_id": "p", "concept_ids": ["a"], "team_size": 3}},
    {"type": "JOIN_ROOM", "payload": {"code": "X", "team": "C"}},
])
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


def test_protocol_error_fields():
    e = ProtocolError(ErrorCode.WRONG_STEP, "nope")
    assert e.code == ErrorCode.WRONG_STEP and e.message == "nope"
