"""中途離開與重連（interfaces §5、protocol §6）。

- 主動離開（LEAVE_ROOM）不是斷線：不暫停、不把這一場之後的訊息送給離開的人。
（v9：築橋對戰與速橋移除後，以抓冒牌句（單人）與真假大考驗（多人）驗證。）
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


def _fib_room(alice, bob):
    code = alice.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1})["code"]
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    alice.w.request("START_GAME", {})
    for p in (alice, bob):
        p.w.step("FIB_WRITE")


def _types_after(p, start):
    return [m["type"] for m in p.w.all[start:]]


DAILY = {"mode": "daily", "pack_id": "test-pack"}


def test_leave_single_player_mid_game_sends_nothing_room_scoped_to_leaver(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", DAILY)
    alice.w.step("DAILY")
    start = len(alice.w.all)
    alice.w.request("LEAVE_ROOM", {})
    alice.w.request("LIST_ROOMS", {})
    assert not ROOM_SCOPED & set(_types_after(alice, start))
    # 可以馬上開新的一場
    alice.w.mark_all_used()
    alice.w.request("CREATE_ROOM", DAILY)
    alice.w.step("DAILY")


def test_leave_multiplayer_does_not_pause_others(players):
    alice, bob = players("alice"), players("bob")
    _fib_room(alice, bob)
    a0, b0 = len(alice.w.all), len(bob.w.all)
    alice.w.request("LEAVE_ROOM", {})
    left = bob.w.wait(lambda m: m["type"] == "PEER_DISCONNECTED")
    assert left["payload"]["user"] == "alice"
    bob.w.request("LIST_ROOMS", {})
    assert "SESSION_PAUSED" not in _types_after(bob, b0)
    alice.w.request("LIST_ROOMS", {})
    assert not ROOM_SCOPED & set(_types_after(alice, a0))


def test_fib_member_leave_ends_game_without_sending_room_messages_to_leaver(client, players):
    alice, bob = players("alice"), players("bob")
    _fib_room(alice, bob)
    for p in (alice, bob):
        p.w.wait(lambda m: m["type"] == "FIB_ROUND")
    alice.w.request("FIB_WRITE", {"round": 1, "text": "月亮其實會自己發光"})
    a0, b0 = len(alice.w.all), len(bob.w.all)
    bob.w.request("LEAVE_ROOM")
    client.portal.call(client.app.state.hub.flush_reports)      # 學習報告在背景寫（SYNC §11.5）：寫完再檢查誰收到
    alice.w.request("LIST_ROOMS")
    bob.w.request("LIST_ROOMS")
    assert "SCORE_REPORT" in _types_after(alice, a0)
    assert alice.w.step("SUMMARY")
    score = alice.w.wait(lambda m: m["type"] == "SCORE_REPORT")["payload"]
    assert score["rounds"] == score["xp"] == 0
    assert "LEARNING_UPDATE" in _types_after(alice, a0)
    assert not {"FIB_OPTIONS", "FIB_RESULT", "FIB_ROUND"} & set(_types_after(alice, a0))
    assert _types_after(bob, b0) == ["RESULT", "RESULT"]
    bob.w.request("CREATE_ROOM", DAILY)
    bob.w.step("DAILY")
