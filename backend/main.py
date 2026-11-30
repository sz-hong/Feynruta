"""FastAPI 入口（specs/interfaces.md §2.9、specs/architecture.md §6）。

執行：uvicorn backend.main:app
"""
from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from shared.protocol import (
    LOBBY_TYPES,
    ErrorCode,
    ProtocolError,
    Step,
    error,
    parse_client_message,
    result,
    server_message,
)

from .ai.client import AIBackend, AIRunner, AIUnavailable
from .auth.passwords import hash_password, verify_password
from .auth.tokens import TokenStore
from .config import Settings, get_settings
from .game.lobby import APPRENTICE_PREFIX, Lobby, Room
from .game.machine import AIRequest, GameMachine, Outbound
from .packs.loader import load_packs
from .store.db import Database


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=20)
    password: str = Field(min_length=8)


class LoginBody(BaseModel):
    username: str
    password: str


class ApiError(Exception):
    def __init__(self, status: int, code: ErrorCode, message: str = ""):
        self.status, self.code, self.message = status, code, message or code.value


class Connection:
    def __init__(self, ws: WebSocket, user: str):
        self.ws, self.user = ws, user
        self.lock = asyncio.Lock()
        self.kicked = False

    async def send(self, message: dict) -> None:
        async with self.lock:
            with contextlib.suppress(Exception):
                await self.ws.send_json(message)


class Hub:
    """把大廳、狀態機、連線與資料庫接在一起的傳輸層。"""

    def __init__(self, settings: Settings, ai_backend: Optional[AIBackend] = None):
        self.settings = settings
        self.ai = AIRunner(ai_backend) if ai_backend is not None else _make_ai(settings)
        self.ai_tasks: set[asyncio.Task] = set()
        self.db = Database(settings.db_path)
        self.tokens = TokenStore()
        self.packs = load_packs(settings.packs_dir)
        self.lobby = Lobby(self.packs, machine_factory=self._make_machine)
        self.connections: dict[str, Connection] = {}
        self.grace_tasks: dict[str, asyncio.Task] = {}
        self.discuss_tasks: dict[str, asyncio.Task] = {}

    def _make_machine(self, room: Room) -> GameMachine:
        return GameMachine(self.packs[room.pack_id], room.concept_ids, room.teams, room.creator,
                           grace_sec=self.settings.grace_sec, hints_per_game=self.settings.hints_per_game,
                           judge="ai" if self.ai is not None else "manual", apprentices=room.apprentices,
                           appeals_per_game=self.settings.appeals_per_game)

    # ------------------------------------------------------------ sending

    async def send_to(self, user: str, message: dict) -> None:
        conn = self.connections.get(user)
        if conn is not None:
            await conn.send(message)

    async def dispatch(self, room: Optional[Room], outbound: list[Outbound]) -> None:
        if room is None:
            return
        for ob in outbound:
            users = room.game.recipients(ob) if room.game else self.lobby.recipients(room, ob)
            for u in users:
                await self.send_to(u, ob.message)
        await self._after_dispatch(room)

    async def _after_dispatch(self, room: Room) -> None:
        game = room.game
        if game is None:
            return
        for req in game.take_ai_requests():
            if self.ai is None:
                await self.dispatch(room, game.on_ai_failed(req.request_id))
                continue
            task = asyncio.create_task(self._run_ai(room, game, req))
            self.ai_tasks.add(task)
            task.add_done_callback(self.ai_tasks.discard)
        task = self.discuss_tasks.get(room.code)
        if game.step == Step.DISCUSS and not game.finished:
            if task is None or task.done():
                self.discuss_tasks[room.code] = asyncio.create_task(self._discuss_timer(room, game.concept_index))
        elif task is not None and not task.done():
            task.cancel()
        if game.finished and room.session_id is not None and not getattr(room, "_persisted", False):
            room._persisted = True
            for user, amount in game.final_xp().items():  # 只含真人
                if amount:
                    await self.db.add_xp(user, room.session_id, amount, "session")
            reason = "ABANDONED" if not game.active else "NORMAL"
            await self.db.end_session(room.session_id, reason)

    async def _run_ai(self, room: Room, game: GameMachine, req: AIRequest) -> None:
        """背景呼叫 AI（specs/ai.md §2）；結果交回狀態機，由狀態機確認請求編號。"""
        async def on_retry(attempt: int) -> None:
            if room.game is game:
                await self.dispatch(room, game.on_ai_retry(req.request_id, attempt))

        try:
            data = await self.ai.run(req.kind, req.data, on_retry=on_retry)
        except AIUnavailable:
            data = None
        if room.game is not game or game.finished:
            return
        if room.session_id is not None:
            await self.db.log_event(room.session_id, None, "AI_RESULT" if data is not None else "AI_FALLBACK",
                                    {"request_id": req.request_id, "kind": req.kind, "result": data})
        if data is None:
            await self.dispatch(room, game.on_ai_failed(req.request_id))
        else:
            await self.dispatch(room, game.on_ai_result(req.request_id, data))

    async def _discuss_timer(self, room: Room, concept_index: int) -> None:
        await asyncio.sleep(self.settings.discuss_sec)
        game = room.game
        if game and game.step == Step.DISCUSS and game.concept_index == concept_index:
            await self.dispatch(room, game.on_discuss_timeout())

    async def _grace_timer(self, room: Room, user: str) -> None:
        await asyncio.sleep(self.settings.grace_sec)
        self.grace_tasks.pop(user, None)
        if room.game and user in room.game.disconnected:
            out = room.game.on_grace_expired(user)
            await self.dispatch(room, out)
            if room.game.finished and not room.game.active:
                self.lobby.close_room(room)

    # ------------------------------------------------------------ connection lifecycle

    async def on_authenticated(self, conn: Connection) -> None:
        old = self.connections.get(conn.user)
        self.connections[conn.user] = conn
        if old is not None and old is not conn:
            old.kicked = True
            with contextlib.suppress(Exception):
                await old.ws.close()
        task = self.grace_tasks.pop(conn.user, None)
        if task:
            task.cancel()
        room = self.lobby.room_of(conn.user)
        if room and room.game:
            await self.dispatch(room, room.game.on_reconnect(conn.user))

    async def on_disconnected(self, conn: Connection) -> None:
        if conn.kicked or self.connections.get(conn.user) is not conn:
            return
        self.connections.pop(conn.user, None)
        room = self.lobby.room_of(conn.user)
        if room is None:
            return
        if room.status == "LOBBY":
            await self.dispatch_lobby_leave(room, conn.user)
            return
        if room.game.finished:
            self.lobby.leave_room(conn.user)
            return
        await self.dispatch(room, room.game.on_disconnect(conn.user))
        self.grace_tasks[conn.user] = asyncio.create_task(self._grace_timer(room, conn.user))

    async def dispatch_lobby_leave(self, room: Room, user: str) -> None:
        members = room.members()
        out = self.lobby.leave_room(user)
        for ob in out:
            for u in members:
                if u != user:
                    await self.send_to(u, ob.message)

    async def kick(self, user: str) -> None:
        conn = self.connections.get(user)
        if conn is None:
            return
        conn.kicked = True
        self.connections.pop(user, None)
        await conn.send(server_message("KICKED", {}))
        with contextlib.suppress(Exception):
            await conn.ws.close(code=4000)

    async def leave(self, user: str) -> None:
        room = self.lobby.room_of(user)
        if room is None:
            return
        if room.status == "LOBBY":
            await self.dispatch_lobby_leave(room, user)
            return
        game = room.game
        if not game.finished:
            await self.dispatch(room, game.on_disconnect(user))
            await self.dispatch(room, game.on_grace_expired(user))
        self.lobby.leave_room(user)

    # ------------------------------------------------------------ messages

    async def handle(self, conn: Connection, raw) -> None:
        req_id = raw.get("req_id") if isinstance(raw, dict) else None
        try:
            msg = parse_client_message(raw)
            user = conn.user
            if msg.type == "AUTH":
                await conn.send(result(msg.req_id, {"user": {"username": user}}))
                return
            if msg.type in LOBBY_TYPES:
                await self._lobby(conn, msg)
                return
            room = self.lobby.room_of(user)
            if room is None or room.game is None:
                raise ProtocolError(ErrorCode.WRONG_STEP, "not in a game")
            data, out = room.game.handle(user, msg.type, msg.payload)
            await conn.send(result(msg.req_id, data))
            if room.session_id is not None:
                await self.db.log_event(room.session_id, user, msg.type, msg.payload.model_dump(mode="json"))
            await self.dispatch(room, out)
        except ProtocolError as exc:
            await conn.send(error(req_id if isinstance(req_id, int) else None, exc.code, exc.message))

    async def _lobby(self, conn: Connection, msg) -> None:
        user = conn.user
        if msg.type == "LIST_ROOMS":
            await conn.send(result(msg.req_id, {"rooms": self.lobby.list_rooms()}))
        elif msg.type == "CREATE_ROOM":
            room, out = self.lobby.create_room(user, msg.payload)
            await conn.send(result(msg.req_id, {"code": room.code}))
            await self.dispatch(room, out)
        elif msg.type == "JOIN_ROOM":
            room, out = self.lobby.join_room(user, msg.payload)
            await conn.send(result(msg.req_id, {"room": {"code": room.code, "teams": room.teams,
                                                        "capacity": room.capacity}}))
            await self.dispatch(room, out)
        elif msg.type == "LEAVE_ROOM":
            await self.leave(user)
            await conn.send(result(msg.req_id, {}))
        elif msg.type == "START_GAME":
            room = self.lobby.room_of(user)
            out = self.lobby.start_game(user)
            room.session_id = await self.db.create_session(
                room.code, room.pack_id, {"concept_ids": room.concept_ids, "team_size": room.team_size},
                [(u, t) for t, ms in room.teams.items() for u in ms if u not in room.apprentices])
            await conn.send(result(msg.req_id, {}))
            await self.dispatch(room, out)


def _make_ai(settings: Settings) -> Optional[AIRunner]:
    if settings.ai == "fake":
        from .ai.fake import FakeAI
        return AIRunner(FakeAI())
    if settings.ai == "claude":
        import anthropic

        from .ai.claude import ClaudeAI
        return AIRunner(ClaudeAI(anthropic.AsyncAnthropic(max_retries=0), settings.ai_model))
    return None


def create_app(settings: Optional[Settings] = None, ai_backend: Optional[AIBackend] = None) -> FastAPI:
    settings = settings or get_settings()
    hub = Hub(settings, ai_backend)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await hub.db.init()
        yield
        for task in list(hub.ai_tasks):
            task.cancel()
        await hub.db.close()

    app = FastAPI(title="Feynruta", lifespan=lifespan)
    app.state.hub = hub

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status, content={"code": exc.code.value, "message": exc.message})

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"code": ErrorCode.INVALID_MESSAGE.value, "message": "invalid request"})

    def current_user(authorization: Optional[str]) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise ApiError(401, ErrorCode.UNAUTHORIZED)
        user = hub.tokens.user_for(authorization[len("Bearer "):])
        if user is None:
            raise ApiError(401, ErrorCode.UNAUTHORIZED)
        return user

    @app.post("/auth/register", status_code=201)
    async def register(body: Credentials):
        if body.username.startswith(APPRENTICE_PREFIX):
            raise ApiError(409, ErrorCode.USERNAME_TAKEN)
        hashed = await asyncio.to_thread(hash_password, body.password)
        if not await hub.db.create_user(body.username, hashed):
            raise ApiError(409, ErrorCode.USERNAME_TAKEN)
        return {"username": body.username}

    @app.post("/auth/login")
    async def login(body: LoginBody):
        hashed = await hub.db.get_password_hash(body.username)
        if hashed is None or not await asyncio.to_thread(verify_password, body.password, hashed):
            raise ApiError(401, ErrorCode.BAD_CREDENTIALS)
        token, old = hub.tokens.issue(body.username)
        if old is not None:
            await hub.kick(body.username)
        return {"token": token, "user": {"username": body.username}}

    @app.post("/auth/logout", status_code=204)
    async def logout(authorization: Optional[str] = Header(default=None)):
        user = current_user(authorization)
        await hub.leave(user)
        hub.tokens.revoke(user)
        conn = hub.connections.pop(user, None)
        if conn:
            conn.kicked = True
            with contextlib.suppress(Exception):
                await conn.ws.close()

    @app.get("/packs")
    async def packs(authorization: Optional[str] = Header(default=None)):
        current_user(authorization)
        return [
            {"pack_id": p.pack_id, "title": p.title,
             "concepts": [{"concept_id": c.concept_id, "title": c.title} for c in p.concepts]}
            for p in hub.packs.values()
        ]

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        try:
            raw = await asyncio.wait_for(ws.receive_json(), timeout=settings.auth_timeout_sec)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            with contextlib.suppress(Exception):
                await ws.close(code=1008)
            return
        req_id = raw.get("req_id") if isinstance(raw, dict) and isinstance(raw.get("req_id"), int) else None
        try:
            msg = parse_client_message(raw)
            user = hub.tokens.user_for(msg.payload.token) if msg.type == "AUTH" else None
        except ProtocolError:
            user = None
        if user is None:
            with contextlib.suppress(Exception):
                await ws.send_json(error(req_id, ErrorCode.UNAUTHORIZED))
                await ws.close(code=1008)
            return
        conn = Connection(ws, user)
        await conn.send(result(req_id, {"user": {"username": user}}))
        await hub.on_authenticated(conn)
        try:
            while True:
                try:
                    raw = await ws.receive_json()
                except ValueError:
                    await conn.send(error(None, ErrorCode.INVALID_MESSAGE, "invalid JSON"))
                    continue
                await hub.handle(conn, raw)
        except WebSocketDisconnect:
            pass
        except RuntimeError:
            pass
        finally:
            await hub.on_disconnected(conn)

    return app


app = create_app()
