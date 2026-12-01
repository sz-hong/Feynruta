"""interfaces §5.6、§6.7、§6.8：速橋／對戰經 WebSocket、LEARNING_UPDATE、REST（歷史、學習歷程、複習、重播）、
每日一橋的錯題與到期概念。

AI 關閉（對照模式，玩家自評）；時間以 create_app(..., clock=...) 注入。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ws import Player, play_bridge_ws, token_for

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


def start(creator: Player, payload: dict, joiners=()):
    """建立場次；bridge 需加入與 START_GAME，solo／hunt／daily 建立後立即開始。"""
    code = creator.w.request("CREATE_ROOM", payload)["code"]
    for p, team in joiners:
        p.w.request("JOIN_ROOM", {"code": code, "team": team})
    if payload.get("mode", "bridge") == "bridge":
        creator.w.request("START_GAME")
    return code


def play(players_teams, verdict=lambda name, pid: "ok", level=3):
    return play_bridge_ws(players_teams, verdict=verdict, level=level)


def leave(p: Player):
    """離開已結束的場次，並把目前收到的訊息全部標為已取用（下一場從頭等待）。"""
    p.w.raw_request("LEAVE_ROOM")
    p.w.mark_all_used()


SOLO_C1 = {"pack_id": "test-pack", "concept_ids": ["c1"], "mode": "solo"}
BRIDGE_C1 = {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1}


def review_xp(update):
    return sum(x["amount"] for x in update["xp_awarded"] if x["reason"] == "review")


def p1_wrong(name, pid):
    return "wrong" if pid == "p1" else "ok"


# ======================================================================
# solo / bridge over websocket + LEARNING_UPDATE
# ======================================================================

def test_solo_game_over_websocket(players):
    alice = players("alice")
    start(alice, SOLO_C1)
    info = play([(alice, "A")])["alice"]
    asg = info["asg"]
    assert asg["bet_mode"] == "per_point"          # spec §6.3-1：只有熟練為 single
    assert asg["stage"] == "novice"
    assert asg["primer"]                             # 第一次玩這個概念：附預習短文
    assert asg["sampled"] is None
    assert info["game_start"]["mode"] == "solo"
    assert info["reveal"]["sampled"] is None
    up = info["update"]
    assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)
    for x in up["xp_awarded"]:
        assert {"reason", "amount"} <= set(x)
    assert up["lesson_added"] == 0
    assert isinstance(up["stage_changes"], list)
    assert {"code": "all_lit", "name": "全島通明", "tier": "single"} in [
        {k: b[k] for k in ("code", "name", "tier")} for b in up["new_badges"]]
    score = [m["payload"] for m in alice.w.all if m["type"] == "SCORE_REPORT" and "max" in m["payload"]]
    if not score:
        score = [alice.w.wait(lambda m: m["type"] == "SCORE_REPORT" and "max" in m["payload"])["payload"]]
    assert score[-1]["max"] == 10 and score[-1]["stars"] == 3


def test_learning_update_only_to_self(players):
    alice, bob = players("alice"), players("bob")
    start(alice, BRIDGE_C1, joiners=[(bob, "B")])
    info = play([(alice, "A"), (bob, "B")])
    assert info["alice"]["update"] and info["bob"]["update"]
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


def test_history_profile_review_after_solo(client, players, clock):
    alice = players("alice")
    start(alice, SOLO_C1)
    play([(alice, "A")])
    h = client.get("/me/history", headers=hdr(alice.token)).json()
    assert len(h) == 1
    assert {"session_id", "pack_id", "mode", "stars", "xp", "ended_at"} <= set(h[0])
    assert h[0]["pack_id"] == "test-pack" and h[0]["mode"] == "solo" and h[0]["stars"] == 3

    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert {"total_xp", "xp_by_reason", "calibration_curve", "badges", "stages", "due_reviews",
            "mode_counts"} <= set(prof)
    assert prof["mode_counts"].get("solo") == 1
    assert prof["total_xp"] > 0
    assert sum(prof["xp_by_reason"].values()) == prof["total_xp"]
    assert len(prof["calibration_curve"]) == 1
    pt = prof["calibration_curve"][0]
    assert pt["session_id"] == h[0]["session_id"]
    assert pt["average"] == 3                       # 每條重點押 3 箱且講對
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
    start(alice, SOLO_C1)
    info = play([(alice, "A")], verdict=p1_wrong, level=3)
    up0 = info["alice"]["update"]
    assert up0["lesson_added"] == 1                 # 押 3 箱卻講錯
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

    leave(alice)
    start(alice, SOLO_C1)
    info = play([(alice, "A")], level=3)
    assert info["alice"]["asg"]["primer"] is None   # 已玩過：不再附預習短文
    up7 = info["alice"]["update"]
    # 錯題第 7 天再挑戰成功 +4；該概念已到期且全部講對 +4
    assert review_xp(up7) == 8
    assert any(b["code"] == "flipper" and b["tier"] == "bronze" for b in up7["new_badges"])
    assert client.get("/me/review", headers=hdr(alice.token)).json()["lessons"] == []
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["xp_by_reason"].get("review") == 8
    assert len(client.get("/me/history", headers=hdr(alice.token)).json()) == 2


def test_failed_rechallenge_on_day7_gives_no_review_xp(client, players, clock):
    alice = players("alice")
    start(alice, SOLO_C1)
    play([(alice, "A")], verdict=p1_wrong, level=3)
    clock.now = DAY0 + timedelta(days=7)
    leave(alice)
    start(alice, SOLO_C1)
    info = play([(alice, "A")], verdict=p1_wrong, level=1)
    assert review_xp(info["alice"]["update"]) == 0
    lessons = client.get("/me/review", headers=hdr(alice.token)).json()["lessons"]
    assert any(les["point_id"] == "p1" for les in lessons)


def test_daily_after_lesson_uses_due_items(client, players, clock):
    alice = players("alice")
    start(alice, SOLO_C1)
    play([(alice, "A")], verdict=p1_wrong, level=3)
    leave(alice)
    clock.now = DAY0 + timedelta(days=1, hours=1)
    start(alice, {"mode": "daily", "pack_id": "test-pack"})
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
    assert [x["mode"] for x in h] == ["daily", "solo"]
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["mode_counts"] == {"solo": 1, "daily": 1}
    daily_badge = next(b for b in prof["badges"] if b["code"] == "daily")
    assert daily_badge["value"] == 1
    r = client.get(f"/sessions/{h[0]['session_id']}/replay", headers=hdr(alice.token))
    assert r.status_code == 200 and isinstance(r.json(), dict)


# ======================================================================
# replay
# ======================================================================

def test_replay_permissions_and_opponent_authors(client, players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    start(alice, BRIDGE_C1, joiners=[(bob, "B")])
    play([(alice, "A"), (bob, "B")])
    sid = client.get("/me/history", headers=hdr(alice.token)).json()[0]["session_id"]
    assert client.get("/me/history", headers=hdr(bob.token)).json()[0]["session_id"] == sid
    assert client.get("/me/history", headers=hdr(alice.token)).json()[0]["mode"] == "bridge"

    assert client.get(f"/sessions/{sid}/replay").status_code == 401
    r = client.get(f"/sessions/{sid}/replay", headers=hdr(carol.token))
    assert r.status_code == 403 and r.json()["code"] == "NOT_YOUR_TURN"
    r = client.get(f"/sessions/{sid + 999}/replay", headers=hdr(alice.token))
    assert r.status_code == 404 and r.json()["code"] == "ROOM_NOT_FOUND"

    ra = client.get(f"/sessions/{sid}/replay", headers=hdr(alice.token)).json()
    assert {"teams", "concepts", "score"} <= set(ra)
    c = ra["concepts"][0]
    assert c["concept_id"] == "c1"
    assert c["bridges"]["A"] and all(s.get("author") == "alice" for s in c["bridges"]["A"])
    assert c["bridges"]["B"] and all("author" not in s for s in c["bridges"]["B"])
    assert len(c["questions"]) == 2
    assert {"brightness", "max", "stars"} <= set(ra["score"])
    cb = client.get(f"/sessions/{sid}/replay", headers=hdr(bob.token)).json()["concepts"][0]
    assert all(s.get("author") == "bob" for s in cb["bridges"]["B"])
    assert all("author" not in s for s in cb["bridges"]["A"])


def test_solo_replay(client, players):
    alice = players("alice")
    start(alice, SOLO_C1)
    play([(alice, "A")])
    sid = client.get("/me/history", headers=hdr(alice.token)).json()[0]["session_id"]
    rd = client.get(f"/sessions/{sid}/replay", headers=hdr(alice.token)).json()
    assert rd["teams"]["A"] == ["alice"]
    assert len(rd["teams"]["B"]) == 1 and rd["teams"]["B"][0].startswith("AI學徒")
    assert all(s.get("author") == "alice" for s in rd["concepts"][0]["bridges"]["A"])


# ======================================================================
# stages from DB
# ======================================================================

def test_stage_from_db_used_in_bridge_game(settings, players):
    from backend.store.db import Database

    alice, bob = players("alice"), players("bob")

    async def set_stage():
        db = Database(settings.db_path)
        await db.init()
        await db.set_stage("bob", "test-pack", "ch1", "expert", False)
    asyncio.run(set_stage())
    start(alice, BRIDGE_C1, joiners=[(bob, "B")])
    a = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    b = bob.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    assert a["stage"] == "novice" and a["bet_mode"] == "per_point"
    assert b["stage"] == "expert" and b["bet_mode"] == "single" and b["sampled"] is None
    assert all(p["name"] is None for p in b["points"])
    assert a["primer"] is None and b["primer"] is None   # 對戰不附預習短文
