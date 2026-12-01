"""interfaces §5.1、§5.6：速橋經 WebSocket、LEARNING_UPDATE、REST（歷史、學習歷程、複習、重播）。

AI 關閉（對照模式，玩家自評）；時間以 create_app(..., clock=...) 注入。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.test_api_ai import WS
from backend.tests.test_api_ws import auth, send, token_for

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


class Player:
    """一個已認證的 WebSocket 連線（WS 包裝）＋ token。"""

    def __init__(self, client, name):
        self.name = name
        self.token = token_for(client, name)
        self.ctx = client.websocket_connect("/ws")
        raw = self.ctx.__enter__()
        auth(raw, self.token)
        self.w = WS(raw, name)

    def close(self):
        try:
            self.ctx.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass

    def raw_request(self, mtype, payload=None):
        self.w.req += 1
        rid = self.w.req
        send(self.w.ws, mtype, payload, req_id=rid)
        return self.w.wait(lambda m: m.get("req_id") == rid)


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
    """建立場次並開始；速橋若已自動開始，START_GAME 的錯誤可以忽略。"""
    code = creator.w.request("CREATE_ROOM", payload)["code"]
    for p, team in joiners:
        p.w.request("JOIN_ROOM", {"code": code, "team": team})
    creator.raw_request("START_GAME")
    for p in [creator, *[j for j, _ in joiners]]:
        p.w.wait(lambda m: m["type"] == "GAME_START")
    return code


def play(players_teams, verdict=lambda name, pid: "ok", level=3):
    """依步驟驅動一場遊戲到 SUMMARY。players_teams：[(Player, "A"/"B")]。回傳 {name: info}。"""
    info = {p.name: {"team": t} for p, t in players_teams}
    ps = [p for p, _ in players_teams]
    group = len(ps) > 1
    for p in ps:
        asg = p.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
        info[p.name]["asg"] = asg
        info[p.name]["points"] = [x["point_id"] for x in asg["points"]]
    cid = info[ps[0].name]["asg"]["concept_id"]

    def bets(p, stage):
        asg = info[p.name]["asg"]
        if asg.get("bet_mode") == "single":
            b = [{"point_id": "*", "level": level}]
        else:
            b = [{"point_id": x, "level": level} for x in info[p.name]["points"]]
        return {"concept_id": cid, "stage": stage, "bets": b}

    for p in ps:
        p.w.step("BET")
        p.w.request("BET", bets(p, "pre"))
    for p in ps:
        p.w.step("EXPLAIN")
        texts = {f"{p.name}說明{x}的內容": x for x in info[p.name]["points"]}
        info[p.name]["text2pid"] = texts
        p.w.request("SUBMIT_STONES", {"concept_id": cid,
                                      "stones": [{"kind": "text", "text": t} for t in texts],
                                      "chain": f"因為{p.name}的甲所以乙"})
    for p in ps:
        bridges = p.w.wait(lambda m: m["type"] == "STONES_REVEALED")["payload"]["bridges"]
        info[p.name]["bridges"] = bridges
        info[p.name]["mine"] = {s["stone_id"] for s in bridges[info[p.name]["team"]]}
        p.w.step("QA")
    if group:
        for p in ps:
            opp = "B" if info[p.name]["team"] == "A" else "A"
            target = next(s for s in info[p.name]["bridges"][opp] if not s["chain"])["stone_id"]
            p.w.request("ASK", {"concept_id": cid, "target_stone_id": target, "card": "must",
                                "text": "請問這一句的意思是什麼呢？"})
            p.w.request("ASK", {"concept_id": cid, "target_stone_id": target, "card": "cause",
                                "text": "為什麼會這樣呢？請說明原因"})
    for p in ps:
        mine = info[p.name]["mine"]
        for _ in range(2):
            q = p.w.wait(lambda m: m["type"] == "QUESTION_POSTED" and m["payload"]["target_stone_id"] in mine)
            p.w.request("ANSWER", {"question_id": q["payload"]["question_id"], "text": "因為入射角度不同"})
    for p in ps:
        p.w.step("REBET")
        p.w.request("BET", bets(p, "post"))
    for p in ps:
        p.w.step("FLAG")
        fog = p.w.wait(lambda m: m["type"] == "FOG")["payload"]
        p.w.request("PLACE_FLAGS", {"concept_id": cid, "final": False, "opponent_stone_id": None,
                                    "fog_sentence_id": fog.get("marked_sentence_id"),
                                    "fog_reason": {"choice": 0}})
    for p in ps:
        p.w.step("DISCUSS")
        p.w.request("PLACE_FLAGS", {"concept_id": cid, "final": True, "opponent_stone_id": None})
    for p in ps:
        p.w.step("MARK")
        marks = []
        for s in info[p.name]["bridges"][info[p.name]["team"]]:
            if s.get("author") != p.name:
                continue
            if s["chain"]:
                marks.append({"stone_id": s["stone_id"], "point_id": None, "verdict": "ok"})
            else:
                pid = info[p.name]["text2pid"][s["text"]]
                marks.append({"stone_id": s["stone_id"], "point_id": pid, "verdict": verdict(p.name, pid)})
        p.w.request("SELF_MARK", {"concept_id": cid, "marks": marks})
    for p in ps:
        info[p.name]["reveal"] = p.w.wait(lambda m: m["type"] == "REVEAL")["payload"]
        p.w.step("INTERLEAVE")
        item = p.w.wait(lambda m: m["type"] == "INTERLEAVE_ITEM")["payload"]
        p.w.request("INTERLEAVE_ANSWER", {"item_id": item["item_id"], "text": "我的作答"})
    for p in ps:
        p.w.step("REPAIR")
        todo = p.w.wait(lambda m: m["type"] == "REPAIR_TODO")["payload"]
        items = []
        for it in todo.get("items", []):
            item = {"point_id": it.get("point_id"), "chain": bool(it.get("chain", False)), "text": "修好的說法"}
            if it.get("needs_why"):
                item["why_wrong"] = "原本錯是因為弄反了"
            items.append(item)
        p.w.request("REPAIR", {"items": items, "flag_responses": []})
    for p in ps:
        p.w.step("SUMMARY")
        info[p.name]["update"] = p.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    return info


def leave(p: Player):
    """離開已結束的場次，並把目前收到的訊息全部標為已取用（下一場從頭等待）。"""
    p.raw_request("LEAVE_ROOM")
    p.w.used.update(range(len(p.w.all)))


SOLO_C1 = {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1, "mode": "solo"}


def review_xp(update):
    return sum(x["amount"] for x in update["xp_awarded"] if x["reason"] == "review")


# ======================================================================
# solo over websocket + LEARNING_UPDATE
# ======================================================================

def test_solo_game_over_websocket(players):
    alice = players("alice")
    start(alice, SOLO_C1)
    info = play([(alice, "A")])["alice"]
    asg = info["asg"]
    assert asg["bet_mode"] == "single"
    assert asg["stage"] == "novice"
    assert asg["primer"]                     # 第一次玩這個概念：附預習短文
    assert len(asg["sampled"]) == 2
    assert info["reveal"]["sampled"] == asg["sampled"]
    up = info["update"]
    assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)
    assert isinstance(up["xp_awarded"], list)
    for x in up["xp_awarded"]:
        assert {"reason", "amount"} <= set(x)
    assert up["lesson_added"] == 0
    assert isinstance(up["stage_changes"], list)
    # 全部講對 → ★★★ → 全島通明
    assert {"code": "all_lit", "name": "全島通明", "tier": "single"} in [
        {k: b[k] for k in ("code", "name", "tier")} for b in up["new_badges"]]
    score = [m["payload"] for m in alice.w.all if m["type"] == "SCORE_REPORT" and "max" in m["payload"]]
    assert score and score[-1]["max"] == 10


def test_learning_update_only_to_self(players):
    alice, bob = players("alice"), players("bob")
    start(alice, {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1}, joiners=[(bob, "B")])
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
    play([(alice, "A")], verdict=lambda n, pid: "ok")
    hist = client.get("/me/history", headers=hdr(alice.token))
    assert hist.status_code == 200
    h = hist.json()
    assert len(h) == 1
    assert {"session_id", "pack_id", "mode", "stars", "xp", "ended_at"} <= set(h[0])
    assert h[0]["pack_id"] == "test-pack" and h[0]["mode"] == "solo" and h[0]["stars"] == 3

    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert {"total_xp", "xp_by_reason", "calibration_curve", "badges", "stages", "due_reviews"} <= set(prof)
    assert prof["total_xp"] > 0
    assert sum(prof["xp_by_reason"].values()) == prof["total_xp"]
    assert len(prof["calibration_curve"]) == 1
    pt = prof["calibration_curve"][0]
    assert {"session_id", "ended_at", "average"} <= set(pt)
    assert pt["session_id"] == h[0]["session_id"]
    assert pt["average"] == 3                     # 單一押注 3 箱、兩條抽查都講對，pre／post 共 4 次 +3
    assert len(prof["badges"]) == 12
    for b in prof["badges"]:
        assert {"code", "name", "tier", "value", "next"} <= set(b)
    assert {"pack_id": "test-pack", "chapter_id": "ch1"} in [
        {k: s[k] for k in ("pack_id", "chapter_id")} for s in prof["stages"]]
    for s in prof["stages"]:
        assert {"pack_id", "chapter_id", "stage", "probe_passed"} <= set(s)
    assert isinstance(prof["due_reviews"], int)

    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert rev["lessons"] == []
    # 第一次玩過 → next_due = day0 + 1 天
    assert [(c["pack_id"], c["concept_id"]) for c in rev["concepts_due"]] in ([], [("test-pack", "c1")])
    clock.now = DAY0 + timedelta(days=2)
    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert [(c["pack_id"], c["concept_id"]) for c in rev["concepts_due"]] == [("test-pack", "c1")]
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["due_reviews"] >= 1


# ======================================================================
# lessons & review XP with injected clock
# ======================================================================

def test_lesson_day0_then_flip_on_day7(client, players, clock):
    alice = players("alice")
    start(alice, SOLO_C1)
    # 第 0 天：押 3 箱，把一條抽查重點講錯 → 錯題本新增 1 筆
    asg = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT", limit=300)
    alice.w.used.discard(alice.w.all.index(asg))         # 讓 play() 再取一次
    bad = asg["payload"]["sampled"][0]
    info = play([(alice, "A")], verdict=lambda n, pid: "wrong" if pid == bad else "ok", level=3)
    up0 = info["alice"]["update"]
    assert up0["lesson_added"] == 1
    assert review_xp(up0) == 0
    rev = client.get("/me/review", headers=hdr(alice.token)).json()
    assert len(rev["lessons"]) == 1
    les = rev["lessons"][0]
    assert les["concept_id"] == "c1" and les["point_id"] == bad
    assert les.get("due") == "waiting"                    # 第 0 天：還沒到第 1 天
    clock.now = DAY0 + timedelta(days=1, hours=1)
    les = client.get("/me/review", headers=hdr(alice.token)).json()["lessons"][0]
    assert les.get("due") == "d1"
    clock.now = DAY0 + timedelta(days=7)
    les = client.get("/me/review", headers=hdr(alice.token)).json()["lessons"][0]
    assert les.get("due") == "d7"

    # 第 7 天：再玩一次同一概念，全部講對
    leave(alice)
    start(alice, SOLO_C1)
    info = play([(alice, "A")], verdict=lambda n, pid: "ok", level=3)
    assert info["alice"]["asg"]["primer"] is None         # 已玩過：不再附預習短文
    up7 = info["alice"]["update"]
    # 錯題第 7 天再挑戰成功 +4；另外該概念 next_due（第 1 天）已到且全部講對，概念到期複習再 +4
    # spec §5.6: 「給複習光點（xp_ledger，reason "review"）」；「複習光點：再挑戰得到的光點；加上『概念到期複習』」
    # → 兩者的 reason 都是 "review"
    assert review_xp(up7) == 8
    assert any(b["code"] == "flipper" and b["tier"] == "bronze" for b in up7["new_badges"])
    assert client.get("/me/review", headers=hdr(alice.token)).json()["lessons"] == []
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["xp_by_reason"].get("review") == 8
    assert len(client.get("/me/history", headers=hdr(alice.token)).json()) == 2


def test_failed_rechallenge_on_day7_gives_no_review_xp(client, players, clock):
    alice = players("alice")
    start(alice, SOLO_C1)
    asg = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")
    alice.w.used.discard(alice.w.all.index(asg))
    bad = asg["payload"]["sampled"][0]
    play([(alice, "A")], verdict=lambda n, pid: "wrong" if pid == bad else "ok", level=3)
    clock.now = DAY0 + timedelta(days=7)
    leave(alice)
    start(alice, SOLO_C1)
    info = play([(alice, "A")], verdict=lambda n, pid: "wrong" if pid == bad else "ok", level=1)
    assert review_xp(info["alice"]["update"]) == 0
    lessons = client.get("/me/review", headers=hdr(alice.token)).json()["lessons"]
    assert any(l["point_id"] == bad for l in lessons)


# ======================================================================
# replay
# ======================================================================

def test_replay_permissions_and_opponent_authors(client, players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    start(alice, {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1}, joiners=[(bob, "B")])
    play([(alice, "A"), (bob, "B")])
    sid = client.get("/me/history", headers=hdr(alice.token)).json()[0]["session_id"]
    assert client.get("/me/history", headers=hdr(bob.token)).json()[0]["session_id"] == sid

    r = client.get(f"/sessions/{sid}/replay")
    assert r.status_code == 401
    r = client.get(f"/sessions/{sid}/replay", headers=hdr(carol.token))
    assert r.status_code == 403 and r.json()["code"] == "NOT_YOUR_TURN"
    r = client.get(f"/sessions/{sid + 999}/replay", headers=hdr(alice.token))
    assert r.status_code == 404 and r.json()["code"] == "ROOM_NOT_FOUND"

    ra = client.get(f"/sessions/{sid}/replay", headers=hdr(alice.token))
    assert ra.status_code == 200
    ra = ra.json()
    assert {"teams", "concepts", "score"} <= set(ra)
    c = ra["concepts"][0]
    assert c["concept_id"] == "c1"
    assert c["bridges"]["A"] and all(s.get("author") == "alice" for s in c["bridges"]["A"])
    assert c["bridges"]["B"] and all("author" not in s for s in c["bridges"]["B"])
    assert len(c["questions"]) == 4
    assert {"brightness", "max", "stars"} <= set(ra["score"])

    rb = client.get(f"/sessions/{sid}/replay", headers=hdr(bob.token)).json()
    cb = rb["concepts"][0]
    assert all(s.get("author") == "bob" for s in cb["bridges"]["B"])
    assert all("author" not in s for s in cb["bridges"]["A"])


def test_solo_replay(client, players):
    alice = players("alice")
    start(alice, SOLO_C1)
    play([(alice, "A")])
    sid = client.get("/me/history", headers=hdr(alice.token)).json()[0]["session_id"]
    r = client.get(f"/sessions/{sid}/replay", headers=hdr(alice.token))
    assert r.status_code == 200
    rd = r.json()
    assert rd["teams"]["A"] == ["alice"]
    assert len(rd["teams"]["B"]) == 1 and rd["teams"]["B"][0].startswith("AI學徒")   # 學徒名稱照常顯示
    assert all(s.get("author") == "alice" for s in rd["concepts"][0]["bridges"]["A"])


# ======================================================================
# CREATE_ROOM validation
# ======================================================================

def expect_error(p: Player, mtype, payload, code):
    m = p.raw_request(mtype, payload)
    assert m["type"] == "ERROR", m
    assert m["payload"]["code"] == code


def test_solo_requires_exactly_one_concept(players):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", {"pack_id": "test-pack", "concept_ids": ["c1", "c2"], "team_size": 1,
                                        "mode": "solo"}, "INVALID_MESSAGE")


def test_solo_ignores_team_size_and_ai_fill(players):
    alice = players("alice")
    start(alice, {"pack_id": "test-pack", "concept_ids": ["c2"], "team_size": 2, "ai_fill": False,
                  "mode": "solo"})
    asg = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    assert asg["concept_id"] == "c2"
    assert len(asg["points"]) == 4                    # 玩家負責全部重點


def test_probe_only_in_solo(players):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1,
                                        "mode": "group", "probe": True}, "INVALID_MESSAGE")


def test_probe_requires_transition_stage(players):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", {**SOLO_C1, "probe": True}, "INVALID_MESSAGE")


def test_probe_allowed_in_transition(settings, players):
    from backend.store.db import Database

    alice = players("alice")

    async def set_stage():
        db = Database(settings.db_path)
        await db.init()
        await db.set_stage("alice", "test-pack", "ch1", "transition", False)
    asyncio.run(set_stage())

    start(alice, {**SOLO_C1, "probe": True})
    asg = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    assert asg["bet_mode"] == "single"
    assert asg["sampled"] is None
    assert all(p["name"] is None for p in asg["points"])


def test_stage_from_db_used_in_group_game(settings, players):
    from backend.store.db import Database

    alice, bob = players("alice"), players("bob")

    async def set_stage():
        db = Database(settings.db_path)
        await db.init()
        await db.set_stage("bob", "test-pack", "ch1", "expert", True)
    asyncio.run(set_stage())
    start(alice, {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1}, joiners=[(bob, "B")])
    a = alice.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    b = bob.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
    assert a["stage"] == "novice" and a["bet_mode"] == "per_point"
    assert b["stage"] == "expert" and b["bet_mode"] == "single"
    assert all(p["name"] is None for p in b["points"])
    assert a["primer"] is None and b["primer"] is None   # 團體模式不附預習短文
