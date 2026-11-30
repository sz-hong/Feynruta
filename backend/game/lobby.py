"""大廳與配對（specs/interfaces.md §2.8；課程 Server 2、7）。"""
from __future__ import annotations

import random
import string
from dataclasses import dataclass, field
from typing import Callable, Optional

from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, server_message

from ..packs.schema import Pack
from .machine import ALL, Audience, GameMachine, Outbound


@dataclass
class Room:
    code: str
    creator: str
    pack_id: str
    concept_ids: list[str]
    team_size: int
    teams: dict[str, list[str]] = field(default_factory=lambda: {"A": [], "B": []})
    status: str = "LOBBY"
    game: Optional[GameMachine] = None
    session_id: Optional[int] = None

    @property
    def capacity(self) -> int:
        return self.team_size * 2

    def members(self) -> list[str]:
        return self.teams["A"] + self.teams["B"]

    @property
    def missing(self) -> int:
        return self.capacity - len(self.members())


def _default_code() -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=5))


class Lobby:
    def __init__(self, packs: dict[str, Pack], code_factory: Optional[Callable[[], str]] = None,
                 machine_factory: Optional[Callable[[Room], GameMachine]] = None) -> None:
        self.packs = packs
        self.code_factory = code_factory or _default_code
        self.machine_factory = machine_factory
        self.rooms: dict[str, Room] = {}
        self.user_room: dict[str, str] = {}

    # ---------------------------------------------------------------- queries

    def room_of(self, user: str) -> Optional[Room]:
        code = self.user_room.get(user)
        return self.rooms.get(code) if code else None

    def list_rooms(self) -> list[dict]:
        out = []
        for r in self.rooms.values():
            out.append({
                "code": r.code,
                "pack_title": self.packs[r.pack_id].title,
                "members": len(r.members()),
                "capacity": r.capacity,
                "status": r.status,
                "current_step": r.game.step.value if r.game else None,
            })
        return out

    def recipients(self, room: Room, outbound: Outbound) -> set[str]:
        a = outbound.audience
        if a.kind == "all":
            return set(room.members())
        if a.kind == "team":
            return set(room.teams.get(a.key or "", []))
        return {a.key} if a.key in room.members() else set()

    def _status(self, room: Room) -> Outbound:
        return Outbound(ALL, server_message("LOBBY_STATUS", {
            "code": room.code,
            "creator": room.creator,
            "teams": {t: list(m) for t, m in room.teams.items()},
            "capacity": room.capacity,
            "missing": room.missing,
            "can_start": room.missing == 0 and room.status == "LOBBY",
        }))

    # ---------------------------------------------------------------- commands

    def create_room(self, user: str, payload: CreateRoomPayload) -> tuple[Room, list[Outbound]]:
        if user in self.user_room:
            raise ProtocolError(ErrorCode.ALREADY_IN_ROOM)
        pack = self.packs.get(payload.pack_id)
        if pack is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown pack")
        known = {c.concept_id for c in pack.concepts}
        if any(cid not in known for cid in payload.concept_ids) or len(set(payload.concept_ids)) != len(payload.concept_ids):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown or duplicate concept")
        code = self.code_factory()
        while code in self.rooms:
            code = self.code_factory()
        room = Room(code, user, payload.pack_id, list(payload.concept_ids), payload.team_size)
        room.teams["A"].append(user)
        self.rooms[code] = room
        self.user_room[user] = code
        return room, [self._status(room)]

    def join_room(self, user: str, payload: JoinRoomPayload) -> tuple[Room, list[Outbound]]:
        room = self.rooms.get(payload.code.strip().upper()) or self.rooms.get(payload.code)
        if room is None:
            raise ProtocolError(ErrorCode.ROOM_NOT_FOUND)
        if user in self.user_room:
            raise ProtocolError(ErrorCode.ALREADY_IN_ROOM)
        if room.status != "LOBBY":
            raise ProtocolError(ErrorCode.SETTINGS_LOCKED, "game already started")
        if len(room.teams[payload.team]) >= room.team_size:
            raise ProtocolError(ErrorCode.TEAM_FULL)
        room.teams[payload.team].append(user)
        self.user_room[user] = room.code
        return room, [self._status(room)]

    def leave_room(self, user: str) -> list[Outbound]:
        room = self.room_of(user)
        if room is None:
            return []
        if room.status == "LOBBY" and user == room.creator:
            out = [Outbound(ALL, server_message("SESSION_END", {"reason": "CREATOR_LEFT"}))]
            self._dissolve(room)
            return out
        for team in room.teams.values():
            if user in team:
                team.remove(user)
        self.user_room.pop(user, None)
        if not room.members():
            self.rooms.pop(room.code, None)
            return []
        if room.status == "LOBBY":
            return [self._status(room)]
        return []

    def _dissolve(self, room: Room) -> None:
        for u in room.members():
            self.user_room.pop(u, None)
        self.rooms.pop(room.code, None)

    def close_room(self, room: Room) -> None:
        self._dissolve(room)

    def start_game(self, user: str) -> list[Outbound]:
        room = self.room_of(user)
        if room is None:
            raise ProtocolError(ErrorCode.ROOM_NOT_FOUND)
        if user != room.creator:
            raise ProtocolError(ErrorCode.NOT_CREATOR)
        if room.status != "LOBBY":
            raise ProtocolError(ErrorCode.WRONG_STEP, "already started")
        if room.missing > 0:
            raise ProtocolError(ErrorCode.NOT_READY)
        if self.machine_factory:
            room.game = self.machine_factory(room)
        else:
            room.game = GameMachine(self.packs[room.pack_id], room.concept_ids, room.teams, room.creator)
        room.status = "PLAYING"
        return [self._status(room)] + room.game.start()
