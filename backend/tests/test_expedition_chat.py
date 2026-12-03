"""島上的聊天（specs/expedition.md §7、§11）：EXP_CHAT 廣播給這座島上所有在線的玩家。"""
from __future__ import annotations

import pytest

from shared.protocol import ErrorCode, ProtocolError, parse_client_message
from backend.tests.test_expedition import new_game, seasons, send  # noqa: F401  (fixture)


def chats(out):
    return [o for o in out if o.message["type"] == "EXP_CHAT"]


def test_chat_is_broadcast_to_everyone_on_the_island(seasons):  # noqa: F811
    g = new_game(seasons, users=("alice", "bob", "carol"))
    data, out = send(g, "alice", "EXP_CHAT", {"text": "  大家好，  村民在左邊！ "})
    assert data == {}
    (o,) = chats(out)
    assert o.message["payload"] == {"user": "alice", "text": "大家好， 村民在左邊！"}     # 空白收成一格
    assert g.recipients(o) == {"alice", "bob", "carol"}                              # 包含自己


def test_chat_skips_disconnected_players(seasons):  # noqa: F811
    g = new_game(seasons, users=("alice", "bob"))
    g.on_disconnect("bob")
    _, out = send(g, "alice", "EXP_CHAT", {"text": "還在嗎？"})
    assert g.recipients(chats(out)[0]) == {"alice"}


def test_chat_works_during_an_encounter(seasons):  # noqa: F811
    from backend.tests.test_expedition import goto
    g = new_game(seasons)
    goto(g, "alice", "z0-villager-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-villager-0"})
    assert chats(send(g, "alice", "EXP_CHAT", {"text": "這題好難"})[1])


def test_chat_rate_limit(seasons):  # noqa: F811
    g = new_game(seasons)
    now = [100.0]
    g.clock = lambda: now[0]
    send(g, "alice", "EXP_CHAT", {"text": "一"})
    with pytest.raises(ProtocolError) as exc:
        send(g, "alice", "EXP_CHAT", {"text": "二"})
    assert exc.value.code == ErrorCode.BUSY
    now[0] += 1.0
    assert chats(send(g, "alice", "EXP_CHAT", {"text": "三"})[1])


@pytest.mark.parametrize("text", ["", "字" * 101])
def test_chat_payload_limits(text):
    with pytest.raises(ProtocolError):
        parse_client_message({"type": "EXP_CHAT", "payload": {"text": text}})


def test_blank_chat_is_rejected(seasons):  # noqa: F811
    g = new_game(seasons)
    with pytest.raises(ProtocolError) as exc:
        send(g, "alice", "EXP_CHAT", {"text": "   "})
    assert exc.value.code == ErrorCode.INVALID_MESSAGE


def test_new_arrivals_see_recent_chat(seasons):  # noqa: F811
    g = new_game(seasons)
    for i in range(35):
        g._last_chat.clear()
        send(g, "alice", "EXP_CHAT", {"text": f"第 {i} 則"})
    out = g.add_player("bob")
    world = next(o.message["payload"] for o in out if o.message["type"] == "EXP_WORLD")
    assert len(world["chat"]) == 30 and world["chat"][-1] == {"user": "alice", "text": "第 34 則"}
