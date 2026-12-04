"""大廳與配對（specs/interfaces.md §2.8、§6.7；課程 Server 2、7）。"""
from __future__ import annotations

import random
import string
from dataclasses import dataclass, field
from typing import Callable, Optional

from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound
from .daily import DailyGame
from .expedition import ExpeditionGame
from .fib import FibGame
from .hunt import HuntGame
from .race import MAX_PLAYERS as RACE_MAX, RaceGame

SINGLE_MODES = {"hunt", "daily"}


@dataclass
class Room:
    code: str
    creator: str
    pack_id: str
    concept_ids: list[str]
    team_size: int
    teams: dict[str, list[str]] = field(default_factory=lambda: {"A": [], "B": []})
    status: str = "LOBBY"
    game: Optional[BaseGame] = None
    session_id: Optional[int] = None
    mode: str = "fib"
    difficulty: str = "normal"

    @property
    def capacity(self) -> int:
        if self.mode in ("hunt", "daily"):
            return 1
        if self.mode == "expedition":               # 探險：1–4 人，不分隊（specs/expedition.md §2）
            return self.team_size
        if self.mode == "race":                     # 寶藏競速島：2–6 人，各自為戰（specs/race.md）
            return RACE_MAX
        return self.team_size * 2

    def members(self) -> list[str]:
        return self.teams["A"] + self.teams["B"]

    @property
    def missing(self) -> int:
        if self.mode in ("fib", "race"):            # 真假大考驗、寶藏競速島：2 人以上即可開始（interfaces §7.3）
            return max(0, 2 - len(self.members()))
        return self.capacity - len(self.members())

    @property
    def can_start(self) -> bool:
        return self.status == "LOBBY" and self.missing == 0

    @property
    def full(self) -> bool:
        return len(self.members()) >= self.capacity


def _default_code() -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=5))


class Lobby:
    def __init__(self, packs: dict[str, Pack], code_factory: Optional[Callable[[], str]] = None,
                 machine_factory: Optional[Callable[[Room], BaseGame]] = None) -> None:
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
                "mode": r.mode,
                "pack_title": self.packs[r.pack_id].title,
                "members": len(r.members()),
                "capacity": r.capacity,
                "status": r.status,
                "current_step": r.game.step.value if r.game else None,
            })
        return out

    def recipients(self, room: Room, outbound: Outbound) -> set[str]:
        humans = room.members()
        a = outbound.audience
        if a.kind == "all":
            return set(humans)
        if a.kind == "team":
            return {u for u in room.teams.get(a.key or "", []) if u in humans}
        return {a.key} if a.key in humans else set()

    def _status(self, room: Room) -> Outbound:
        return Outbound(ALL, server_message("LOBBY_STATUS", {
            "code": room.code,
            "mode": room.mode,
            "creator": room.creator,
            "teams": {t: list(m) for t, m in room.teams.items()},
            "capacity": room.capacity,
            "missing": room.missing,
            "can_start": room.can_start,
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
        n = len(payload.concept_ids)
        if payload.mode in ("hunt", "fib") and not 1 <= n <= 3:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "this mode takes 1-3 concepts")
        if payload.mode == "fib" and payload.team_size > 3:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "fib rooms have at most 6 players")
        code = self.code_factory()
        while code in self.rooms:
            code = self.code_factory()
        if payload.mode == "expedition":
            # 建立後立即開始；玩家由 Hub 讀取存檔後用 game.add_player 加入
            room = Room(code, user, payload.pack_id, [c.concept_id for c in pack.concepts], payload.team_size,
                        mode="expedition")
            room.teams["A"].append(user)
            self.rooms[code] = room
            self.user_room[user] = code
            room.game = self.machine_factory(room) if self.machine_factory else default_machine(pack, room)
            room.status = "PLAYING"
            return room, []
        single = payload.mode in SINGLE_MODES
        room = Room(code, user, payload.pack_id, list(payload.concept_ids), 1 if single else payload.team_size,
                    mode=payload.mode, difficulty=payload.difficulty)
        room.teams["A"].append(user)
        self.rooms[code] = room
        self.user_room[user] = code
        if single:
            return room, self.start_game(user)     # 單人模式建立後立即開始
        return room, [self._status(room)]

    def join_room(self, user: str, payload: JoinRoomPayload) -> tuple[Room, list[Outbound]]:
        room = self.rooms.get(payload.code.strip().upper()) or self.rooms.get(payload.code)
        if room is None:
            raise ProtocolError(ErrorCode.ROOM_NOT_FOUND)
        if user in self.user_room:
            raise ProtocolError(ErrorCode.ALREADY_IN_ROOM)
        if room.mode == "expedition":
            # 探險可以隨時加入（不分隊）
            if room.full:
                raise ProtocolError(ErrorCode.TEAM_FULL)
            room.teams["A"].append(user)
            self.user_room[user] = room.code
            return room, []
        if room.mode not in ("fib", "race"):
            raise ProtocolError(ErrorCode.TEAM_FULL, "single-player room")
        if room.status != "LOBBY":
            raise ProtocolError(ErrorCode.SETTINGS_LOCKED, "game already started")
        if room.mode == "race":                     # 不分隊：全部放在 A
            if room.full:
                raise ProtocolError(ErrorCode.TEAM_FULL)
            room.teams["A"].append(user)
            self.user_room[user] = room.code
            return room, [self._status(room)]
        if len(room.teams[payload.team]) >= room.team_size or (room.mode == "fib" and room.full):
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
        if not room.can_start and room.mode not in SINGLE_MODES:
            raise ProtocolError(ErrorCode.NOT_READY)
        if self.machine_factory:
            room.game = self.machine_factory(room)
        else:
            room.game = default_machine(self.packs[room.pack_id], room)
        room.status = "PLAYING"
        return [self._status(room)] + room.game.start()


def default_machine(pack: Pack, room: Room, judge: str = "manual", items=None, **kw) -> BaseGame:
    """依場次模式建立狀態機（interfaces §6.7）。築橋對戰與速橋已移除（specs/expedition.md §15）。"""
    if room.mode == "hunt":
        return HuntGame(pack, room.concept_ids, room.creator, room.difficulty, **kw)
    if room.mode == "daily":
        return DailyGame(pack, room.creator, items or [], judge=judge, **kw)
    if room.mode == "fib":
        return FibGame(pack, room.concept_ids, room.teams, room.creator, **kw)
    if room.mode == "race":
        return RaceGame(pack, room.concept_ids, room.teams, room.creator, grace_sec=kw.get("grace_sec", 60))
    if room.mode == "expedition":
        return ExpeditionGame(pack, room.creator, judge=judge, grace_sec=kw.get("grace_sec", 60))
    raise ValueError(f"unknown mode: {room.mode}")
