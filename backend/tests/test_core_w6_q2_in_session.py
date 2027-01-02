"""W6-Q2（protocol §2 AUTH；client-ui §7.3「重連時已不在場次」）：AUTH 的 RESULT 在帶 features 的同一處、同一條件下
多帶 `in_session`：認證當下仍在某個房間（含寬限期內）→ true；不在（伺服器重啟、寬限過了、本來就在大廳）→ false。
開關關閉時不帶，回覆與現在相同。"""
from __future__ import annotations

import pytest

from backend.tests.test_core_negotiation import island, make  # noqa: F401

main = pytest.importorskip("backend.main")


async def auth(h, user):
    return (await h.send(user, "AUTH", {"token": "x"}))["payload"]


async def test_w6_q2_in_lobby_is_false(make):  # noqa: F811
    h = await make(enabled=True)
    await h.connect("alice")
    p = await auth(h, "alice")
    assert p["in_session"] is False and p["features"] == ["exp_ai_v1", "pos_batch_v1"]


async def test_w6_q2_in_a_room_and_within_grace_is_true_and_after_grace_false(make):  # noqa: F811
    h = await make(enabled=True)
    await island(h, "alice", "bob")
    assert (await auth(h, "alice"))["in_session"] is True
    await h.disconnect("alice")
    await h.clock.advance(10)
    await h.connect("alice")
    assert (await auth(h, "alice"))["in_session"] is True                    # 寬限期內回來：還在原本的島
    await h.disconnect("alice")
    await h.clock.advance(h.hub.settings.grace_sec + 1)
    await h.connect("alice")
    assert h.room("alice") is None and (await auth(h, "alice"))["in_session"] is False


async def test_w6_q2_switch_off_reply_unchanged(make):  # noqa: F811
    h = await make(enabled=False)
    await h.connect("bob")
    p = await auth(h, "bob")
    assert "in_session" not in p and "features" not in p


def test_w6_q2_fresh_server_says_false_over_the_websocket(tmp_path, packs_dir):
    from fastapi.testclient import TestClient

    from backend.tests.core_hub import settings
    app = main.create_app(settings(tmp_path, packs_dir, exp_ai_enabled=True))
    with TestClient(app) as c:
        c.post("/auth/register", json={"username": "alice", "password": "password1"})
        token = c.post("/auth/login", json={"username": "alice", "password": "password1"}).json()["token"]
        with c.websocket_connect("/ws") as ws:
            ws.send_json({"type": "AUTH", "req_id": 0, "payload": {"token": token}})
            assert ws.receive_json()["payload"]["in_session"] is False
