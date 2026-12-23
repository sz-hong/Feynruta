"""G01 W4 X-8：只送本人的訊息（protocol §3）。Hub 送出前檢查：EXP_DIRECTOR、EXP_GUIDE、帶 pick_reason 的
EXP_BATTLE 只能用 to_user；送給全隊、全房一律不送並記 ERROR。金絲雀：每種訊息逐一檢查每個收件人。"""
from __future__ import annotations

import logging

import pytest

from backend.game.base import ALL, Outbound, to_team, to_user
from backend.tests.test_core_lab_wiring import island, real_lab  # noqa: F401  (real_lab 是 fixture)
from shared.protocol import server_message

USERS = ("alice", "bob", "carol")
CANARY = "CANARY-7f3a"

PRIVATE = {
    "EXP_DIRECTOR": {"suggestion_id": "s1", "intent": "counterexample", "reason_key": "director.sure_wrong",
                     "text": CANARY, "option_id": None, "point_id": None},
    "EXP_GUIDE": {"turn_id": 1, "mode": "follow", "memory": [],
                  "line": {"intent_id": "ask_why", "template_id": "t1", "text": CANARY, "source": "template"}},
    "EXP_BATTLE": {"encounter_id": "b1", "battle": {"hp": 3},
                   "pick_reason": {"reason_key": CANARY, "point_id": None}},
}


def leaked(h, user):
    return [m for m in h.sent(user) if CANARY in str(m)]


@pytest.mark.parametrize("msg_type", sorted(PRIVATE))
async def test_private_message_reaches_only_its_owner(real_lab, msg_type):
    h = await real_lab()
    room, g, _ = await island(h, USERS)
    await h.hub._deliver(room, [Outbound(to_user("alice"), server_message(msg_type, PRIVATE[msg_type]))])
    got = leaked(h, "alice")
    assert [m["type"] for m in got] == [msg_type]
    for other in USERS[1:]:
        assert leaked(h, other) == [], other


@pytest.mark.parametrize("audience", [ALL, to_team("A")], ids=["all", "team"])
@pytest.mark.parametrize("msg_type", sorted(PRIVATE))
async def test_private_message_to_many_is_dropped_and_logged(real_lab, caplog, msg_type, audience):
    h = await real_lab()
    room, g, _ = await island(h, USERS)
    ok = server_message("EXP_STATE", {"note": "after"})
    with caplog.at_level(logging.ERROR, logger="feynruta.hub"):
        await h.hub._deliver(room, [Outbound(audience, server_message(msg_type, PRIVATE[msg_type])),
                                    Outbound(ALL, ok)])
    for u in USERS:
        assert leaked(h, u) == [], u
        assert h.sent(u)[-1]["payload"] == {"note": "after"}            # 同批其他訊息照送
    assert any(r.levelno == logging.ERROR and msg_type in r.getMessage() for r in caplog.records)


async def test_battle_without_pick_reason_still_goes_to_all(real_lab):
    h = await real_lab()
    room, g, _ = await island(h, USERS)
    await h.hub._deliver(room, [Outbound(ALL, server_message("EXP_BATTLE", {"encounter_id": "b1", "battle": {}}))])
    for u in USERS:
        assert h.types(u)[-1] == "EXP_BATTLE"


async def test_broadcast_refuses_private_messages(real_lab, caplog):
    h = await real_lab()
    await island(h, USERS)
    with caplog.at_level(logging.ERROR, logger="feynruta.hub"):
        await h.hub.broadcast(list(USERS), server_message("EXP_DIRECTOR", PRIVATE["EXP_DIRECTOR"]))
    for u in USERS:
        assert leaked(h, u) == []
    assert any(r.levelno == logging.ERROR for r in caplog.records)


# ---------------------------------------------------------------- W4c：members 白名單與草稿（Hub 端）

async def test_lab_push_with_members_outside_the_whitelist_is_dropped(real_lab, caplog):
    h = await real_lab()
    room, g, _ = await island(h, USERS)
    bad = server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "members": [
        {"user": "alice", "status": "working", "online": True, "text": CANARY}]}})
    ok = server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "members": [
        {"user": "alice", "status": "working", "online": True, "role": "operator+observer", "has_draft": True}]}})
    with caplog.at_level(logging.ERROR, logger="feynruta.hub"):
        await h.hub._deliver(room, [Outbound(ALL, bad), Outbound(to_user("bob"), bad), Outbound(ALL, ok)])
    for u in USERS:
        assert leaked(h, u) == [], u
        assert h.sent(u)[-1]["payload"]["lab"]["members"][0]["has_draft"] is True
    assert any(r.levelno == logging.ERROR and "members" in r.getMessage() for r in caplog.records)


def test_game_cannot_build_a_draft_push():
    """草稿內容走推播：server_message 直接拋例外（狀態機的錯誤，不送出）。"""
    with pytest.raises(ValueError, match="draft"):
        server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "members": [
            {"user": "alice", "status": "working", "online": True, "draft": CANARY}]}})
