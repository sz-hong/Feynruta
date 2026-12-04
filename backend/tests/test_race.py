"""specs/race.md：寶藏競速島 RaceGame（狀態機）與大廳。時鐘以注入的函式控制。"""
from __future__ import annotations

import math
import random

import pytest

from backend.game import race as R
from backend.game.lobby import Lobby
from backend.game.race import RaceGame, race_points
from backend.game.expedition.questions import grade
from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, parse_client_message

TEAMS = {"A": ["amy", "ben", "cat"], "B": []}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def payload(mtype, data):
    return parse_client_message({"type": mtype, "payload": data}).payload


def types(out):
    return [o.message["type"] for o in out]


def for_user(out, user, mtype):
    return [o.message["payload"] for o in out if o.message["type"] == mtype
            and (o.audience.kind == "all" or o.audience.key == user)]


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def game(pack, clock):
    g = RaceGame(pack, [], TEAMS, "amy", rng=random.Random(3), clock=clock)
    g.start()
    return g


def walk_to(g, clock, user, x, z):
    """一步一步走過去（每步 0.5 秒、4 單位，不超過速度上限）。"""
    r = g.racers[user]
    for _ in range(40):
        d = math.hypot(x - r.x, z - r.z)
        if d < 0.5:
            return
        step = min(4.0, d)
        clock.t += 0.5
        g.handle(user, "RACE_MOVE", payload("RACE_MOVE", {
            "x": r.x + (x - r.x) * step / d, "z": r.z + (z - r.z) * step / d, "heading": 0}))


def right_answer(chest):
    k = chest.key
    if chest.qtype == "fog":
        return {"sentence_id": k["error_id"], "choice": k["correct_choice"]}
    if chest.qtype == "chain":
        return list(k["order"])
    return k["answer"]


def wrong_answer(chest):
    k = chest.key
    if chest.qtype == "fog":
        other = next(s["sentence_id"] for s in chest.public["sentences"] if s["sentence_id"] != k["error_id"])
        return {"sentence_id": other, "choice": 0}
    if chest.qtype == "chain":
        return list(reversed(k["order"]))
    return (k["answer"] + 1) % len(chest.public["choices"])


def open_chest(g, clock, user, chest):
    walk_to(g, clock, user, chest.x, chest.z)
    data, out = g.handle(user, "RACE_OPEN", payload("RACE_OPEN", {"chest_id": chest.chest_id}))
    return data, out


def answer(g, user, chest, ans, level):
    return g.handle(user, "RACE_ANSWER", payload("RACE_ANSWER", {"chest_id": chest.chest_id, "answer": ans,
                                                                 "level": level}))


# ---------------------------------------------------------------------- 開場


def test_start_sends_each_player_the_island_and_first_chests(pack, clock):
    g = RaceGame(pack, [], TEAMS, "amy", rng=random.Random(1), clock=clock)
    out = g.start()
    assert types(out) == ["RACE_START"] * 3
    assert {o.audience.key for o in out} == set(TEAMS["A"])
    p = out[0].message["payload"]
    assert p["duration"] == R.DURATION and p["remaining"] == R.DURATION
    assert len(p["chests"]) == R.FIRST_CHESTS
    assert {x["user"] for x in p["players"]} == set(TEAMS["A"])
    for c in p["chests"]:      # 寶箱公開資料不含題目與答案
        assert set(c) == {"chest_id", "x", "z", "tier", "value", "opened_by"}
        assert math.hypot(c["x"], c["z"]) <= R.CHEST_RADIUS + 1e-6


def test_all_concepts_used_when_none_chosen(game, pack):
    assert game.concept_ids == [c.concept_id for c in pack.concepts]


def test_chest_questions_are_auto_graded_types(game):
    for _ in range(40):
        q, public, key = game._question(R.TIERS[2])
        assert q in ("quiz", "scenario", "fog", "chain")
        assert "answer" not in public and "order" not in public and "error_id" not in public


# ---------------------------------------------------------------------- 時間


def test_tick_spawns_until_cap_and_respects_interval(game, clock):
    cap = R.max_chests(3)
    assert len(game.chests) == R.FIRST_CHESTS
    assert game.tick() == [] or all(t != "RACE_CHEST" for t in types(game.tick()))
    for _ in range(20):
        clock.t += R.SPAWN_EVERY
        game.tick()
    assert len(game.chests) == cap
    # 寶箱之間不會擠在一起（盡量相隔 MIN_GAP）
    cs = list(game.chests.values())
    close = [(a, b) for i, a in enumerate(cs) for b in cs[i + 1:] if math.hypot(a.x - b.x, a.z - b.z) < 2]
    assert not close


def test_unopened_chest_sinks_after_life(game, clock):
    first = next(iter(game.chests))
    clock.t += R.CHEST_LIFE + 0.1
    out = game.tick()
    gone = [p for p in for_user(out, "amy", "RACE_CHEST_GONE") if p["chest_id"] == first]
    assert gone and gone[0]["by"] is None
    assert first not in game.chests


def test_game_ends_after_duration_with_leaderboard(game, clock):
    clock.t += R.DURATION + 0.5
    out = game.tick()
    assert game.finished
    ends = [o for o in out if o.message["type"] == "RACE_END"]
    assert {o.audience.key for o in ends} == set(TEAMS["A"])
    board = ends[0].message["payload"]["leaderboard"]
    assert [r["rank"] for r in board] == [1, 1, 1]          # 全部 0 分：並列第一
    with pytest.raises(ProtocolError):
        game.handle("amy", "RACE_MOVE", payload("RACE_MOVE", {"x": 0, "z": 0, "heading": 0}))
    assert game.tick() == []


# ---------------------------------------------------------------------- 移動


def test_move_is_clamped_to_speed_and_island(game, clock):
    r = game.racers["amy"]
    x0, z0 = r.x, r.z
    clock.t += 0.2
    game.handle("amy", "RACE_MOVE", payload("RACE_MOVE", {"x": 900, "z": 0, "heading": 0}))
    assert math.hypot(r.x - x0, r.z - z0) <= R.SPEED_MAX * 0.2 + 1.5 + 1e-6
    for _ in range(60):
        clock.t += 1
        game.handle("amy", "RACE_MOVE", payload("RACE_MOVE", {"x": 900, "z": 0, "heading": 0}))
    assert math.hypot(r.x, r.z) <= R.RADIUS + 1e-6


def test_move_broadcast_has_position(game, clock):
    clock.t += 0.5
    _, out = game.handle("ben", "RACE_MOVE", payload("RACE_MOVE", {"x": 1, "z": 1, "heading": 0.5}))
    assert types(out) == ["RACE_POS"] and out[0].message["payload"]["user"] == "ben"


# ---------------------------------------------------------------------- 開寶箱與計分


def test_must_be_close_to_open(game):
    far = max(game.chests.values(), key=lambda c: math.hypot(c.x - game.racers["amy"].x, c.z - game.racers["amy"].z))
    with pytest.raises(ProtocolError) as e:
        game.handle("amy", "RACE_OPEN", payload("RACE_OPEN", {"chest_id": far.chest_id}))
    assert e.value.code == ErrorCode.TOO_FAR


def test_first_correct_answer_takes_the_chest(game, clock):
    chest = next(iter(game.chests.values()))
    data, out = open_chest(game, clock, "amy", chest)
    assert data["question"] == chest.public and data["seconds"] == R.ANSWER_SEC
    assert for_user(out, "ben", "RACE_CHEST")[0]["chest"]["opened_by"] == ["amy"]
    open_chest(game, clock, "ben", chest)
    _, out = answer(game, "amy", chest, right_answer(chest), 2)
    res = for_user(out, "amy", "RACE_RESULT")[0]
    assert res["verdict"] == "ok" and res["points"] == chest.value + 2
    assert game.racers["amy"].score == chest.value + 2 and game.racers["amy"].chests == 1
    assert chest.chest_id not in game.chests
    gone = for_user(out, "cat", "RACE_CHEST_GONE")[0]
    assert gone["by"] == "amy"
    taken = [p for p in for_user(out, "ben", "RACE_RESULT") if p["verdict"] == "taken"]
    assert taken and taken[0]["points"] == 0
    assert game.racers["ben"].current is None and game.racers["ben"].score == 0
    scores = for_user(out, "cat", "RACE_SCORES")[0]["players"]
    assert {p["user"]: p["score"] for p in scores}["amy"] == chest.value + 2


def test_wrong_answer_costs_by_confidence_and_locks(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "amy", chest)
    _, out = answer(game, "amy", chest, wrong_answer(chest), 3)
    res = for_user(out, "amy", "RACE_RESULT")[0]
    assert res["verdict"] in ("wrong", "partial")
    assert res["points"] == race_points(chest.value, 3, res["verdict"])
    assert res["correction"]
    assert chest.chest_id in game.chests                       # 寶箱還在，別人可以搶
    with pytest.raises(ProtocolError) as e:
        game.handle("amy", "RACE_OPEN", payload("RACE_OPEN", {"chest_id": chest.chest_id}))
    assert e.value.code == ErrorCode.LOCKED


@pytest.mark.parametrize("level,ok,partial,wrong", [(1, 1, 0, 0), (2, 2, 1, -1), (3, 3, 1, -3)])
def test_race_points_table(level, ok, partial, wrong):
    assert race_points(2, level, "ok") == 2 + ok
    assert race_points(2, level, "partial") == partial
    assert race_points(2, level, "wrong") == wrong


def test_honest_confidence_maximizes_expected_points():
    """信心照實選，期望分數最高（proper scoring；同探險 §5）。"""
    for p, want in ((0.3, 1), (0.6, 2), (0.9, 3)):      # 門檻：1/2 與 2/3
        ev = {lv: p * race_points(1, lv, "ok") + (1 - p) * race_points(1, lv, "wrong") for lv in (1, 2, 3)}
        assert max(ev, key=ev.get) == want


def test_cannot_open_two_chests_or_move_while_answering(game, clock):
    for _ in range(10):
        clock.t += R.SPAWN_EVERY
        game.tick()
    a, b = list(game.chests.values())[:2]
    open_chest(game, clock, "amy", a)
    r = game.racers["amy"]
    x, z = r.x, r.z
    clock.t += 1
    game.handle("amy", "RACE_MOVE", payload("RACE_MOVE", {"x": x + 1, "z": z, "heading": 0}))
    assert (r.x, r.z) == (x, z)
    with pytest.raises(ProtocolError) as e:
        game.handle("amy", "RACE_OPEN", payload("RACE_OPEN", {"chest_id": b.chest_id}))
    assert e.value.code in (ErrorCode.BUSY, ErrorCode.TOO_FAR)


def test_close_gives_up_without_penalty(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "amy", chest)
    _, out = game.handle("amy", "RACE_CLOSE", payload("RACE_CLOSE", {"chest_id": chest.chest_id}))
    assert for_user(out, "amy", "RACE_RESULT")[0]["verdict"] == "closed"
    assert game.racers["amy"].score == 0 and game.racers["amy"].current is None
    assert "amy" in chest.locked


def test_answer_timeout(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "amy", chest)
    clock.t += R.ANSWER_SEC + 2
    out = game.tick()
    assert [p["verdict"] for p in for_user(out, "amy", "RACE_RESULT")] == ["timeout"]
    with pytest.raises(ProtocolError):
        answer(game, "amy", chest, right_answer(chest), 1)


def test_open_chest_does_not_expire_while_someone_answers(game, clock):
    chest = next(iter(game.chests.values()))
    clock.t = chest.born + R.CHEST_LIFE - 5
    open_chest(game, clock, "amy", chest)
    clock.t = chest.born + R.CHEST_LIFE + 1
    game.tick()
    assert chest.chest_id in game.chests


def test_grading_uses_expedition_rules(game):
    for c in game.chests.values():
        assert grade(c.qtype, c.key, right_answer(c))[0] == "ok"


# ---------------------------------------------------------------------- 排名、學習紀錄


def finish(game, clock):
    clock.t += R.DURATION + 1
    return game.tick()


def test_leaderboard_ranks_and_xp(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "ben", chest)
    answer(game, "ben", chest, right_answer(chest), 3)
    other = next(iter(game.chests.values()))
    open_chest(game, clock, "cat", other)
    answer(game, "cat", other, wrong_answer(other), 3)
    out = finish(game, clock)
    board = for_user(out, "amy", "RACE_END")[0]["leaderboard"]
    assert board[0]["user"] == "ben" and board[0]["rank"] == 1
    assert board[-1]["user"] == "cat"
    xp = game.final_xp()
    assert xp["ben"] == chest.value + 3 + 3          # 分數＋第一名 3
    assert xp["cat"] == 0                            # 最低 0
    end_cat = for_user(out, "cat", "RACE_END")
    mine = [p for p in end_cat if p["me"] == "cat"][0]
    assert mine["mistakes"] and mine["mistakes"][0]["correction"]
    assert any("信心 3" in line for line in mine["feedback"])


def test_learning_report_puts_bold_mistakes_in_lesson_book(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "cat", chest)
    answer(game, "cat", chest, wrong_answer(chest), 3)
    finish(game, clock)
    rep = game.learning_report()
    assert set(rep) == set(TEAMS["A"])
    cat = rep["cat"]
    assert cat["mode"] == "race" and cat["calibration"] == [-3]
    pts = cat["concepts"][0]["points"]
    assert pts[0]["bet"] == 3 and pts[0]["success"] is False and pts[0]["correction"]
    assert cat["race"]["answers"] == 1
    assert game.replay_data()["mode"] == "race"


# ---------------------------------------------------------------------- 斷線：比賽不暫停


def test_disconnect_does_not_pause(game, clock):
    chest = next(iter(game.chests.values()))
    open_chest(game, clock, "amy", chest)
    out = game.on_disconnect("amy")
    assert not game.paused
    assert "amy" not in game.recipients(out[-1])
    assert game.racers["amy"].current is None
    game.handle("ben", "RACE_MOVE", payload("RACE_MOVE", {"x": 0, "z": 0, "heading": 0}))
    out = game.on_reconnect("amy")
    assert types(out)[0] == "RACE_START" and out[0].audience.key == "amy"


def test_everyone_leaves_ends_without_scores(game):
    for u in TEAMS["A"]:
        game.on_leave(u)
    assert game.finished and game.score_public is None


def test_grace_expired_removes_player(game):
    game.on_disconnect("cat")
    game.on_grace_expired("cat")
    assert "cat" not in game.active
    assert all(p["user"] != "cat" for p in game._players_public())


# ---------------------------------------------------------------------- 大廳


def test_lobby_race_room_needs_two_and_creator_starts(packs):
    lobby = Lobby(packs, code_factory=iter(["RACE1"]).__next__)
    room, out = lobby.create_room("amy", CreateRoomPayload(mode="race", pack_id="test-pack"))
    assert room.capacity == 6 and room.missing == 1 and not room.can_start
    with pytest.raises(ProtocolError):
        lobby.start_game("amy")
    room, _ = lobby.join_room("ben", JoinRoomPayload(code="RACE1", team="B"))
    assert room.teams["A"] == ["amy", "ben"] and room.can_start
    with pytest.raises(ProtocolError) as e:
        lobby.start_game("ben")
    assert e.value.code == ErrorCode.NOT_CREATOR
    out = lobby.start_game("amy")
    assert isinstance(room.game, RaceGame)
    assert "RACE_START" in types(out)
    with pytest.raises(ProtocolError):
        lobby.join_room("cat", JoinRoomPayload(code="RACE1", team="A"))


def test_lobby_race_room_full_at_six(packs):
    lobby = Lobby(packs, code_factory=iter(["R6"]).__next__)
    lobby.create_room("u0", CreateRoomPayload(mode="race", pack_id="test-pack"))
    for i in range(1, 6):
        lobby.join_room(f"u{i}", JoinRoomPayload(code="R6", team="A"))
    with pytest.raises(ProtocolError) as e:
        lobby.join_room("u6", JoinRoomPayload(code="R6", team="A"))
    assert e.value.code == ErrorCode.TEAM_FULL
