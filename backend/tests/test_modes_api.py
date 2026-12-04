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


def say(it: dict, verdict: str) -> str:
    """test-pack 裡，沒有 AI 時自動比對會判成 verdict 的一句話（不讓玩家自評，v11.3）。"""
    n = "一二三"[int(it["concept_id"][1:]) - 1]
    return {"ok": f"概念{n}的第 {it['point_id'][1:]} 條重點內容", "partial": "概念的重點", "wrong": "不知道"}[verdict]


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
        alice.w.request("RECALL", {"item_id": it["item_id"], "text": say(it, v)})      # 沒有 AI：自動比對
        r = alice.w.wait(lambda m: m["type"] == "RECALL_RESULT" and m["payload"]["item_id"] == it["item_id"])
        assert r["payload"]["verdict"] == v and r["payload"]["judge"] == "auto"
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
    expect_error(alice, "RECALL_MARK", {"item_id": "d1", "verdict": "ok"}, "INVALID_MESSAGE")   # 自評已移除
    alice.w.request("RECALL", {"item_id": "d1", "text": "x"})
    expect_error(alice, "RECALL", {"item_id": "d1", "text": "x"}, "ALREADY_SUBMITTED")
    expect_error(alice, "RECALL", {"item_id": "d2", "text": "x" * 161}, "INVALID_MESSAGE")


def test_next_game_after_leaving(players):
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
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
    {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"]},         # v10 移除
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": []},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1", "c2", "c3", "c1"]},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["zz"]},
    {"mode": "daily", "pack_id": "no-such-pack"},
    {"mode": "expedition", "pack_id": "no-such-pack"},
    {"mode": "group", "pack_id": "test-pack", "concept_ids": ["c1"]},
], ids=lambda p: f"{p.get('mode', 'default')}-{len(p.get('concept_ids', []))}")
def test_create_room_validation(players, payload):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", payload, "INVALID_MESSAGE")
    # 失敗後仍可建立場次
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})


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
    h_code = carol.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})["code"]
    rooms = {r["code"]: r for r in bob.w.request("LIST_ROOMS")["rooms"]}
    assert rooms[b_code]["mode"] == "fib" and rooms[b_code]["status"] == "LOBBY"
    for r in rooms.values():
        assert {"code", "pack_title", "mode", "members", "capacity", "status", "current_step"} <= set(r)
    if h_code in rooms:   # spec 未規定單人場次是否列在清單中；若列出，mode 必須正確
        assert rooms[h_code]["mode"] == "daily" and rooms[h_code]["status"] == "PLAYING"
