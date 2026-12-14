"""FastAPI 入口（specs/interfaces.md §2.9、specs/architecture.md §6）。

執行：uvicorn backend.main:app
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import random
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Callable, Optional

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from shared.protocol import (
    HARBOR_TYPES,
    LOBBY_TYPES,
    MAX_FRAME_BYTES,
    ErrorCode,
    ProtocolError,
    error,
    parse_client_message,
    result,
    server_message,
)

from .ai.client import AIBackend, AIRunner, AIUnavailable
from .auth.passwords import hash_password, verify_password
from .auth.tokens import TokenStore
from .config import Settings, get_settings
from .game.expedition import ExpeditionGame
from .game.harbor import Harbor
from .game.base import AIRequest, BaseGame, Outbound
from .game.lobby import Lobby, Room, default_machine
from .game.naval import NavalGame
from .learning import service as learning
from .packs.loader import load_packs
from .security import AIBudget, RateLimiter, client_ip
from .store.db import Database

# 帳號只能用字母（含中文等各國文字）、數字、底線與連字號：不會被當成 HTML 或跳脫字元（specs/deployment.md「資安」）
USERNAME_PATTERN = r"^[\w-]{3,20}$"
PASSWORD_MAX = 128          # PBKDF2 對超長密碼很耗 CPU，設上限避免被拿來拖慢伺服器
MAX_BODY_BYTES = 16 * 1024  # REST 請求的 body 上限
WS_DROP_LIMIT = 200         # 一條連線被丟掉這麼多則訊息就斷線

# 觸發這次處理的玩家（AI 額度記在他身上）；背景工作（計時器、AI 回覆）是 None，只算全站額度
_actor: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("actor", default=None)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=USERNAME_PATTERN)
    password: str = Field(min_length=8, max_length=PASSWORD_MAX)


class LoginBody(BaseModel):
    username: str = Field(max_length=20)
    password: str = Field(max_length=PASSWORD_MAX)


class ApiError(Exception):
    def __init__(self, status: int, code: ErrorCode, message: str = ""):
        self.status, self.code, self.message = status, code, message or code.value


class Connection:
    def __init__(self, ws: WebSocket, user: str, msgs_per_sec: float = 0):
        self.ws, self.user = ws, user
        self.lock = asyncio.Lock()
        self.kicked = False
        # 每條連線的訊息限流：平均每秒 msgs_per_sec 則，短時間可到 2 倍（0 表示不限）
        self.bucket = RateLimiter(msgs_per_sec, msgs_per_sec * 2) if msgs_per_sec > 0 else None
        self.dropped = 0

    async def send(self, message: dict) -> None:
        async with self.lock:
            with contextlib.suppress(Exception):
                await self.ws.send_json(message)

    async def send_text(self, text: str) -> None:
        """送已經序列化好的訊息（廣播時只序列化一次）。"""
        async with self.lock:
            with contextlib.suppress(Exception):
                await self.ws.send_text(text)


class Hub:
    """把大廳、狀態機、連線與資料庫接在一起的傳輸層。"""

    def __init__(self, settings: Settings, ai_backend: Optional[AIBackend] = None,
                 clock: Optional[Callable[[], datetime]] = None):
        self.settings = settings
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._setup: dict = {}      # 建立狀態機前由 _prepare 填入（每日一橋的題目）
        self.ai = AIRunner(ai_backend) if ai_backend is not None else _make_ai(settings)
        self.ai_tasks: set[asyncio.Task] = set()
        self.db = Database(settings.db_path)
        self.tokens = TokenStore(ttl=settings.token_ttl_sec or None)
        self.ai_budget = AIBudget(settings.ai_per_user_hour, settings.ai_global_hour)
        self.login_ip = RateLimiter.per(settings.login_per_min, 60)
        self.login_fail = RateLimiter.per(settings.login_fail_per_user, 900)
        self.register_ip = RateLimiter.per(settings.register_per_hour, 3600)
        self.register_all = RateLimiter.per(settings.register_global_hour, 3600)
        self.packs = load_packs(settings.packs_dir)
        self.lobby = Lobby(self.packs, machine_factory=self._make_machine)
        self.harbor = Harbor()
        self.connections: dict[str, Connection] = {}
        self.grace_tasks: dict[str, asyncio.Task] = {}
        self.tick_tasks: set[asyncio.Task] = set()
        self.tick_sec = 1.0           # 海上砲戰：每秒推進一次時間（作答逾時、自動開火、比賽結束）
        self.harbor_task: Optional[asyncio.Task] = None

    def _make_machine(self, room: Room):
        """依模式建立狀態機（interfaces §6.7）；每日一橋的題目由 _prepare 事先備好。"""
        judge = "ai" if self.ai is not None else "manual"
        setup, self._setup = self._setup, {}
        return default_machine(self.packs[room.pack_id], room, judge=judge, items=setup.get("items"),
                               grace_sec=self.settings.grace_sec)

    async def _prepare(self, user: str, pack_id: str) -> None:
        """每日一橋：建立狀態機前從資料庫取出今天的題目（interfaces §6.7）。"""
        pack = self.packs.get(pack_id)
        self._setup = {"items": await learning.daily_items(self.db, pack, user, self.clock(), random.Random())} if pack else {}

    # ------------------------------------------------------------ sending

    async def send_to(self, user: str, message: dict) -> None:
        conn = self.connections.get(user)
        if conn is not None:
            await conn.send(message)

    @staticmethod
    def _room_lock(room: Room) -> asyncio.Lock:
        """同一個場次的「改狀態 → 送出」一次只做一件，訊息才會照狀態改變的順序送到
        （否則兩人幾乎同時送出時，較舊的 EXP_STATE 可能比較新的晚到，畫面停在舊的數字）。"""
        lock = getattr(room, "_lock", None)
        if lock is None:
            lock = room._lock = asyncio.Lock()
        return lock

    async def dispatch(self, room: Optional[Room], outbound: list[Outbound], exclude: Optional[str] = None) -> None:
        if room is None:
            return
        for ob in outbound:
            users = room.game.recipients(ob) if room.game else self.lobby.recipients(room, ob)
            for u in users:
                if u != exclude:
                    await self.send_to(u, ob.message)
        await self._after_dispatch(room)

    async def _after_dispatch(self, room: Room) -> None:
        game = room.game
        if game is None:
            return
        if isinstance(game, ExpeditionGame):
            await self._expedition_persist(room, game)
        for req in game.take_ai_requests():
            if self.ai is None or not self.ai_budget.allow(_actor.get()):   # 沒有 AI 或額度用完：改用備案
                await self.dispatch(room, game.on_ai_failed(req.request_id))
                continue
            task = asyncio.create_task(self._run_ai(room, game, req))
            self.ai_tasks.add(task)
            task.add_done_callback(self.ai_tasks.discard)
        if game.finished and room.session_id is not None and not getattr(room, "_persisted", False):
            room._persisted = True
            totals = game.final_xp()   # 只含真人
            for user, items in game.xp_items.items():
                if user not in totals:
                    continue
                by_reason: dict[str, int] = {}
                for reason, amount in items:
                    by_reason[reason] = by_reason.get(reason, 0) + amount
                for reason, amount in by_reason.items():
                    if amount:
                        await self.db.add_xp(user, room.session_id, amount, reason)
                raw = sum(by_reason.values())
                if totals[user] != raw:          # 整場光點最低為 0
                    await self.db.add_xp(user, room.session_id, totals[user] - raw, "floor")
            reason = "ABANDONED" if not game.active_humans() else "NORMAL"
            await self.db.end_session(room.session_id, reason)
            if game.score_public is not None:
                await self._record_learning(room, game)

    async def _expedition_persist(self, room: Room, game: ExpeditionGame) -> None:
        """探險：存檔與每一趟的學習紀錄（specs/expedition.md §10、§13）。"""
        for user, state in game.take_saves():
            await self.db.save_expedition(user, room.pack_id, state)
        for user, report in game.take_reports():
            if room.session_id is not None:
                if report["xp"]:
                    await self.db.add_xp(user, room.session_id, report["xp"], "expedition")
                update = await learning.record_report(self.db, self.packs[room.pack_id], user, report,
                                                      room.session_id, self.clock())
                await self.send_to(user, server_message("LEARNING_UPDATE", update))

    async def _expedition_join(self, room: Room, user: str, fresh: bool = False) -> None:
        if fresh:                                      # 開新的一局：清掉這個主題包的存檔（學習紀錄保留）
            await self.db.delete_expedition_save(user, room.pack_id)
        save = None if fresh else await self.db.get_expedition_save(user, room.pack_id)
        if room.session_id is not None:
            await self.db.add_session_member(room.session_id, user)
        async with self._room_lock(room):
            await self.dispatch(room, room.game.add_player(user, save))

    async def _record_learning(self, room: Room, game: BaseGame) -> None:
        updates = await learning.record_session(self.db, self.packs[room.pack_id], game, room.session_id, self.clock())
        for user, payload in updates.items():
            if user in game.active:
                await self.send_to(user, server_message("LEARNING_UPDATE", payload))

    async def _run_ai(self, room: Room, game: BaseGame, req: AIRequest) -> None:
        """背景呼叫 AI（specs/ai.md §2）；結果交回狀態機，由狀態機確認請求編號。"""
        _actor.set(None)              # AI 回覆後若又觸發 AI，只算全站額度

        async def on_retry(attempt: int) -> None:
            if room.game is game:
                async with self._room_lock(room):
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
        async with self._room_lock(room):
            if data is None:
                await self.dispatch(room, game.on_ai_failed(req.request_id))
            else:
                await self.dispatch(room, game.on_ai_result(req.request_id, data))

    def _start_ticker(self, room: Room) -> None:
        game = room.game
        if not isinstance(game, NavalGame):
            return
        task = asyncio.create_task(self._ticker(room, game))
        self.tick_tasks.add(task)
        task.add_done_callback(self.tick_tasks.discard)

    async def _ticker(self, room: Room, game: NavalGame) -> None:
        """海上砲戰的時鐘（specs/naval.md §4）：狀態機本身不碰時間，由這裡定時呼叫 tick()。"""
        _actor.set(None)
        while room.game is game and not game.finished:
            await asyncio.sleep(self.tick_sec)
            if room.game is not game:
                return
            async with self._room_lock(room):
                await self.dispatch(room, game.tick())

    async def _grace_timer(self, room: Room, user: str) -> None:
        _actor.set(None)
        await asyncio.sleep(self.settings.grace_sec)
        self.grace_tasks.pop(user, None)
        if room.game and user in room.game.disconnected:
            async with self._room_lock(room):
                await self.dispatch(room, room.game.on_grace_expired(user))
            if isinstance(room.game, ExpeditionGame):
                self.lobby.leave_room(user)      # 探險不等人：寬限期滿就離開島（進度已存檔）
                return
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
            async with self._room_lock(room):
                await self.dispatch(room, room.game.on_reconnect(conn.user))

    async def on_disconnected(self, conn: Connection) -> None:
        if conn.kicked or self.connections.get(conn.user) is not conn:
            return
        self.connections.pop(conn.user, None)
        await self._harbor_out(self.harbor.leave(conn.user, remember=False))   # 離線：下次登入回到出生點
        room = self.lobby.room_of(conn.user)
        if room is None:
            return
        if room.status == "LOBBY":
            await self.dispatch_lobby_leave(room, conn.user)
            return
        if room.game.finished:
            self.lobby.leave_room(conn.user)
            return
        async with self._room_lock(room):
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
        task = self.grace_tasks.pop(user, None)
        if task:
            task.cancel()
        if not game.finished:
            # 主動離開不是斷線：不暫停場次，也不把這一場的訊息再送給離開的人（否則回到港口後畫面會停在「暫停／連線中斷」）
            async with self._room_lock(room):
                await self.dispatch(room, game.on_leave(user), exclude=user)
        self.lobby.leave_room(user)

    # ------------------------------------------------------------ messages

    async def handle(self, conn: Connection, raw) -> None:
        req_id = raw.get("req_id") if isinstance(raw, dict) else None
        token = _actor.set(conn.user)
        try:
            await self._handle(conn, raw, req_id)
        finally:
            _actor.reset(token)

    async def _handle(self, conn: Connection, raw, req_id) -> None:
        try:
            if conn.bucket is not None and not conn.bucket.allow(""):
                conn.dropped += 1
                if req_id is None:        # 不需要回覆的訊息（移動）直接丟掉，不回錯誤
                    return
                raise ProtocolError(ErrorCode.RATE_LIMITED, "too many messages")
            msg = parse_client_message(raw)
            user = conn.user
            if msg.type == "AUTH":
                await conn.send(result(msg.req_id, {"user": {"username": user}}))
                return
            if msg.type in LOBBY_TYPES:
                await self._lobby(conn, msg)
                return
            if msg.type in HARBOR_TYPES:
                await self._harbor(conn, msg)
                return
            room = self.lobby.room_of(user)
            if room is None or room.game is None:
                raise ProtocolError(ErrorCode.WRONG_STEP, "not in a game")
            async with self._room_lock(room):
                data, out = room.game.handle(user, msg.type, msg.payload)
                if msg.type in ("EXP_MOVE", "SEA_STEER"):   # 移動不回覆、不記錄，避免來回流量（同港口的 BOAT_MOVE）
                    # 位置不回傳給送出的人；開船觸發的開火、結束等訊息照常送給所有人
                    moves = [o for o in out if msg.type == "EXP_MOVE" or o.message.get("type") == "SEA_SHIP"]
                    await self.dispatch(room, moves, exclude=user)
                    rest = [o for o in out if o not in moves]
                    if rest:
                        await self.dispatch(room, rest)
                    return
                await conn.send(result(msg.req_id, data))
                if room.session_id is not None:
                    await self.db.log_event(room.session_id, user, msg.type, msg.payload.model_dump(mode="json"))
                await self.dispatch(room, out)
        except ProtocolError as exc:
            await conn.send(error(req_id if isinstance(req_id, int) else None, exc.code, exc.message))

    async def _harbor_out(self, out) -> None:
        for users, message in out:
            for u in users:
                await self.send_to(u, message)

    async def broadcast(self, users: list[str], message: dict) -> None:
        """同一則訊息送給很多人：只序列化一次，同時送出（一個人網路慢不會拖到其他人）。"""
        text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        conns = [c for c in (self.connections.get(u) for u in users) if c is not None]
        await asyncio.gather(*(c.send_text(text) for c in conns))

    def _harbor_flusher_start(self) -> None:
        if self.harbor_task is None or self.harbor_task.done():
            self.harbor_task = asyncio.create_task(self._harbor_flusher())
            self.tick_tasks.add(self.harbor_task)
            self.harbor_task.add_done_callback(self.tick_tasks.discard)

    async def _harbor_flusher(self) -> None:
        """港口定時合併廣播（protocol §4.4）：每 harbor_flush_sec 秒把動過的船合成一則 BOAT_BATCH；港口空了就停。"""
        _actor.set(None)
        while self.harbor.boats:
            await asyncio.sleep(self.settings.harbor_flush_sec)
            batch = self.harbor.flush()
            if batch is not None:
                await self.broadcast(*batch)

    async def _harbor(self, conn: Connection, msg) -> None:
        """港口裡的船（protocol §4.4）：在場次中的人沒有船；BOAT_MOVE 不回覆，避免來回流量。"""
        user = conn.user
        if msg.type == "HARBOR_ENTER":
            if self.lobby.room_of(user) is not None:
                raise ProtocolError(ErrorCode.WRONG_STEP, "in a room")
            snapshot, out = self.harbor.enter(user)
            await conn.send(result(msg.req_id, snapshot))
            await self._harbor_out(out)
        elif msg.type == "HARBOR_LEAVE":
            await self._harbor_out(self.harbor.leave(user))
            if msg.req_id is not None:
                await conn.send(result(msg.req_id, {}))
        else:
            p = msg.payload
            if self.harbor.move(user, p.x, p.z, p.heading):
                self._harbor_flusher_start()

    async def _lobby(self, conn: Connection, msg) -> None:
        user = conn.user
        if msg.type == "LIST_ROOMS":
            await conn.send(result(msg.req_id, {"rooms": self.lobby.list_rooms()}))
        elif msg.type == "CREATE_ROOM":
            p = msg.payload
            if p.mode == "daily":
                await self._prepare(user, p.pack_id)
            room, out = self.lobby.create_room(user, p)
            await self._harbor_out(self.harbor.leave(user))     # 進入場次就離開港口
            if room.status == "PLAYING":
                room.session_id = await self.db.create_session(
                    room.code, room.pack_id, {"concept_ids": room.concept_ids, "mode": room.mode}, [(user, "A")])
            await conn.send(result(msg.req_id, {"code": room.code}))
            await self.dispatch(room, out)
            if room.mode == "expedition":
                await self._expedition_join(room, user, p.fresh)
        elif msg.type == "JOIN_ROOM":
            room, out = self.lobby.join_room(user, msg.payload)
            await self._harbor_out(self.harbor.leave(user))
            await conn.send(result(msg.req_id, {"room": {"code": room.code, "teams": room.teams,
                                                        "capacity": room.capacity, "mode": room.mode}}))
            await self.dispatch(room, out)
            if room.mode == "expedition":
                await self._expedition_join(room, user, msg.payload.fresh)
        elif msg.type == "LEAVE_ROOM":
            await self.leave(user)
            await conn.send(result(msg.req_id, {}))
        elif msg.type == "START_GAME":
            room = self.lobby.room_of(user)
            out = self.lobby.start_game(user)
            room.session_id = await self.db.create_session(
                room.code, room.pack_id, {"concept_ids": room.concept_ids, "mode": room.mode, "team_size": room.team_size},
                [(u, t) for t, ms in room.teams.items() for u in ms])
            await conn.send(result(msg.req_id, {}))
            await self.dispatch(room, out)
            self._start_ticker(room)


def _decode(text: str):
    """一則 WebSocket 訊息：超過 MAX_FRAME_BYTES 或不是 JSON 就拒絕（protocol §1）。"""
    if len(text) > MAX_FRAME_BYTES or len(text.encode("utf-8")) > MAX_FRAME_BYTES:
        raise ValueError("message too large")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid JSON") from exc


def _make_ai(settings: Settings) -> Optional[AIRunner]:
    if settings.ai == "fake":
        from .ai.fake import FakeAI
        return AIRunner(FakeAI())
    if settings.ai == "claude":
        import anthropic

        from .ai.claude import ClaudeAI
        return AIRunner(ClaudeAI(anthropic.AsyncAnthropic(max_retries=0), settings.ai_model))
    return None


def create_app(settings: Optional[Settings] = None, ai_backend: Optional[AIBackend] = None,
               clock: Optional[Callable[[], datetime]] = None) -> FastAPI:
    settings = settings or get_settings()
    hub = Hub(settings, ai_backend, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await hub.db.init()
        yield
        for task in list(hub.ai_tasks) + list(hub.tick_tasks):
            task.cancel()
        await hub.db.close()

    app = FastAPI(title="Feynruta", lifespan=lifespan)
    app.state.hub = hub

    @app.middleware("http")
    async def _limit_body(request: Request, call_next):
        """REST 請求的 body 太大就直接拒絕（帳密、token 都很短）。"""
        length = request.headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            return JSONResponse(status_code=413, content={"code": ErrorCode.INVALID_MESSAGE.value, "message": "body too large"})
        return await call_next(request)

    def ip_of(request: Request) -> str:
        return client_ip(request.headers, request.client.host if request.client else None, settings.client_ip_header)

    def too_many(limiter: Optional[RateLimiter], key: str) -> None:
        if limiter is not None and not limiter.allow(key):
            raise ApiError(429, ErrorCode.RATE_LIMITED,
                           f"too many requests, retry after {int(limiter.retry_after(key)) + 1}s")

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

    @app.get("/healthz")
    async def healthz():
        """給託管平台的健康檢查。"""
        return {"ok": True}

    @app.post("/auth/register", status_code=201)
    async def register(body: Credentials, request: Request):
        too_many(hub.register_ip, ip_of(request))
        too_many(hub.register_all, "*")
        hashed = await asyncio.to_thread(hash_password, body.password)
        if not await hub.db.create_user(body.username, hashed):
            raise ApiError(409, ErrorCode.USERNAME_TAKEN)
        return {"username": body.username}

    @app.post("/auth/login")
    async def login(body: LoginBody, request: Request):
        too_many(hub.login_ip, ip_of(request))
        name = body.username.casefold()
        if hub.login_fail is not None and hub.login_fail.retry_after(name) > 0:          # 這個帳號最近猜錯太多次：先擋，不驗密碼
            raise ApiError(429, ErrorCode.RATE_LIMITED,
                           f"too many failed logins, retry after {int(hub.login_fail.retry_after(name)) + 1}s")
        hashed = await hub.db.get_password_hash(body.username)
        if hashed is None or not await asyncio.to_thread(verify_password, body.password, hashed):
            if hub.login_fail is not None:
                hub.login_fail.allow(name)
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
             "chapters": [{"chapter_id": ch.chapter_id, "title": ch.title} for ch in p.chapters],
             "concepts": [{"concept_id": c.concept_id, "title": c.title, "chapter_id": c.chapter_id} for c in p.concepts]}
            for p in hub.packs.values()
        ]

    # ---------------------------------------------------------------- M3：歷史與學習歷程（interfaces §5.6）

    @app.get("/me/history")
    async def me_history(authorization: Optional[str] = Header(default=None)):
        return await learning.history(hub.db, current_user(authorization))

    @app.get("/me/profile")
    async def me_profile(authorization: Optional[str] = Header(default=None)):
        return await learning.profile(hub.db, current_user(authorization), hub.clock())

    @app.get("/me/review")
    async def me_review(authorization: Optional[str] = Header(default=None)):
        return await learning.review(hub.db, current_user(authorization), hub.clock())

    @app.get("/sessions/{session_id}/replay")
    async def session_replay(session_id: int, authorization: Optional[str] = Header(default=None)):
        user = current_user(authorization)
        try:
            return await learning.replay(hub.db, session_id, user)
        except KeyError:
            raise ApiError(404, ErrorCode.ROOM_NOT_FOUND)
        except PermissionError:
            raise ApiError(403, ErrorCode.NOT_YOUR_TURN)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        try:
            raw = _decode(await asyncio.wait_for(ws.receive_text(), timeout=settings.auth_timeout_sec))
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError, KeyError):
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
        conn = Connection(ws, user, settings.ws_msgs_per_sec)
        await conn.send(result(req_id, {"user": {"username": user}}))
        await hub.on_authenticated(conn)
        try:
            while True:
                text = await ws.receive_text()
                try:
                    raw = _decode(text)
                except ValueError as exc:
                    await conn.send(error(None, ErrorCode.INVALID_MESSAGE, str(exc)))
                    continue
                await hub.handle(conn, raw)
                if conn.dropped >= WS_DROP_LIMIT:            # 持續洗訊息：斷線
                    with contextlib.suppress(Exception):
                        await ws.close(code=1008)
                    break
        except WebSocketDisconnect:
            pass
        except (RuntimeError, KeyError):   # 連線已關閉，或收到二進位訊框
            pass
        finally:
            await hub.on_disconnected(conn)

    return app


app = create_app()
