"""G01 W4c：未預期的例外不讓連線的處理迴圈結束（protocol「未預期的例外（W4c）」）。

LabStub（test_core_lab_path）以 handle_raises／outbound_raises 注入失敗；全部用 FakeClock，決定性。"""
from __future__ import annotations

import asyncio
import json
import logging

import pytest
from starlette.websockets import WebSocketDisconnect

from backend.tests.test_core_lab_path import after, count, lab, predict, take  # noqa: F401（lab 是 fixture）

main = pytest.importorskip("backend.main")
MSG = "server could not complete the request"


def replies(h, user, req_id):
    return [m for m in h.sent(user) if m.get("req_id") == req_id and m["type"] in ("RESULT", "ERROR")]


def no_canary(caplog):
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "CANARY-W4C" not in text, text


async def test_failure_before_the_reply_answers_wrong_step_without_detail(lab, caplog):
    room = await lab.island()
    room.game.handle_raises = True
    with caplog.at_level(logging.ERROR, logger="backend.main"):
        r = await lab.send("alice", "EXP_LAB", predict("a1"))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP", r
    assert r["payload"]["message"] == MSG and r["payload"].get("detail") is None, r
    errs = [x.getMessage() for x in caplog.records if x.levelno >= logging.ERROR]
    assert any(room.code in e and "EXP_LAB" in e and "RuntimeError" in e for e in errs), errs
    no_canary(caplog)
    assert await count(lab, "exp_lab_actions") == 0
    room.game.handle_raises = False
    r2 = await lab.send("alice", "EXP_LAB", predict("a2"))               # 同一條連線的下一則照常處理
    assert r2["type"] == "RESULT", r2


async def test_failure_after_commit_keeps_one_reply_and_does_not_double_apply(lab, caplog):
    room = await lab.island()
    room.game.outbound_raises = True
    n_bob = len(lab.sent("bob"))
    with caplog.at_level(logging.ERROR, logger="backend.main"):
        r = await lab.send("alice", "EXP_LAB", predict("a1"))
    assert r["type"] == "RESULT" and "duplicate" not in r["payload"], r
    assert len(replies(lab, "alice", r["req_id"])) == 1                   # 已回覆：不回第二則
    pushed = [m["payload"]["lab"] for m in after(lab, "bob", n_bob) if m["type"] == "EXP_LAB"]
    assert pushed == [{"rev": 4, "members": [{"user": "alice", "status": "locked", "online": True}]}]   # 推送略過，改送快照
    errs = [x.getMessage() for x in caplog.records if x.levelno >= logging.ERROR]
    assert any(room.code in e and "EXP_LAB" in e and "ValueError" in e for e in errs), errs
    no_canary(caplog)
    assert room.game.locked == {"alice": "inside"} and await count(lab, "exp_lab_actions") == 1
    room.game.outbound_raises = False
    again = await lab.send("alice", "EXP_LAB", predict("a1"))           # 同 action_id 重送：照帳本，不重演
    assert again["type"] == "RESULT" and again["payload"]["duplicate"] is True, again
    nxt = await lab.send("alice", "EXP_LAB", take("t1", room.game.rev))
    assert nxt["type"] == "RESULT", nxt
    assert room.game.locked == {"alice": "inside"} and await count(lab, "exp_lab_actions") == 2
    assert await count(lab, "lesson_attempts") <= 1


async def test_the_connection_worker_survives_a_failing_message(lab):
    room = await lab.island()
    room.game.handle_raises = True
    conn = lab.conns["alice"]
    inbox: asyncio.Queue = asyncio.Queue()
    for rid, t, pl in ((901, "EXP_LAB", predict("a1")), (902, "AUTH", {"token": "x"})):
        inbox.put_nowait(json.dumps({"type": t, "req_id": rid, "payload": pl}))

    async def receive():
        if inbox.empty():
            raise WebSocketDisconnect(1000)
        return inbox.get_nowait()

    async def close(code):
        return None

    await main.pump(lab.hub, conn, receive, close)
    first, second = replies(lab, "alice", 901), replies(lab, "alice", 902)
    assert [m["payload"]["code"] for m in first] == ["WRONG_STEP"], first
    assert [m["type"] for m in second] == ["RESULT"], second


def lab_views(h, user, n):
    return [m["payload"]["lab"] for m in after(h, user, n) if m["type"] == "EXP_LAB"]


async def test_after_a_post_commit_push_failure_every_member_resyncs_to_the_committed_state(lab):
    room = await lab.island()
    room.game.outbound_raises = True
    n_a, n_b = len(lab.sent("alice")), len(lab.sent("bob"))
    r = await lab.send("alice", "EXP_LAB", predict("a1"))
    assert r["type"] == "RESULT", r
    for user, n in (("bob", n_b), ("alice", n_a)):                        # 推送略過 → 每人立刻收到快照
        views = lab_views(lab, user, n)
        assert views and views[-1]["members"] == [{"user": "alice", "status": "locked", "online": True}], (user, views)
        assert [m["type"] for m in after(lab, user, n) if m["type"] != "RESULT"][-2:] == ["EXP_LAB", "EXP_STATE"]


async def test_a_member_whose_resync_also_fails_is_resynced_before_their_next_message(lab, caplog):
    room = await lab.island()
    room.game.outbound_raises = True
    room.game.resync_raises = {"bob"}
    n_b = len(lab.sent("bob"))
    with caplog.at_level(logging.ERROR, logger="backend.main"):
        assert (await lab.send("alice", "EXP_LAB", predict("a1")))["type"] == "RESULT"
    assert not lab_views(lab, "bob", n_b)                                  # bob 的快照也失敗：先記下
    no_canary(caplog)
    room.game.outbound_raises = False
    n_b = len(lab.sent("bob"))
    r = await lab.send("bob", "EXP_LAB", take("t1", room.game.rev))        # bob 的下一則：先補快照再處理
    assert r["type"] == "RESULT", r
    msgs = after(lab, "bob", n_b)
    first_lab = next(i for i, m in enumerate(msgs) if m["type"] == "EXP_LAB")
    assert msgs[first_lab]["payload"]["lab"]["members"] == [{"user": "alice", "status": "locked", "online": True}]
    assert first_lab < next(i for i, m in enumerate(msgs) if m.get("req_id") == r["req_id"])
    n_b = len(lab.sent("bob"))
    await lab.send("bob", "EXP_LAB", take("t2", room.game.rev))            # 補過一次就不再重送
    assert not [m for m in after(lab, "bob", n_b) if m["type"] == "EXP_STATE"]
