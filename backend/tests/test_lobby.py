"""interfaces §2.8、§6.7：Lobby（含 v8 的 mode）；FR-LOB-1～6。"""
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


def create(lobby, user, team_size=1, concepts=("c1",), pack_id="test-pack", **kw):
    return lobby.create_room(user, CreateRoomPayload(pack_id=pack_id, concept_ids=list(concepts), team_size=team_size,
                                                     **kw))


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
    st = statuses(lobby, room, outs)
    assert st
    p, rec = st[-1]
    assert p["capacity"] == 4 and p["missing"] == 3 and p["can_start"] is False
    assert p["teams"] == {"A": ["alice"], "B": []}
    assert p["mode"] == "bridge"
    assert rec == {"alice"}
    assert room.mode == "bridge"


def test_create_errors(lobby):
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("c1",), "no-such-pack")
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("zz",))
    create(lobby, "alice")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice")


def test_join_updates_missing(lobby):
    room, _ = create(lobby, "alice", team_size=2)
    _, outs = join(lobby, "bob", room.code, "B")
    p, rec = statuses(lobby, room, outs)[-1]
    assert p["missing"] == 2 and p["can_start"] is False
    assert rec == {"alice", "bob"}
    join(lobby, "carol", room.code, "A")
    _, outs = join(lobby, "dave", room.code, "B")
    p, rec = statuses(lobby, room, outs)[-1]
    assert p["missing"] == 0 and p["can_start"] is True
    assert rec == {"alice", "bob", "carol", "dave"}
    assert room.teams == {"A": ["alice", "carol"], "B": ["bob", "dave"]}
    assert lobby.room_of("dave") is room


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
    room, _ = create(lobby, "alice", team_size=1)
    err(ErrorCode.NOT_READY, lobby.start_game, "alice")
    join(lobby, "bob", room.code, "B")
    err(ErrorCode.NOT_CREATOR, lobby.start_game, "bob")
    outs = lobby.start_game("alice")
    assert room.status == "PLAYING" and room.game is not None
    assert Step(room.game.step) == Step.BET
    types = [ob.message["type"] for ob in outs]
    assert {"GAME_START", "ASSIGNMENT", "STEP"} <= set(types)
    for ob in outs:
        rec = lobby.recipients(room, ob)
        if ob.message["type"] == "ASSIGNMENT":
            assert len(rec) == 1
        if ob.message["type"] in ("GAME_START", "STEP"):
            assert rec == {"alice", "bob"}
    # 開始後加入 → SETTINGS_LOCKED
    err(ErrorCode.SETTINGS_LOCKED, join, lobby, "carol", room.code, "B")


def test_start_with_2v2(lobby):
    room, _ = create(lobby, "a1", team_size=2, concepts=("c2",))
    join(lobby, "b1", room.code, "B")
    join(lobby, "a2", room.code, "A")
    err(ErrorCode.NOT_READY, lobby.start_game, "a1")
    join(lobby, "b2", room.code, "B")
    lobby.start_game("a1")
    assert room.status == "PLAYING"


def test_list_rooms(lobby):
    r1, _ = create(lobby, "alice")
    r2, _ = create(lobby, "carol", team_size=2)
    join(lobby, "bob", r1.code, "B")
    lobby.start_game("alice")
    rooms = {r["code"]: r for r in lobby.list_rooms()}
    assert set(rooms) == {r1.code, r2.code}
    for r in rooms.values():
        assert {"code", "pack_title", "mode", "members", "capacity", "status", "current_step"} <= set(r)
        assert r["mode"] == "bridge"
        assert r["pack_title"] == "測試主題包"
    assert rooms[r1.code]["status"] == "PLAYING" and rooms[r1.code]["current_step"] == "BET"
    assert rooms[r2.code]["status"] == "LOBBY"
    assert rooms[r2.code]["capacity"] == 4
    m1 = rooms[r1.code]["members"]
    assert (m1 == 2) if isinstance(m1, int) else (len(m1) == 2)


def test_member_leave_updates_status(lobby):
    room, _ = create(lobby, "alice", team_size=1)
    join(lobby, "bob", room.code, "B")
    outs = lobby.leave_room("bob")
    assert lobby.room_of("bob") is None
    p, rec = statuses(lobby, room, outs)[-1]
    assert p["missing"] == 1 and p["can_start"] is False
    assert "alice" in rec and "bob" not in rec
    assert room.teams["B"] == []
    # 離開後可加入別的場次
    join(lobby, "bob", room.code, "B")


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
    r1, _ = lb.create_room("alice", CreateRoomPayload(pack_id="test-pack", concept_ids=["c1"], team_size=1))
    r2, _ = lb.create_room("bob", CreateRoomPayload(pack_id="test-pack", concept_ids=["c1"], team_size=1))
    assert r1.code and r2.code and r1.code != r2.code


# ======================================================================
# v8 modes (§6.7)
# ======================================================================

@pytest.mark.parametrize("mode,concepts", [
    ("bridge", ()), ("bridge", ("c1", "c2")), ("solo", ()), ("solo", ("c1", "c2")), ("hunt", ()),
])
def test_concept_count_per_mode(lobby, mode, concepts):
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, concepts, "test-pack", mode=mode)
    assert lobby.room_of("alice") is None


@pytest.mark.parametrize("mode", ["bridge", "solo", "hunt"])
def test_unknown_concept_per_mode(lobby, mode):
    err(ErrorCode.INVALID_MESSAGE, create, lobby, "alice", 1, ("zz",), "test-pack", mode=mode)


def test_solo_starts_immediately(lobby):
    room, outs = create(lobby, "alice", mode="solo")
    assert room.mode == "solo"
    assert room.status == "PLAYING" and room.game is not None
    assert room.teams == {"A": ["alice"], "B": ["AI學徒B"]}
    assert Step(room.game.step) == Step.BET
    assert room.game.mode == "solo"
    types = [ob.message["type"] for ob in outs]
    assert {"GAME_START", "ASSIGNMENT", "STEP"} <= set(types)
    for ob in outs:
        assert lobby.recipients(room, ob) <= {"alice"}
    assert lobby.room_of("alice") is room


def test_solo_ignores_team_size(lobby):
    room, _ = create(lobby, "alice", team_size=2, concepts=("c2",), mode="solo", ai_fill=False)
    assert room.status == "PLAYING"
    assert room.teams["A"] == ["alice"] and len(room.teams["B"]) == 1


@pytest.mark.parametrize("concepts", [("c1",), ("c1", "c2", "c3")])
def test_hunt_starts_immediately(lobby, concepts):
    room, outs = create(lobby, "alice", concepts=concepts, mode="hunt", difficulty="hard")
    assert room.mode == "hunt" and room.difficulty == "hard"
    assert room.status == "PLAYING" and room.game is not None
    assert Step(room.game.step) == Step.HUNT
    types = [ob.message["type"] for ob in outs]
    assert {"GAME_START", "STEP", "HUNT_ROUND"} <= set(types)
    for ob in outs:
        assert lobby.recipients(room, ob) <= {"alice"}


def test_join_non_bridge_room_team_full(lobby):
    solo_room, _ = create(lobby, "alice", mode="solo")
    hunt_room, _ = create(lobby, "carol", mode="hunt")
    for code in (solo_room.code, hunt_room.code):
        for team in ("A", "B"):
            err(ErrorCode.TEAM_FULL, join, lobby, "bob", code, team)
    assert lobby.room_of("bob") is None


def test_list_rooms_includes_mode(lobby):
    b, _ = create(lobby, "alice")
    h, _ = create(lobby, "carol", mode="hunt")
    s, _ = create(lobby, "dave", mode="solo")
    rooms = {r["code"]: r for r in lobby.list_rooms()}
    assert rooms[b.code]["mode"] == "bridge"
    assert rooms[h.code]["mode"] == "hunt"
    assert rooms[s.code]["mode"] == "solo"
    assert rooms[h.code]["status"] == "PLAYING"


def test_already_in_room_across_modes(lobby):
    create(lobby, "alice", mode="hunt")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice")
    err(ErrorCode.ALREADY_IN_ROOM, create, lobby, "alice", 1, ("c1",), "test-pack", mode="solo")
