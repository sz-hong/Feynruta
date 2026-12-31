"""FastAPI 入口（specs/interfaces.md §2.9、specs/architecture.md §6）。

執行：uvicorn backend.main:app
"""
from __future__ import annotations

import asyncio
import collections
import hmac
import contextlib
import copy
import gc
import contextvars
import json
import logging
import os
import random
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from shared.protocol import (
    HARBOR_TYPES,
    LOBBY_TYPES,
    POS_BATCH_FEATURE,
    MAX_FRAME_BYTES,
    ErrorCode,
    ExpGuideResult,
    ExpIdleResult,
    ProtocolError,
    error,
    check_lab_members,
    check_lab_result,
    check_talk_result,
    check_log_result,
    check_boss_entry_result, check_boss_mode_result, check_port_check_result,
    is_private_only,
    register_lab_control_ids,
    parse_client_message,
    result,
    server_message,
    strip_unsafe,
)

from .packs.registry import default_registry
from .ai.client import AIBackend, AIRunner, AIUnavailable
from .auth.passwords import hash_password, verify_password
from .auth.tokens import TokenStore
from .config import Settings, get_settings, load_trial_teams
from .game.expedition import ExpeditionGame
from .game.expedition.lab import LAB_DEFAULTS
from .game.expedition.boss_restore import BossRestoreRefused
from .game.harbor import Harbor
from .game.base import AIRequest, BaseGame, Outbound, to_user
from .game.lobby import Lobby, Room, default_machine
from .game.naval import NavalGame
from .game.plan import ActionLedger, LabPlan, payload_hash, result_text
from .learning.aggregate import LearningHistory
from .learning import service as learning
from .learning.review import lesson_due
from .learning.events import row_to_event
from .learning.metrics import boss_round_report
from .packs.loader import load_packs, pack_revision
from .security import AIBudget, RateLimiter, client_ip
from .store.db import BOSS_KEEP_S, Conflict, Database, Duplicate, StorageError, port_state
from .game.expedition import port as port_mod
from .ai import recap as ai_recap
from .packs import typing_free as typing_free_mod
from .ai.schemas import P1_SCHEMAS
from .game.expedition.lab import event_log_payload

log = logging.getLogger("feynruta.hub")
EXP_AI_FEATURE = "exp_ai_v1"
LAB_MODEL = "solar_shadow"          # P0 唯一的活動模型（SPEC-PACK）

# 帳號只能用字母（含中文等各國文字）、數字、底線與連字號：不會被當成 HTML 或跳脫字元（specs/deployment.md「資安」）
USERNAME_PATTERN = r"^[\w-]{3,20}$"
PASSWORD_MAX = 128          # PBKDF2 對超長密碼很耗 CPU，設上限避免被拿來拖慢伺服器
MAX_BODY_BYTES = 16 * 1024  # REST 請求的 body 上限
SHUTDOWN_FLUSH_S = 5.0      # 關閉 Server 時寫入剩下報告最多等幾秒（SYNC §2.3）
WS_DROP_LIMIT = 200         # 一條連線在 WS_DROP_WINDOW_S 秒內被丟掉這麼多則訊息就斷線（protocol §2）
WS_DROP_WINDOW_S = 60.0

# 觸發這次處理的玩家（AI 額度記在他身上）；背景工作（計時器、AI 回覆）是 None，只算全站額度
_actor: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("actor", default=None)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=USERNAME_PATTERN)
    password: str = Field(min_length=8, max_length=PASSWORD_MAX)

    @field_validator("username", mode="before")
    @classmethod
    def _clean(cls, v):
        return strip_unsafe(v, keep_newline=False) if isinstance(v, str) else v


class LoginBody(BaseModel):
    username: str = Field(max_length=20)
    password: str = Field(max_length=PASSWORD_MAX)

    @field_validator("username", mode="before")
    @classmethod
    def _clean(cls, v):
        return strip_unsafe(v, keep_newline=False) if isinstance(v, str) else v


class _TimedLock:
    """房鎖：`async with` 時記下等了多久（毫秒，GET /debug/stats）。"""

    def __init__(self, lock: asyncio.Lock, sink) -> None:
        self.lock, self.sink = lock, sink

    async def __aenter__(self):
        t0 = time.perf_counter()
        await self.lock.acquire()
        self.sink.append((time.perf_counter() - t0) * 1000)
        return self

    async def __aexit__(self, *exc) -> None:
        self.lock.release()

    def locked(self) -> bool:
        return self.lock.locked()


def _event_stats(hub: "Hub") -> dict:
    """非權威 events 的批次寫入佇列（SYNC §11.5）。"""
    return {"queued": hub.db.events_queued, "dropped": hub.db.events_dropped, "batches": hub.db.event_batches}


def _history_stats(hub: "Hub") -> dict:
    """DEFECT-8 觀測：增量彙總快取裡的玩家數與原始列數（記憶體大約與列數成正比）。"""
    live = list(hub.learning_history._live.values())
    out = {"users": len(live), "lru": len(hub.learning_history._lru), "rows": sum(len(h.rows) for h in live)}
    for k in ("folded", "rebuilds", "full_recomputes"):
        out[k] = sum(h.stats.get(k, 0) for h in live)
    return out


def _pcts(values) -> dict:
    v = sorted(values)
    if not v:
        return {"p50": None, "p95": None, "count": 0}
    pick = lambda q: round(v[min(len(v) - 1, int(q * len(v)))], 3)       # noqa: E731
    return {"p50": pick(0.5), "p95": pick(0.95), "count": len(v)}


def _pause_stats(values) -> dict:
    v = sorted(values)
    out = _pcts(v)
    out["max"] = round(v[-1], 3) if v else None
    return out


WAL_STATS_WINDOW_S = 10.0


class GcWatch:
    """W5.16：GC 的回收次數與暫停（gc.callbacks）。QA 50 房、0.5 CPU：gen-2 在事件迴圈上停 297–993 ms，
    每個請求都等它；長度跟著追蹤的物件數。/debug/stats 的 gc 讀這裡。"""

    def __init__(self) -> None:
        self.collections = [0, 0, 0]
        self.collected = [0, 0, 0]
        self.uncollectable = 0
        self.gen2_ms: collections.deque = collections.deque(maxlen=1000)
        self.gen2_at: collections.deque = collections.deque(maxlen=1000)
        self._t0 = 0.0

    def __call__(self, phase: str, info: dict) -> None:
        if phase == "start":
            self._t0 = time.perf_counter()
            return
        gen = info.get("generation", 0)
        self.collections[gen] += 1
        self.collected[gen] += info.get("collected", 0)
        self.uncollectable += info.get("uncollectable", 0)
        if gen == 2:
            self.gen2_ms.append((time.perf_counter() - self._t0) * 1000)
            self.gen2_at.append(time.monotonic())

    def install(self) -> None:
        if self not in gc.callbacks:
            gc.callbacks.append(self)

    def remove(self) -> None:
        with contextlib.suppress(ValueError):
            gc.callbacks.remove(self)

    def stats(self) -> dict:
        now = time.monotonic()
        recent = [p for p, t in zip(list(self.gen2_ms), list(self.gen2_at)) if now - t <= WAL_STATS_WINDOW_S]
        return {"collections": list(self.collections), "collected": list(self.collected),
                "uncollectable": self.uncollectable, "gen2_pause_ms": _pause_stats(list(self.gen2_ms)),
                "gen2_pause_ms_10s": _pause_stats(recent), "frozen": gc.get_freeze_count(),
                "thresholds": list(gc.get_threshold()), "counts": list(gc.get_count())}


def freeze_static_heap() -> None:
    """W5.16：啟動完成後（主題包、資料庫、第一次清除之後）呼叫一次：先回收啟動期間的垃圾，再把現有物件移到永久代，
    之後的全量回收不再掃它們（主題包、模組、設定等靜態內容）。關閉時 thaw_static_heap。"""
    gc.collect()
    gc.freeze()


def thaw_static_heap() -> None:
    gc.unfreeze()


def _wal_stats(db) -> dict:
    """W5.10：WAL 的大小與停寫（拿著寫入鎖寫回最後幾頁或截斷）的時間；pause_ms_10s 只算最近 10 秒（§11.3 的視窗）。"""
    if not hasattr(db, "wal_pause_ms"):
        return {}
    pauses, at = list(db.wal_pause_ms), list(db.wal_pause_at)
    now = db.clock()
    recent = [p for p, t in zip(pauses, at) if now - t <= WAL_STATS_WINDOW_S]
    return {"bytes": db._wal_size(), "log_bytes": db.wal_log_bytes, "max_bytes": db.wal_max_bytes,
            "pause_ms": _pause_stats(pauses), "pause_ms_10s": _pause_stats(recent),
            "truncations": db.wal_truncations, "restarts": db.wal_restarts, "skips": db.wal_truncate_skips,
            "over_hard": db.wal_over_hard, "write_waits": db.wal_write_waits}


class BodyLimit:
    """REST 請求的 body 上限（deployment.md REST）：以實際收到的位元組計算，分塊上傳也算。

    Content-Length 超過就不讀直接回 413；沒有 Content-Length 時邊讀邊數，超過就回 413、不再讀，
    應用程式之後送出的回應與因此拋出的例外都丟掉。"""

    def __init__(self, app, limit: int) -> None:
        self.app, self.limit = app, limit

    async def _reject(self, send) -> None:
        body = json.dumps({"code": ErrorCode.INVALID_MESSAGE.value, "message": "body too large"}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.limit):
            await self._reject(send)
            return
        state = {"total": 0, "over": False}

        async def limited_receive():
            if state["over"]:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.request":
                state["total"] += len(msg.get("body", b""))
                if state["total"] > self.limit:
                    state["over"] = True
                    await self._reject(send)
                    return {"type": "http.disconnect"}
            return msg

        async def guarded_send(msg):
            if not state["over"]:
                await send(msg)
        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not state["over"]:
                raise


class ApiError(Exception):
    def __init__(self, status: int, code: ErrorCode, message: str = ""):
        self.status, self.code, self.message = status, code, message or code.value


def encode(message: dict) -> str:
    """一則 Server 訊息的 JSON 文字（與 starlette send_json 相同格式）。"""
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"), default=str)


class Connection:
    def __init__(self, ws: WebSocket, user: str, msgs_per_sec: float = 0,
                 clock: Optional[Callable[[], float]] = None):
        self.ws, self.user = ws, user
        self.idle_at: Optional[float] = None       # 上一次收到 EXP_IDLE 的單調時間（protocol「Hub 路由與限次」）
        self.lock = asyncio.Lock()
        self.kicked = False
        self.clock = clock or time.monotonic
        # 每條連線的訊息限流：平均每秒 msgs_per_sec 則，短時間可到 2 倍（0 表示不限）
        self.bucket = RateLimiter(msgs_per_sec, msgs_per_sec * 2, clock=self.clock) if msgs_per_sec > 0 else None
        self.dropped = 0                                   # 累計（統計用）
        self._drops: collections.deque = collections.deque()   # 最近 WS_DROP_WINDOW_S 秒內每次丟棄的時刻
        self.flooding = False                              # 已達斷線門檻（pump 看到就以 1008 關閉）
        self.replied = None                                # 最近一則已回覆（RESULT／ERROR）的 req_id
        self.port_cards_sent: set[str] = set()             # W5：這條連線已送過的回港卡 card_id

    def drop(self) -> bool:
        """丟掉一則訊息（protocol §2「訊息頻率」）；回傳 True 表示 60 秒內已丟 WS_DROP_LIMIT 則以上，該以 1008 斷線。"""
        now = self.clock()
        self.dropped += 1
        self._drops.append(now)
        while self._drops and self._drops[0] <= now - WS_DROP_WINDOW_S:
            self._drops.popleft()
        if len(self._drops) >= WS_DROP_LIMIT:
            self.flooding = True
        return self.flooding

    async def send(self, message: dict) -> None:
        if message.get("type") in ("RESULT", "ERROR"):
            self.replied = message.get("req_id")          # protocol「未預期的例外」：這則請求已回覆
        async with self.lock:
            with contextlib.suppress(Exception):
                await self.ws.send_json(message)

    async def send_text(self, text: str) -> None:
        """送已經序列化好的訊息（廣播時只序列化一次）。"""
        async with self.lock:
            with contextlib.suppress(Exception):
                await self.ws.send_text(text)


W4_FLAGS = ("cross_pack_recall", "lab_roles", "lab_continue_solo", "strategy_registry_enabled",
            "port_cards", "boss_explain_modes", "boss_phases", "fog_followups")                      # SYNC §12（W5：port_cards、G08）
BOSS_MODE_CFG = ("boss_mode_timeout_s", "boss_mode_ready_grace_s", "boss_offline_wait_s")                                   # SYNC §12（W5 G08）→ game.lab_cfg


def _active_travels(packs, settings) -> dict:
    """內容包的跨包映射（backend/packs/travels.py）；旗標 cross_pack_recall 關閉時是空表。"""
    from backend.packs import travels
    try:
        return dict(travels.active_travels(packs, settings))
    except Exception:                                                  # noqa: BLE001  映射有誤不擋啟動
        log.exception("active_travels failed; cross-pack recall disabled")
        return {}


def pack_control_ids(packs, registry) -> set:
    """主題包活動實際用到的控制 ID（由登錄表建出每個活動取 control.control_id）；建不出來的活動略過。"""
    ids: set = set()
    for pack in packs.values():
        for _, a in pack.activities():
            if not registry.has(a.model, a.model_version):
                continue
            try:
                ids.add(registry.build(pack, a.item_id).control.control_id)
            except Exception:                                          # noqa: BLE001
                log.exception("pack %s: cannot build activity %s", pack.pack_id, a.item_id)
    return ids


@dataclass(eq=False)
class BossAttempt:
    """§9.6 一次關主戰寫入的嘗試：提交標記、flush、這次寫了幾份存檔／幾筆 XP、dirty。"""
    token: str
    plan: Any
    n_saves: int
    xp: dict
    dirty: list
    rec: Any = None
    dset: Any = None                                 # 讀到的 boss_dirty 集合本身（成功後從它移除）
    statics: dict = field(default_factory=dict)     # 這次寫了 static 的 {battle_id: static_rev}
    overs: list = field(default_factory=list)


BOSS_MARK_USER = ""        # §9.6 提交標記在 exp_lab_actions 的 username（不會是真的帳號）；隨場次清除


@dataclass(frozen=True)
class LedgerKey:
    """一筆 EXP_LAB 已處理動作的鍵與雜湊（SYNC §4.2「提交後通知遺失」）。"""
    session_id: int
    user: str
    action_id: str
    digest: Optional[str]


@dataclass(eq=False)
class Unreconciled:
    """查帳本失敗、還不知道有沒有提交的動作：plan、證據紀錄，以及當時的房間變動計數。"""
    ledger: LedgerKey
    plan: Any
    rec: Any
    epoch: int


def _epoch(room) -> int:
    return getattr(room, "_epoch", 0)


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _port_card_rank(card: dict) -> int:
    """W5-14：跨包挑卡的順序＝lab-engine 包內用的 SPEC-EXP-LEARN §3.5 順序。lab-engine 提供 port.card_rank 就用它；
    否則直接讀 port 模組的 NEXT_ORDER（不另抄一份表），學徒檢查卡排在其後（W5-13），none 最後。"""
    rank = getattr(port_mod, "card_rank", None)
    if rank is not None:
        return rank(card)
    order = tuple(port_mod.NEXT_ORDER) + (port_mod.TEACH_TEMPLATE,)
    tid = card.get("template_id")
    return order.index(tid) if tid in order else len(order)


def _servable_packs(packs: dict, settings: Settings) -> dict:
    """W4-SEC-1（PM-3、content-pack §1.8、§1.15）：status 不是 reviewed，或標了 dev_only 的包，只在
    allow_pending_packs 時載入；否則記 ERROR、不列出、不能開房。"""
    if settings.allow_pending_packs:
        return packs
    out = {}
    for pid, pack in packs.items():
        status = getattr(pack, "status", "reviewed")
        if status != "reviewed":
            log.error("pack %s is %s; not served (set FEYNRUTA_ALLOW_PENDING_PACKS=1 only on dev/test islands)",
                      pid, status)
            continue
        if getattr(pack, "dev_only", False):               # §1.15：審完不等於上架，要另外拿掉 dev_only
            log.error("pack %s is dev_only; not served (set FEYNRUTA_ALLOW_PENDING_PACKS=1 only on dev/test islands)", pid)
            continue
        out[pid] = pack
    return out


def _where(exc: BaseException) -> str:
    """例外在本專案內最深一層的程式位置（相對於專案根目錄的路徑:行號，W4-SEC-9）；整條都在專案外才用最內層。
    不含例外訊息，以免把 payload 寫進記錄。"""
    tb, ours, last = exc.__traceback__, None, None
    while tb is not None:
        path = os.path.abspath(tb.tb_frame.f_code.co_filename)
        last = (path, tb.tb_lineno)
        if path.startswith(_REPO_ROOT + os.sep) and f"{os.sep}site-packages{os.sep}" not in path:
            ours = last
        tb = tb.tb_next
    pick = ours or last
    if pick is None:
        return "?"
    path, line = pick
    rel = os.path.relpath(path, _REPO_ROOT) if ours else os.path.basename(path)
    return f"{rel.replace(os.sep, '/')}:{line}"


def _stale_members(room) -> set:
    """推送失敗後、快照還沒成功送到的成員（protocol「未預期的例外」第 4 點）。"""
    d = getattr(room, "_stale_members", None)
    if d is None:
        d = room._stale_members = set()
    return d


class _EvidenceCapture:
    """假的交易：只收 add_evidence 的列，其餘語句忽略（_mark_settled 用）。"""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add_evidence(self, row: dict) -> None:
        self.rows.append(dict(row))

    def __getattr__(self, name):
        return lambda *a, **k: None


def _boss_xp_done(room) -> dict:
    """§9.6：每人 xp_items 已在關主結算交易寫入的筆數（收尾只寫剩下的）。"""
    done = getattr(room, "_boss_xp_done", None)
    if done is None:
        done = room._boss_xp_done = {}
    return done


def _boss_static_written(room) -> dict:
    """§9.6 W6-P1：每場戰鬥已提交的 static_rev（不同才寫 static）。"""
    w = getattr(room, "_boss_static", None)
    if w is None:
        w = room._boss_static = {}
    return w


def _pack_rev(room, game) -> str:
    rev = getattr(room, "_pack_rev", None)
    if rev is None:
        rev = room._pack_rev = pack_revision(game.pack)
    return rev


def _bump_epoch(room) -> None:
    room._epoch = _epoch(room) + 1


def _unreconciled(room) -> dict:
    d = getattr(room, "_unreconciled", None)
    if d is None:
        d = room._unreconciled = {}
    return d


@dataclass
class RoomTimer:
    """擴充房的截止時間 task（SPEC-EXP-SYNC §8）與伺服器端交易的重試狀態（ADR-0001 §5.4）。"""
    task: Optional[asyncio.Task] = None
    at: Optional[float] = None
    busy: bool = False
    retry_at: Optional[float] = None
    retry_n: int = 0
    idle_at: Optional[float] = None       # 上一次觸發時讀到的時間，且那次沒有事可做（DEFECT-3 保護）


@dataclass
class MoveHold:
    """SPEC-EXP-SYNC §4.3 轉動合併：一位組員上一次送出 move 推送的時間、暫存中的最新一則與送出它的 task。"""
    sent_at: float
    pending: Optional[list] = None
    task: Optional[asyncio.Task] = None


# SPEC-EXP-SYNC §4.3：計入每場次動作上限的訊息（EXP_PEER_* 另外以前綴判斷）；EXP_MOVE 不算
SESSION_CAPPED = frozenset({"EXP_LAB", "EXP_INTERACT", "EXP_ANSWER", "EXP_RALLY_START", "EXP_RALLY_SKIP",
                            "EXP_GUIDE", "EXP_IDLE", "EXP_BOSS_MODE"})
EAI_ONLY = frozenset({"EXP_LAB", "EXP_RALLY_SKIP", "EXP_GUIDE", "EXP_IDLE", "EXP_BOSS_MODE"})     # 一般房回 WRONG_STEP
FLAG_ONLY = {"EXP_BOSS_MODE": "boss_explain_modes"}                # W5 G08：旗標關 → WRONG_STEP，不交給狀態機
IDLE_MIN_INTERVAL_S = 10.0          # protocol「Hub 路由與限次」：EXP_IDLE 每條連線至少間隔（Client 45 秒一次）
RESULT_MODELS = {"EXP_IDLE": ExpIdleResult, "EXP_GUIDE": ExpGuideResult,     # RESULT 送出前驗證
                 "EXP_TALK": check_talk_result,                                 # I-12：talk_result.correction
                 "EXP_LOG": check_log_result,                                   # W5：recap
                 "EXP_PORT_CHECK": check_port_check_result,                     # W5-4：學徒檢查的畫面
                 "EXP_BOSS_MODE": check_boss_mode_result,                       # W5 G08：作答方式
                 "EXP_INTERACT": check_boss_entry_result,                       # G08：進關主戰的本人欄位
                 "EXP_RALLY_START": check_boss_entry_result}
RESULT_CHECKS = frozenset({"EXP_TALK", "EXP_LOG", "EXP_PORT_CHECK", "EXP_BOSS_MODE", "EXP_INTERACT", "EXP_RALLY_START"})                                         # 上表中是函式而非模型的


@dataclass(eq=False)
class AIJob:
    """一個已准入的 AI 請求（SPEC-EXP-SYNC §10）。waiting：玩家在等（meta.user），否則是背景請求。"""
    room: Room
    game: BaseGame
    req: AIRequest
    waiting: bool
    state: str = "queued"                 # queued → running → done
    task: Optional[asyncio.Task] = None
    timeout_task: Optional[asyncio.Task] = None


@dataclass(eq=False)
class ReportJob:
    """一份待寫入的學習報告（ADR-0001 §10）：交易失敗就留在佇列，storage_retry_s 後重試，不遺失。"""
    user: str
    pack_id: str
    report: dict
    session_id: int
    now: datetime
    visit_id: Optional[str] = None
    xp: int = 0                            # 探險 XP：與學習紀錄同一筆交易（extra）
    expansion: bool = False
    evidence: Optional[list] = None
    notify: bool = True                    # False：本人已主動離場，照寫但不送 LEARNING_UPDATE（#79）
    tries: int = 0


@dataclass
class HubStats:
    storage_retry: int = 0
    reports_dropped: int = 0              # 報告重試佇列滿了丟掉的筆數（SYNC §2.3）
    reject_reason: dict = field(default_factory=dict)


class Hub:
    """把大廳、狀態機、連線與資料庫接在一起的傳輸層。

    clock：日期時鐘（學習紀錄、複習到期）。mono_clock／sleep_until：計時用的注入時鐘（SPEC-EXP-SYNC §8）；
    探險狀態機的 clock 用同一個 mono_clock。測試用 backend/tests/fake_clock.py 的 FakeClock。"""

    def __init__(self, settings: Settings, ai_backend: Optional[AIBackend] = None,
                 clock: Optional[Callable[[], datetime]] = None,
                 mono_clock: Optional[Callable[[], float]] = None,
                 sleep_until: Optional[Callable[[float], Awaitable[None]]] = None,
                 db: Optional[Database] = None):
        self.settings = settings
        self.trial_teams = load_trial_teams(settings.trial_teams_path)   # W5-7：格式不對就不啟動
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.mono_clock = mono_clock or time.monotonic
        self.sleep_until = sleep_until or self._real_sleep_until
        self.grace_deadline: dict[str, float] = {}      # 斷線寬限的截止時間（mono_clock 秒）
        self._grace_room: dict[str, Room] = {}
        self.storage_low = False                       # §2.5：磁碟低水位，拒絕建立新組
        self.stats = HubStats()
        self.lock_wait_ms: collections.deque = collections.deque(maxlen=1000)   # 房鎖等待（SYNC §11.4）
        self.maintenance_task: Optional[asyncio.Task] = None
        self._user_locks: dict[str, asyncio.Lock] = {}
        self._ai_jobs: list[AIJob] = []                 # 進行中＋排隊中（§10）
        self._ai_queue: list[AIJob] = []                # 排隊中，先到先跑
        self._ai_timeouts: set[asyncio.Task] = set()
        self._reports: list[ReportJob] = []             # 待寫入（或等重試）的學習報告，依交出順序
        self._report_task: Optional[asyncio.Task] = None
        self._drain_task: Optional[asyncio.Task] = None     # 背景寫報告（SYNC §11.5）
        self._reports_dirty = False
        self._report_drain = asyncio.Lock()
        self._setup: dict = {}      # 建立狀態機前由 _prepare 填入（每日一橋的題目）
        self.ai = AIRunner(ai_backend) if ai_backend is not None else _make_ai(settings)
        if self.ai is not None and _recap_flags(settings):
            self.ai.timeouts.setdefault(ai_recap.KIND, ai_recap.TIMEOUT_S)      # SPEC-AI §8.5：5 秒、3 次
        self.ai_tasks: set[asyncio.Task] = set()
        self._recap_tasks: dict[asyncio.Task, Room] = {}       # W5-16：進行中的 exp_recap → 房（算進 AI 佇列的進行中）
        self._recap_asked: collections.OrderedDict = collections.OrderedDict()   # (user, visit_id)：每趟 1 次
        self._private_calls: collections.OrderedDict = collections.OrderedDict() # (user, visit_id) → 已用次數
        self.db = db if db is not None else Database(settings.db_path)   # AC-EXT-07b：可替換儲存（測試替身）
        if hasattr(self.db, "wal_max_bytes"):
            self.db.wal_max_bytes = settings.db_wal_max_mb * 1024 * 1024    # W5.9：WAL 上限
        self.tokens = TokenStore(ttl=settings.token_ttl_sec or None)
        self.ai_budget = AIBudget(settings.ai_per_user_hour, settings.ai_global_hour)
        self.login_ip = RateLimiter.per(settings.login_per_min, 60)
        self.login_fail = RateLimiter.per(settings.login_fail_per_user, 900)
        self.register_ip = RateLimiter.per(settings.register_per_hour, 3600)
        self.register_all = RateLimiter.per(settings.register_global_hour, 3600)
        n = settings.history_reads_per_min                    # 讀個人歷程的 GET：依帳號、每個路由各自一個桶
        self.history_reads = RateLimiter(n / 60, n, clock=lambda: self.mono_clock()) if n > 0 else None
        n = settings.session_actions_per_sec                  # SYNC §4.3：每位玩家每場次的動作上限
        self.session_actions = RateLimiter(n, n, clock=lambda: self.mono_clock()) if n > 0 else None
        self.packs = _servable_packs(load_packs(settings.packs_dir), settings)
        self.learning_history = LearningHistory(self.packs)   # DEFECT-6：每位玩家的證據增量彙總（ADR-0001 §10）
        self.lobby = Lobby(self.packs, machine_factory=self._make_machine)
        self._rooms_cache: tuple = (None, "[]")                 # W5.15：LIST_ROOMS（_rooms_text）
        self.gc_watch = GcWatch()                                # W5.16：/debug/stats 的 gc
        self.travel_links: dict = _active_travels(self.packs, settings)
        control_ids = pack_control_ids(self.packs, default_registry())      # protocol「EAI P1-A」：登錄控制 ID
        if control_ids:
            register_lab_control_ids(control_ids)   # SYNC §12 跨包回想：{(pack_id, npc_id): TravelLink}
        self.harbor = Harbor()
        self.connections: dict[str, Connection] = {}
        self.grace_tasks: dict[str, asyncio.Task] = {}
        self.tick_tasks: set[asyncio.Task] = set()
        self.cleanup_tasks: set[asyncio.Task] = set()   # 斷線後的離線清理（serve），不隨連線任務取消
        self.tick_sec = 1.0           # 海上砲戰：每秒推進一次時間（作答逾時、自動開火、比賽結束）
        self.harbor_task: Optional[asyncio.Task] = None

    def _make_machine(self, room: Room):
        """依模式建立狀態機（interfaces §6.7）；每日一橋的題目由 _prepare 事先備好。
        房間版本 exp_ai 在這裡決定且之後不變（SPEC-EXP-SYNC §5）；探險的 clock 用 Hub 的注入時鐘（§8）。"""
        judge = "ai" if self.ai is not None else "manual"
        setup, self._setup = self._setup, {}
        game = default_machine(self.packs[room.pack_id], room, judge=judge, items=setup.get("items"),
                               grace_sec=self.settings.grace_sec)
        game.exp_ai = int(bool(setup.get("exp_ai"))) if room.mode == "expedition" else 0
        room.exp_ai = game.exp_ai
        if isinstance(game, ExpeditionGame):
            game.clock = self.mono_clock
            game.wall_clock = self.clock                                        # 事件的 occurred_at（SYNC §1）
            game.lab_cfg = {k: getattr(self.settings, k) for k in (*LAB_DEFAULTS, *BOSS_MODE_CFG)}   # SYNC §13；G08 計時
            game.flags = {k: bool(getattr(self.settings, k)) for k in W4_FLAGS}   # SYNC §12 W4 開關
            game.trial = dict(TRIAL_DEFAULT)                 # W5-7：有人登島時由 _assign_trial 改寫
            pack_id = room.pack_id

            async def loader(user: str, game=game) -> dict:           # reload_learning 也走這裡：分組不會掉
                return self._with_group(game, await self._load_learning_ctx(user, pack_id))
            game.learning_loader = loader
        return game

    def _typing_free(self, room: Room) -> Optional[dict]:
        """G08 D（AC-JNY-04、契約 §G.5）：島建好後，用實際主題包、種子與本房真的開啟的功能檢查免打字路徑。
        回 {ok, gaps, teacher_notes}；只給開局紀錄與報告，不送給玩家。出錯只記錄，遊戲照常（回 None）。
        純函式、只讀記憶體，很快，在建房流程裡直接算（不持房鎖）。"""
        game = room.game
        world = getattr(game, "world", None)
        if room.mode != "expedition" or world is None:
            return None
        features = []
        if self.exp_ai_of(room):
            features.append(typing_free_mod.FEATURE_EXP_AI)
            if (getattr(game, "flags", None) or {}).get("boss_explain_modes"):
                features.append(typing_free_mod.FEATURE_COMPOSE)
        try:
            rep = typing_free_mod.typing_free(game.pack, world, features)
            return {"ok": bool(rep["ok"]), "gaps": list(rep["gaps"]),
                    "teacher_notes": list(typing_free_mod.teacher_notes(rep, world))}
        except Exception:
            log.exception("typing_free check failed for room %s pack %s; game continues", room.code, room.pack_id)
            return None

    def _set_session(self, room: Room, session_id: int) -> None:
        """建立場次後：房間與狀態機都要知道 session_id（擴充房的事件列沒有它就不寫；SYNC §1）。"""
        room.session_id = session_id
        if room.game is not None and hasattr(room.game, "session_id"):
            room.game.session_id = session_id

    async def _load_learning_ctx(self, user: str, pack_id: str) -> dict:
        """登島前（房鎖外）讀好本人的學習資料，給 LabPlan 規劃用（SYNC §2.6；規劃不能讀資料庫）。

        history_view：本人證據的增量彙總（learning.aggregate.LearningHistory.handle，第一次才讀 db.evidence）；due_points：{(concept_id, point_id)}
        這個主題包已到期、未結案的錯題（review.lesson_due）；lessons：這個主題包未結案的錯題本列；
        attempts_by_lesson：{lesson_id: db.lesson_attempts(lesson_id)}。"""
        now = self.clock()
        view = await self.learning_history.handle(self.db, user)
        lessons = [e for e in await self.db.unresolved_lessons(user) if e["pack_id"] == pack_id]   # 不讀已結案（QA W5 漂移）
        ctx = {"history_view": view,
               "due_points": {(e["concept_id"], e["point_id"]) for e in lessons if lesson_due(e, now)},
               "lessons": lessons,
               "attempts_by_lesson": {e["id"]: await self.db.lesson_attempts(e["id"]) for e in lessons}}
        if self.settings.cross_pack_recall:
            ctx["travel_sources"] = await self._travel_sources(user, pack_id)
        return ctx

    async def _travel_sources(self, user: str, pack_id: str) -> dict:
        """SYNC §12 跨包回想：{story_id: [成果 ID…]}。只讀本人來源包自己的 eai_v1.npc[src][夥伴村民].facts，
        換成目前來源包裡那些活動的 effect_id；來源存檔不存在（fresh）或沒有有效成果 → 沒有這個 story_id。"""
        out: dict[str, set] = {}
        for (dst, _npc), link in sorted(self.travel_links.items(), key=lambda kv: kv[0]):
            src = getattr(link, "partner_pack_id", None)
            if dst != pack_id or not src or src == pack_id or src not in self.packs:
                continue
            part = await self.db.npc_memory(user, src)
            if not part:
                continue
            facts = (part.get(getattr(link, "partner_npc_id", None)) or {}).get("facts") or []
            ids = set()
            for item in facts if isinstance(facts, list) else []:
                try:
                    ids.add(self.packs[src].activity(item).effect_id)
                except (KeyError, TypeError):
                    continue                                    # 來源包已沒有這個活動
            ids.discard(None)
            if ids:
                out.setdefault(link.story_id, set()).update(ids)
        return {k: sorted(v) for k, v in out.items()}

    async def _real_sleep_until(self, deadline: float) -> None:
        while (left := deadline - self.mono_clock()) > 0:
            await asyncio.sleep(left)

    def user_lock(self, user: str) -> asyncio.Lock:
        """同一位玩家跨房的「讀 → 寫」序列化（SPEC-EXP-SYNC §2.3、§2.6；learning 的 record_report 使用）。"""
        lock = self._user_locks.get(user)
        if lock is None:
            lock = self._user_locks[user] = asyncio.Lock()
        return lock

    @staticmethod
    def exp_ai_of(room: Optional[Room]) -> int:
        return int(getattr(room, "exp_ai", 0) or 0) if room is not None else 0

    def pack_supports_lab(self, pack) -> bool:
        """主題包每個活動的模型版本都已登錄（registry.supports）才能開擴充房；否則降為一般房（SPEC-EXP-SYNC §5）。"""
        if pack is None:
            return False
        return default_registry().supports(pack)         # 每個活動的模型版本都登錄過（w4-content §5）

    def auth_payload(self, user: str) -> dict:
        """AUTH 的 RESULT：開關開啟時帶 features（SPEC-EXP-SYNC §5）與 in_session（W6-Q2，protocol §2 AUTH）。"""
        out: dict = {"user": {"username": user}}
        if self.settings.exp_ai_enabled:
            out["features"] = [EXP_AI_FEATURE, POS_BATCH_FEATURE]     # W5m：位置合併只在開關開啟時協商
            out["in_session"] = self.lobby.room_of(user) is not None   # W6-Q2：仍在某個房間（含寬限期內）
        return out

    def _set_pos_batch(self, room: Optional[Room], user: str, declared: bool) -> None:
        """W5m：EXP_PLAYERS_BATCH 跟著這條連線最後一次的宣告（CREATE_ROOM／JOIN_ROOM）；開關關閉時一律沒有。"""
        fn = getattr(room.game, "set_pos_batch", None) if room is not None and room.game is not None else None
        if fn is not None:
            fn(user, bool(declared and self.settings.exp_ai_enabled))

    async def _prepare(self, user: str, pack_id: str) -> None:
        """每日一橋：建立狀態機前從資料庫取出今天的題目（interfaces §6.7）。"""
        pack = self.packs.get(pack_id)
        self._setup = {"items": await learning.daily_items(self.db, pack, user, self.clock(), random.Random())} if pack else {}

    # ------------------------------------------------------------ sending

    async def send_to(self, user: str, message: dict) -> None:
        conn = self.connections.get(user)
        if conn is not None:
            await conn.send(message)

    def _room_lock(self, room: Room) -> "_TimedLock":
        """同一個場次的「改狀態 → 送出」一次只做一件，訊息才會照狀態改變的順序送到
        （否則兩人幾乎同時送出時，較舊的 EXP_STATE 可能比較新的晚到，畫面停在舊的數字）。"""
        lock = getattr(room, "_lock", None)
        if lock is None:
            lock = room._lock = asyncio.Lock()
        return _TimedLock(lock, self.lock_wait_ms)

    async def dispatch(self, room: Optional[Room], outbound: list[Outbound], exclude: Optional[str] = None,
                       boss_checked: bool = False) -> None:
        if room is None:
            return
        _bump_epoch(room)                         # SYNC §4.2「提交後通知遺失」：房間有變動
        if not boss_checked and self._boss_due(room, keep=True) and not await self._boss_commit(room, (list(outbound), exclude)):
            await self._after_dispatch(room)       # §9.6：關主戰轉移沒寫進去 → 這批推送暫存，下一次提交成功後送
            self._schedule_room_timer(room)
            return
        if outbound:
            await self._flush_moves(room)        # §4.3：房間有其他推送，先送出暫存的轉動，順序不變
        await self._deliver(room, outbound, exclude)
        await self._after_dispatch(room)
        self._schedule_room_timer(room)

    async def _deliver(self, room: Room, outbound: list[Outbound], exclude: Optional[str] = None) -> None:
        for ob in outbound:
            if ob.message.get("type") == "EXP_LAB":
                try:
                    check_lab_members((ob.message.get("payload") or {}).get("lab"))
                except ValueError as exc:                                   # protocol EAI P1-A：members 白名單
                    log.error("privacy: dropped EXP_LAB with members outside the whitelist: %s",
                              str(exc).splitlines()[0])
                    continue
            if ob.audience.kind != "user" and is_private_only(ob.message):
                log.error("privacy: dropped %s addressed to %s (only to_user allowed)",
                          ob.message.get("type"), ob.audience.kind)              # protocol §3 W4 X-8
                continue
            if room.mode == "expedition" and ob.message.get("type") == "EXP_WORLD":
                ob.message.setdefault("payload", {}).setdefault("exp_ai", self.exp_ai_of(room))   # §5
            users = room.game.recipients(ob) if room.game else self.lobby.recipients(room, ob)
            conns = [c for c in (self.connections.get(u) for u in users if u != exclude) if c is not None]
            if not conns:
                continue
            text = encode(ob.message)                   # 每則推送只序列化一次，所有收件人送同一份文字
            for c in conns:
                await c.send_text(text)
            if ob.message.get("type") == "EXP_CLEAR" and ob.audience.kind == "user":   # W5-16：規則回顧已送到本人
                self._recap_shown(room, ob.audience.key, (ob.message.get("payload") or {}).get("recap"))

    # ------------------------------------------------------------ §4.3 轉動合併（持有房鎖）

    @staticmethod
    def _move_holds(room: Room) -> dict:
        holds = getattr(room, "_move_holds", None)
        if holds is None:
            holds = room._move_holds = {}
        return holds

    def _hold_move(self, room: Room, user: str, out: list[Outbound]) -> bool:
        """這則 move 的推送要不要暫存：上一則送出不到 lab_move_coalesce_ms → 暫存（只留最新），回 True。
        推送裡有 EXP_LAB 以外的訊息（例如轉到正午揭曉）不合併，照常送（會先送出暫存的）。"""
        window = self.settings.lab_move_coalesce_ms / 1000
        if window <= 0 or not out or any(ob.message.get("type") != "EXP_LAB" for ob in out):
            return False
        holds, now = self._move_holds(room), self.mono_clock()
        h = holds.get(user)
        if h is None or (h.pending is None and now - h.sent_at >= window):
            holds[user] = MoveHold(sent_at=now)                   # 第一則立即送
            return False
        h.pending = out
        if h.task is None or h.task.done():
            h.task = asyncio.create_task(self._release_move(room, user, h))
            self.tick_tasks.add(h.task)
            h.task.add_done_callback(self.tick_tasks.discard)
        return True

    async def _release_move(self, room: Room, user: str, h: MoveHold) -> None:
        """時間到才送出暫存的最新一則轉動。"""
        _actor.set(None)
        window = self.settings.lab_move_coalesce_ms / 1000
        while self.mono_clock() < h.sent_at + window:
            await self.sleep_until(h.sent_at + window)
        async with self._room_lock(room):
            h.task = None
            holds = self._move_holds(room)
            if holds.get(user) is not h:
                return
            if h.pending is None:
                holds.pop(user, None)
                return
            out, h.pending, h.sent_at = h.pending, None, self.mono_clock()
            await self._deliver(room, out)

    async def _flush_moves(self, room: Room) -> None:
        holds = getattr(room, "_move_holds", None)
        if not holds:
            return
        for h in list(holds.values()):
            if h.pending is not None:
                out, h.pending, h.sent_at = h.pending, None, self.mono_clock()
                await self._deliver(room, out)

    async def _after_dispatch(self, room: Room) -> None:
        game = room.game
        if game is None:
            return
        await self._log_ai_outcomes(room, game)
        if isinstance(game, ExpeditionGame):
            if game.finished and self.exp_ai_of(room) and not getattr(room, "_final_timer", False):
                room._final_timer = True
                await self._final_timer(room, game)
            if game.finished and self._boss_due(room) and not getattr(room, "_boss_final", False):
                room._boss_final = True                # §9.6：收尾那一筆沒寫進去 → 同 _final_retry 重試，不隨房間丟掉
                task = asyncio.create_task(self._boss_final_retry(room))
                self.tick_tasks.add(task)
                task.add_done_callback(self.tick_tasks.discard)
            await self._expedition_persist(room, game)
        for req in game.take_ai_requests():
            if self.ai is None or not self.ai_budget.allow(_actor.get()):   # 沒有 AI 或額度用完：改用備案
                await self.dispatch(room, game.on_ai_failed(req.request_id))
                continue
            await self._ai_admit(room, game, req)
        if game.finished:
            self._cancel_room_ai(room)
        if (game.finished and room.session_id is not None and not getattr(room, "_persisted", False)
                and not self._boss_due(room)):    # §9.6：關主戰那一筆沒寫進去（或未核對）→ 收尾等它寫進去再做
            room._persisted = True
            totals = game.final_xp()   # 只含真人
            done = _boss_xp_done(room)
            for user, items in game.xp_items.items():
                if user not in totals:
                    continue
                by_reason: dict[str, int] = {}
                raw_all = sum(a for _, a in items)
                for reason, amount in items[done.get(user, 0):]:      # §9.6：關主結算時已寫的不再寫
                    by_reason[reason] = by_reason.get(reason, 0) + amount
                for reason, amount in by_reason.items():
                    if amount:
                        await self.db.add_xp(user, room.session_id, amount, reason)
                raw = raw_all
                if totals[user] != raw:          # 整場光點最低為 0
                    await self.db.add_xp(user, room.session_id, totals[user] - raw, "floor")
                done[user] = len(items)
            reason = "ABANDONED" if not game.active_humans() else "NORMAL"
            await self.db.end_session(room.session_id, reason)
            if game.score_public is not None:
                await self._record_learning(room, game)

    # ------------------------------------------------------------ §9.6 關主戰跨重啟（W6-1）

    def _boss_due(self, room: Room, keep: bool = False) -> bool:
        """擴充房、有場次，且有沒寫進資料庫的關主戰轉移（或上次沒寫進去而暫存的推送）。"""
        game = room.game
        if not isinstance(game, ExpeditionGame) or room.session_id is None or not self.exp_ai_of(room):
            return False
        if getattr(room, "_boss_held", None) or getattr(room, "_boss_unrec", None) is not None:
            return True
        if getattr(game, "boss_active", True) is False:   # W6-P1：沒有戰鬥（也沒有待報的 over）→ 不讀 dirty
            return False
        d = getattr(game, "boss_dirty", None)
        if keep:                                           # keep：呼叫端緊接著 _boss_commit，直接用這次讀到的集合
            room._boss_dirty_seen = d
        return bool(d)

    async def _boss_commit(self, room: Room, pending: Optional[tuple] = None,
                           plan: Optional[LabPlan] = None) -> bool:
        """§9.6 寫入：boss_flush（證據）＋全部待寫存檔＋還沒寫的 XP＋dirty 的快照＋提交標記，同一筆交易；成功後才清
        dirty、才送出暫存的推送。失敗：存檔與 dirty 留著，pending（這次的推送）排進暫存，回 False。快照不記日誌。

        提交標記（exp_lab_actions，每次嘗試一個 action_id）：StorageError 時查標記，有 → 其實已提交，照成功處理；
        沒有 → 之後重試；查詢失敗 → 記為未核對，下一次寫入前先再查（查到才繼續，絕不盲寫）。"""
        game, sid = room.game, room.session_id
        held: list = getattr(room, "_boss_held", None) or []
        if pending is not None:
            held.append(pending)
        room._boss_held = held
        unrec = getattr(room, "_boss_unrec", None)
        if unrec is not None:                         # 上一次嘗試的結果還不知道：先查，不盲寫
            found = await self._boss_lookup(room, unrec)
            if found is None:
                return self._boss_failed(room)
            room._boss_unrec = None
            if found:
                self._boss_settle(room, unrec, apply=True, clear_dirty=False)   # 期間狀態可能又變：dirty 留著重寫
        saves = (getattr(room, "_boss_saves", None) or []) + game.take_saves()
        room._boss_saves = saves
        dset = getattr(room, "_boss_dirty_seen", None)
        room._boss_dirty_seen = None
        if dset is None:
            dset = getattr(game, "boss_dirty", None)
        dirty = sorted(dset or ())
        snaps = [game.boss_snapshot(eid) for eid in dirty]
        done = _boss_xp_done(room)
        xp = {u: items[done.get(u, 0):] for u, items in game.xp_items.items() if len(items) > done.get(u, 0)}
        if plan is not None:                          # 計時器轉移的 LabPlan：它已含 flush 的事件（W6-D1）
            flush = plan
        else:
            flush = game.boss_flush() if hasattr(game, "boss_flush") else LabPlan.noop()
        room._boss_seq = getattr(room, "_boss_seq", 0) + 1
        written = _boss_static_written(room)
        statics = {sn["battle_id"]: sn.get("static_rev") for sn in snaps
                   if not sn.get("over") and sn.get("static") is not None
                   and written.get(sn["battle_id"]) != sn.get("static_rev")}
        att = BossAttempt(f"boss-{room._boss_seq}", flush, len(saves), {u: len(v) for u, v in xp.items()}, dirty,
                          dset=dset,
                          statics=statics, overs=[sn.get("battle_id") for sn in snaps if sn.get("over")])
        pack_id = room.pack_id

        def extra(tx) -> None:
            att.rec = tx
            for user, state in saves:
                tx.save_expedition(user, pack_id, state)
            for user, items in xp.items():
                by_reason: dict[str, int] = {}
                for reason, amount in items:
                    by_reason[reason] = by_reason.get(reason, 0) + amount
                for reason, amount in by_reason.items():
                    if amount:
                        tx.add_xp(user, sid, amount, reason)
            for sn in snaps:                          # W6-P1：static 只在 static_rev 和已寫的不同時才寫
                tx.put_boss_battle(sn, sid, write_static=sn.get("battle_id") in statics)
            tx.record_lab_action(sid, BOSS_MARK_USER, att.token, "boss", "boss_commit", att.token, {})

        try:
            ok = await self._commit_plan(room, flush, extra=extra)
        except (Conflict, Duplicate) as exc:          # 錯題快取過期等（已 ROLLBACK）：下一次派送重新規劃、再寫
            if plan is not None:
                self._boss_failed(room)
                raise                                 # 計時器路徑照它自己的 Conflict／Duplicate 處理（重讀、重新規劃）
            log.warning("room %s: boss transition not written: %s", room.code, type(exc).__name__)
            for u in (flush.users or ()):
                await self._reload_learning(room, u)
            return self._boss_failed(room)
        if not ok:                                    # StorageError：可能其實已提交（通知遺失）→ 查標記
            found = await self._boss_lookup(room, att)
            if not found:
                if found is None:
                    room._boss_unrec = att
                return self._boss_failed(room)
            log.warning("room %s: boss commit notice lost but its marker is in the ledger; applying", room.code)
            self._boss_settle(room, att, apply=True, clear_dirty=True)
        else:
            self._boss_settle(room, att, apply=False, clear_dirty=True)
        room._boss_retry_at = None
        room._boss_held = []
        for item in held:
            if item is not pending:                   # 這一批（pending）由呼叫端照原本的路徑送
                await self._deliver(room, *item)
        resync, room._boss_resync = sorted(getattr(room, "_boss_resync", None) or ()), set()
        for u in resync:            # 經 dispatch：副本若開出新的回合（W6-2 暫停的回合），也先提交再送
            await self.dispatch(room, self._boss_resync(room, u))
        return True

    def _boss_failed(self, room: Room) -> bool:
        room._boss_retry_at = self.mono_clock() + self.settings.storage_retry_s   # 沒人動作也會再試
        return False

    async def _boss_lookup(self, room: Room, att: "BossAttempt") -> Optional[bool]:
        """查提交標記：True 已提交、False 沒有、None 查詢失敗（未核對）。"""
        try:
            return await self.db.get_lab_action(room.session_id, BOSS_MARK_USER, att.token) is not None
        except Exception as exc:                      # noqa: BLE001
            log.error("room %s: boss commit marker lookup failed (%s); unreconciled", room.code,
                      type(exc).__name__)
            return None

    def _boss_settle(self, room: Room, att: "BossAttempt", apply: bool, clear_dirty: bool) -> None:
        """這次嘗試已提交：存檔與 XP 指標前進；apply（通知遺失時）才套用 flush；clear_dirty 才清 dirty。"""
        if apply:
            self._apply_committed(room, att.plan, att.rec)
        room._boss_saves = (getattr(room, "_boss_saves", None) or [])[att.n_saves:]
        done = _boss_xp_done(room)
        for u, n in att.xp.items():
            done[u] = done.get(u, 0) + n
        written = _boss_static_written(room)
        written.update(att.statics)
        for bid in att.overs:
            written.pop(bid, None)
        if clear_dirty and att.dset is not None:
            att.dset.difference_update(att.dirty)

    async def _boss_final_retry(self, room: Room) -> None:
        """遊戲已結束（最後一人離開）而關主戰的最後一筆（存檔、over 刪列）沒寫進去：storage_retry_s 後重試。"""
        _actor.set(None)
        for _ in range(self.settings.storage_retry_max):
            await self.sleep_until(self.mono_clock() + self.settings.storage_retry_s)
            async with self._room_lock(room):
                if not self._boss_due(room, keep=True) or await self._boss_commit(room):
                    await self._after_dispatch(room)          # 收尾（XP、結束場次）等到這一筆寫進去才做
                    return
        log.critical("room %s: final boss battle write lost after %s retries", room.code,
                     self.settings.storage_retry_max)

    def _boss_resync(self, room: Room, user: str) -> list[Outbound]:
        """STORAGE_RETRY 之後補寫成功：給請求者自己的戰鬥副本（同重連），畫面回到已作答的狀態。"""
        game = room.game
        p = (getattr(game, "players", None) or {}).get(user)
        fn = getattr(game, "boss_on_reconnect", None)
        if p is None or fn is None:
            return []
        try:
            return list(fn(p))
        except Exception as exc:                       # noqa: BLE001
            log.error("room %s: boss resync failed (%s)", room.code, type(exc).__name__)
            return []

    async def _boss_land(self, room: Room, user: str) -> None:
        """§9.6 登島（持有房鎖、add_player 之後）：接回本島已還原的戰鬥，或認領一場等待中的戰鬥並還原。"""
        game = room.game
        if (not isinstance(game, ExpeditionGame) or room.session_id is None or not self.exp_ai_of(room)
                or not hasattr(game, "boss_restore")):
            return
        restored: dict = getattr(room, "_boss_restored", None) or {}
        for bid, snap in restored.items():
            if user in (snap.get("members") or ()):
                try:
                    outs = game.boss_restore(snap, user)
                except (ValueError, BossRestoreRefused):   # 已離開、被擊倒、在別的遭遇：正常情況
                    log.info("room %s: boss battle not re-attached for a member", room.code)
                    return
                await self.dispatch(room, outs)
                return
        found = await self.db.find_boss_battle(user, room.pack_id)
        if found is None:
            return
        bid = found["battle_id"]
        if (self.db.clock() - found["started_at"] > BOSS_KEEP_S
                or found["pack_revision"] != _pack_rev(room, game)):
            log.info("room %s: closing an expired or outdated boss battle", room.code)
            await self.db.drop_boss_battle(bid)
            return
        if not await self.db.claim_boss_battle(bid, room.session_id):
            return                                    # 別座島先認領了
        snap = found["snapshot"]
        try:
            outs = game.boss_restore(snap, user)
        except ValueError:
            log.info("room %s: boss battle cannot be restored here; closed", room.code)
            await self.db.drop_boss_battle(bid)
            await self.dispatch(room, [])
            return
        except BossRestoreRefused:                     # 這位現在不能接回（正常情況）：放開認領、保留該列給其他成員
            log.info("room %s: boss battle not restored for this member; claim released", room.code)
            await self.db.release_boss_battle(bid, room.session_id)
            return
        except Exception as exc:                       # noqa: BLE001  不記內容（W6-R5）
            log.error("room %s: boss restore failed (%s); released", room.code, type(exc).__name__)
            await self.db.release_boss_battle(bid, room.session_id)
            return
        restored[bid] = snap
        room._boss_restored = restored
        if snap.get("static") is not None:              # 認領時 static 已在表上（static_rev 相同就不再寫）
            _boss_static_written(room)[bid] = snap.get("static_rev")
        await self.dispatch(room, outs)

    async def _expedition_persist(self, room: Room, game: ExpeditionGame) -> None:
        """探險：存檔與每一趟的學習紀錄（specs/expedition.md §10、§13；SPEC-EXP-SYNC §2.3）。

        report["events"]（可省略）是這一趟的事件，交給 record_report 的 evidence，不寫進 report_json。"""
        for user, state in game.take_saves():
            await self.db.save_expedition(user, room.pack_id, state)
        expansion = bool(self.exp_ai_of(room))
        for user, report in game.take_reports():
            if room.session_id is None:
                continue
            report = dict(report)
            evidence = report.pop("events", None)
            self._enqueue_report(ReportJob(user, room.pack_id, report, room.session_id, self.clock(),
                                           visit_id=report.get("visit_id"), xp=int(report.get("xp") or 0),
                                           expansion=expansion, evidence=evidence))
        self._kick_reports()                       # 房鎖外由背景 task 寫（SYNC §11.5）

    async def _log_ai_outcomes(self, room: Room, game: BaseGame) -> None:
        """遊戲收下的 AI 結果記 AI_RESULT；驗證不過的記一筆 AI_FALLBACK reject_reason=validation（AC-AI-05）。"""
        take = getattr(game, "take_ai_log", None)
        if take is None:
            return
        entries = take()
        if room.session_id is None:
            return
        for e in entries:
            if e.outcome == "accepted":
                self.db.submit_event(room.session_id, None, "AI_RESULT",
                                        {"request_id": e.request_id, "kind": e.kind, "result": e.result})
            else:
                self.stats.reject_reason["validation"] = self.stats.reject_reason.get("validation", 0) + 1
                self.db.submit_event(room.session_id, None, "AI_FALLBACK",
                                        {"request_id": e.request_id, "kind": e.kind, "result": None,
                                         "reject_reason": "validation"})

    async def _final_timer(self, room: Room, game: ExpeditionGame) -> None:
        """最後一人離開（game.finished）：拆房前跑一次 on_timer(now)，提交它交出的 LabPlan，
        暫存的事件與排隊中的關組才不會遺失（ADR-0001 §10）。交易失敗 → storage_retry_s 後重試。"""
        failed: list[LabPlan] = []
        for it in game.on_timer(self.mono_clock()):
            if not isinstance(it, LabPlan):
                await self.dispatch(room, [it])
                continue
            if not await self._commit_final(room, it):
                failed.append(it)
                continue
            await self.dispatch(room, it.outbound())
        if failed:
            task = asyncio.create_task(self._final_retry(room, failed))
            self.tick_tasks.add(task)
            task.add_done_callback(self.tick_tasks.discard)

    async def _commit_final(self, room: Room, plan: LabPlan) -> bool:
        try:
            return await self._commit_plan(room, plan)
        except (Duplicate, Conflict) as exc:
            log.error("room %s: final plan rejected by storage guard: %r", room.code, exc)
            return True                                  # guard 命中：已寫過或不可能再寫，不再重試

    async def _final_retry(self, room: Room, plans: list[LabPlan]) -> None:
        _actor.set(None)
        for n in range(1, self.settings.storage_retry_max + 1):
            await self.sleep_until(self.mono_clock() + self.settings.storage_retry_s)
            left = []
            for plan in plans:
                if await self._commit_final(room, plan):
                    await self.dispatch(room, plan.outbound())
                else:
                    left.append(plan)
            if not (plans := left):
                return
        log.critical("room %s: %s final lab plans lost after %s retries", room.code, len(plans),
                     self.settings.storage_retry_max)

    async def _expedition_join(self, room: Room, user: str, fresh: bool = False, pos_batch: bool = False) -> None:
        save = await self.db.get_expedition_save(user, room.pack_id)
        if fresh:                                      # 開新的一局：清掉這個主題包的遊戲進度（學習紀錄保留）
            save = port_mod.fresh_carry(save)          # W5h：本人的已見歷程留著（單一語句換掉整份存檔）
            await self.db.reset_expedition_save(user, room.pack_id, save)
        if room.session_id is not None:
            await self.db.add_session_member(room.session_id, user)
        await self._assign_trial(room, user)           # W5-7：add_player 之前指派固定分組
        if self.exp_ai_of(room):                       # 房鎖外讀好，add_player 之前放進去（SYNC §2.6）
            room.game.learning_ctx[user] = self._with_group(room.game, await self._load_learning_ctx(user, room.pack_id))
        async with self._room_lock(room):
            self._set_pos_batch(room, user, pos_batch)
            await self.dispatch(room, room.game.add_player(user, save))
            if not fresh:                              # §9.6：「重新開始」不認領、不還原（列留給其他成員）
                await self._boss_land(room, user)

    async def _assign_trial(self, room: Room, user: str) -> None:
        """protocol「固定分組」：本場次登島過的人（只增不減）→ assign_trial → game.trial 與 session_trial。"""
        seen = getattr(room, "_trial_users", None)
        if seen is None:
            seen = room._trial_users = []
        if user not in seen:
            seen.append(user)
        trial = assign_trial(self.trial_teams, seen)
        room.game.trial = trial
        for ctx in (getattr(room.game, "learning_ctx", None) or {}).values():   # 混隊時全隊一起改
            if isinstance(ctx, dict):
                ctx["ai_group"] = ai_group(trial, bool(self.trial_teams))
        if room.session_id is not None:
            await self.db.set_session_trial(room.session_id, trial)

    def _with_group(self, game, ctx: dict) -> dict:
        """learning_ctx[user]["ai_group"]：lab-engine 讀的對照組鍵（port.recap_group）。"""
        ctx["ai_group"] = ai_group(getattr(game, "trial", TRIAL_DEFAULT), bool(self.trial_teams))
        return ctx

    async def _record_learning(self, room: Room, game: BaseGame) -> None:
        """遊戲結束時（每日一橋、砲戰、虛張聲勢…）：重播存檔，每人一份報告走同一條佇列。"""
        reports = game.learning_report()
        await self.db.save_replay(room.session_id, game.replay_data())
        now = self.clock()
        for user, report in reports.items():
            self._enqueue_report(ReportJob(user, room.pack_id, report, room.session_id, now,
                                           notify=user in game.active))
        self._kick_reports()

    async def _write_report(self, job: ReportJob) -> Optional[dict]:
        xp, sid, user = job.xp, job.session_id, job.user

        def extra(tx) -> None:
            if xp:
                tx.add_xp(user, sid, xp, "expedition")
        return await learning.record_report(self.db, self.packs[job.pack_id], user, job.report, sid, job.now,
                                            visit_id=job.visit_id, lock=self.user_lock(user), extra=extra,
                                            expansion=job.expansion, evidence=job.evidence,
                                            history=self.learning_history)

    async def _drain_reports(self) -> None:
        """依序寫入佇列中的報告（ADR-0001 §10）。回 None（同一趟已寫過）→ 不送 LEARNING_UPDATE。
        StorageError／二次 Conflict → 留在佇列（同一人之後的報告也等它），storage_retry_s 後重試。"""
        async with self._report_drain:
            failed_users: set[str] = set()
            for job in list(self._reports):
                if job.user in failed_users:
                    continue
                try:
                    update = await self._write_report(job)
                except (StorageError, Conflict) as exc:
                    job.tries += 1
                    failed_users.add(job.user)
                    self.stats.storage_retry += 1
                    level = logging.CRITICAL if job.tries > self.settings.storage_retry_max else logging.WARNING
                    log.log(level, "learning report for %s (session %s) not written (try %s): %r",
                            job.user, job.session_id, job.tries, exc)
                    continue
                self._reports.remove(job)
                if job.visit_id is not None:           # W5r：這一趟結束了，放掉它的摺疊前綴（可重建）
                    self.learning_history.release(job.user)
                if update is not None and job.notify:
                    await self.send_to(job.user, server_message("LEARNING_UPDATE", update))
            if self._reports:
                self._schedule_report_retry()

    def _kick_reports(self) -> None:
        """有新報告：叫背景 task 寫（不在房鎖內等 record_report）。正在寫的話，寫完這一輪再寫一輪。"""
        self._reports_dirty = True
        if self._drain_task is None or self._drain_task.done():
            self._drain_task = asyncio.create_task(self._drain_reports_bg())

    async def _drain_reports_bg(self) -> None:
        _actor.set(None)
        while self._reports_dirty:
            self._reports_dirty = False
            await self._drain_reports()

    async def flush_reports(self) -> None:
        """等背景的報告寫入跑完（測試與關閉用）。"""
        while self._drain_task is not None and not self._drain_task.done():
            await asyncio.shield(self._drain_task)

    def _enqueue_report(self, job: ReportJob) -> None:
        """報告重試佇列最多 report_queue_max 筆（SYNC §2.3）：滿了丟最舊的一筆，只記識別資訊、不記作答文字。"""
        cap = max(1, int(self.settings.report_queue_max))
        while len(self._reports) >= cap:
            old = self._reports.pop(0)
            self.stats.reports_dropped += 1
            log.error("report queue full (%s): dropped learning report visit_id=%s session=%s user=%s",
                      cap, old.visit_id or "", old.session_id, old.user)
        self._reports.append(job)

    def _schedule_report_retry(self) -> None:
        if self._report_task is not None and not self._report_task.done():
            return
        self._report_task = asyncio.create_task(self._report_retry(self.mono_clock() + self.settings.storage_retry_s))

    async def _report_retry(self, at: float) -> None:
        _actor.set(None)
        await self.sleep_until(at)
        self._report_task = None
        await self._drain_reports()

    # ------------------------------------------------------------ AI 佇列（SPEC-EXP-SYNC §10）

    def ai_queue_depth(self) -> tuple[int, int]:
        """(進行中, 排隊中)。進行中含 exp_recap（W5-16：不排隊，但佔 ai_concurrency）。"""
        running = sum(1 for j in self._ai_jobs if j.state == "running") + len(self._recap_tasks)
        return running, len(self._ai_queue)

    def _ai_pending(self, room: Optional[Room] = None) -> int:
        """「進行中＋排隊」：全站，或某一房（ai_queue_max／ai_room_pending_max 用）。含 exp_recap。"""
        if room is None:
            return len(self._ai_jobs) + len(self._recap_tasks)
        return sum(1 for j in self._ai_jobs if j.room is room) + sum(1 for r in self._recap_tasks.values() if r is room)

    async def _ai_admit(self, room: Room, game: BaseGame, req: AIRequest) -> None:
        """准入：本房達 ai_room_pending_max 或全站達 ai_queue_max → 立即備案（queue_full）；
        全站滿載時，玩家在等的請求可淘汰一個排隊中、尚未開始的背景請求。"""
        st = self.settings
        waiting = game.ai_request_user(req.request_id) is not None
        if self._ai_pending(room) >= st.ai_room_pending_max:
            await self._ai_reject(room, AIJob(room, game, req, waiting), "queue_full", room)
            return
        if self._ai_pending() >= st.ai_queue_max:
            victim = next((j for j in self._ai_queue if not j.waiting), None) if waiting else None
            if victim is None:
                await self._ai_reject(room, AIJob(room, game, req, waiting), "queue_full", room)
                return
            self._ai_forget(victim)
            await self._ai_reject(victim.room, victim, "queue_full", room)
        job = AIJob(room, game, req, waiting)
        self._ai_jobs.append(job)
        if self.ai_queue_depth()[0] < st.ai_concurrency:
            self._ai_start(job)
            return
        self._ai_queue.append(job)
        if waiting:                                   # 玩家在等：排隊超過 ai_queue_wait_s 走備案（timeout）
            job.timeout_task = asyncio.create_task(self._ai_queue_timeout(job, self.mono_clock() + st.ai_queue_wait_s))
            self._ai_timeouts.add(job.timeout_task)
            job.timeout_task.add_done_callback(self._ai_timeouts.discard)

    def _ai_start(self, job: AIJob) -> None:
        job.state = "running"
        job.task = asyncio.create_task(self._run_ai(job.room, job.game, job.req, job))
        self.ai_tasks.add(job.task)
        job.task.add_done_callback(self.ai_tasks.discard)

    def _ai_forget(self, job: AIJob) -> None:
        if job in self._ai_queue:
            self._ai_queue.remove(job)
        if job in self._ai_jobs:
            self._ai_jobs.remove(job)
        if job.timeout_task is not None and job.timeout_task is not asyncio.current_task():
            job.timeout_task.cancel()
        job.state = "done"

    def _ai_finish(self, job: AIJob) -> None:
        self._ai_forget(job)
        while self._ai_queue and self.ai_queue_depth()[0] < self.settings.ai_concurrency:
            nxt = self._ai_queue.pop(0)
            if nxt.timeout_task is not None:
                nxt.timeout_task.cancel()
            self._ai_start(nxt)

    async def _ai_queue_timeout(self, job: AIJob, deadline: float) -> None:
        _actor.set(None)
        while self.mono_clock() < deadline:
            await self.sleep_until(deadline)
        if job.state != "queued":
            return
        self._ai_forget(job)
        await self._ai_reject(job.room, job, "timeout", None)

    async def _ai_reject(self, room: Room, job: AIJob, reason: str, locked_room: Optional[Room]) -> None:
        """備案並記 reject_reason（ai.md §8.4）。呼叫端持有 locked_room 的房鎖；其他房另取房鎖。"""
        self.stats.reject_reason[reason] = self.stats.reject_reason.get(reason, 0) + 1
        if room.session_id is not None:
            self.db.submit_event(room.session_id, None, "AI_FALLBACK", {
                "request_id": job.req.request_id, "kind": job.req.kind, "result": None, "reject_reason": reason})
        if room.game is not job.game or job.game.finished:
            return
        if locked_room is room:
            await self.dispatch(room, job.game.on_ai_failed(job.req.request_id))
            return
        async with self._room_lock(room):
            if room.game is job.game:
                await self.dispatch(room, job.game.on_ai_failed(job.req.request_id))

    def _cancel_room_ai(self, room: Room) -> None:
        """房間銷毀或場次結束：取消該房所有排隊與進行中的 AI 任務（記 stale）；結果不套用、不退額度。"""
        for job in [j for j in self._ai_jobs if j.room is room]:
            self.stats.reject_reason["stale"] = self.stats.reject_reason.get("stale", 0) + 1
            task = job.task
            self._ai_forget(job)
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        self._ai_finish_queue()

    def _ai_finish_queue(self) -> None:
        while self._ai_queue and self.ai_queue_depth()[0] < self.settings.ai_concurrency:
            self._ai_start(self._ai_queue.pop(0))

    async def _run_ai(self, room: Room, game: BaseGame, req: AIRequest, job: Optional[AIJob] = None) -> None:
        try:
            await self._run_ai_inner(room, game, req)
        finally:
            if job is not None:
                self._ai_finish(job)

    async def _run_ai_inner(self, room: Room, game: BaseGame, req: AIRequest) -> None:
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
        except Exception as exc:                                  # noqa: BLE001  後端 bug：同樣走備案，不讓玩家一直等
            log.error("room %s: AI %s failed outside the backend contract: %s", room.code, req.kind,
                      type(exc).__name__)                         # 只記類型（訊息可能含玩家文字，specs/ai.md §2 第 5 條）
            data = None
        if room.game is not game or game.finished:
            return
        if room.session_id is not None and (data is None or not hasattr(game, "take_ai_log")):
            # AI 沒有回覆：記 AI_FALLBACK。有回覆時等遊戲驗證後才記（_log_ai_outcomes，SPEC-AI §1.1）
            self.db.submit_event(room.session_id, None, "AI_RESULT" if data is not None else "AI_FALLBACK",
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

    # ------------------------------------------------------------ 斷線寬限與截止時間（SPEC-EXP-SYNC §8）

    def _start_grace(self, room: Room, user: str) -> None:
        """記 grace_deadline[user] = clock() + grace_sec。擴充房併入房間截止時間 task；其他房每人一個 task。"""
        self._cancel_grace(user)
        deadline = self.mono_clock() + self.settings.grace_sec
        self.grace_deadline[user] = deadline
        self._grace_room[user] = room
        if self.exp_ai_of(room):
            self._schedule_room_timer(room)
        else:
            self.grace_tasks[user] = asyncio.create_task(self._grace_timer(room, user, deadline))

    def _cancel_grace(self, user: str) -> None:
        self.grace_deadline.pop(user, None)
        room = self._grace_room.pop(user, None)
        task = self.grace_tasks.pop(user, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        if room is not None and self.exp_ai_of(room):
            self._schedule_room_timer(room)

    async def _grace_timer(self, room: Room, user: str, deadline: float) -> None:
        _actor.set(None)
        while self.mono_clock() < deadline:
            await self.sleep_until(deadline)
        if self.grace_deadline.get(user) != deadline:
            return
        self.grace_tasks.pop(user, None)
        async with self._room_lock(room):
            await self._expire_grace(room, user)

    async def _expire_grace(self, room: Room, user: str) -> None:
        """寬限期滿（呼叫端持有房鎖）：現行 on_grace_expired 與離島流程。"""
        self.grace_deadline.pop(user, None)
        self._grace_room.pop(user, None)
        _unreconciled(room).pop(user, None)          # SYNC §4.2：離島就丟掉未核對標記
        if room.game and user in room.game.disconnected:
            await self.dispatch(room, room.game.on_grace_expired(user))
            if isinstance(room.game, ExpeditionGame):
                self.lobby.leave_room(user)      # 探險不等人：寬限期滿就離開島（進度已存檔）
            elif room.game.finished and not room.game.active:
                self.lobby.close_room(room)
            self._check_room_gone(room)

    def _timer(self, room: Room) -> RoomTimer:
        rt = getattr(room, "_timer", None)
        if rt is None:
            rt = room._timer = RoomTimer()
        return rt

    def room_timer_task(self, room: Room) -> Optional[asyncio.Task]:
        rt = getattr(room, "_timer", None)
        return rt.task if rt is not None and rt.task is not None and not rt.task.done() else None

    def _alive(self, room: Room) -> bool:
        return self.lobby.rooms.get(room.code) is room

    def _room_deadline(self, room: Room) -> Optional[float]:
        rt = self._timer(room)
        ds = [d for u, d in self.grace_deadline.items() if self._grace_room.get(u) is room] \
            if self.exp_ai_of(room) else []                # 一般房的寬限各有自己的 task（_grace_timer）
        game = room.game
        if game is not None and not game.finished:
            g = game.next_deadline()
            if g is not None:
                ds.append(max(g, rt.retry_at) if rt.retry_at is not None else g)
        if getattr(room, "_boss_retry_at", None) is not None and self._boss_due(room):
            ds.append(room._boss_retry_at)                 # §9.6：關主戰轉移寫入失敗後的重試
        return min(ds) if ds else None

    def _schedule_room_timer(self, room: Room) -> None:
        """擴充房：每次 dispatch 後與寬限變動時重新設定截止時間 task（處理中則等處理完再排）。"""
        if not self.exp_ai_of(room) and not getattr(room.game, "MOVE_TIMER", False):
            return                                         # 一般探險房：只為節流後待送的位置排（W5k）
        rt = self._timer(room)
        if rt.busy:
            return
        at = self._room_deadline(room) if self._alive(room) else None
        if at is not None and rt.idle_at is not None and at <= max(rt.idle_at, self.mono_clock()):
            # 上一次觸發（idle_at）沒事可做，新的截止時間卻已經到了：立即重排只會再空轉一次，退避
            log.error("room %s: deadline %.6f already due after an idle firing at %.6f; backing off",
                      room.code, at, rt.idle_at)
            at = rt.idle_at + self.settings.storage_retry_s
        if rt.task is not None and not rt.task.done():
            if rt.at == at:
                return
            rt.task.cancel()
        rt.task, rt.at = None, at
        if at is not None:
            rt.task = asyncio.create_task(self._room_timer(room, at))

    async def _room_timer(self, room: Room, at: float) -> None:
        _actor.set(None)
        await self.sleep_until(at)
        rt = self._timer(room)
        rt.busy, rt.task = True, None
        try:
            async with self._room_lock(room):
                if self._alive(room):
                    await self._fire_room(room)
        finally:
            rt.busy, rt.at = False, None
            self._schedule_room_timer(room)

    async def _fire_room(self, room: Room) -> None:
        """同一時刻多個到期：先寬限（依 user 字典序），再實驗截止（§8「順序」）。呼叫端持有房鎖。

        每次觸發只讀一次時鐘（now）；觸發期間遊戲的 clock 也固定回傳 now，next_deadline() 回傳「現在」時
        才會 <= now 而觸發（DEFECT-3）。沒有任何事可做時記下 idle_at，_schedule_room_timer 不會在它之前重排。"""
        now = self.mono_clock()
        rt = self._timer(room)
        with self._frozen_clock(room.game, now):
            fired = await self._fire_room_at(room, now)
        rt.idle_at = None if fired else now

    async def _fire_room_at(self, room: Room, now: float) -> bool:
        fired = False
        for user in sorted(u for u, d in self.grace_deadline.items() if d <= now and self._grace_room.get(u) is room
                           and self.exp_ai_of(room)):
            await self._expire_grace(room, user)
            fired = True
        game, rt = room.game, self._timer(room)
        bra = getattr(room, "_boss_retry_at", None)
        if bra is not None and bra <= now and self._boss_due(room, keep=True):
            await self._boss_commit(room)
            fired = True
        if game is None or game.finished or not self._alive(room):
            return fired
        nd = game.next_deadline()
        if nd is None or nd > now or (rt.retry_at is not None and rt.retry_at > now):
            return fired
        await self._run_timer_items(room, game, game.on_timer(now), now)
        return True

    @contextlib.contextmanager
    def _frozen_clock(self, game, now: float):
        """觸發期間遊戲讀到的時間固定為 Hub 讀到的 now；結束後恢復。"""
        if game is None or not callable(getattr(game, "clock", None)):
            yield
            return
        old = game.clock
        game.clock = lambda: now
        try:
            yield
        finally:
            if game.clock is not old:
                game.clock = old

    async def _run_timer_items(self, room: Room, game: BaseGame, items: list, now: float,
                               replanned: bool = False) -> None:
        """on_timer 的結果：Outbound 直接送；LabPlan 走交易，失敗時記憶體不變、storage_retry_s 後重試。

        LabPlan 撞 Conflict（錯題快取過期，SYNC §2.6）：先為 plan.users（空的就是房內所有玩家）重讀學習資料，
        再呼叫一次 on_timer(now) 重新規劃；重新規劃仍撞 Conflict 才走 storage_retry_s。"""
        rt, failed, pending = self._timer(room), False, []
        for it in items:
            if not isinstance(it, LabPlan):
                pending.append(it)
                continue
            boss = self._boss_due(room, keep=True)
            if pending and not boss:
                await self.dispatch(room, pending)
                pending = []
            try:
                if boss:
                    # §9.6（W6-D1）：這個計時器轉移的 LabPlan（含緩衝事件）和關主戰快照、存檔、XP 同一筆交易；
                    # 推送在提交之後送（失敗就暫存），不再另外 boss_flush 一次同樣的事件
                    ok = await self._boss_commit(room, plan=it)
                    if pending:
                        if ok:
                            await self.dispatch(room, pending)
                        else:
                            room._boss_held.append((pending, None))
                        pending = []
                else:
                    ok = await self._commit_plan(room, it)
            except Conflict as exc:
                if replanned:
                    log.warning("room %s: server-side plan conflicted again after reload: %r", room.code, exc)
                    ok = False
                else:
                    for user in (it.users or tuple(sorted(getattr(game, "players", {}) or {}))):
                        await self._reload_learning(room, user)
                    if pending:
                        await self.dispatch(room, pending)
                    await self._run_timer_items(room, game, game.on_timer(now), now, replanned=True)
                    return
            except Duplicate:
                # 結算已在證據表（例如另一條路徑先結算了同一個 attempt）：標記後重新規劃一次（不記內容）
                log.error("room %s: server-side plan hit an existing settlement; replanning", room.code)
                if not replanned and await self._mark_settled(room, it):
                    if pending:
                        await self.dispatch(room, pending)
                    await self._run_timer_items(room, game, game.on_timer(now), now, replanned=True)
                    return
                ok = False
            if ok:
                await self.dispatch(room, it.outbound())
            else:
                failed = True
        if pending:
            await self.dispatch(room, pending)
        if not failed:
            rt.retry_n, rt.retry_at = 0, None
            nd = game.next_deadline() if not game.finished else None
            if nd is not None and nd <= now:          # 狀態機沒有處理這個截止時間：退避，避免空轉
                log.error("room %s: next_deadline still due after on_timer; backing off", room.code)
                rt.retry_at = now + self.settings.storage_retry_s
            return
        rt.retry_n += 1
        rt.retry_at = now + self.settings.storage_retry_s
        if rt.retry_n > self.settings.storage_retry_max:
            log.critical("room %s: server-side transition failed %s times; freezing it", room.code, rt.retry_n)
            rt.retry_n = 0
            await self.dispatch(room, game.on_timer_giveup(now))

    async def _commit_plan(self, room: Room, plan: LabPlan, extra: Optional[Callable] = None,
                           ledger: Optional["LedgerKey"] = None) -> bool:
        """ADR-0001 §5.3：writes → 單一交易 → apply。交易失敗回 False（記憶體不變）；guard／require 命中照拋。

        ledger：這筆交易寫的已處理動作（EXP_LAB）。StorageError 時先查帳本（SYNC §4.2「提交後通知遺失」）：
        有列 → 其實已提交，照成功處理；沒有 → False；查帳本也失敗 → False，並把（房間, 本人）標為未核對。"""
        if plan.is_noop and extra is None:
            return True
        try:
            async with self.db.transaction() as tx:
                rec = self.learning_history.recorder(tx)       # 記下這筆交易寫的證據，commit 後併入彙總
                if extra is not None:
                    extra(rec)
                plan.writes(rec)
        except StorageError as exc:
            log.warning("room %s: transaction failed: %s", room.code, exc)
            if ledger is not None:
                try:
                    row = await self.db.get_lab_action(ledger.session_id, ledger.user, ledger.action_id)
                except Exception as exc2:                              # noqa: BLE001  查帳本也失敗
                    log.error("room %s: ledger check for %s/%s failed: %r", room.code, ledger.user,
                              ledger.action_id, exc2)
                    _unreconciled(room)[ledger.user] = Unreconciled(ledger, plan, rec, _epoch(room))
                    self.stats.storage_retry += 1
                    return False
                if row is not None and row["payload_hash"] == ledger.digest:
                    log.warning("room %s: commit notice lost but %s/%s is in the ledger; applying",
                                room.code, ledger.user, ledger.action_id)
                    self._apply_committed(room, plan, rec)
                    return True
            self.stats.storage_retry += 1
            return False
        self._apply_committed(room, plan, rec)
        return True

    def _apply_committed(self, room: Room, plan: LabPlan, rec) -> None:
        self.learning_history.committed(rec)                   # 只在 commit 成功後；在 apply 之前
        _bump_epoch(room)
        try:
            plan.apply()
        except Exception:                      # apply 只做指派，不該拋例外；萬一發生記 CRITICAL（ADR-0001 §8）
            log.critical("room %s: LabPlan.apply raised after commit", room.code, exc_info=True)

    async def _reconcile(self, conn: Connection, room: Room, msg) -> bool:
        """SYNC §4.2：本人有未核對的動作 → 先重查帳本。回 False 表示這則已回 STORAGE_RETRY，不要再處理。"""
        user = conn.user
        pend = _unreconciled(room).get(user)
        if pend is None:
            return True
        k = pend.ledger
        try:
            row = await self.db.get_lab_action(k.session_id, k.user, k.action_id)
        except Exception as exc:                                       # noqa: BLE001
            log.error("room %s: ledger check for %s/%s still failing: %r", room.code, user, k.action_id, exc)
            self.stats.storage_retry += 1
            action_id = getattr(msg.payload, "action_id", None)
            await conn.send(error(msg.req_id, ErrorCode.STORAGE_RETRY, "storage unavailable; resend",
                                  {"action_id": action_id} if action_id else None))
            return False
        _unreconciled(room).pop(user, None)
        if row is None or row["payload_hash"] != k.digest:
            return True                                                # 沒有提交：當作 STORAGE_RETRY 已回過
        game = room.game
        if _epoch(room) == pend.epoch:                                 # 房間沒變：記下的 plan 仍可套用
            self._apply_committed(room, pend.plan, pend.rec)
            game.action_ledger.record(user, k.action_id, k.digest, pend.plan.reply)
            await self.dispatch(room, pend.plan.outbound())
            return True
        # 房間已變：舊 plan 會蓋掉別人的變動。以存檔為準重載本人（同重連）
        self.learning_history.invalidate(user)                         # 證據已寫入，彙總快取沒收到
        game.action_ledger.record(user, k.action_id, k.digest, row["result"])
        save = await self.db.get_expedition_save(user, room.pack_id)
        reload = getattr(game, "reload_player", None)
        if reload is None:
            log.error("room %s: %s/%s committed while unreconciled; game has no reload_player",
                      room.code, user, k.action_id)
            return True
        await self.dispatch(room, reload(user, save))
        return True

    def _check_room_gone(self, room: Room) -> None:
        """房間被移除（最後一人離開、close_room）或場次結束：取消它的截止時間 task 與 AI 任務（§8、§10）。"""
        if self._alive(room) and not (room.game is not None and room.game.finished):
            return
        rt = getattr(room, "_timer", None)
        if rt is not None and rt.task is not None and rt.task is not asyncio.current_task():
            rt.task.cancel()
            rt.task, rt.at = None, None
        for user, r in list(self._grace_room.items()):
            if r is room and not self._alive(room):
                self._cancel_grace(user)
        self._cancel_room_ai(room)


    # ------------------------------------------------------------ 維護（SPEC-EXP-SYNC §2.5）

    async def maintenance_once(self) -> dict:
        """清除過期資料並檢查磁碟；低於 storage_min_free_mb 時記警告並拒絕建立新組。"""
        st = self.settings
        stats: dict = {}
        try:
            stats = await self.db.purge(action_keep_h=st.action_ledger_keep_h, evidence_keep_days=st.evidence_keep_days,
                                        event_keep_days=st.session_event_keep_days,
                                        evidence_max_rows=st.evidence_max_rows)
            self.learning_history.invalidate()                 # 證據可能被刪：下次重新讀取
        except Exception:
            log.exception("retention purge failed")
        self.storage_low = self.db.storage_low(st.storage_min_free_mb)
        if self.storage_low:
            log.warning("free disk below %s MB: new lab groups are refused", st.storage_min_free_mb)
        return stats

    async def start_maintenance(self) -> None:
        await self.maintenance_once()                      # 啟動時一次
        if self.maintenance_task is None or self.maintenance_task.done():
            self.maintenance_task = asyncio.create_task(self._maintenance_loop())
            self.tick_tasks.add(self.maintenance_task)
            self.maintenance_task.add_done_callback(self.tick_tasks.discard)

    async def _maintenance_loop(self) -> None:
        _actor.set(None)
        while True:
            await self.sleep_until(self.mono_clock() + self.settings.maintenance_interval_s)
            await self.maintenance_once()

    async def shutdown(self) -> None:
        """關閉 Server：取消所有背景工作（AI、計時器、寬限、維護）並關閉資料庫。"""
        if self.cleanup_tasks:                         # 斷線清理先做完（它可能再開寬限 task），最多等 SHUTDOWN_FLUSH_S
            await asyncio.wait(list(self.cleanup_tasks), timeout=SHUTDOWN_FLUSH_S)
        tasks = (list(self.ai_tasks) + list(self.tick_tasks) + list(self.grace_tasks.values())
                 + list(self._ai_timeouts))
        for room in list(self.lobby.rooms.values()):
            t = self.room_timer_task(room)
            if t is not None:
                tasks.append(t)
        if self._report_task is not None:
            tasks.append(self._report_task)
        if self._drain_task is not None and not self._drain_task.done():
            with contextlib.suppress(Exception):           # 正在寫的那一輪先寫完，最多等 SHUTDOWN_FLUSH_S
                await asyncio.wait_for(asyncio.shield(self._drain_task), SHUTDOWN_FLUSH_S)
            self._drain_task.cancel()
        for task in tasks:
            task.cancel()
        if self._reports:
            with contextlib.suppress(Exception):       # 最後再寫一次，最多等 SHUTDOWN_FLUSH_S；仍失敗的記 CRITICAL
                await asyncio.wait_for(self._drain_reports(), SHUTDOWN_FLUSH_S)
            for job in self._reports:
                log.critical("shutdown: learning report lost visit_id=%s session=%s user=%s", job.visit_id or "", job.session_id, job.user)
        await self.db.close()

    # ------------------------------------------------------------ connection lifecycle

    async def on_authenticated(self, conn: Connection) -> None:
        old = self.connections.get(conn.user)
        self.connections[conn.user] = conn
        if old is not None and old is not conn:
            old.kicked = True
            with contextlib.suppress(Exception):
                await old.ws.close()
        self._cancel_grace(conn.user)
        room = self.lobby.room_of(conn.user)
        if room and room.game:
            async with self._room_lock(room):
                self._set_pos_batch(room, conn.user, False)           # W5m：新連線在重新宣告前沒有能力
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
            self._check_room_gone(room)
            return
        async with self._room_lock(room):
            await self.dispatch(room, room.game.on_disconnect(conn.user))
            self._start_grace(room, conn.user)

    async def dispatch_lobby_leave(self, room: Room, user: str) -> None:
        members = room.members()
        out = self.lobby.leave_room(user)
        for ob in out:
            for u in members:
                if u != user:
                    await self.send_to(u, ob.message)

    async def kick(self, user: str) -> None:
        """REST 重新登入踢掉舊連線。探險房視同斷線：on_disconnect 並啟動寬限（SPEC-EXP-SYNC §6.2）；
        其他模式維持 protocol §8.7「不算離線、不暫停」。"""
        conn = self.connections.get(user)
        if conn is None:
            return
        conn.kicked = True
        self.connections.pop(user, None)
        await conn.send(server_message("KICKED", {}))
        with contextlib.suppress(Exception):
            await conn.ws.close(code=4000)
        room = self.lobby.room_of(user)
        if room is not None and room.mode == "expedition" and room.game is not None and not room.game.finished:
            async with self._room_lock(room):
                await self.dispatch(room, room.game.on_disconnect(user))
                self._start_grace(room, user)

    async def leave(self, user: str) -> None:
        room = self.lobby.room_of(user)
        if room is None:
            return
        if room.status == "LOBBY":
            await self.dispatch_lobby_leave(room, user)
            return
        game = room.game
        self._cancel_grace(user)
        _unreconciled(room).pop(user, None)          # SYNC §4.2：離開就丟掉未核對標記（存檔是權威）
        if not game.finished:
            # 主動離開不是斷線：不暫停場次，也不把這一場的訊息再送給離開的人（否則回到港口後畫面會停在「暫停／連線中斷」）
            async with self._room_lock(room):
                await self.dispatch(room, game.on_leave(user), exclude=user)
        self.lobby.leave_room(user)
        self.learning_history.release(user)          # W5r：同 _drain_reports
        self._check_room_gone(room)

    # ------------------------------------------------------------ messages

    async def handle(self, conn: Connection, raw) -> None:
        req_id = raw.get("req_id") if isinstance(raw, dict) else None
        token = _actor.set(conn.user)
        conn.replied = None
        try:
            await self._handle(conn, raw, req_id)
        except Exception as exc:                          # noqa: BLE001  protocol「未預期的例外（W4c）」
            await self._unexpected(conn, raw, req_id, exc)
        finally:
            _actor.reset(token)

    async def _unexpected(self, conn: Connection, raw, req_id, exc: Exception) -> None:
        """記 ERROR（房號、類型、例外類別與位置，不記 payload 或例外文字）；還沒回覆就回 WRONG_STEP（不帶 detail）。
        處理迴圈不結束：下一則照常處理。"""
        room = self.lobby.room_of(conn.user)
        msg_type = raw.get("type") if isinstance(raw, dict) and isinstance(raw.get("type"), str) else "?"
        log.error("room %s: unexpected %s while handling %s from %s at %s; worker kept",
                  room.code if room is not None else "-", type(exc).__name__, msg_type[:40], conn.user, _where(exc))
        if isinstance(req_id, int) and conn.replied != req_id:
            await conn.send(error(req_id, ErrorCode.WRONG_STEP, "server could not complete the request"))

    async def _handle(self, conn: Connection, raw, req_id) -> None:
        try:
            if conn.bucket is not None and not conn.bucket.allow(""):
                conn.drop()
                if req_id is None:        # 不需要回覆的訊息（移動）直接丟掉，不回錯誤
                    return
                raise ProtocolError(ErrorCode.RATE_LIMITED, "too many messages")
            msg = parse_client_message(raw)
            user = conn.user
            if msg.type == "AUTH":
                await conn.send(result(msg.req_id, self.auth_payload(user)))
                return
            if msg.type in LOBBY_TYPES:
                await self._lobby(conn, msg)
                return
            if msg.type in HARBOR_TYPES:
                await self._harbor(conn, msg)
                return
            if msg.type == "EXP_PORT_CHOICE":
                await self._port_choice(conn, msg)
                return
            room = self.lobby.room_of(user)
            if room is None or room.game is None:
                raise ProtocolError(ErrorCode.WRONG_STEP, "not in a game")
            self._check_room_version(room, msg)
            self._check_idle_interval(conn, msg.type)
            self._check_session_cap(room, user, msg.type)
            async with self._room_lock(room):
                if user in _stale_members(room):           # 推送失敗後的快照還沒送到：先補
                    await self._resync_members(room, [user])
                if ((getattr(room, "_boss_retry_at", None) is not None or getattr(room, "_boss_unrec", None) is not None)
                        and self._boss_due(room, keep=True) and not await self._boss_commit(room)):   # §9.6：先補上次沒寫進去的
                    self._schedule_room_timer(room)
                    raise ProtocolError(ErrorCode.STORAGE_RETRY, "storage busy; try again")
                if msg.type == "EXP_LAB":
                    await self._handle_lab(conn, room, msg)
                    return
                if msg.type == "EXP_PORT_CHECK":            # W5-4：登島目標是學徒檢查時，交給 lab-engine
                    handled = self._port_teach_check(room, user, msg.payload)
                else:
                    handled = room.game.handle(user, msg.type, msg.payload)
                if isinstance(handled, LabPlan):
                    await self._run_action_plan(conn, room, msg, handled)
                    return
                data, out = handled
                if self._boss_due(room, keep=True) and not await self._boss_commit(room, (list(out), None)):
                    # §9.6：這次的關主戰轉移（含第一個答案）寫進資料庫之前，不回 RESULT、不推給隊友
                    room._boss_resync = (getattr(room, "_boss_resync", None) or set()) | {user}
                    self._schedule_room_timer(room)
                    raise ProtocolError(ErrorCode.STORAGE_RETRY, "storage busy; try again")
                if msg.type in ("EXP_MOVE", "SEA_STEER"):   # 移動不回覆、不記錄，避免來回流量（同港口的 BOAT_MOVE）
                    # 位置不回傳給送出的人；開船觸發的開火、結束等訊息照常送給所有人
                    moves = [o for o in out if msg.type == "EXP_MOVE" or o.message.get("type") == "SEA_SHIP"]
                    await self.dispatch(room, moves, exclude=user, boss_checked=True)
                    rest = [o for o in out if o not in moves]
                    if rest:
                        await self.dispatch(room, rest, boss_checked=True)
                    return
                model = RESULT_MODELS.get(msg.type)
                if model is not None:
                    try:
                        model(data) if msg.type in RESULT_CHECKS else model.model_validate(data)
                    except ValueError as exc:
                        log.error("room %s: %s result from the game is invalid; not sent: %s", room.code, msg.type,
                                  str(exc).splitlines()[0])
                        raise ProtocolError(ErrorCode.WRONG_STEP, f"{msg.type} not available") from None
                await conn.send(result(msg.req_id, data))
                if msg.type == "EXP_LOG" and isinstance(data, dict):             # W5-16：規則回顧已送到本人
                    self._recap_shown(room, user, data.get("recap"))
                if room.session_id is not None:
                    self.db.submit_event(room.session_id, user, msg.type,      # W4-SEC-3：不存草稿文字
                                         event_log_payload(msg.type, msg.payload.model_dump(mode="json")))
                await self.dispatch(room, out, boss_checked=True)     # 上面剛檢查並寫入過
        except ProtocolError as exc:
            await conn.send(error(req_id if isinstance(req_id, int) else None, exc.code, exc.message, exc.detail))

    # ------------------------------------------------------------ 擴充房的工作單元路徑（ADR-0001 §5.3、SPEC-EXP-SYNC §4）

    def _check_room_version(self, room: Room, msg) -> None:
        """§4.1 第 2 點：一般房的 EXP_LAB、EXP_RALLY_SKIP、EXP_INTERACT.path 回 WRONG_STEP；
        §2.5：磁碟低水位時拒絕建立新組（EXP_INTERACT path → STORAGE_RETRY）。"""
        lab_entry = msg.type == "EXP_INTERACT" and getattr(msg.payload, "path", None) is not None
        if msg.type in EAI_ONLY or lab_entry:
            if not self.exp_ai_of(room):
                raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        flag = FLAG_ONLY.get(msg.type)
        if flag is not None and not getattr(self.settings, flag):
            raise ProtocolError(ErrorCode.WRONG_STEP, f"{flag} is off")
        if lab_entry and self.storage_low:
            raise ProtocolError(ErrorCode.STORAGE_RETRY, "storage low; try again later")

    def _check_idle_interval(self, conn: Connection, msg_type: str) -> None:
        """EXP_IDLE 每條連線至少間隔 IDLE_MIN_INTERVAL_S（注入的單調時鐘）；太快 → RATE_LIMITED，不交給狀態機。"""
        if msg_type != "EXP_IDLE":
            return
        now = self.mono_clock()
        last = getattr(conn, "idle_at", None)
        if last is not None and now - last < IDLE_MIN_INTERVAL_S:
            raise ProtocolError(ErrorCode.RATE_LIMITED, "idle reports too frequent")
        conn.idle_at = now

    def _check_session_cap(self, room: Room, user: str, msg_type: str) -> None:
        """§4.3：每位玩家每場次的探險動作上限（連線上限之後檢查）。超過 → RATE_LIMITED，不經狀態機、不寫任何列。"""
        if self.session_actions is None or room.mode != "expedition":
            return
        if msg_type not in SESSION_CAPPED and not msg_type.startswith("EXP_PEER_"):
            return
        session = room.session_id if room.session_id is not None else f"room:{room.code}"
        if not self.session_actions.allow(f"{session}:{user}"):
            raise ProtocolError(ErrorCode.RATE_LIMITED, "too many actions")

    async def _handle_lab(self, conn: Connection, room: Room, msg) -> None:
        """EXP_LAB（持有房鎖）：去重 → handle 回 LabPlan → 交易 → apply → RESULT → 通知。"""
        if not await self._reconcile(conn, room, msg):
            return
        game, user, pl = room.game, conn.user, msg.payload
        ledger = game.action_ledger
        if ledger.session_id is None:
            ledger.session_id = room.session_id
        digest = payload_hash(pl)
        previous = ledger.check_text(user, pl.action_id, digest)     # 同 id 不同雜湊 → INVALID_MESSAGE
        if previous is not None:
            await self._send_duplicate(conn, room, msg.req_id, previous)
            return
        try:
            handled = game.handle(user, msg.type, pl)
        except ProtocolError as exc:
            await conn.send(error(msg.req_id, exc.code, exc.message, exc.detail))
            if exc.code == ErrorCode.STALE_REVISION:                # 先 ERROR，再推最新快照（§4.2）
                await self.dispatch(room, game.lab_resync(user))
            return
        if not isinstance(handled, LabPlan):
            raise ProtocolError(ErrorCode.WRONG_STEP, "lab action not available")
        self._check_lab_reply(room, handled, msg.payload.action)
        await self._run_action_plan(conn, room, msg, handled, digest)

    @staticmethod
    def _check_lab_reply(room: Room, plan: LabPlan, action: Optional[str] = None) -> None:
        """EXP_LAB 的 RESULT 在交易前驗證（members 白名單、private.draft 形狀）；不合格記 ERROR、WRONG_STEP，不提交。"""
        try:
            check_lab_result(plan.reply, action)
        except ValueError as exc:
            log.error("room %s: EXP_LAB reply outside the whitelist; not committed: %s", room.code,
                      str(exc).splitlines()[0])
            raise ProtocolError(ErrorCode.WRONG_STEP, "lab action not available") from None

    async def _reload_learning(self, room: Room, user: str) -> None:
        """Conflict 之後、重新規劃之前：遊戲有 reload_learning 就交給它，否則 Hub 直接重讀 learning_ctx。"""
        game = room.game
        reload = getattr(game, "reload_learning", None)
        if reload is not None:
            await reload(user)
        elif self.exp_ai_of(room) and isinstance(getattr(game, "learning_ctx", None), dict):
            game.learning_ctx[user] = self._with_group(game, await self._load_learning_ctx(user, room.pack_id))

    async def _send_duplicate(self, conn: Connection, room: Room, req_id, previous: str) -> None:
        """§4.2：同 action_id、同雜湊 → 原 RESULT 加 duplicate: true，再推本人 EXP_LAB → EXP_STATE；不重演副作用。
        previous：帳本裡原 payload 的 JSON 文字（W5.16）；送出的文字與 conn.send(result(req_id, {**原, duplicate})) 相同。"""
        conn.replied = req_id
        await conn.send_text(ActionLedger.replay(req_id, previous))
        await self.dispatch(room, room.game.lab_resync(conn.user))

    async def _run_action_plan(self, conn: Connection, room: Room, msg, plan: LabPlan,
                               digest: Optional[str] = None, redo: bool = True) -> None:
        """玩家動作的 plan → commit → apply → RESULT → outbound（ADR-0001 §5.3，持有房鎖）。

        交易內由 Hub 寫：已處理動作（EXP_LAB，guard）與這則訊息的 events 紀錄；其餘由 plan.writes 寫。
        交易失敗 → ERROR STORAGE_RETRY {action_id}，不廣播、不改狀態。require 命中（Conflict）→ 重新規劃一次。"""
        user, pl, sid = conn.user, msg.payload, room.session_id
        action_id = getattr(pl, "action_id", None)

        def extra(tx) -> None:
            if sid is None:
                return
            if msg.type == "EXP_LAB":
                tx.record_lab_action(sid, user, pl.action_id, pl.lab_id, pl.action, digest, plan.reply)
            tx.log_event(sid, user, msg.type, event_log_payload(msg.type, pl.model_dump(mode="json")))   # W4-SEC-3

        key = LedgerKey(sid, user, action_id, digest) if msg.type == "EXP_LAB" and sid is not None else None
        try:
            ok = await self._commit_plan(room, plan, extra, key)
        except Duplicate:
            row = await self.db.get_lab_action(sid, user, action_id) if msg.type == "EXP_LAB" and sid is not None else None
            if row is not None and row["payload_hash"] != digest:
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "action_id reused")      # §4.2：同 id、不同雜湊
            if row is not None:
                text = room.game.action_ledger.record(user, action_id, digest, row["result"])
                await self._send_duplicate(conn, room, msg.req_id, text)
                return
            # 這個 action_id 沒處理過：撞到的是已存在的結算證據（同一 attempt 被別的路徑先結算）。
            # 內部錯誤：只記房號與動作種類，不記內容；標記已結算後重新規劃一次，否則照「交易失敗」回 STORAGE_RETRY。
            log.error("room %s: %s %s hit an existing settlement record; replanning", room.code, msg.type,
                      getattr(pl, "action", "-"))
            if redo and await self._mark_settled(room, plan):
                handled = room.game.handle(user, msg.type, pl)
                if isinstance(handled, LabPlan):
                    if msg.type == "EXP_LAB":
                        self._check_lab_reply(room, handled, pl.action)
                    await self._run_action_plan(conn, room, msg, handled, digest, redo=False)
                    return
            ok = False
        except Conflict:
            if not redo:
                ok = False
            else:
                await self._reload_learning(room, user)              # §2.6：先重讀錯題快取
                handled = room.game.handle(user, msg.type, pl)        # 記憶體未改：重讀後重做一次（§2.6）
                if not isinstance(handled, LabPlan):
                    raise ProtocolError(ErrorCode.WRONG_STEP, "lab action not available")
                if msg.type == "EXP_LAB":
                    self._check_lab_reply(room, handled, pl.action)
                await self._run_action_plan(conn, room, msg, handled, digest, redo=False)
                return
        if not ok:
            await conn.send(error(msg.req_id, ErrorCode.STORAGE_RETRY, "storage unavailable; resend",
                                  {"action_id": action_id} if action_id else None))
            return
        if msg.type == "EXP_LAB":                                 # 帳本存編碼後的文字，第一次的 RESULT 用同一份（W5.16）
            conn.replied = msg.req_id
            await conn.send_text(result_text(msg.req_id, room.game.action_ledger.record(user, action_id, digest,
                                                                                        plan.reply)))
        else:
            await conn.send(result(msg.req_id, plan.reply))      # 請求者的 RESULT 不合併（§4.3）
        try:
            out = plan.outbound()
            if msg.type == "EXP_LAB" and pl.action == "move" and self._hold_move(room, user, out):
                out = []
            await self.dispatch(room, out)
        except Exception as exc:                          # noqa: BLE001  已提交：不撤回、不重回，推送略過
            _bump_epoch(room)                             # SYNC §4.2：房間照樣算有變動
            log.error("room %s: %s committed but its pushes failed (%s at %s); pushes skipped, resyncing members",
                      room.code, msg.type, type(exc).__name__, _where(exc))
            await self._resync_members(room, sorted(room.members()))

    async def _mark_settled(self, room: Room, plan: LabPlan) -> bool:
        """plan 想寫、但本人證據表已經有的結算 event_id → 交給 lab-engine 記成已結算（之後重新規劃會跳過）。"""
        cap = _EvidenceCapture()
        try:
            plan.writes(cap)                                # writes 不讀資料庫：拿來看它要寫哪些證據
        except Exception:                                   # noqa: BLE001
            log.exception("room %s: could not inspect a plan's evidence", room.code)
            return False
        by_user: dict[str, list[str]] = {}
        for row in cap.rows:
            if row.get("username") and row.get("event_id"):
                by_user.setdefault(row["username"], []).append(row["event_id"])
        mark = getattr(room.game, "lab_mark_settled", None)
        hit = False
        for u, ids in by_user.items():
            found = await self.db.existing_evidence_ids(u, ids)
            if found and mark is not None:
                hit = bool(mark(u, sorted(found))) or hit
        return hit

    async def _resync_members(self, room: Room, users) -> None:
        """protocol「未預期的例外」第 4 點：推送失敗後每位成員各收一份目前的快照（lab_resync：EXP_LAB → EXP_STATE）。
        某人的快照也失敗 → 記下，在他的下一則訊息之前再補（持有房鎖）。"""
        stale = _stale_members(room)
        for u in users:
            try:
                out = room.game.lab_resync(u)
                await self._deliver(room, out)
            except Exception as exc:                      # noqa: BLE001
                stale.add(u)
                log.error("room %s: resync of %s failed (%s at %s); retried before their next message",
                          room.code, u, type(exc).__name__, _where(exc))
            else:
                stale.discard(u)

    async def _harbor_out(self, out) -> None:
        for users, message in out:
            for u in users:
                await self.send_to(u, message)

    async def broadcast(self, users: list[str], message: dict) -> None:
        """同一則訊息送給很多人：只序列化一次，同時送出（一個人網路慢不會拖到其他人）。"""
        if is_private_only(message):
            log.error("privacy: refused to broadcast %s", message.get("type"))   # protocol §3 W4 X-8
            return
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

    # ------------------------------------------------------------ W5（G10）：回港卡（protocol「EAI W5（G10）」）

    async def _send_port_cards(self, conn: Connection, pack_ids: Optional[list[str]] = None, game=None) -> None:
        """W5-1、W5-14：一次只送一張邀請（SPEC-JOURNEY §3、AC-JNY-07）。
        離房後（pack_ids）：只看剛離開的包，用剛離開的那局的 port_card_of。
        進港（pack_ids None）：讀本人所有存檔，以 port 模組的同一個 port_card_of（只讀存檔）取 offered 的卡，
        依 lab-engine 的 §3.5 順序（_port_card_rank）取最前一張、同級取 pack_id 小的；那張這條連線已送過就什麼都不送
        （還沒決定前不換卡）。卡不合 PortCard → 記 ERROR（不記內容）、不送。旗標關閉時什麼都不做。"""
        if not self.settings.port_cards:
            return
        user = conn.user
        if pack_ids is None:
            saves = [(s["pack_id"], s["state"]) for s in await self.db.list_expedition_saves(user)]
        else:
            saves = [(pid, await self.db.get_expedition_save(user, pid)) for pid in pack_ids]
        card_of = getattr(game, "port_card_of", None)
        offered = []
        for pack_id, state in saves:
            # port_card_of 只讀存檔、不用局的狀態：港口沒有局時直接呼叫同一個函式
            c = card_of(user, state) if card_of is not None else port_mod.PortMixin.port_card_of(None, user, state)
            if c is not None:
                offered.append((_port_card_rank(c), pack_id, c))
        if not offered:
            return
        _, pack_id, c = min(offered, key=lambda x: (x[0], x[1]))
        if c.get("card_id") in conn.port_cards_sent:
            return
        try:
            msg = server_message("EXP_PORT_CARD", {**c, "pack_id": pack_id})
        except ValueError as exc:
            log.error("port card of %s in %s is invalid; not sent: %s", user, pack_id,
                      type(exc.__cause__ or exc).__name__)
            return
        conn.port_cards_sent.add(c["card_id"])
        await conn.send(msg)

    # ------------------------------------------------------------ W5-16：AI 改寫的回顧（SPEC-PROTOCOL「AI 改寫的回顧」）

    def _recap_reject(self, room: Room, reason: str, adopted: bool = False) -> None:
        self.stats.reject_reason[reason] = self.stats.reject_reason.get(reason, 0) + 1
        if room.session_id is not None:
            self.db.submit_event(room.session_id, None, "AI_FALLBACK",
                                 {"kind": ai_recap.KIND, "reject_reason": reason, "adopted": adopted})

    @staticmethod
    def _remember(d: collections.OrderedDict, key, value) -> None:
        d[key] = value
        d.move_to_end(key)
        while len(d) > 4096:
            d.popitem(last=False)

    def _recap_shown(self, room: Room, user: Optional[str], recap) -> None:
        """本人的規則回顧剛送到（呼叫端持有房鎖，同步）：只做快照與檢查，AI 呼叫交給房鎖外的背景 task。"""
        st = self.settings
        if (user is None or self.ai is None or not _recap_flags(st) or not self.exp_ai_of(room)
                or ai_recap.KIND not in self.ai.timeouts or not isinstance(recap, dict) or recap.get("source") != "rule"):
            return
        game = room.game
        p = (getattr(game, "players", None) or {}).get(user)
        visit = getattr(p, "visit_id", None)
        if p is None or not visit or (user, visit) in self._recap_asked:
            return
        group = getattr(game, "recap_group", None)
        if group is not None and group(user) == "control":            # 對照組只用規則句，不呼叫
            return
        req = ai_recap.build_request(recap, list(p.events_mem), game.pack, user=user, visit_id=visit)
        if req is None:                                               # 沒有可用事實：不呼叫、不扣額度
            return
        self._remember(self._recap_asked, (user, visit), True)
        if (self._ai_pending() >= st.ai_queue_max or self._ai_pending(room) >= st.ai_room_pending_max
                or self.ai_queue_depth()[0] >= st.ai_concurrency):   # 不排隊：規則回顧已在畫面上，晚到的改寫沒有用
            self._recap_reject(room, "queue_full")
            return
        task = asyncio.create_task(self._recap_job(room, game, user, req))
        self._recap_tasks[task] = room
        self.ai_tasks.add(task)
        task.add_done_callback(self.ai_tasks.discard)
        task.add_done_callback(self._recap_done)

    def _recap_done(self, task: asyncio.Task) -> None:
        """回顧結束：讓出 ai_concurrency 的位子，排隊中的 AI 請求接著開始。"""
        self._recap_tasks.pop(task, None)
        self._ai_finish_queue()

    def _take_private_call(self, user: str, visit: str) -> Optional[str]:
        """一次私人 AI 嘗試（含重試）：每趟上限 → 本人額度 → 全站額度。可以 → None；否則 reject_reason。"""
        key = (user, visit)
        if self._private_calls.get(key, 0) >= self.settings.exp_private_calls_per_visit:
            return "budget_visit"
        b = self.ai_budget
        if b.user is not None and b.user.retry_after(user) > 0:
            b.denied += 1
            return "budget_user"
        if not b.allow(user):
            return "budget_global"
        self._remember(self._private_calls, key, self._private_calls.get(key, 0) + 1)
        return None

    async def _recap_job(self, room: Room, game: BaseGame, user: str, req) -> None:
        """房鎖外：build_request 的請求 → produce（AIRunner：5 秒、3 次；每次嘗試扣額度）→ on_recap_result。"""
        _actor.set(None)
        why = self._take_private_call(user, req.visit_id)
        if why is not None:
            self._recap_reject(room, why)
            return
        stop: list[str] = []
        hub = self

        class _Runner:                                                # 每次重試先扣額度，不夠就放棄
            async def run(self, kind, data):
                async def on_retry(attempt: int) -> None:
                    w = hub._take_private_call(user, req.visit_id)
                    if w is not None:
                        stop.append(w)
                        raise AIUnavailable(w)
                return await hub.ai.run(kind, data, on_retry=on_retry)

        result, why = await ai_recap.produce(_Runner(), req)
        if result is None:
            self._recap_reject(room, stop[0] if stop else (why or "timeout"))
            return
        out = await self.on_recap_result(room.code, user, result, req.templates(), visit_id=req.visit_id, game=game)
        if out is None:
            self._recap_reject(room, "late")
        elif not out.get("adopted"):
            self._recap_reject(room, out.get("reject_reason") or "validation")
        elif room.session_id is not None:
            self.db.submit_event(room.session_id, None, "AI_RESULT",
                                 {"kind": ai_recap.KIND, "reject_reason": None, "adopted": True})

    async def on_recap_result(self, room_code: str, user: str, result: Optional[dict], templates: dict,
                              visit_id: Optional[str] = None, game=None) -> Optional[dict]:
        """exp_recap 結果回呼（AC-JNY-08）：房鎖內交給 lab-engine 的 port_recap_result（已展示、未遲到、合法、
        非 control、每趟一次）。房間、本人、同一局或同一趟（visit_id）已不在 → None（丟棄）。
        採用 → 只送本人 EXP_RECAP；dispatch 之後照一般流程存檔。"""
        room = self.lobby.rooms.get(room_code)
        g = getattr(room, "game", None)
        fn = getattr(g, "port_recap_result", None)
        if fn is None or self.lobby.room_of(user) is not room or (game is not None and g is not game):
            return None
        async with self._room_lock(room):
            if room.game is not g or self.lobby.room_of(user) is not room:
                return None
            p = (getattr(g, "players", None) or {}).get(user)
            if visit_id is not None and getattr(p, "visit_id", None) != visit_id:
                return None
            out = fn(user, result, templates)
            if out.get("adopted") and out.get("recap") is not None and p is not None:
                await self.dispatch(room, [Outbound(to_user(user), server_message(
                    "EXP_RECAP", {"visit_id": p.visit_id, "recap": out["recap"]}))])
            return out

    @staticmethod
    def _port_teach_check(room: Room, user: str, pl):
        fn = getattr(room.game, "port_teach_check", None)
        if fn is None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no apprentice check here")
        return fn(user, pl.action, pl.choice_id)

    async def _port_choice(self, conn: Connection, msg) -> None:
        """EXP_PORT_CHOICE：只在港口；改本人存檔的卡（accept → chosen、decline → declined＋記拒絕）。冪等。"""
        user, pl = conn.user, msg.payload
        if not self.settings.port_cards:
            raise ProtocolError(ErrorCode.WRONG_STEP, "port cards are off")
        if self.lobby.room_of(user) is not None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "port choices are made in the harbor")
        async with self.user_lock(user):
            for s in await self.db.list_expedition_saves(user):
                c = port_state(s["state"])["card"]
                if c is None or c["card_id"] != pl.card_id:
                    continue
                new = copy.deepcopy(s["state"])
                eai = new.setdefault("eai_v1", {"v": 1})
                if port_mod.apply_choice(eai, pl.card_id, pl.action):      # lab-engine 的純函式：不是 offered 就不改
                    await self.db.save_expedition(user, s["pack_id"], new)
                state = port_state(new)["card"]["state"]
                await conn.send(result(msg.req_id, {"card_id": pl.card_id, "state": state}))
                return
        raise ProtocolError(ErrorCode.WRONG_STEP, "no such port card")

    async def _harbor(self, conn: Connection, msg) -> None:
        """港口裡的船（protocol §4.4）：在場次中的人沒有船；BOAT_MOVE 不回覆，避免來回流量。"""
        user = conn.user
        if msg.type == "HARBOR_ENTER":
            if self.lobby.room_of(user) is not None:
                raise ProtocolError(ErrorCode.WRONG_STEP, "in a room")
            snapshot, out = self.harbor.enter(user)
            await conn.send(result(msg.req_id, snapshot))
            await self._harbor_out(out)
            await self._send_port_cards(conn)                          # W5-1：寬限期滿離島的卡由存檔補送
        elif msg.type == "HARBOR_LEAVE":
            await self._harbor_out(self.harbor.leave(user))
            if msg.req_id is not None:
                await conn.send(result(msg.req_id, {}))
        else:
            p = msg.payload
            if self.harbor.move(user, p.x, p.z, p.heading):
                self._harbor_flusher_start()

    async def _rejoin(self, conn: Connection, room: Room, req_id, pos_batch: bool = False) -> None:
        """已經在這一房又送 JOIN_ROOM（例如重連後重送）：不回 ALREADY_IN_ROOM、不清存檔、不改名單；
        回同樣的 RESULT，再推目前的快照（同重連：探險 EXP_WORLD → EXP_LAB → EXP_STATE；其他模式 SESSION_SYNC
        或大廳的 LOBBY_STATUS）。"""
        user = conn.user
        await conn.send(result(req_id, {"room": {"code": room.code, "teams": room.teams,
                                                 "capacity": room.capacity, "mode": room.mode}}))
        if room.game is not None:
            async with self._room_lock(room):
                self._set_pos_batch(room, user, pos_batch)             # W5m：這次的宣告為準
                again = getattr(room.game, "resync", room.game.on_reconnect)   # 探險：只重送快照，不當成又一次重連
                await self.dispatch(room, again(user))
        else:
            await conn.send(self.lobby._status(room).message)

    def _rooms_key(self) -> tuple:
        """LIST_ROOMS 清單上看得到的每個欄位（Lobby.list_rooms 加 exp_ai）。50 房約 8 µs，重建＋編碼約 70 µs。"""
        packs = self.lobby.packs
        return tuple((r.code, r.mode, r.pack_id, packs[r.pack_id].title, len(r.teams["A"]) + len(r.teams["B"]),
                      r.capacity, r.status, r.game.step if r.game else None, self.exp_ai_of(r))
                     for r in self.lobby.rooms.values())

    def _rooms_text(self) -> str:
        """W5.15：LIST_ROOMS 的房間清單（JSON 文字）只在清單上看得到的欄位變了才重建、重編（QA W5.14：50 房時佔 3.7–6.4 %
        CPU）。每次比一次鍵，所以不論大廳是哪條路徑改的（建房、加入、離開、開始、步驟、設定、結束、斷線離房）都不會送出舊清單。
        清單沒有依使用者不同的部分。"""
        key = self._rooms_key()
        if key != self._rooms_cache[0]:
            rooms = self.lobby.list_rooms()
            for r in rooms:                                      # §5：新版 Server 一律帶 exp_ai
                r["exp_ai"] = self.exp_ai_of(self.lobby.rooms.get(r["code"]))
            self._rooms_cache = (key, json.dumps(rooms, ensure_ascii=False, separators=(",", ":"), default=str))
        return self._rooms_cache[1]

    async def _lobby(self, conn: Connection, msg) -> None:
        user = conn.user
        if msg.type == "LIST_ROOMS":
            # 與 conn.send(result(...)) 同樣的文字（encode 的格式）；清單部分快取（_rooms_text），req_id 每則各自的
            conn.replied = msg.req_id
            await conn.send_text(f'{{"type":"RESULT","req_id":{json.dumps(msg.req_id)},'
                                 f'"payload":{{"rooms":{self._rooms_text()}}}}}')
        elif msg.type == "CREATE_ROOM":
            p = msg.payload
            if p.mode == "daily":
                await self._prepare(user, p.pack_id)
            # §5：只有探險、Client 宣告 exp_ai_v1、開關開啟、主題包有 P0 活動時才是擴充房；其他模式忽略旗標
            self._setup["exp_ai"] = int(p.mode == "expedition" and p.exp_ai_v1 and self.settings.exp_ai_enabled
                                        and self.pack_supports_lab(self.packs.get(p.pack_id)))
            try:
                room, out = self.lobby.create_room(user, p)
            finally:
                self._setup = {}
            await self._harbor_out(self.harbor.leave(user))     # 進入場次就離開港口
            if room.status == "PLAYING":
                start = {"concept_ids": room.concept_ids, "mode": room.mode}
                tf = self._typing_free(room)                            # G08 D：只進開局紀錄，不送玩家
                if tf is not None:
                    start["typing_free"] = tf
                self._set_session(room, await self.db.create_session(room.code, room.pack_id, start, [(user, "A")]))
            await conn.send(result(msg.req_id, {"code": room.code, "exp_ai": self.exp_ai_of(room)}))
            await self.dispatch(room, out)
            if room.mode == "expedition":
                await self._expedition_join(room, user, p.fresh, p.pos_batch_v1)
        elif msg.type == "JOIN_ROOM":
            # §5：版本檢查早於入房、離開港口與 fresh 清檔
            target = self.lobby.rooms.get(msg.payload.code.strip().upper()) or self.lobby.rooms.get(msg.payload.code)
            if self.exp_ai_of(target) and not msg.payload.exp_ai_v1:
                raise ProtocolError(ErrorCode.CLIENT_OUTDATED, f"this island requires {EXP_AI_FEATURE}")
            if target is not None and self.lobby.room_of(user) is target:
                await self._rejoin(conn, target, msg.req_id, msg.payload.pos_batch_v1)   # protocol §2：同一房再加入一次 → 目前的快照
                return
            room, out = self.lobby.join_room(user, msg.payload)
            await self._harbor_out(self.harbor.leave(user))
            await conn.send(result(msg.req_id, {"room": {"code": room.code, "teams": room.teams,
                                                        "capacity": room.capacity, "mode": room.mode}}))
            await self.dispatch(room, out)
            if room.mode == "expedition":
                await self._expedition_join(room, user, msg.payload.fresh, msg.payload.pos_batch_v1)
        elif msg.type == "LEAVE_ROOM":
            left = self.lobby.room_of(user)
            await self.leave(user)
            await conn.send(result(msg.req_id, {}))
            if left is not None and left.mode == "expedition":
                await self._send_port_cards(conn, [left.pack_id], left.game)      # W5-1：卡在存檔裡，離房後由 Hub 送
        elif msg.type == "START_GAME":
            room = self.lobby.room_of(user)
            out = self.lobby.start_game(user)
            self._set_session(room, await self.db.create_session(
                room.code, room.pack_id, {"concept_ids": room.concept_ids, "mode": room.mode, "team_size": room.team_size},
                [(u, t) for t, ms in room.teams.items() for u in ms]))
            await conn.send(result(msg.req_id, {}))
            await self.dispatch(room, out)
            self._start_ticker(room)


def assign_trial(registry: dict, users) -> dict:
    """W5-7 分組規則（protocol「固定分組」）。users：本場次依序登島過的人。
    全部屬於同一支登錄隊伍 → 該隊；有人未登錄 → registered false；有人屬於不同隊伍 → mixed true。
    未登錄或混隊一律 template；team_key／team_size 取第一位登錄者的隊伍（沒有就 null）。"""
    teams = [registry.get(u) for u in users]
    known = [t for t in teams if t is not None]
    if not known:
        return dict(TRIAL_DEFAULT)
    first = known[0]
    mixed = any(t.team_key != first.team_key for t in known)
    registered = all(t is not None for t in teams)
    arm = first.dialogue_arm if registered and not mixed else "template"
    return {"team_key": first.team_key, "dialogue_arm": arm, "registered": registered, "mixed": mixed,
            "team_size": first.team_size}


def ai_group(trial: dict, registry: bool) -> Optional[str]:
    """lab-engine 讀的 learning_ctx[user]["ai_group"]：有試玩登錄表時 dialogue_arm ai → "ai"、template → "control"
    （未登錄、混隊都是 control）；沒有登錄表（不是試玩）→ None，不分組、不擋 AI。"""
    if not registry:
        return None
    return "ai" if trial.get("dialogue_arm") == "ai" else "control"


TRIAL_DEFAULT = {"team_key": None, "dialogue_arm": "template", "registered": False, "mixed": False, "team_size": None}


COALESCED_INBOUND = frozenset({"EXP_MOVE"})     # protocol §3：只看最新位置的訊息，排隊中連續多則只處理最後一則
INBOX_MAX = 512             # 一條連線排隊中的訊息上限（合併後）；超過的視同被限流丟掉


def _coalescable(raw) -> bool:
    return isinstance(raw, dict) and raw.get("type") in COALESCED_INBOUND


class Inbox:
    """每條連線的收件佇列（protocol §3「訊息頻率」）：讀取與處理分開，Server 忙的時候訊息先在這裡排隊。

    佇列尾端是移動、新進來的也是移動 → 取代尾端那一則（只留最新的位置，被取代的不回覆、不計入限流）。
    其他訊息照收到的順序處理：移動與其他訊息的先後不變，所以其他訊息最多只等前面的一則移動。"""

    def __init__(self, maxlen: int = INBOX_MAX) -> None:
        self.items: collections.deque = collections.deque()
        self.maxlen = maxlen
        self.skipped = 0
        self.closed = False
        self._ready = asyncio.Event()

    def put(self, raw) -> bool:
        """放進佇列；佇列滿了回 False（呼叫端當作被限流丟掉）。"""
        if self.items and _coalescable(raw) and _coalescable(self.items[-1]) \
                and self.items[-1].get("type") == raw.get("type"):
            self.items[-1] = raw
            self.skipped += 1
            return True
        if len(self.items) >= self.maxlen:
            return False
        self.items.append(raw)
        self._ready.set()
        return True

    def close(self) -> None:
        self.closed = True
        self._ready.set()

    async def get(self):
        """下一則；佇列空了且已關閉回 None。"""
        while not self.items:
            if self.closed:
                return None
            self._ready.clear()
            await self._ready.wait()
        return self.items.popleft()


async def pump(hub: "Hub", conn: Connection, receive: Callable[[], Awaitable[str]], close: Callable[[int], Awaitable]) -> None:
    """一條已認證連線的收發迴圈：一個 task 讀、一個 task 依序處理（protocol §3）。
    讀到斷線後，已收到的訊息照樣處理完才結束。"""
    inbox = Inbox()

    async def flood_close() -> None:
        if not inbox.closed:
            inbox.close()
            inbox.items.clear()
            with contextlib.suppress(Exception):
                await close(1008)

    async def process() -> None:
        while (raw := await inbox.get()) is not None:
            await hub.handle(conn, raw)
            if conn.flooding:                            # 60 秒內丟了 WS_DROP_LIMIT 則以上：斷線
                await flood_close()
                return

    worker = asyncio.create_task(process())
    try:
        while not inbox.closed:
            text = await receive()
            try:
                raw = _decode(text)
            except ValueError as exc:
                await conn.send(error(None, ErrorCode.INVALID_MESSAGE, str(exc)))
                continue
            if not inbox.put(raw):                           # 處理不完還一直送：視同限流丟掉
                conn.drop()
                req_id = raw.get("req_id") if isinstance(raw, dict) else None
                if isinstance(req_id, int):
                    await conn.send(error(req_id, ErrorCode.RATE_LIMITED, "too many messages"))
                if conn.flooding:
                    await flood_close()
                    break
    except (WebSocketDisconnect, RuntimeError, KeyError):   # 斷線、連線已關閉，或收到二進位訊框
        pass
    finally:
        inbox.close()
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            worker.cancel()
            raise


async def serve(hub: "Hub", conn: Connection, receive: Callable[[], Awaitable[str]],
                close: Callable[[int], Awaitable]) -> None:
    """已認證連線的其餘生命週期：收發（pump），結束後做離線清理（離港、斷線寬限）。

    清理放在自己的 task、用 shield 等：連線任務在斷線後被取消（Starlette TestClient 關閉時、Server 關閉時；
    anyio 的取消會在每個 await 重送）也不會把清理砍在一半，留下幽靈船或沒有寬限的玩家。"""
    try:
        await pump(hub, conn, receive, close)
    finally:
        cleanup = asyncio.ensure_future(hub.on_disconnected(conn))
        hub.cleanup_tasks.add(cleanup)
        cleanup.add_done_callback(hub.cleanup_tasks.discard)
        await asyncio.shield(cleanup)


def _decode(text: str):
    """一則 WebSocket 訊息：超過 MAX_FRAME_BYTES 或不是 JSON 就拒絕（protocol §1）。"""
    if len(text) > MAX_FRAME_BYTES or len(text.encode("utf-8")) > MAX_FRAME_BYTES:
        raise ValueError("message too large")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid JSON") from exc


def _recap_flags(settings: Settings) -> bool:
    """W5-16：exp_recap 只在 exp_ai_enabled 與 port_cards 都開時註冊（P1，預設關；AC-AI-09 的 P0 清單不變）。"""
    return bool(settings.exp_ai_enabled and settings.port_cards)


def _make_ai(settings: Settings) -> Optional[AIRunner]:
    p1 = _recap_flags(settings)
    if settings.ai == "fake":
        from .ai.fake import FakeAI
        return AIRunner(FakeAI(responses={ai_recap.KIND: ai_recap.fake_output} if p1 else None))
    if settings.ai == "claude":
        import anthropic

        from .ai.claude import ClaudeAI
        extra = {"schemas": P1_SCHEMAS, "effort": {ai_recap.KIND: ai_recap.EFFORT}} if p1 else {}   # 只在旗標開時
        return AIRunner(ClaudeAI(anthropic.AsyncAnthropic(max_retries=0), settings.ai_model, **extra))
    return None


def create_app(settings: Optional[Settings] = None, ai_backend: Optional[AIBackend] = None,
               clock: Optional[Callable[[], datetime]] = None) -> FastAPI:
    settings = settings or get_settings()
    hub = Hub(settings, ai_backend, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await hub.db.init()
        await hub.start_maintenance()
        hub.gc_watch.install()
        freeze_static_heap()
        try:
            yield
        finally:
            hub.gc_watch.remove()
            thaw_static_heap()
        await hub.shutdown()

    app = FastAPI(title="Feynruta", lifespan=lifespan)
    app.state.hub = hub

    app.add_middleware(BodyLimit, limit=MAX_BODY_BYTES)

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

    @app.get("/debug/stats")
    async def debug_stats(authorization: Optional[str] = Header(default=None)):
        """SPEC-EXP-SYNC §11.4：FEYNRUTA_STATS_TOKEN 沒設 → 404；Bearer 不對 → 401。"""
        require_stats_token(authorization)
        running, queued = hub.ai_queue_depth()
        return {"room_lock_wait_ms": _pcts(hub.lock_wait_ms), "tx_ms": _pcts(hub.db.tx_ms),
                "ai_queue": {"running": running, "queued": queued},
                "reject_reason": dict(hub.stats.reject_reason), "storage_retry": hub.stats.storage_retry,
                "reports": {"queued": len(hub._reports), "dropped": hub.stats.reports_dropped},
                "events": _event_stats(hub), "learning_history": _history_stats(hub), "wal": _wal_stats(hub.db),
                "gc": hub.gc_watch.stats()}

    def require_stats_token(authorization: Optional[str]) -> None:
        """營運端（含教材報告）的授權：FEYNRUTA_STATS_TOKEN 沒設 → 404；Bearer 不對（含玩家的登入 token）→ 401。"""
        token = settings.stats_token
        if not token:
            raise ApiError(404, ErrorCode.INVALID_MESSAGE, "not found")
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
            raise ApiError(401, ErrorCode.UNAUTHORIZED)

    @app.get("/sessions/{session_id}/boss_report")
    async def session_boss_report(session_id: int, authorization: Optional[str] = Header(default=None)):
        """W5 G08（SPEC-EXP-LEARN §7.8）：教材報告的關主作答方式統計。只有彙總數字，沒有玩家名稱、沒有作答文字。
        typing_free 取自開局紀錄；形狀不對 → null（未知），報告照常。"""
        require_stats_token(authorization)
        start = await hub.db.session_start(session_id)
        if start is None:
            raise ApiError(404, ErrorCode.ROOM_NOT_FOUND)
        try:
            tf = json.loads(start["settings_json"] or "{}").get("typing_free")
        except (ValueError, AttributeError):
            tf = None
        events = [row_to_event(r) for r in await hub.db.session_evidence(session_id)]
        try:
            report = boss_round_report(events, typing_free=tf)
        except ValueError:
            log.warning("session %s: typing_free in the start record is malformed; reported as unknown", session_id)
            report = boss_round_report(events, typing_free=None)
        return {"session_id": session_id, "pack_id": start["pack_id"], "report": report}

    def history_reader(authorization: Optional[str], route: str) -> str:
        """讀個人歷程的 GET：先驗身分，再依帳號（不依 IP：一班共用一個 IP）、每個路由各自限次（history_reads_per_min）。"""
        user = current_user(authorization)
        too_many(hub.history_reads, f"{route}:{user}")
        return user

    @app.get("/me/history")
    async def me_history(authorization: Optional[str] = Header(default=None)):
        return await learning.history(hub.db, history_reader(authorization, "history"))

    @app.get("/me/profile")
    async def me_profile(authorization: Optional[str] = Header(default=None)):
        return await learning.profile(hub.db, history_reader(authorization, "profile"), hub.clock(), packs=hub.packs)

    @app.get("/me/review")
    async def me_review(authorization: Optional[str] = Header(default=None)):
        return await learning.review(hub.db, history_reader(authorization, "review"), hub.clock())

    @app.get("/sessions/{session_id}/replay")
    async def session_replay(session_id: int, authorization: Optional[str] = Header(default=None)):
        user = history_reader(authorization, "replay")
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
        conn = Connection(ws, user, settings.ws_msgs_per_sec, clock=hub.mono_clock)
        await conn.send(result(req_id, hub.auth_payload(user)))
        await hub.on_authenticated(conn)
        await serve(hub, conn, ws.receive_text, lambda code: ws.close(code=code))

    return app


app = create_app()
