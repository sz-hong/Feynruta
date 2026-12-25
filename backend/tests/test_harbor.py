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


def test_move_is_batched_until_flush_and_clamps():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    h.enter("bob")
    clock.t += 1
    assert h.move("alice", 999, -999, 0.25) is True
    clock.t += 1
    h.move("alice", 999, -999, 0.25)                      # 同一艘船動兩次：只送最新位置一次
    h.move("bob", 1, 2, 0.5)
    users, msg = h.flush()
    assert sorted(users) == ["alice", "bob"] and msg["type"] == "BOAT_BATCH"
    boats = {b["user"]: b for b in msg["payload"]["boats"]}
    assert boats == {"alice": {"user": "alice", "x": X_MAX, "z": Z_MIN, "heading": 0.25},
                     "bob": {"user": "bob", "x": 1, "z": 2, "heading": 0.5}}
    assert h.flush() is None                              # 沒人再動：不送


def test_flush_skips_boats_that_left_and_lonely_harbor():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    clock.t += 1
    h.move("alice", 1, 1, 0)
    assert h.flush() is None                              # 港口只有自己：不用送
    h.enter("bob")
    h.enter("carol")
    clock.t += 1
    h.move("alice", 2, 2, 0)
    h.move("carol", 3, 3, 0)
    h.leave("carol")
    users, msg = h.flush()
    assert sorted(users) == ["alice", "bob"] and [b["user"] for b in msg["payload"]["boats"]] == ["alice"]


def test_fast_moves_keep_the_newest_position():
    """W5k：間隔內的移動不再丟棄（最後一個位置就是停下來的位置）；廣播照舊由 flush 定時合併成一則。"""
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    h.enter("bob")
    clock.t += 1
    assert h.move("alice", 1, 1, 0)
    clock.t += MIN_INTERVAL / 2
    assert h.move("alice", 2, 2, 0)
    assert (h.boats["alice"].x, h.boats["alice"].z) == (2, 2)
    users, msg = h.flush()
    assert [(b["x"], b["z"]) for b in msg["payload"]["boats"]] == [(2, 2)]
    assert h.flush() is None


def test_heading_is_normalised():
    clock = Clock()
    h = Harbor(clock)
    h.enter("alice")
    clock.t += 1
    h.move("alice", 0, 0, 7 * math.pi)
    assert -math.pi <= h.boats["alice"].heading <= math.pi


def test_move_without_boat_is_ignored():
    assert Harbor(Clock()).move("ghost", 1, 1, 0) is False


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
    batch = alice.w.wait(lambda m: m["type"] == "BOAT_BATCH")["payload"]
    assert [(b["user"], b["x"], b["z"]) for b in batch["boats"]] == [("bob", 5, 6)]


def test_boat_leaves_when_player_creates_room(players):
    alice, bob = players("alice"), players("bob")
    alice.w.request("HARBOR_ENTER", {})
    bob.w.request("HARBOR_ENTER", {})
    bob.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})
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


# ======================================================================
# 回港位置（RUN-uxredesign-005 P3）：回到剛才那座島旁邊，第一次進港／離線／伺服器重啟才用出生點
# ======================================================================

from backend.game.harbor import BOAT_R, ISLANDS, NEAR, return_point  # noqa: E402


def _shore(x, z):
    """離最近的島岸邊多遠（扣掉船身），以及那座島。"""
    best = min(ISLANDS, key=lambda it: math.hypot(x - it[0], z - it[1]) - it[2])
    return math.hypot(x - best[0], z - best[1]) - best[2] - BOAT_R, best


@pytest.mark.parametrize("isle", ISLANDS)
@pytest.mark.parametrize("side", [0.0, 1.3, 2.6, -1.9])
def test_return_point_is_beside_the_same_island_facing_out(isle, side):
    cx, cz, r = isle
    bx, bz = cx + math.cos(side) * (r + 2.0), cz + math.sin(side) * (r + 2.0)   # 剛才靠岸登島的位置
    x, z, h = return_point(bx, bz, 0.0)
    gap, near = _shore(x, z)
    assert near == isle                                    # 還是那座島
    assert NEAR < gap < NEAR + 2.5                         # 不卡在島上、不擋登島提示，也不會離太遠
    for ox, oz, orr in ISLANDS:                            # 也不在別座島的登島範圍內
        if (ox, oz) != (cx, cz):
            assert math.hypot(x - ox, z - oz) - orr - BOAT_R > NEAR
    out = (x - cx, z - cz)
    face = (math.cos(h), -math.sin(h))                     # 船頭方向
    assert (out[0] * face[0] + out[1] * face[1]) / math.hypot(*out) > 0.99   # 船頭朝外


def test_return_point_far_from_islands_keeps_position():
    assert return_point(0.0, 20.0, 1.0) == (0.0, 20.0, 1.0)
    x, z, h = spawn_point("回港測試A")                     # 出生點附近開港口選單進圖書塔：回來時原地，不會被搬到圖書塔旁
    assert return_point(x, z, h) == (x, z, h)
    assert return_point(8.0, 15.0, 1.0) == (8.0, 15.0, 1.0)


def test_enter_after_playing_returns_beside_island():
    h = Harbor(Clock())
    h.enter("alice")
    h.move("alice", -29.0 + 5.5, -12.0, 0.0)               # 靠近探險港東岸
    h.enter("bob")
    h.leave("alice")                                       # 進入場次
    snap, out = h.enter("alice")                           # 回港
    me = snap["me"]
    assert me["x"] > -29.0 + 3.9 + BOAT_R + NEAR and abs(me["z"] + 12.0) < 0.01
    assert abs(me["heading"]) < 0.01                       # 朝東（朝外）
    (users, msg), = out
    assert users == ["bob"] and msg["payload"]["x"] == me["x"] and msg["payload"]["joined"] is True   # 別人看到的一致


def test_first_enter_and_after_disconnect_use_spawn():
    h = Harbor(Clock())
    snap, _ = h.enter("alice")
    assert (snap["me"]["x"], snap["me"]["z"]) == tuple(round(v, 2) for v in spawn_point("alice")[:2])
    h.move("alice", 25.0, -12.0, 0.0)
    h.leave("alice", remember=False)                       # 離線
    snap, _ = h.enter("alice")
    assert (snap["me"]["x"], snap["me"]["z"]) == tuple(round(v, 2) for v in spawn_point("alice")[:2])


def test_server_restart_forgets_return_point():
    h = Harbor(Clock())
    h.enter("alice")
    h.move("alice", 25.0, -12.0, 0.0)
    h.leave("alice")
    snap, _ = Harbor(Clock()).enter("alice")               # 伺服器重啟＝新的 Harbor
    assert (snap["me"]["x"], snap["me"]["z"]) == tuple(round(v, 2) for v in spawn_point("alice")[:2])


def test_ws_return_beside_island_after_room_and_spawn_after_relogin(players):
    alice = players("alice")
    first = alice.w.request("HARBOR_ENTER", {})["me"]
    send(alice.w.ws, "BOAT_MOVE", {"x": 29.0 - 5.5, "z": -12.0, "heading": 0.0})   # 靠近每日一橋西岸
    alice.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})
    alice.w.request("LEAVE_ROOM", {})
    back = alice.w.request("HARBOR_ENTER", {})["me"]
    gap, isle = _shore(back["x"], back["z"])
    assert isle[:2] == (29.0, -12.0) and gap > NEAR and back["x"] < 29.0
    alice.close()
    again = players("alice").w.request("HARBOR_ENTER", {})["me"]
    assert (again["x"], again["z"]) == (first["x"], first["z"])
