"""G01 W3perf DEFECT-7：同一房再送 JOIN_ROOM 是冪等的（protocol §2 JOIN_ROOM）。

不回 ALREADY_IN_ROOM、不清存檔、名單不變；回同樣的 RESULT 並推目前的快照。加入別的房仍是 ALREADY_IN_ROOM。"""
from __future__ import annotations

import pytest

from backend.tests.test_core_lab_wiring import group_to_predict, island, real_lab  # noqa: F401

main = pytest.importorskip("backend.main")


async def test_rejoining_the_same_island_returns_the_snapshot_instead_of_already_in_room(real_lab):
    h = await real_lab()
    room, g, _ = await island(h)
    members = [list(t) for t in room.teams.values()]
    base = len(h.sent("bob"))
    r = await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A", "exp_ai_v1": True, "fresh": True})
    assert r["type"] == "RESULT", r
    assert r["payload"]["room"]["code"] == room.code and r["payload"]["room"]["mode"] == "expedition"
    assert [list(t) for t in room.teams.values()] == members
    after = [m["type"] for m in h.sent("bob")[base:] if m.get("req_id") is None]
    assert "EXP_WORLD" in after                                   # 目前的快照（同重連）
    assert "bob" in g.players and h.room("bob") is room


async def test_rejoin_does_not_wipe_the_save_even_with_fresh(real_lab):
    h = await real_lab()
    room, g, _ = await island(h)
    g.players["bob"].lights = 3
    await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A", "exp_ai_v1": True, "fresh": True})
    assert g.players["bob"].lights == 3


async def test_joining_a_different_room_is_still_already_in_room(real_lab):
    h = await real_lab()
    room, g, _ = await island(h)
    await h.connect("carol")
    r = await h.send("carol", "CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons",
                                              "team_size": 4, "exp_ai_v1": True})
    other = r["payload"]["code"]
    r = await h.send("bob", "JOIN_ROOM", {"code": other, "team": "A", "exp_ai_v1": True})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_IN_ROOM", r


async def test_version_check_still_comes_first_on_rejoin(real_lab):
    h = await real_lab()
    room, g, _ = await island(h)
    r = await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "CLIENT_OUTDATED", r
    assert h.room("bob") is room


async def _open_lab(h):
    room, g, enc_id = await island(h)
    await group_to_predict(h, enc_id)
    return room, g


def _entered(g, user):
    p = g.players[user]                                       # 同一筆可能同時在兩份裡：依 event_id 去重
    return list({e["event_id"]: e for e in p.events_mem + p.event_buf if e["verb"] == "encounter_entered"}.values())


async def test_rejoin_while_connected_is_a_snapshot_not_another_reconnect(real_lab):
    """protocol §2：連線中的人再送 JOIN_ROOM（重連後重新宣告能力）只重送他自己的快照。真正的重連已在登入時處理：
    再處理一次會多寫一筆 encounter_entered {resume: true}，也會讓組員又收到一輪 joined／EXP_LAB／EXP_STATE。"""
    h = await real_lab()
    room, g = await _open_lab(h)
    await h.disconnect("bob")
    await h.connect("bob")
    entered, mark, others = len(_entered(g, "bob")), len(h.sent("bob")), len(h.sent("alice"))
    r = await h.send("bob", "JOIN_ROOM", {"code": room.code, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})
    assert r["type"] == "RESULT", r
    types = [m["type"] for m in h.sent("bob")[mark:] if m.get("req_id") is None]
    assert types[:3] == ["EXP_WORLD", "EXP_LAB", "EXP_STATE"], types     # SYNC §6.1 的順序
    assert len(_entered(g, "bob")) == entered
    assert h.sent("alice")[others:] == []
    assert "bob" in g.pos_batch


async def test_a_real_reconnect_still_records_the_resume(real_lab):
    h = await real_lab()
    room, g = await _open_lab(h)
    n = len(_entered(g, "bob"))
    await h.disconnect("bob")
    await h.connect("bob")
    assert len(_entered(g, "bob")) == n + 1 and _entered(g, "bob")[-1]["resume"] is True
