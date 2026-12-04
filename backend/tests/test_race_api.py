"""specs/race.md §4、§7：寶藏競速島經 WebSocket 建立、加入、開始、搶寶箱，時間到結束並寫入學習紀錄。"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.game import race as R
from backend.tests.test_api_ws import Player, send
from backend.tests.test_race import right_answer, wrong_answer

main = pytest.importorskip("backend.main")


class Clock:
    def __init__(self):
        self.t = time.monotonic()

    def __call__(self):
        return self.t


@pytest.fixture
def app(tmp_path, packs_dir):
    s = Settings(db_path=str(tmp_path / "race.db"), packs_dir=str(packs_dir))
    return main.create_app(s)


@pytest.fixture
def client(app):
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


def start_race(app, alice, bob):
    hub = app.state.hub
    hub.race_tick = 0.02
    code = alice.w.request("CREATE_ROOM", {"mode": "race", "pack_id": "test-pack"})["code"]
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]
    assert st["mode"] == "race" and st["capacity"] == 6 and not st["can_start"]
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS" and m["payload"]["can_start"])["payload"]
    assert st["teams"]["A"] == ["alice", "bob"]
    room = hub.lobby.room_of("alice")
    clock = Clock()
    alice.w.request("START_GAME")
    room.game.clock = clock
    room.game.started_at = clock.t
    return hub, room, clock


def test_race_over_websocket(app, players):
    alice, bob = players("alice"), players("bob")
    hub, room, clock = start_race(app, alice, bob)
    game = room.game
    for p in (alice, bob):
        start = p.w.wait(lambda m: m["type"] == "RACE_START")["payload"]
        assert start["me"] == p.name and len(start["chests"]) == R.FIRST_CHESTS
    assert "STEP" not in alice.w.types()           # 競速島不送 STEP（Client 才不會切到對戰畫面）

    # 移動不回覆，別人收到 RACE_POS
    clock.t += 0.5
    send(alice.w.ws, "RACE_MOVE", {"x": 3.0, "z": 1.0, "heading": 0.3})
    pos = bob.w.wait(lambda m: m["type"] == "RACE_POS")["payload"]
    assert pos["user"] == "alice"

    chest = next(iter(game.chests.values()))
    for u in ("alice", "bob"):
        game.racers[u].x, game.racers[u].z = chest.x, chest.z
    q = alice.w.request("RACE_OPEN", {"chest_id": chest.chest_id})
    assert q["question"]["type"] == chest.qtype
    bob.w.request("RACE_OPEN", {"chest_id": chest.chest_id})
    alice.w.request("RACE_ANSWER", {"chest_id": chest.chest_id, "answer": right_answer(chest), "level": 3})
    res = alice.w.wait(lambda m: m["type"] == "RACE_RESULT")["payload"]
    assert res["verdict"] == "ok" and res["points"] == chest.value + 3
    taken = bob.w.wait(lambda m: m["type"] == "RACE_RESULT")["payload"]
    assert taken["verdict"] == "taken"
    gone = bob.w.wait(lambda m: m["type"] == "RACE_CHEST_GONE")["payload"]
    assert gone["by"] == "alice"

    other = next(iter(game.chests.values()))
    game.racers["bob"].x, game.racers["bob"].z = other.x, other.z
    bob.w.request("RACE_OPEN", {"chest_id": other.chest_id})
    bob.w.request("RACE_ANSWER", {"chest_id": other.chest_id, "answer": wrong_answer(other), "level": 3})

    # 時間到：Hub 的時鐘呼叫 tick() 結束比賽
    clock.t += R.DURATION + 1
    end = alice.w.wait(lambda m: m["type"] == "RACE_END")["payload"]
    assert end["leaderboard"][0]["user"] == "alice"
    upd = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert upd is not None
    bob.w.wait(lambda m: m["type"] == "RACE_END")
    assert bob.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]["lesson_added"] >= 1

    for p in (alice, bob):
        p.w.request("LEAVE_ROOM")
    assert hub.lobby.room_of("alice") is None


def test_race_errors(app, players):
    alice, bob = players("alice"), players("bob")
    _, room, _ = start_race(app, alice, bob)
    alice.w.wait(lambda m: m["type"] == "RACE_START")
    far = max(room.game.chests.values(), key=lambda c: abs(c.x) + abs(c.z))
    room.game.racers["alice"].x, room.game.racers["alice"].z = -far.x, -far.z
    m = alice.w.raw_request("RACE_OPEN", {"chest_id": far.chest_id})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "TOO_FAR"
    m = alice.w.raw_request("RACE_ANSWER", {"chest_id": far.chest_id, "answer": 0, "level": 4})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "INVALID_MESSAGE"
    m = alice.w.raw_request("RACE_OPEN", {"chest_id": "nope"})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "WRONG_STEP"
