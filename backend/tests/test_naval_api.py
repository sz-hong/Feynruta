"""specs/naval.md §4、§7：海上砲戰經 WebSocket 建立、分隊、開始、開船、開砲，打沉後寫入學習紀錄。"""
from __future__ import annotations

import math
import time

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.game import naval as N
from backend.tests.test_api_ws import Player, send
from backend.tests.test_naval import right_answer, wrong_answer

main = pytest.importorskip("backend.main")


class Clock:
    def __init__(self):
        self.t = time.monotonic()

    def __call__(self):
        return self.t


@pytest.fixture
def app(tmp_path, packs_dir):
    s = Settings(db_path=str(tmp_path / "naval.db"), packs_dir=str(packs_dir))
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


def start_battle(app, alice, bob):
    hub = app.state.hub
    hub.tick_sec = 0.02
    code = alice.w.request("CREATE_ROOM", {"mode": "naval", "pack_id": "test-pack", "team_size": 1})["code"]
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]
    assert st["mode"] == "naval" and st["capacity"] == 2 and st["missing"] == 1 and not st["can_start"]
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS" and m["payload"]["can_start"])["payload"]
    assert st["teams"] == {"A": ["alice"], "B": ["bob"]}
    room = hub.lobby.room_of("alice")
    clock = Clock()
    alice.w.request("START_GAME")
    room.game.clock = clock
    room.game.started_at = clock.t
    for s in room.game.ships.values():
        s.last_move = clock.t
    return hub, room, clock


def test_naval_over_websocket(app, players):
    alice, bob = players("alice"), players("bob")
    hub, room, clock = start_battle(app, alice, bob)
    game = room.game
    for p, team in ((alice, "A"), (bob, "B")):
        start = p.w.wait(lambda m: m["type"] == "SEA_START")["payload"]
        assert start["me"] == p.name and start["team"] == team and start["ships"][team]["captain"] == p.name
    assert "STEP" not in alice.w.types()           # 不送 STEP（Client 才不會切到卡片畫面）

    # 船長開船：不回覆，對方收到 SEA_SHIP
    clock.t += 0.5
    send(alice.w.ws, "SEA_STEER", {"x": 2.0, "z": 18.0, "heading": 0.1})
    ship = bob.w.wait(lambda m: m["type"] == "SEA_SHIP")["payload"]
    assert ship["team"] == "A" and ship["x"] == 2.0

    # 兩艘船進入射界；alice 開砲押 3 → 自動開火
    game.ships["A"].x, game.ships["A"].z, game.ships["A"].heading = 0.0, 10.0, 0.0
    game.ships["B"].x, game.ships["B"].z, game.ships["B"].heading = 0.0, -10.0, math.pi
    q = alice.w.request("SEA_DRAW", {"action": "fire"})
    gq = game.gunners["alice"].current
    assert q["qid"] == gq.qid and q["question"]["type"] == gq.qtype
    alice.w.request("SEA_ANSWER", {"qid": gq.qid, "answer": right_answer(gq), "level": 3})
    res = alice.w.wait(lambda m: m["type"] == "SEA_RESULT")["payload"]
    assert res["effect"] == "loaded" and res["amount"] == 3
    shot = bob.w.wait(lambda m: m["type"] == "SEA_EVENT")["payload"]
    assert shot["kind"] == "shot" and shot["team"] == "A" and shot["hp"]["B"] == 7

    # bob 押 3 答錯：炸膛
    q = bob.w.request("SEA_DRAW", {"action": "fire"})
    gq = game.gunners["bob"].current
    bob.w.request("SEA_ANSWER", {"qid": gq.qid, "answer": wrong_answer(gq), "level": 3})
    ev = alice.w.wait(lambda m: m["type"] == "SEA_EVENT" and m["payload"]["kind"] == "misfire")["payload"]
    assert ev["hp"]["B"] == 4

    # 打沉：alice 再開兩砲
    for _ in range(2):
        clock.t += N.RELOAD
        alice.w.request("SEA_DRAW", {"action": "fire"})
        gq = game.gunners["alice"].current
        alice.w.request("SEA_ANSWER", {"qid": gq.qid, "answer": right_answer(gq), "level": 3})
    end = bob.w.wait(lambda m: m["type"] == "SEA_END")["payload"]
    assert end["winner"] == "A" and end["reason"] == "sunk" and end["mistakes"]
    mine = alice.w.wait(lambda m: m["type"] == "SEA_END")["payload"]
    assert mine["xp"] == 7 + 3                                      # 打到 3＋3＋1（剩 1 血就打沉）＋勝利
    assert alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"] is not None
    assert bob.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]["lesson_added"] >= 1
    for p in (alice, bob):
        p.w.request("LEAVE_ROOM")
    assert hub.lobby.room_of("alice") is None


def test_naval_time_up_by_ticker(app, players):
    alice, bob = players("alice"), players("bob")
    _, room, clock = start_battle(app, alice, bob)
    alice.w.wait(lambda m: m["type"] == "SEA_START")
    room.game.ships["B"].hp -= 1
    clock.t += N.DURATION + 1                       # Hub 的時鐘呼叫 tick() 結束比賽
    end = alice.w.wait(lambda m: m["type"] == "SEA_END")["payload"]
    assert end["winner"] == "A" and end["reason"] == "time"


def test_naval_errors(app, players):
    alice, bob = players("alice"), players("bob")
    _, room, _ = start_battle(app, alice, bob)
    alice.w.wait(lambda m: m["type"] == "SEA_START")
    m = alice.w.raw_request("SEA_ANSWER", {"qid": "q9", "answer": 0, "level": 4})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "INVALID_MESSAGE"
    m = alice.w.raw_request("SEA_ANSWER", {"qid": "q9", "answer": 0, "level": 2})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "WRONG_STEP"
    m = alice.w.raw_request("SEA_DRAW", {"action": "shoot"})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "INVALID_MESSAGE"
    alice.w.request("SEA_DRAW", {"action": "repair"})
    m = alice.w.raw_request("SEA_DRAW", {"action": "fire"})
    assert m["type"] == "ERROR" and m["payload"]["code"] == "BUSY"
