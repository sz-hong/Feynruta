"""interfaces §2.8、§6.7：Lobby；FR-LOB-1～6。v9：築橋對戰與速橋移除，等人的場次只剩真假大考驗（fib）。"""
from __future__ import annotations

import itertools

import pytest

from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, Step

lobby_mod = pytest.importorskip("backend.game.lobby")
Lobby = lobby_mod.Lobby


@pytest.fixture
def lobby(packs):
    codes = (f"R{i:03d}" for i in itertools.count(1))
    return Lobby(packs, code_factory=lambda: next(codes))


def create(lobby, user, team_size=1, concepts=("c1",), pack_id="test-pack", mode="fib", **kw):
    return lobby.create_room(user, CreateRoomPayload(pack_id=pack_id, concept_ids=list(concepts), team_size=team_size,
                                                     mode=mode, **kw))


def join(lobby, user, code, team):
    return lobby.join_room(user, JoinRoomPayload(code=code, team=team))


def statuses(lobby, room, outs):
    res = []
    for ob in outs:
        if ob.message["type"] == "LOBBY_STATUS":
            res.append((ob.message["payload"], lobby.recipients(room, ob)))
    return res


def err(code, fn, *args, **kw):
    with pytest.raises(ProtocolError) as ei:
        fn(*args, **kw)
    assert ei.value.code == code


def test_create_room(lobby):
    room, outs = create(lobby, "alice", team_size=2)
    assert room.code == "R001"
    assert room.creator == "alice" and room.pack_id == "test-pack"
    assert list(room.concept_ids) == ["c1"] and room.team_size == 2
    assert room.teams == {"A": ["alice"], "B": []}
    assert room.status == "LOBBY" and room.game is None
    assert lobby.room_of("alice") is room
    p, rec = statuses(lobby, room, outs)[-1]
    # 吹牛大會預設空位由 AI 船長補上：1 人就能開始（interfaces §10）
    assert p["capacity"] == 4 and p["missing"] == 0 and p["can_start"] is True
    assert p["ai_fill"] is True and p["ai_seats"] == 3
    assert p["teams"] == {"A": ["alice"], "B": []}
    assert p["mode"] == "fib" and "ai_fill_slots" not in p
    assert rec == {"alice"}


def test_create_errors(lobby):
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("c1",), "no-such-pack")
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("zz",))
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 4)        # fib 最多 6 人
    create(lobby, "alice")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice")


def test_join_updates_missing(lobby):
    room, _ = create(lobby, "alice", team_size=2)
    _, outs = join(lobby, "bob", room.code, "B")
    p, rec = statuses(lobby, room, outs)[-1]
    assert p["missing"] == 0 and p["can_start"] is True
    assert rec == {"alice", "bob"}
    join(lobby, "carol", room.code, "A")
    _, outs = join(lobby, "dave", room.code, "B")
    assert statuses(lobby, room, outs)[-1][1] == {"alice", "bob", "carol", "dave"}
    assert room.teams == {"A": ["alice", "carol"], "B": ["bob", "dave"]}
    assert lobby.room_of("dave") is room
    err(ErrorCode.TEAM_FULL, join, lobby, "erin", room.code, "A")


def test_join_errors(lobby):
    room, _ = create(lobby, "alice", team_size=1)
    err(ErrorCode.ROOM_NOT_FOUND, join, lobby, "bob", "NOPE", "B")
    err(ErrorCode.TEAM_FULL, join, lobby, "bob", room.code, "A")
    err(ErrorCode.ALREADY_IN_ROOM, join, lobby, "alice", room.code, "B")
    join(lobby, "bob", room.code, "B")
    err(ErrorCode.ALREADY_IN_ROOM, join, lobby, "bob", room.code, "B")
    other, _ = create(lobby, "carol")
    err(ErrorCode.ALREADY_IN_ROOM, join, lobby, "bob", other.code, "B")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "bob")


def test_start_errors_and_success(lobby):
    room, _ = create(lobby, "alice", team_size=1, ai_fill=False)       # 不補 AI：真假大考驗要 2 人
    err(ErrorCode.NOT_READY, lobby.start_game, "alice")
    join(lobby, "bob", room.code, "B")
    err(ErrorCode.NOT_CREATOR, lobby.start_game, "bob")
    outs = lobby.start_game("alice")
    assert room.status == "PLAYING" and room.game is not None
    assert Step(room.game.step) == Step.FIB_WRITE
    types = [ob.message["type"] for ob in outs]
    assert {"GAME_START", "STEP"} <= set(types)
    for ob in outs:
        assert lobby.recipients(room, ob) <= {"alice", "bob"}
    # 開始後加入 → SETTINGS_LOCKED；開始後不能再開始
    err(ErrorCode.SETTINGS_LOCKED, join, lobby, "carol", room.code, "B")
    err(ErrorCode.WRONG_STEP, lobby.start_game, "alice")


def test_list_rooms(lobby):
    r1, _ = create(lobby, "alice")
    r2, _ = create(lobby, "carol", team_size=2)
    join(lobby, "bob", r1.code, "B")
    lobby.start_game("alice")
    rooms = {r["code"]: r for r in lobby.list_rooms()}
    assert set(rooms) == {r1.code, r2.code}
    for r in rooms.values():
        assert {"code", "pack_title", "mode", "members", "capacity", "status", "current_step"} <= set(r)
        assert r["mode"] == "fib" and r["pack_title"] == "測試主題包"
    assert rooms[r1.code]["status"] == "PLAYING" and rooms[r1.code]["current_step"] == "FIB_WRITE"
    assert rooms[r2.code]["status"] == "LOBBY" and rooms[r2.code]["capacity"] == 4
    assert rooms[r1.code]["members"] == 2


def test_member_leave_updates_status(lobby):
    room, _ = create(lobby, "alice", team_size=1, ai_fill=False)
    join(lobby, "bob", room.code, "B")
    outs = lobby.leave_room("bob")
    assert lobby.room_of("bob") is None
    p, rec = statuses(lobby, room, outs)[-1]
    assert p["missing"] == 1 and p["can_start"] is False
    assert "alice" in rec and "bob" not in rec
    assert room.teams["B"] == []
    join(lobby, "bob", room.code, "B")       # 離開後可以再加入


def test_creator_leave_dissolves(lobby):
    room, _ = create(lobby, "alice", team_size=2)
    join(lobby, "bob", room.code, "B")
    join(lobby, "carol", room.code, "A")
    outs = lobby.leave_room("alice")
    ends = [ob for ob in outs if ob.message["type"] == "SESSION_END"]
    assert ends and ends[0].message["payload"]["reason"] == "CREATOR_LEFT"
    rec = set().union(*(lobby.recipients(room, ob) for ob in ends))
    assert {"bob", "carol"} <= rec
    for u in ("alice", "bob", "carol"):
        assert lobby.room_of(u) is None
    assert room.code not in {r["code"] for r in lobby.list_rooms()}
    err(ErrorCode.ROOM_NOT_FOUND, join, lobby, "dave", room.code, "B")


def test_default_code_factory_unique(packs):
    lb = Lobby(packs)
    r1, _ = lb.create_room("alice", CreateRoomPayload(mode="fib", pack_id="test-pack", concept_ids=["c1"]))
    r2, _ = lb.create_room("bob", CreateRoomPayload(mode="fib", pack_id="test-pack", concept_ids=["c1"]))
    assert r1.code and r2.code and r1.code != r2.code


# ======================================================================
# 各模式（§6.7；expedition §2）
# ======================================================================

@pytest.mark.parametrize("mode,concepts", [("fib", ()), ("fib", ("c1", "c2", "c3", "c4"))])
def test_concept_count_per_mode(lobby, mode, concepts):
    if len(concepts) > 3:
        with pytest.raises(Exception):         # 超過 3 個概念由協定擋下
            create(lobby, "alice", 1, concepts, "test-pack", mode=mode)
    else:
        err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, concepts, "test-pack", mode=mode)
    assert lobby.room_of("alice") is None


@pytest.mark.parametrize("mode", ["fib", "daily"])
def test_unknown_concept_per_mode(lobby, mode):
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("zz",), "test-pack", mode=mode)


def test_daily_starts_immediately(lobby):
    room, outs = create(lobby, "alice", concepts=(), mode="daily")
    assert room.mode == "daily" and room.status == "PLAYING" and room.game is not None
    assert Step(room.game.step) in (Step.DAILY, Step.SUMMARY)       # 沒有到期題目時直接結算
    for ob in outs:
        assert lobby.recipients(room, ob) <= {"alice"}


def test_hunt_mode_removed(lobby):
    """抓冒牌句已移除（v10）：協定不接受 mode=hunt。"""
    with pytest.raises(Exception):
        create(lobby, "alice", mode="hunt")
    assert lobby.room_of("alice") is None


def test_expedition_starts_immediately_and_joins_anytime(lobby):
    room, outs = create(lobby, "alice", team_size=2, concepts=(), mode="expedition")
    assert room.status == "PLAYING" and Step(room.game.step) == Step.EXPLORE and outs == []
    assert room.capacity == 2
    join(lobby, "bob", room.code, "B")                       # 不分隊，一律放在 A
    assert room.teams == {"A": ["alice", "bob"], "B": []}
    err(ErrorCode.TEAM_FULL, join, lobby, "carol", room.code, "A")


def test_join_single_player_room_team_full(lobby):
    daily_room, _ = create(lobby, "carol", concepts=(), mode="daily")
    for team in ("A", "B"):
        err(ErrorCode.TEAM_FULL, join, lobby, "bob", daily_room.code, team)
    assert lobby.room_of("bob") is None


def test_list_rooms_includes_mode(lobby):
    f, _ = create(lobby, "alice")
    h, _ = create(lobby, "carol", concepts=(), mode="daily")
    e, _ = create(lobby, "dave", concepts=(), mode="expedition")
    rooms = {r["code"]: r for r in lobby.list_rooms()}
    assert (rooms[f.code]["mode"], rooms[h.code]["mode"], rooms[e.code]["mode"]) == ("fib", "daily", "expedition")
    assert rooms[h.code]["status"] == "PLAYING" and rooms[e.code]["current_step"] == "EXPLORE"


def test_already_in_room_across_modes(lobby):
    create(lobby, "alice", concepts=(), mode="daily")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice", 1, (), "test-pack", mode="expedition")


def test_fib_ai_fill_starts_alone_and_fills_seats(lobby):
    """吹牛大會 1 人就能開始，空位由 AI 船長補上；AI 不在場次成員裡、也不收訊息（interfaces §10）。"""
    room, _ = create(lobby, "alice", team_size=2)
    join(lobby, "bob", room.code, "B")
    outs = lobby.start_game("alice")
    game = room.game
    assert len(game.bots) == 2 and game.humans == ["alice", "bob"]
    assert sorted(len(m) for m in game.teams.values()) == [2, 2]
    assert room.teams == {"A": ["alice"], "B": ["bob"]}                 # 場次只記真人
    start = next(ob.message for ob in outs if ob.message["type"] == "GAME_START")
    assert start["payload"]["bots"] == game.bots
    assert all(set(game.recipients(ob)) <= {"alice", "bob"} for ob in outs)


def test_fib_without_ai_fill_has_no_bots(lobby):
    room, _ = create(lobby, "alice", team_size=2, ai_fill=False)
    join(lobby, "bob", room.code, "B")
    lobby.start_game("alice")
    assert room.game.bots == [] and room.game.members == ["alice", "bob"]
