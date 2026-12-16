"""G01 W3perf DEFECT-7：同一房再送 JOIN_ROOM 是冪等的（protocol §2 JOIN_ROOM）。

不回 ALREADY_IN_ROOM、不清存檔、名單不變；回同樣的 RESULT 並推目前的快照。加入別的房仍是 ALREADY_IN_ROOM。"""
from __future__ import annotations

import pytest

from backend.tests.test_core_lab_wiring import island, real_lab  # noqa: F401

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
