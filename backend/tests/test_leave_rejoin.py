"""中途離開與重連（interfaces §5、protocol §6）。

- 主動離開（LEAVE_ROOM）不是斷線：不暫停、不把這一場之後的訊息送給離開的人。
- 重連時 SESSION_SYNC 帶 submitted_step，Client 才不會要求重送已送出的步驟。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ws import Player

main = pytest.importorskip("backend.main")

ROOM_SCOPED = {"SESSION_PAUSED", "SESSION_RESUMED", "PEER_DISCONNECTED", "SESSION_END"}


@pytest.fixture
def client(tmp_path, packs_dir):
    app = main.create_app(Settings(db_path=str(tmp_path / "leave.db"), packs_dir=str(packs_dir)))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def players(client):
    made = []

    def make(name):
        p = Player(client, name)
        made.append(p)
        return p

    yield make
    for p in made:
        p.close()


def _bridge_room(alice, bob):
    code = alice.w.request("CREATE_ROOM", {"mode": "bridge", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})["code"]
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    alice.w.request("START_GAME", {})
    for p in (alice, bob):
        p.w.step("BET")


def _types_after(p, start):
    return [m["type"] for m in p.w.all[start:]]


def test_leave_solo_mid_game_sends_nothing_room_scoped_to_leaver(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]})
    alice.w.step("BET")
    start = len(alice.w.all)
    alice.w.request("LEAVE_ROOM", {})
    alice.w.request("LIST_ROOMS", {})
    assert not ROOM_SCOPED & set(_types_after(alice, start))
    # 可以馬上開新的一場
    alice.w.request("CREATE_ROOM", {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]})
    alice.w.step("BET")


def test_leave_multiplayer_does_not_pause_others(players):
    alice, bob = players("alice"), players("bob")
    _bridge_room(alice, bob)
    a0, b0 = len(alice.w.all), len(bob.w.all)
    alice.w.request("LEAVE_ROOM", {})
    left = bob.w.wait(lambda m: m["type"] == "PEER_DISCONNECTED")
    assert left["payload"]["user"] == "alice"
    bob.w.request("LIST_ROOMS", {})
    assert "SESSION_PAUSED" not in _types_after(bob, b0)
    alice.w.request("LIST_ROOMS", {})
    assert not ROOM_SCOPED & set(_types_after(alice, a0))


def test_sync_reports_submitted_step_after_reconnect(client, players):
    alice, bob = players("alice"), players("bob")
    _bridge_room(alice, bob)
    asg = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    alice.w.request("BET", {"concept_id": asg["concept_id"], "bets": [{"point_id": p["point_id"], "level": 2} for p in asg["points"]]})
    alice.close()
    again = Player(client, "alice")
    try:
        sync = again.w.wait(lambda m: m["type"] == "SESSION_SYNC")["payload"]
        assert sync["step"] == "BET" and sync["submitted_step"] == "BET"
    finally:
        again.close()
