"""interfaces §5.6、§6.7、§6.8：LEARNING_UPDATE、REST（歷史、學習歷程、複習、重播）、每日一橋的錯題與到期概念。
v9：學習紀錄的來源從速橋改為島嶼探險（specs/expedition.md §13）；押 2–3 卻講錯的重點進錯題本。

AI 關閉（對照模式，玩家自評）；時間以 create_app(..., clock=...) 注入。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ws import Player, send, token_for

main = pytest.importorskip("backend.main")

DAY0 = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock(DAY0)


@pytest.fixture
def settings(tmp_path, packs_dir):
    return Settings(db_path=str(tmp_path / "m3api.db"), packs_dir=str(packs_dir))


@pytest.fixture
def client(settings, clock):
    app = main.create_app(settings, clock=clock)
    with TestClient(app) as c:
        yield c


def hdr(token):
    return {"Authorization": f"Bearer {token}"}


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


EXP = {"mode": "expedition", "pack_id": "test-pack", "team_size": 2}
VILLAGER = "z0-villager-0"            # 負責 c1 的重點 p1


def enter(p: Player, payload=None) -> dict:
    """出航並登上探險島，回傳 EXP_WORLD。"""
    p.w.request("CREATE_ROOM", payload or EXP)
    w = p.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
    p.w.wait(lambda m: m["type"] == "EXP_STATE")
    return w


def talk(p: Player, world: dict, eid: str, level: int, verdict: str) -> dict:
    """走到村民旁邊、用自己的話解釋（沒有 AI：對照答案卡自評）。"""
    e = next(x for x in world["encounters"] if x["encounter_id"] == eid)
    time.sleep(0.06)                   # 移動有節流
    send(p.w.ws, "EXP_MOVE", {"x": e["x"], "z": e["z"] + 1, "heading": 0})
    q = p.w.request("EXP_INTERACT", {"encounter_id": eid})["encounter"]["question"]
    assert q["type"] == "talk" and q["point_id"] == "p1"
    check = p.w.request("EXP_ANSWER", {"encounter_id": eid, "level": level, "answer": "地軸是傾斜的，所以有季節"})
    assert "check" in check
    return p.w.request("EXP_SELF_MARK", {"encounter_id": eid, "verdict": verdict})["result"]


def leave(p: Player) -> dict:
    """離開探險島：這一趟寫入學習紀錄，回傳 LEARNING_UPDATE；之後的等待從頭開始。"""
    p.w.request("LEAVE_ROOM")
    up = p.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    p.w.mark_all_used()
    return up


def review_xp(update):
    return sum(x["amount"] for x in update["xp_awarded"] if x["reason"] == "review")


# ======================================================================
# expedition over websocket + LEARNING_UPDATE
# ======================================================================

def test_expedition_visit_sends_learning_update(players):
    alice = players("alice")
    w = enter(alice)
    res = talk(alice, w, VILLAGER, 3, "ok")
    assert res["verdict"] == "ok" and res["lights"] == 3 and res["completed"]
    up = leave(alice)
    assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)
    assert up["lesson_added"] == 0 and isinstance(up["stage_changes"], list)


def test_learning_update_only_to_self(players):
    alice, bob = players("alice"), players("bob")
    code = alice.w.request("CREATE_ROOM", EXP)["code"]
    w = alice.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    wb = bob.w.wait(lambda m: m["type"] == "EXP_WORLD")["payload"]
    talk(alice, w, VILLAGER, 2, "ok")
    talk(bob, wb, VILLAGER, 2, "ok")      # 進度各自獨立：同一位村民兩個人都可以完成
    assert leave(alice) and leave(bob)
    assert len([m for m in alice.w.all if m["type"] == "LEARNING_UPDATE"]) == 1
    assert len([m for m in bob.w.all if m["type"] == "LEARNING_UPDATE"]) == 1


# ======================================================================
# REST
# ======================================================================

@pytest.mark.parametrize("path", ["/me/history", "/me/profile", "/me/review", "/sessions/1/replay"])
def test_rest_requires_token(client, path):
    r = client.get(path)
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHORIZED"
    r = client.get(path, headers=hdr("not-a-token"))
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHORIZED"


def test_rest_empty_user(client):
    tok = token_for(client, "carol")
    assert client.get("/me/history", headers=hdr(tok)).json() == []
    prof = client.get("/me/profile", headers=hdr(tok)).json()
    assert prof["total_xp"] == 0
    assert len(prof["badges"]) == 12
    rev = client.get("/me/review", headers=hdr(tok)).json()
    assert rev["lessons"] == [] and rev["concepts_due"] == []


def test_history_profile_review_after_expedition(client, players, clock):
    alice = players("alice")
    w = enter(alice)
    talk(alice, w, VILLAGER, 3, "ok")
    leave(alice)
    h = client.get("/me/history", headers=hdr(alice.token)).json()
    assert len(h) == 1
    assert {"session_id", "pack_id", "mode", "stars", "xp", "ended_at"} <= set(h[0])
    assert h[0]["pack_id"] == "test-pack" and h[0]["mode"] == "expedition" and h[0]["xp"] == 3

    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert {"total_xp", "xp_by_reason", "calibration_curve", "badges", "stages", "due_reviews",
            "mode_counts"} <= set(prof)
    assert prof["mode_counts"].get("expedition") == 1
    assert prof["total_xp"] > 0
    assert sum(prof["xp_by_reason"].values()) == prof["total_xp"]
    assert len(prof["calibration_curve"]) == 1
    pt = prof["calibration_curve"][0]
    assert pt["session_id"] == h[0]["session_id"]
    assert pt["average"] == 3                       # 押 3 且講對
    codes = {b["code"] for b in prof["badges"]}
    assert len(prof["badges"]) == 12
    assert "daily" in codes and "author" not in codes     # spec §6.8：出題人改為每日一橋
    for st in prof["stages"]:
        assert {"pack_id", "chapter_id", "stage"} <= set(st)
        assert st["stage"] in ("novice", "expert")

    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert rev["lessons"] == []
    clock.now = DAY0 + timedelta(days=2)
    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert [(c["pack_id"], c["concept_id"]) for c in rev["concepts_due"]] == [("test-pack", "c1")]


# ======================================================================
# lessons & review XP with injected clock
# ======================================================================

def test_lesson_day0_then_flip_on_day7(client, players, clock):
    alice = players("alice")
    w = enter(alice)
    assert talk(alice, w, VILLAGER, 3, "wrong")["hp_loss"] == 3
    up0 = leave(alice)
    assert up0["lesson_added"] == 1                 # 押 3 卻講錯
    assert review_xp(up0) == 0
    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert len(rev["lessons"]) == 1
    les = rev["lessons"][0]
    assert les["concept_id"] == "c1" and les["point_id"] == "p1"
    assert les.get("due") == "waiting"
    clock.now = DAY0 + timedelta(days=1, hours=1)
    assert client.get("/me/review", headers=hdr(alice.token)).json()["lessons"][0].get("due") == "d1"
    clock.now = DAY0 + timedelta(days=7)
    assert client.get("/me/review", headers=hdr(alice.token)).json()["lessons"][0].get("due") == "d7"

    w = enter(alice)                                # 從存檔接續：村民的委託還在
    assert talk(alice, w, VILLAGER, 3, "ok")["completed"]
    up7 = leave(alice)
    # 錯題第 7 天再挑戰成功 +4；該概念已到期且這一趟全部講對 +4
    assert review_xp(up7) == 8
    assert any(b["code"] == "flipper" and b["tier"] == "bronze" for b in up7["new_badges"])
    assert client.get("/me/review", headers=hdr(alice.token)).json()["lessons"] == []
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["xp_by_reason"].get("review") == 8
    assert len(client.get("/me/history", headers=hdr(alice.token)).json()) == 2


def test_failed_rechallenge_on_day7_gives_no_review_xp(client, players, clock):
    alice = players("alice")
    w = enter(alice)
    talk(alice, w, VILLAGER, 3, "wrong")
    leave(alice)
    clock.now = DAY0 + timedelta(days=7)
    w = enter(alice)
    talk(alice, w, VILLAGER, 1, "wrong")
    assert review_xp(leave(alice)) == 0
    lessons = client.get("/me/review", headers=hdr(alice.token)).json()["lessons"]
    assert any(les["point_id"] == "p1" for les in lessons)


def test_daily_after_lesson_uses_due_items(client, players, clock):
    alice = players("alice")
    w = enter(alice)
    talk(alice, w, VILLAGER, 3, "wrong")
    leave(alice)
    clock.now = DAY0 + timedelta(days=1, hours=1)
    alice.w.request("CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    alice.w.wait(lambda m: m["type"] == "GAME_START" and m["payload"]["mode"] == "daily")
    items = alice.w.wait(lambda m: m["type"] == "DAILY_ITEMS")["payload"]["items"]
    # spec §6.8 daily_items：到期錯題 → 到期概念 → 不足 3 題補練習題
    assert [i["item_id"] for i in items] == ["d1", "d2", "d3"]
    assert (items[0]["kind"], items[0]["concept_id"], items[0]["point_id"]) == ("lesson", "c1", "p1")
    assert (items[1]["kind"], items[1]["concept_id"]) == ("concept", "c1")
    assert items[2]["kind"] == "practice"
    for it in items:
        alice.w.request("RECALL", {"item_id": it["item_id"], "text": "我記得是這樣的"})
        alice.w.wait(lambda m: m["type"] == "RECALL_CHECK" and m["payload"]["item_id"] == it["item_id"])
        alice.w.request("RECALL_MARK", {"item_id": it["item_id"], "verdict": "ok"})
        alice.w.wait(lambda m: m["type"] == "RECALL_RESULT" and m["payload"]["item_id"] == it["item_id"])
    alice.w.step("SUMMARY")
    up = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert review_xp(up) == 4 + 4                   # 錯題第 1 天 +4；到期概念講對 +4
    h = client.get("/me/history", headers=hdr(alice.token)).json()
    assert [x["mode"] for x in h] == ["daily", "expedition"]
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["mode_counts"] == {"expedition": 1, "daily": 1}
    daily_badge = next(b for b in prof["badges"] if b["code"] == "daily")
    assert daily_badge["value"] == 1
    r = client.get(f"/sessions/{h[0]['session_id']}/replay", headers=hdr(alice.token))
    assert r.status_code == 200 and isinstance(r.json(), dict)


# ======================================================================
# replay
# ======================================================================

def test_replay_permissions(client, players):
    alice, carol = players("alice"), players("carol")
    alice.w.request("CREATE_ROOM", {"mode": "hunt", "pack_id": "test-pack", "concept_ids": ["c1"], "difficulty": "easy"})
    while True:
        rnd = alice.w.wait(lambda m: m["type"] == "HUNT_ROUND")["payload"]
        alice.w.request("HUNT", {"round": rnd["round"], "sentence_ids": [rnd["marked_sentence_id"]],
                                 "reason": {"choice": 0, "text": None}})
        alice.w.wait(lambda m: m["type"] == "HUNT_RESULT")
        if rnd["round"] == rnd["total"]:
            break
    alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")
    sid = client.get("/me/history", headers=hdr(alice.token)).json()[0]["session_id"]
    assert client.get(f"/sessions/{sid}/replay").status_code == 401
    r = client.get(f"/sessions/{sid}/replay", headers=hdr(carol.token))
    assert r.status_code == 403 and r.json()["code"] == "NOT_YOUR_TURN"
    r = client.get(f"/sessions/{sid + 999}/replay", headers=hdr(alice.token))
    assert r.status_code == 404 and r.json()["code"] == "ROOM_NOT_FOUND"
    assert client.get(f"/sessions/{sid}/replay", headers=hdr(alice.token)).json()["mode"] == "hunt"
