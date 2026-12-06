"""interfaces §7.3（大廳、Hub、學習紀錄）、protocol §4–§7：真假大考驗經 WebSocket 建立、加入、玩完一場；
LEARNING_UPDATE、history、replay、profile（迷霧獵人計入選中真的；game-rules §8）。

AI 關閉、注入時鐘。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.tests.conftest import make_pack_dict
from backend.tests.test_api_ws import Player

main = pytest.importorskip("backend.main")

NOW = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)

POINTS = {(c["concept_id"], p["point_id"]): p for c in make_pack_dict()["concepts"] for p in c["points"]}


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def client(tmp_path, packs_dir, clock):
    s = Settings(db_path=str(tmp_path / "fib.db"), packs_dir=str(packs_dir))
    app = main.create_app(s, clock=clock)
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


def hdr(token):
    return {"Authorization": f"Bearer {token}"}


def expect_error(p: Player, mtype, payload, code):
    m = p.w.raw_request(mtype, payload)
    assert m["type"] == "ERROR", m
    assert m["payload"]["code"] == code


def lobby(p: Player):
    return p.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]


def lobby_with(p: Player, n_members: int):
    """等到成員數為 n_members 的 LOBBY_STATUS。"""
    def ok(m):
        if m["type"] != "LOBBY_STATUS":
            return False
        teams = m["payload"]["teams"]
        return len(teams.get("A", [])) + len(teams.get("B", [])) == n_members
    return p.w.wait(ok)["payload"]


def fib_room(p: Player, concept_ids=("c1",), team_size=1, **extra):
    payload = {"mode": "fib", "pack_id": "test-pack", "concept_ids": list(concept_ids), "team_size": team_size,
               "ai_fill": False}           # 這些測試只有真人；AI 船長補位另見 test_ai_fill_*
    payload.update(extra)
    return p.w.request("CREATE_ROOM", payload)["code"]


FAKE = {
    "alice": "月亮其實會自己發光",
    "bob": "地球是平的而且不會轉動",
    "carol": "海水是甜的因為裡面有糖",
}


def play_fib_ws(ps, vote_for):
    """以 WebSocket 玩完一場 fib。vote_for(name) → "truth" 或另一位玩家的名字（投其假說法）。

    回傳 {name: {"game_start", "results", "score", "update", "rounds"}}。
    """
    info = {p.name: {"results": [], "rounds": []} for p in ps}
    for p in ps:
        info[p.name]["game_start"] = p.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
    total = None
    n = 0
    while True:
        n += 1
        for p in ps:
            p.w.step("FIB_WRITE")
            rnd = p.w.wait(lambda m: m["type"] == "FIB_ROUND")["payload"]
            assert rnd["round"] == n
            info[p.name]["rounds"].append(rnd)
            total = rnd["total"]
        truth = POINTS[(rnd["concept_id"], rnd["point_id"])]["content"]
        for p in ps:
            p.w.request("FIB_WRITE", {"round": n, "text": FAKE[p.name]})
        for p in ps:
            p.w.step("FIB_VOTE")
            opts = p.w.wait(lambda m: m["type"] == "FIB_OPTIONS")["payload"]
            assert opts["round"] == n
            by_text = {o["text"].strip(): o for o in opts["options"]}
            assert by_text[FAKE[p.name]]["mine"] is True
            target = vote_for(p.name)
            oid = by_text[truth if target == "truth" else FAKE[target]]["option_id"]
            p.w.request("FIB_VOTE", {"round": n, "option_id": oid})
        for p in ps:
            res = p.w.wait(lambda m: m["type"] == "FIB_RESULT")["payload"]
            assert res["round"] == n
            info[p.name]["results"].append(res)
        if n == total:
            break
    for p in ps:
        p.w.step("SUMMARY")
        info[p.name]["score"] = p.w.wait(lambda m: m["type"] == "SCORE_REPORT" and "xp" in m["payload"])["payload"]
        info[p.name]["update"] = p.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    return info


def leave_all(ps):
    for p in ps:
        p.w.raw_request("LEAVE_ROOM")
        p.w.mark_all_used()


# ======================================================================
# CREATE_ROOM validation
# ======================================================================

@pytest.mark.parametrize("payload", [
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": []},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1", "c2", "c3", "c1"]},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["zz"]},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1", "zz"]},
    {"mode": "fib", "pack_id": "no-such-pack", "concept_ids": ["c1"]},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 4},
    {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 0},
    {"mode": "bridge", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 3},
    {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 3},
], ids=["none", "four", "unknown", "one-unknown", "no-pack", "ts4", "ts0", "bridge-ts3", "default-ts3"])
def test_create_room_validation(players, payload):
    alice = players("alice")
    expect_error(alice, "CREATE_ROOM", payload, "INVALID_MESSAGE")
    # 失敗後仍可建立 fib 場次
    fib_room(alice)


@pytest.mark.parametrize("concepts", [["c1"], ["c1", "c2"], ["c1", "c2", "c3"]])
def test_create_room_concept_counts_ok(players, concepts):
    alice = players("alice")
    assert fib_room(alice, concepts)


@pytest.mark.parametrize("team_size,capacity", [(1, 2), (2, 4), (3, 6)])
def test_capacity_is_twice_team_size(players, team_size, capacity):
    alice = players("alice")
    fib_room(alice, team_size=team_size)
    st = lobby(alice)
    assert st["mode"] == "fib"
    assert st["capacity"] == capacity
    assert st["missing"] == 1
    assert st["can_start"] is False


# ======================================================================
# lobby: missing / can_start / join either team
# ======================================================================

def test_lobby_missing_and_can_start(players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    code = fib_room(alice, team_size=3)
    st = lobby(alice)
    assert (st["missing"], st["can_start"]) == (1, False)
    # spec: protocol §7「NOT_READY 人數未到齊」；fib 少於 2 人不能開始
    expect_error(alice, "START_GAME", {}, "NOT_READY")
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})       # 可選 A 隊（和建立者同隊）
    st = lobby_with(alice, 2)
    assert (st["missing"], st["can_start"]) == (0, True)
    assert set(st["teams"]["A"]) == {"alice", "bob"}
    carol.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    st = lobby_with(alice, 3)
    assert (st["missing"], st["can_start"]) == (0, True)          # 不需滿員
    assert st["capacity"] == 6
    assert st["teams"]["B"] == ["carol"]
    rooms = {r["code"]: r for r in carol.w.request("LIST_ROOMS")["rooms"]}
    assert rooms[code]["mode"] == "fib" and rooms[code]["capacity"] == 6


def test_join_team_b_and_start_two_players(players):
    alice, bob = players("alice"), players("bob")
    code = fib_room(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    st = lobby_with(alice, 2)
    assert (st["missing"], st["can_start"]) == (0, True)
    expect_error(bob, "START_GAME", {}, "NOT_CREATOR")
    alice.w.request("START_GAME")
    for p in (alice, bob):
        gs = p.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
        assert gs["mode"] == "fib"
        p.w.step("FIB_WRITE")
        rnd = p.w.wait(lambda m: m["type"] == "FIB_ROUND")["payload"]
        assert rnd["round"] == 1 and rnd["total"] == 3


def test_ai_fill_solo_full_game(players):
    """v11：吹牛大會 1 人就能開始，空位由 AI 船長補上；AI 船長也吹牛、也押注（interfaces §10）。"""
    alice = players("alice")
    code = alice.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 2})["code"]
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]
    assert (st["missing"], st["can_start"], st["ai_fill"], st["ai_seats"]) == (0, True, True, 3)
    alice.w.request("START_GAME")
    start = alice.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
    bots = start["bots"]
    assert len(bots) == 3 and "alice" not in bots
    assert sorted(start["teams"]["A"] + start["teams"]["B"]) == sorted(["alice", *bots])
    for n in (1, 2, 3):
        alice.w.step("FIB_WRITE")
        alice.w.request("FIB_WRITE", {"round": n, "text": FAKE["alice"]})
        alice.w.step("FIB_VOTE")
        opts = alice.w.wait(lambda m: m["type"] == "FIB_OPTIONS" and m["payload"]["round"] == n)["payload"]["options"]
        assert 3 <= len(opts) <= 5                                      # 真話 + 自己 + AI 船長的吹牛（相同的合併）
        theirs = next(o for o in opts if not o["mine"])
        alice.w.request("FIB_VOTE", {"round": n, "option_id": theirs["option_id"]})
        res = alice.w.wait(lambda m: m["type"] == "FIB_RESULT" and m["payload"]["round"] == n)["payload"]
        assert sum(o["votes"] for o in res["options"]) == 4             # 自己 + 3 位 AI 船長
        for o in res["options"]:
            assert set(o["ai_authors"]) <= set(bots) and not ({"author", "authors", "voters"} & set(o))
        assert any(o["ai_authors"] for o in res["options"] if not o["is_truth"])
    alice.w.step("SUMMARY")
    score = alice.w.wait(lambda m: m["type"] == "SCORE_REPORT" and "xp" in m["payload"])["payload"]
    assert {r["name"] for r in score["ranking"]} == {"alice", *bots}
    assert next(r for r in score["ranking"] if r["me"])["name"] == "alice"
    update = alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    assert "xp_awarded" in update


def test_without_ai_fill_needs_two(players):
    alice = players("alice")
    fib_room(alice)
    st = alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")["payload"]
    assert (st["missing"], st["can_start"], st["ai_seats"]) == (1, False, 0)
    expect_error(alice, "START_GAME", {}, "NOT_READY")


# ======================================================================
# full game
# ======================================================================

def start_three(players):
    alice, bob, carol = players("alice"), players("bob"), players("carol")
    code = fib_room(alice, team_size=2)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "A"})
    carol.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    alice.w.request("START_GAME")
    return alice, bob, carol


def test_three_player_full_game(players):
    ps = start_three(players)
    # alice、carol 投真的；bob 投 alice 的假說法
    info = play_fib_ws(ps, lambda name: "alice" if name == "bob" else "truth")
    for p in ps:
        assert info[p.name]["game_start"]["mode"] == "fib"
        assert len(info[p.name]["results"]) == 3
        steps = [m["payload"]["step"] for m in p.w.all if m["type"] == "STEP"]
        assert steps == ["FIB_WRITE", "FIB_VOTE"] * 3 + ["SUMMARY"]
        for r in info[p.name]["results"]:
            assert {"round", "truth_option_id", "options", "correction", "my_vote", "fooled", "points"} <= set(r)
            for o in r["options"]:
                assert not ({"author", "authors", "voters"} & set(o))
    a, b, c = (info[n]["score"] for n in ("alice", "bob", "carol"))
    assert (a["xp"], a["rounds"], a["truth_hits"], a["fooled"]) == (9, 3, 3, 3)
    assert (b["xp"], b["rounds"], b["truth_hits"], b["fooled"]) == (0, 3, 0, 0)
    assert (c["xp"], c["truth_hits"], c["fooled"]) == (6, 3, 0)
    assert [r["points"] for r in info["alice"]["results"]] == [3, 3, 3]
    for n in ("alice", "bob", "carol"):
        up = info[n]["update"]
        assert {"xp_awarded", "new_badges", "lesson_added", "stage_changes"} <= set(up)


def test_errors_over_ws(players):
    alice, bob = players("alice"), players("bob")
    code = fib_room(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    alice.w.request("START_GAME")
    rnd = alice.w.wait(lambda m: m["type"] == "FIB_ROUND")["payload"]
    truth = POINTS[(rnd["concept_id"], rnd["point_id"])]["content"]
    expect_error(alice, "FIB_WRITE", {"round": 1, "text": truth}, "TOO_CLOSE")
    expect_error(alice, "FIB_WRITE", {"round": 2, "text": FAKE["alice"]}, "WRONG_STEP")
    expect_error(alice, "FIB_WRITE", {"round": 1, "text": "短"}, "INVALID_MESSAGE")
    expect_error(alice, "FIB_VOTE", {"round": 1, "option_id": "o1"}, "WRONG_STEP")
    alice.w.request("FIB_WRITE", {"round": 1, "text": FAKE["alice"]})
    expect_error(alice, "FIB_WRITE", {"round": 1, "text": FAKE["bob"]}, "ALREADY_SUBMITTED")
    bob.w.request("FIB_WRITE", {"round": 1, "text": FAKE["bob"]})
    opts = alice.w.wait(lambda m: m["type"] == "FIB_OPTIONS")["payload"]["options"]
    mine = next(o for o in opts if o["mine"])
    expect_error(alice, "FIB_VOTE", {"round": 1, "option_id": mine["option_id"]}, "INVALID_MESSAGE")
    expect_error(alice, "FIB_VOTE", {"round": 1, "option_id": "o99"}, "INVALID_MESSAGE")


def test_history_replay_profile_and_fog_hunter(client, players, clock):
    ps = start_three(players)
    alice, bob, carol = ps
    info = play_fib_ws(ps, lambda name: "alice" if name == "bob" else "truth")
    assert not any(b["code"] == "fog_hunter" for b in info["alice"]["update"]["new_badges"])

    h = client.get("/me/history", headers=hdr(alice.token)).json()
    assert len(h) == 1 and h[0]["mode"] == "fib"
    assert h[0]["stars"] == 0 and h[0]["xp"] == 9
    sid = h[0]["session_id"]
    assert client.get("/me/history", headers=hdr(bob.token)).json()[0]["session_id"] == sid

    r = client.get(f"/sessions/{sid}/replay", headers=hdr(carol.token))
    assert r.status_code == 200
    rp = r.json()
    assert rp["mode"] == "fib" and len(rp["rounds"]) == 3
    for rd in rp["rounds"]:
        assert {"round", "point_id", "prompt", "correction", "options"} <= set(rd)
        assert sum(1 for o in rd["options"] if o["is_truth"]) == 1
        assert sum(o["votes"] for o in rd["options"]) == 3
    for name in ("alice", "bob", "carol"):
        assert f'"{name}"' not in r.text                              # 不含作者與投票者
    dave = players("dave")
    assert client.get(f"/sessions/{sid}/replay", headers=hdr(dave.token)).status_code == 403

    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["mode_counts"] == {"fib": 1}
    fh = next(b for b in prof["badges"] if b["code"] == "fog_hunter")
    assert fh["value"] == 3 and fh["tier"] is None
    fb = next(b for b in client.get("/me/profile", headers=hdr(bob.token)).json()["badges"]
              if b["code"] == "fog_hunter")
    assert fb["value"] == 0

    # 第二場（2 人）：alice 再選中真的 3 次 → 合計 6 ≥ 5 → 迷霧獵人銅
    leave_all(ps)
    clock.now = NOW + timedelta(hours=1)
    code = fib_room(alice)
    bob.w.request("JOIN_ROOM", {"code": code, "team": "B"})
    alice.w.request("START_GAME")
    info2 = play_fib_ws([alice, bob], lambda name: "truth")
    assert any(b["code"] == "fog_hunter" and b["tier"] == "bronze" for b in info2["alice"]["update"]["new_badges"])
    prof = client.get("/me/profile", headers=hdr(alice.token)).json()
    assert prof["mode_counts"] == {"fib": 2}
    fh = next(b for b in prof["badges"] if b["code"] == "fog_hunter")
    assert fh["value"] == 6 and fh["tier"] == "bronze"
    fb = next(b for b in client.get("/me/profile", headers=hdr(bob.token)).json()["badges"]
              if b["code"] == "fog_hunter")
    assert fb["value"] == 3 and fb["tier"] is None
    assert [x["mode"] for x in client.get("/me/history", headers=hdr(alice.token)).json()] == ["fib", "fib"]


def test_fib_rounds_show_up_on_the_concept_map(client, players):
    """吹牛大會結算後，概念地圖有這個概念的紀錄（uxredesign C5、AC5）；開場有 primer。"""
    alice = players("alice")
    alice.w.request("CREATE_ROOM", {"mode": "fib", "pack_id": "test-pack", "concept_ids": ["c2"], "team_size": 2})
    alice.w.wait(lambda m: m["type"] == "LOBBY_STATUS")
    alice.w.request("START_GAME")
    for n in (1, 2, 3):
        alice.w.step("FIB_WRITE")
        rnd = alice.w.wait(lambda m: m["type"] == "FIB_ROUND" and m["payload"]["round"] == n)["payload"]
        assert rnd["primer"] == "短文"
        alice.w.request("FIB_WRITE", {"round": n, "text": FAKE["alice"]})
        opts = alice.w.wait(lambda m: m["type"] == "FIB_OPTIONS" and m["payload"]["round"] == n)["payload"]["options"]
        alice.w.request("FIB_VOTE", {"round": n, "option_id": next(o for o in opts if not o["mine"])["option_id"]})
        res = alice.w.wait(lambda m: m["type"] == "FIB_RESULT" and m["payload"]["round"] == n)["payload"]
        assert all(o["why_wrong"] for o in res["options"] if not o["is_truth"])
    alice.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")
    model = client.get("/me/profile", headers=hdr(alice.token)).json()["learner_model"]
    c2 = next(c for c in model["concepts"] if c["concept_id"] == "c2")
    assert c2["answered"] == 3 and c2["pack_id"] == "test-pack"
    assert all(s["answered"] == 0 for s in model["skills"])               # 題型雷達只看探險
