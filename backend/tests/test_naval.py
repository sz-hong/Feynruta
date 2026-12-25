"""specs/naval.md：海上砲戰 NavalGame（狀態機）與大廳。時鐘以注入的函式控制。"""
from __future__ import annotations

import math
import random

import pytest

from backend.game import naval as N
from backend.game.lobby import Lobby
from backend.game.naval import NavalGame, in_arc
from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, parse_client_message

TEAMS = {"A": ["amy", "ben"], "B": ["cat"]}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def payload(mtype, data):
    return parse_client_message({"type": mtype, "payload": data}).payload


def types(out):
    return [o.message["type"] for o in out]


def msgs(out, mtype, user=None):
    return [o.message["payload"] for o in out if o.message["type"] == mtype
            and (user is None or o.audience.kind == "all" or o.audience.key == user)]


def right_answer(q):
    k = q.key
    if q.qtype == "fog":
        return {"sentence_id": k["error_id"], "choice": k["correct_choice"]}
    if q.qtype == "chain":
        return list(k["order"])
    return k["answer"]


def wrong_answer(q):
    k = q.key
    if q.qtype == "fog":
        other = next(s["sentence_id"] for s in q.public["sentences"] if s["sentence_id"] != k["error_id"])
        return {"sentence_id": other, "choice": 0}
    if q.qtype == "chain":
        return list(reversed(k["order"]))
    return (k["answer"] + 1) % len(q.public["choices"])


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def game(pack, clock):
    g = NavalGame(pack, [], TEAMS, "amy", rng=random.Random(5), clock=clock)
    g.start()
    return g


def draw(g, clock, user, action="fire"):
    gun = g.gunners[user]
    if clock.t < gun.ready_at:
        clock.t = gun.ready_at
    g.handle(user, "SEA_DRAW", payload("SEA_DRAW", {"action": action}))
    return gun.current


def answer(g, user, q, level, right=True):
    return g.handle(user, "SEA_ANSWER", payload("SEA_ANSWER", {
        "qid": q.qid, "level": level, "answer": right_answer(q) if right else wrong_answer(q)}))


def face_off(g):
    """把兩艘船擺到彼此的側舷射界內（相距 20，船頭都朝 x 方向）。"""
    g.ships["A"].x, g.ships["A"].z, g.ships["A"].heading = 0.0, 10.0, 0.0
    g.ships["B"].x, g.ships["B"].z, g.ships["B"].heading = 0.0, -10.0, math.pi


# ---------------------------------------------------------------------- 開場

def test_start_ships_and_crews(pack, clock):
    g = NavalGame(pack, [], TEAMS, "amy", rng=random.Random(1), clock=clock)
    out = g.start()
    starts = {o.audience.key: o.message["payload"] for o in out}
    assert set(starts) == {"amy", "ben", "cat"} and types(out) == ["SEA_START"] * 3
    s = starts["ben"]
    assert s["team"] == "A" and s["me"] == "ben" and s["range"] == N.RANGE and s["current"] is None
    # 血量＝10 × 對方人數：A 隊（2 人）對 1 人，B 隊（1 人）對 2 人
    assert s["ships"]["A"]["max_hp"] == 10 and s["ships"]["B"]["max_hp"] == 20
    assert s["ships"]["A"]["captain"] == "amy" and s["ships"]["B"]["captain"] == "cat"
    assert [c["user"] for c in s["crews"]["A"]["crew"]] == ["amy", "ben"]
    # 開場相距 40：超出射程
    a, b = g.ships["A"], g.ships["B"]
    assert math.hypot(a.x - b.x, a.z - b.z) > N.RANGE
    assert not in_arc(a.x, a.z, a.heading, b.x, b.z)


def test_in_arc_geometry():
    # 船頭朝 +x（heading 0），目標在正側面
    assert in_arc(0, 0, 0.0, 0, 20) and in_arc(0, 0, 0.0, 0, -20)
    assert not in_arc(0, 0, 0.0, 20, 0)                 # 正前方
    assert not in_arc(0, 0, 0.0, -20, 0)                # 正後方
    assert not in_arc(0, 0, 0.0, 0, 31)                 # 超出射程
    a = math.radians(90 - N.ARC + 2)                    # 側面偏 38°：在射界內
    assert in_arc(0, 0, 0.0, 20 * math.cos(a), 20 * math.sin(a))
    a = math.radians(90 - N.ARC - 2)
    assert not in_arc(0, 0, 0.0, 20 * math.cos(a), 20 * math.sin(a))


# ---------------------------------------------------------------------- 開船與掌舵

def test_only_captain_steers_and_speed_is_clamped(game, clock):
    a = game.ships["A"]
    clock.t += 0.5
    _, out = game.handle("ben", "SEA_STEER", payload("SEA_STEER", {"x": 3, "z": 20, "heading": 0}))
    assert out == [] and (a.x, a.z) == (0.0, N.START_GAP)
    _, out = game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 50, "z": 20, "heading": 0.2}))
    assert types(out) == ["SEA_SHIP"]
    assert a.x == pytest.approx(N.SPEED_MAX * 0.5 + 1.5) and a.heading == pytest.approx(0.2)
    # W5k：0.05 秒內的移動照樣套用（最新船位），只是不廣播；間隔到才送一則
    first = a.x
    clock.t += 0.01
    _, out = game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": first + 0.1, "z": 20, "heading": 0.3}))
    assert "SEA_SHIP" not in types(out) and a.x == pytest.approx(first + 0.1) and a.heading == pytest.approx(0.3)
    for _ in range(4):                                     # 間隔內連送：速度上限從上一次廣播的位置量起，不累加
        clock.t += 0.005
        game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": first + 50, "z": 20, "heading": 0.3}))
    assert a.x - first <= N.SPEED_MAX * 0.03 + 1.5 + 1e-9
    due = game.next_deadline()
    assert due is not None
    clock.t = due
    out = game.on_timer(due)
    assert types(out) and set(types(out)) == {"SEA_SHIP"}
    assert all(o.audience.key != "amy" for o in out)   # 不回送給掌舵的人
    assert game.next_deadline() is None


@pytest.mark.parametrize("between", ["none", "helm", "draw"])
def test_actions_between_steers_never_add_speed_slack(game, clock, between):
    """補送船位（本人的動作）或放開再接手舵輪，都不會重算速度起點：寬限每 0.05 秒最多一次。"""
    a = game.ships["A"]
    clock.t += 0.5
    game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 0, "z": 20, "heading": 0}))
    x0, t0 = a.x, clock.t
    for _ in range(20):                                    # 0.04 秒內 20 輪
        clock.t += 0.002
        game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 45, "z": 20, "heading": 0}))
        if between == "helm":
            game.handle("amy", "SEA_HELM", payload("SEA_HELM", {"take": False}))
            game.handle("amy", "SEA_HELM", payload("SEA_HELM", {"take": True}))
        elif between == "draw" and game.gunners["amy"].current is None:
            game.gunners["amy"].ready_at = clock.t
            game.handle("amy", "SEA_DRAW", payload("SEA_DRAW", {"action": "repair"}))
            game.gunners["amy"].current = None
    assert a.x - x0 <= N.SPEED_MAX * (clock.t - t0) + 1.5 + 1e-9


def test_a_new_captain_gets_the_pending_ship_position(game, clock):
    a = game.ships["A"]
    clock.t += 0.5
    game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 1, "z": 20, "heading": 0}))
    clock.t += 0.01
    game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 1.5, "z": 20, "heading": 0}))
    game.on_disconnect("amy")
    _, out = game.handle("ben", "SEA_HELM", payload("SEA_HELM", {"take": True}))
    got = msgs(out, "SEA_SHIP", "ben")
    assert [m["x"] for m in got] == [1.5] == [a.x]
    assert game.next_deadline() is None and a.captain == "ben"


def test_ships_stay_in_arena_and_do_not_collide(game, clock):
    a, b = game.ships["A"], game.ships["B"]
    a.x, a.z = 0.0, N.ARENA - 1
    a.anchor = None                                        # 測試直接擺船：速度起點跟著重設
    clock.t += 1
    game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 0, "z": N.ARENA + 5, "heading": 0}))
    assert math.hypot(a.x, a.z) == pytest.approx(N.ARENA)
    a.x, a.z, b.x, b.z = 0.0, 10.0, 0.0, 0.0
    a.anchor = None
    clock.t += 1
    game.handle("amy", "SEA_STEER", payload("SEA_STEER", {"x": 0, "z": 5, "heading": 1.0}))
    assert (a.x, a.z) == (0.0, 10.0) and a.heading == pytest.approx(1.0)     # 不能撞上去，只轉向


def test_helm_take_and_release(game):
    with pytest.raises(ProtocolError) as e:
        game.handle("ben", "SEA_HELM", payload("SEA_HELM", {"take": True}))
    assert e.value.code == ErrorCode.BUSY
    data, out = game.handle("amy", "SEA_HELM", payload("SEA_HELM", {"take": False}))
    assert data == {"captain": None} and msgs(out, "SEA_CREW")[0]["captain"] is None
    data, _ = game.handle("ben", "SEA_HELM", payload("SEA_HELM", {"take": True}))
    assert data == {"captain": "ben"} and game.ships["A"].captain == "ben"


# ---------------------------------------------------------------------- 開砲、修船、炸膛

def test_draw_rules(game, clock):
    q = draw(game, clock, "amy")
    assert q.action == "fire" and q.qtype in ("quiz", "scenario", "fog", "chain")
    with pytest.raises(ProtocolError) as e:
        game.handle("amy", "SEA_DRAW", payload("SEA_DRAW", {"action": "repair"}))
    assert e.value.code == ErrorCode.BUSY
    answer(game, "amy", q, 2)
    assert game.gunners["amy"].loaded == 2                      # 開場不在射界內：砲彈留在砲膛
    with pytest.raises(ProtocolError):                          # 裝填中：3 秒內不能拿下一題
        game.handle("amy", "SEA_DRAW", payload("SEA_DRAW", {"action": "repair"}))
    clock.t += N.RELOAD
    with pytest.raises(ProtocolError):                          # 已經裝填：不能再拿開砲題
        game.handle("amy", "SEA_DRAW", payload("SEA_DRAW", {"action": "fire"}))
    data, _ = game.handle("amy", "SEA_DRAW", payload("SEA_DRAW", {"action": "repair"}))   # 但可以修船
    assert data["action"] == "repair" and data["question"]["type"] == game.gunners["amy"].current.qtype


def test_loaded_cannon_fires_when_enemy_enters_arc(game, clock):
    q = draw(game, clock, "cat")
    _, out = answer(game, "cat", q, 3)
    assert msgs(out, "SEA_RESULT")[0]["effect"] == "loaded" and "SEA_EVENT" not in types(out)
    # B 的船長開進射界：自動開火
    a, b = game.ships["A"], game.ships["B"]
    a.x, a.z, a.heading = 0.0, 10.0, 0.0
    b.x, b.z, b.heading = 0.0, -9.0, math.pi
    clock.t += 1
    _, out = game.handle("cat", "SEA_STEER", payload("SEA_STEER", {"x": 0, "z": -10, "heading": math.pi}))
    shot = msgs(out, "SEA_EVENT")[0]
    assert shot == {"kind": "shot", "team": "B", "user": "cat", "level": 3, "amount": 3, "volley": False,
                    "hp": {"A": 7, "B": 20}}
    assert game.gunners["cat"].loaded is None and game.gunners["cat"].damage == 3


def test_fire_immediately_when_already_in_arc(game, clock):
    face_off(game)
    q = draw(game, clock, "cat")
    _, out = answer(game, "cat", q, 1)
    assert [e["amount"] for e in msgs(out, "SEA_EVENT")] == [1] and game.ships["A"].hp == 9


@pytest.mark.parametrize("level,hurt", [(1, 0), (2, 1), (3, 3)])
def test_wrong_answer_misfires_by_confidence(game, clock, level, hurt):
    q = draw(game, clock, "cat")
    _, out = answer(game, "cat", q, level, right=False)
    res = msgs(out, "SEA_RESULT")[0]
    assert res["verdict"] == "wrong" and res["effect"] == "misfire" and res["amount"] == hurt
    assert res["correction"]
    assert game.ships["B"].hp == 20 - hurt and game.gunners["cat"].self_damage == hurt
    assert msgs(out, "SEA_EVENT")[0]["kind"] == "misfire"


def test_repair_heals_up_to_max(game, clock):
    game.ships["B"].hp = 17
    q = draw(game, clock, "cat", "repair")
    _, out = answer(game, "cat", q, 3)
    assert msgs(out, "SEA_RESULT")[0]["effect"] == "repaired" and game.ships["B"].hp == 19
    q = draw(game, clock, "cat", "repair")
    answer(game, "cat", q, 3)
    assert game.ships["B"].hp == 20 and game.gunners["cat"].healed == 3       # 只補到上限


def test_expected_points_reward_honest_confidence():
    """開砲的期望值（打到的傷害 − 炸膛）：p 低時押 1、中間押 2、高時押 3（同探險燈火）。"""
    def ev(p, level):
        return p * N.SHOT_DAMAGE[level] - (1 - p) * N.MISFIRE[level]
    best = {p: max((1, 2, 3), key=lambda lv: ev(p, lv)) for p in (0.3, 0.6, 0.9)}
    assert best == {0.3: 1, 0.6: 2, 0.9: 3}


def test_cancel_and_timeout_are_duds(game, clock):
    q = draw(game, clock, "cat")
    _, out = game.handle("cat", "SEA_CANCEL", payload("SEA_CANCEL", {"qid": q.qid}))
    assert msgs(out, "SEA_RESULT")[0]["verdict"] == "closed" and game.gunners["cat"].current is None
    q = draw(game, clock, "cat")
    clock.t += N.ANSWER_SEC + 2
    out = game.tick()
    res = msgs(out, "SEA_RESULT", "cat")[0]
    assert res["verdict"] == "timeout" and res["effect"] == "dud" and game.ships["B"].hp == 20
    with pytest.raises(ProtocolError):
        answer(game, "cat", q, 1)


# ---------------------------------------------------------------------- 齊射與勝負

def test_volley_bonus_when_whole_crew_fires(game, clock):
    face_off(game)
    q = draw(game, clock, "amy")
    _, out = answer(game, "amy", q, 1)
    assert msgs(out, "SEA_EVENT")[0]["volley"] is False
    clock.t += 2
    q = draw(game, clock, "ben")
    _, out = answer(game, "ben", q, 2)
    shot = msgs(out, "SEA_EVENT")[0]
    assert shot["volley"] is True and shot["amount"] == 2 + N.VOLLEY_BONUS
    assert game.ships["B"].hp == 20 - 1 - 4


def test_no_volley_after_window(game, clock):
    face_off(game)
    q = draw(game, clock, "amy")
    answer(game, "amy", q, 1)
    clock.t += N.VOLLEY_WINDOW + 1
    q = draw(game, clock, "ben")
    _, out = answer(game, "ben", q, 1)
    assert msgs(out, "SEA_EVENT")[0]["volley"] is False


def test_sinking_ends_the_battle(game, clock):
    face_off(game)
    game.ships["A"].hp = 2
    q = draw(game, clock, "cat")
    _, out = answer(game, "cat", q, 3)
    ends = {o.audience.key: o.message["payload"] for o in out if o.message["type"] == "SEA_END"}
    assert set(ends) == {"amy", "ben", "cat"} and game.finished
    e = ends["cat"]
    assert e["winner"] == "B" and e["reason"] == "sunk" and e["ships"]["A"]["hp"] == 0
    assert e["xp"] == 2 + 3                                   # 打到 2 點（剩 2 血）＋勝利 3
    assert ends["amy"]["xp"] == 0 and ends["amy"]["feedback"]
    with pytest.raises(ProtocolError):
        draw(game, clock, "amy")


def test_misfire_can_sink_your_own_ship(game, clock):
    game.ships["A"].hp = 1
    q = draw(game, clock, "amy")
    _, out = answer(game, "amy", q, 3, right=False)
    assert game.finished and msgs(out, "SEA_END", "amy")[0]["winner"] == "B"


def test_time_up_compares_hp_ratio(game, clock):
    game.ships["A"].hp = 6           # 60%
    game.ships["B"].hp = 14          # 70%
    clock.t += N.DURATION + 1
    out = game.tick()
    e = msgs(out, "SEA_END", "amy")[0]
    assert e["winner"] == "B" and e["reason"] == "time"
    lb = e["leaderboard"]
    assert [r["team"] for r in lb] == ["A", "A", "B"]


def test_time_up_draw(game, clock):
    game.ships["A"].hp = 5
    game.ships["B"].hp = 10
    clock.t += N.DURATION + 1
    e = msgs(game.tick(), "SEA_END", "cat")[0]
    assert e["winner"] is None and e["xp"] == 0


# ---------------------------------------------------------------------- 斷線、離開、學習紀錄

def test_disconnect_frees_helm_and_reconnect_resends_start(game, clock):
    q = draw(game, clock, "amy")
    out = game.on_disconnect("amy")
    assert game.ships["A"].captain is None and game.gunners["amy"].current is None and not game.paused
    assert msgs(out, "SEA_CREW")[0]["crew"][0]["online"] is False
    game.handle("ben", "SEA_HELM", payload("SEA_HELM", {"take": True}))
    out = game.on_reconnect("amy")
    start = msgs(out, "SEA_START", "amy")[0]
    assert start["ships"]["A"]["captain"] == "ben" and start["current"] is None
    del q


def test_whole_team_leaving_forfeits(game):
    out = game.on_leave("cat")
    e = msgs(out, "SEA_END", "amy")[0]
    assert game.finished and e["winner"] == "A" and e["reason"] == "forfeit"
    row = next(r for r in e["leaderboard"] if r["user"] == "cat")
    assert row["left"] is True


def test_everyone_leaving_records_nothing(pack, clock):
    g = NavalGame(pack, [], {"A": ["amy"], "B": ["cat"]}, "amy", clock=clock)
    g.start()
    g.on_leave("amy")       # A 隊沒人：B 獲勝
    assert g.finished and g.score_public["winner"] == "B"
    g2 = NavalGame(pack, [], {"A": ["amy"], "B": ["cat"]}, "amy", clock=clock)
    g2.start()
    g2.on_disconnect("amy")
    g2.on_disconnect("cat")
    g2.on_grace_expired("cat")
    g2.on_grace_expired("amy")
    assert g2.finished


def test_learning_report(game, clock):
    face_off(game)
    q = draw(game, clock, "amy")
    answer(game, "amy", q, 3, right=False)                    # 押 3 答錯：進錯題本
    q = draw(game, clock, "amy")
    answer(game, "amy", q, 1, right=False)                    # 押 1 答錯：不進
    q = draw(game, clock, "ben")
    answer(game, "ben", q, 2)
    clock.t += N.DURATION
    game.tick()
    rep = game.learning_report()
    amy, ben = rep["amy"], rep["ben"]
    assert amy["mode"] == "naval" and len(amy["calibration"]) == 2
    assert sum(len(c["points"]) for c in amy["concepts"]) == 1 and amy["concepts"][0]["points"][0]["bet"] == 3
    # A 剩 7/10（炸膛 3），B 剩 18/20：B 獲勝
    assert ben["counts"] == {"naval_damage": 2, "naval_answers": 1, "naval_wins": 0}
    assert rep["cat"]["counts"]["naval_wins"] == 1 and rep["cat"]["naval"]["won"] is True
    assert ben["naval"]["won"] is False and amy["naval"]["self_damage"] == 3
    replay = game.replay_data()
    assert replay["mode"] == "naval" and [e["kind"] for e in replay["events"]] == ["misfire", "misfire", "shot"]


def test_concepts_limit_questions(pack, clock):
    cid = pack.concepts[0].concept_id
    g = NavalGame(pack, [cid], TEAMS, "amy", rng=random.Random(2), clock=clock)
    g.start()
    for _ in range(6):
        q = draw(g, clock, "amy", "repair")
        assert q.public["concept_id"] == cid
        g.handle("amy", "SEA_CANCEL", payload("SEA_CANCEL", {"qid": q.qid}))


# ---------------------------------------------------------------------- 大廳

def test_lobby_naval_room(pack):
    lobby = Lobby({pack.pack_id: pack})
    room, out = lobby.create_room("amy", CreateRoomPayload(mode="naval", pack_id=pack.pack_id, team_size=2))
    assert room.capacity == 4 and room.missing == 1 and not room.can_start
    lobby.join_room("ben", JoinRoomPayload(code=room.code, team="A"))
    assert room.missing == 1                                  # B 船還沒有人
    with pytest.raises(ProtocolError) as e:
        lobby.join_room("dan", JoinRoomPayload(code=room.code, team="A"))
    assert e.value.code == ErrorCode.TEAM_FULL
    lobby.join_room("cat", JoinRoomPayload(code=room.code, team="B"))
    assert room.can_start
    out = lobby.start_game("amy")
    assert isinstance(room.game, NavalGame) and "SEA_START" in types(out)
    with pytest.raises(ProtocolError):
        lobby.join_room("eve", JoinRoomPayload(code=room.code, team="B"))
    with pytest.raises(ProtocolError):
        lobby.create_room("zed", CreateRoomPayload(mode="naval", pack_id=pack.pack_id, team_size=4))
