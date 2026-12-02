"""interfaces §6.7、protocol 3.0 §4–§6、§8.8：抓冒牌句與每日一橋經 WebSocket 建立並玩完一場（AI 關閉、注入時鐘）。
築橋對戰與速橋已在 v9 移除（specs/expedition.md §15）；真假大考驗見 test_fib_api.py，島嶼探險見 test_expedition_api.py。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ws import Player

main = pytest.importorskip("backend.main")

NOW = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(tmp_path, packs_dir):
    s = Settings(db_path=str(tmp_path / "modes.db"), packs_dir=str(packs_dir))
    app = main.create_app(s, clock=lambda: NOW)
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


def expect_error(p: Player, mtype, payload, code):
    m = p.w.raw_request(mtype, payload)
    assert m["type"] == "ERROR", m
    assert m["payload"]["code"] == code


def seen_or_wait(p: Player, pred):
    got = [m["payload"] for m in p.w.all if pred(m)]
    return got[-1] if got else p.w.wait(pred)["payload"]


def personal_score(p: Player):
    return seen_or_wait(p, lambda m: m["type"] == "SCORE_REPORT" and "xp" in m["payload"])


def public_score(p: Player):
    return seen_or_wait(p, lambda m: m["type"] == "SCORE_REPORT" and "max" in m["payload"])


# ======================================================================
# one full game per mode
# ======================================================================

def test_hunt_full_game(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"],
                                    "difficulty": "easy"})
    gs = alice.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
    assert gs["mode"] == "hunt"
    alice.w.step("HUNT")
    total = None
    for n in range(1, 10):
        rnd = alice.w.wait(lambda m: m["type"] == "HUNT_ROUND")["payload"]
        assert rnd["round"] == n
        total = rnd["total"]
        assert rnd["marked_sentence_id"]
        res = alice.w.request("HUNT", {"round": n, "sentence_ids": [rnd["marked_sentence_id"]],
                                       "reason": {"choice": 0, "text": None}})
        assert res["points"] == 2 and res["round"] == n
        hr = alice.w.wait(lambda m: m["type"] == "HUNT_RESULT")["payload"]
        assert hr["error_sentence_ids"] == [rnd["marked_sentence_id"]]
        if n == total:
            break
    assert total == 2
    alice.w.step("SUMMARY")
    sc = personal_score(alice)
    assert sc["xp"] == 4 and sc["hits"] == 2
    up = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)


def test_hunt_errors_over_ws(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1", "c2"],
                                    "difficulty": "normal"})
    rnd = alice.w.wait(lambda m: m["type"] == "HUNT_ROUND")["payload"]
    assert rnd["total"] == 4 and rnd["marked_sentence_id"] is None
    ids = [s["sentence_id"] for s in rnd["sentences"]]
    expect_error(alice, "HUNT", {"round": 2, "sentence_ids": [], "reason": None}, "WRONG_STEP")
    expect_error(alice, "HUNT", {"round": 1, "sentence_ids": ids[:2], "reason": None}, "INVALID_MESSAGE")
    expect_error(alice, "HUNT", {"round": 1, "sentence_ids": ["nope"], "reason": None}, "INVALID_MESSAGE")
    expect_error(alice, "RECALL", {"item_id": "d1", "text": "x"}, "WRONG_STEP")


def test_daily_full_game_manual(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    gs = alice.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
    assert gs["mode"] == "daily"
    alice.w.step("DAILY")
    items = alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")["payload"]["items"]
    # 新使用者：沒有錯題與到期概念 → 補 3 題練習題（spec §6.8）
    assert [i["item_id"] for i in items] == ["d1", "d2", "d3"]
    assert all(i["kind"] == "practice" for i in items)
    for i in items:
        assert i["prompt"].startswith("用 1–2 句講清楚「") and i["prompt"].endswith("」。")
    verdicts = ["ok", "partial", "wrong"]
    for it, v in zip(items, verdicts):
        alice.w.request("RECALL", {"item_id": it["item_id"], "text": "我記得是這樣的"})
        chk = alice.w.wait(lambda m: m["type"] == "RECALL_CHECK" and m["payload"]["item_id"] == it["item_id"])
        assert {"name", "content", "source"} <= set(chk["payload"]["answer"])
        alice.w.request("RECALL_MARK", {"item_id": it["item_id"], "verdict": v})
        r = alice.w.wait(lambda m: m["type"] == "RECALL_RESULT" and m["payload"]["item_id"] == it["item_id"])
        assert r["payload"]["verdict"] == v
    alice.w.step("SUMMARY")
    sc = personal_score(alice)
    assert sc["xp"] == 3
    grid = sc["grid"]
    grid = [c for c in grid if c.strip()] if isinstance(grid, str) else list(grid)
    assert grid == ["🟩", "🟨", "🟥"]
    up = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert sum(x["amount"] for x in up["xp_awarded"] if x["reason"] == "review") == 0   # 練習題不給複習分數


def test_daily_errors_over_ws(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")
    expect_error(alice, "RECALL", {"item_id": "zz", "text": "x"}, "INVALID_MESSAGE")
    expect_error(alice, "RECALL_MARK", {"item_id": "d1", "verdict": "ok"}, "WRONG_STEP")
    alice.w.request("RECALL", {"item_id": "d1", "text": "x"})
    expect_error(alice, "RECALL", {"item_id": "d1", "text": "x"}, "ALREADY_SUBMITTED")
    expect_error(alice, "RECALL", {"item_id": "d2", "text": "x" * 161}, "INVALID_MESSAGE")


def test_next_game_after_leaving(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"],
                                    "difficulty": "hard"})
    expect_error(alice, "CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"}, "ALREADY_IN_ROOM")
    alice.w.raw_request("LEAVE_ROOM")
    alice.w.mark_all_used()
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")


# ======================================================================
# CREATE_ROOM validation, JOIN_ROOM, LIST_ROOMS
# ======================================================================

@pytest.mark.parametrize("payload", [
    {"mode": "bridge", "pack_id": "test-pack", "concept_ids": ["c1"]},      # v9 移除
    {"mode": "solo", "pack_id": "test-pack", "concept_ids": ["c1"]},        # v9 移除
    {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1},         # mode 必填
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": []},
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1", "c2", "c3", "c1"]},
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["zz"]},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["zz"]},
    {"mode": "daily", "pack_id": "no-such-pack"},
    {"mode": "expedition", "pack_id": "no-such-pack"},
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"], "difficulty": "extreme"},
    {"mode": "group", "pack_id": "test-pack", "concept_ids": ["c1"]},
], ids=lambda p: f"{p.get('mode', 'default')}-{len(p.get('concept_ids', []))}")
def test_create_room_validation(players, payload):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", payload, "INVALID_MESSAGE")
    # 失敗後仍可建立場次
    alice.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"]})


def test_join_single_player_room_is_team_full(players):
    bob, carol = players("bob"), players("carol")
    codes = [carol.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"]})["code"]]
    for code in codes:
        for team in ("A", "B"):
            expect_error(bob, "JOIN_ROOM", {"code": code, "team": team}, "TEAM_FULL")


def test_join_daily_room_is_team_full(players):
    alice, bob = players("alice"), players("bob")
    code = alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})["code"]
    expect_error(bob, "JOIN_ROOM", {"code": code, "team": "B"}, "TEAM_FULL")


def test_list_rooms_and_lobby_status_include_mode(players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    b_code = alice.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 2})["code"]
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]
    assert st["mode"] == "fib"
    assert {"teams", "capacity", "missing", "can_start"} <= set(st)
    h_code = carol.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"],
                                             "difficulty": "easy"})["code"]
    rooms = {r["code"]: r for r in bob.w.request("LIST_ROOMS")["rooms"]}
    assert rooms[b_code]["mode"] == "fib" and rooms[b_code]["status"] == "LOBBY"
    for r in rooms.values():
        assert {"code", "pack_title", "mode", "members", "capacity", "status", "current_step"} <= set(r)
    if h_code in rooms:   # spec 未規定單人場次是否列在清單中；若列出，mode 必須正確
        assert rooms[h_code]["mode"] == "hunt" and rooms[h_code]["status"] == "PLAYING"
