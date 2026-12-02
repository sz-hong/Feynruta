"""protocol §4.4：港口（大廳）裡的船。每個在大廳的玩家一艘船；移動同步給其他人；進場次或離線就消失。"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.game.harbor import MIN_INTERVAL, X_MAX, Z_MIN, Harbor, spawn_point
from backend.tests.test_api_ws import Player, send
from shared.protocol import ProtocolError, client_message, parse_client_message

main = pytest.importorskip("backend.main")


# ======================================================================
# Harbor（純邏輯）
# ======================================================================

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_enter_creates_boat_and_announces_to_others():
    h = Harbor(Clock())
    snap, out = h.enter("alice")
    assert snap["me"]["user"] == "alice" and [b["user"] for b in snap["boats"]] == ["alice"]
    assert out == [([], out[0][1])] and out[0][1]["type"] == "BOAT_UPDATE"
    snap, out = h.enter("bob")
    assert {b["user"] for b in snap["boats"]} == {"alice", "bob"}
    (users, msg), = out
    assert users == ["alice"] and msg["payload"]["user"] == "bob" and msg["payload"]["joined"] is True


def test_enter_twice_keeps_position_and_does_not_rebroadcast():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    clock.t += 1
    h.move("alice", 3, 4, 0.5)
    snap, out = h.enter("alice")
    assert out == [] and (snap["me"]["x"], snap["me"]["z"]) == (3, 4)


def test_spawn_is_deterministic_and_faces_north():
    assert spawn_point("alice") == spawn_point("alice")
    x, z, heading = spawn_point("bob")
    assert math.isclose(heading, math.pi / 2) and z > 0


def test_move_broadcasts_to_others_and_clamps():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    h.enter("bob")
    clock.t += 1
    (users, msg), = h.move("alice", 999, -999, 0.25)
    assert users == ["bob"]
    assert msg["payload"] == {"user": "alice", "x": X_MAX, "z": Z_MIN, "heading": 0.25}


def test_move_is_throttled():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    h.enter("bob")
    clock.t += 1
    assert h.move("alice", 1, 1, 0)
    clock.t += MIN_INTERVAL / 2
    assert h.move("alice", 2, 2, 0) == []
    clock.t += MIN_INTERVAL
    assert h.move("alice", 3, 3, 0)


def test_heading_is_normalised():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    clock.t += 1
    h.move("alice", 0, 0, 7 * math.pi)
    assert -math.pi <= h.boats["alice"].heading <= math.pi


def test_move_without_boat_is_ignored():
    assert Harbor(Clock()).move("ghost", 1, 1, 0) == []


def test_leave_announces_and_is_idempotent():
    h = Harbor(Clock())
    h.enter("alice")
    h.enter("bob")
    (users, msg), = h.leave("alice")
    assert users == ["bob"] and msg == {"type": "BOAT_LEFT", "req_id": None, "payload": {"user": "alice"}}
    assert h.leave("alice") == []


# ======================================================================
# protocol
# ======================================================================

def test_boat_move_payload():
    m = parse_client_message(client_message("BOAT_MOVE", {"x": 1.5, "z": -2, "heading": 0.3}))
    assert m.payload.x == 1.5
    for bad in ({"x": 1, "z": 2}, {"x": 1, "z": 2, "heading": 0, "speed": 3}, {"x": 1e9, "z": 0, "heading": 0}):
        with pytest.raises(ProtocolError):
            parse_client_message({"type": "BOAT_MOVE", "payload": bad})


# ======================================================================
# 透過 WebSocket
# ======================================================================

@pytest.fixture
def client(tmp_path, packs_dir):
    app = main.create_app(Settings(db_path=str(tmp_path / "harbor.db"), packs_dir=str(packs_dir)))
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


def test_two_players_see_each_others_boats(players):
    alice, bob = players("alice"), players("bob")
    snap = alice.w.request("HARBOR_ENTER", {})
    assert snap["me"]["user"] == "alice"
    snap = bob.w.request("HARBOR_ENTER", {})
    assert {b["user"] for b in snap["boats"]} == {"alice", "bob"}
    joined = alice.w.wait(lambda m: m["type"] == "BOAT_UPDATE")["payload"]
    assert joined["user"] == "bob" and joined["joined"] is True

    send(bob.w.ws, "BOAT_MOVE", {"x": 5, "z": 6, "heading": 1})
    moved = alice.w.wait(lambda m: m["type"] == "BOAT_UPDATE" and m["payload"]["x"] == 5)["payload"]
    assert (moved["user"], moved["z"]) == ("bob", 6)


def test_boat_leaves_when_player_creates_room(players):
    alice, bob = players("alice"), players("bob")
    alice.w.request("HARBOR_ENTER", {})
    bob.w.request("HARBOR_ENTER", {})
    bob.w.request("CREATE_ROOM", {"mode": "bridge", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})
    left = alice.w.wait(lambda m: m["type"] == "BOAT_LEFT")["payload"]
    assert left == {"user": "bob"}
    assert bob.w.raw_request("HARBOR_ENTER", {})["payload"]["code"] == "WRONG_STEP"


def test_boat_leaves_on_disconnect_and_harbor_leave(players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    for p in (alice, bob, carol):
        p.w.request("HARBOR_ENTER", {})
    carol.w.request("HARBOR_LEAVE", {})
    assert alice.w.wait(lambda m: m["type"] == "BOAT_LEFT")["payload"] == {"user": "carol"}
    bob.close()
    assert alice.w.wait(lambda m: m["type"] == "BOAT_LEFT" and m["payload"]["user"] == "bob")
