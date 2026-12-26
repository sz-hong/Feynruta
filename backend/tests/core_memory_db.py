"""G01 W4 AC-EXT-07b：記憶體測試替身，放在 Database 介面後面（P1 可替換儲存）。

只用 Python 的 dict 存資料，不用 SQLite：交易是「複製一份 → 依序套用 → 成功才換上」，失敗就丟掉複本。
語意對齊 backend/store/db.py：guard 命中 → Duplicate、require 命中 → Conflict、提交前失敗 → StorageError，
都不留下任何寫入。另有 inject_lost_notice()：資料已提交但呼叫端收到 StorageError（AC-SYNC-17）。

只實作 Hub 與實驗路徑用得到的方法；不解讀 SQL：UnitOfWork 的 execute／guard／require 直接拋 NotImplementedError，
依賴原始 SQL 的路徑（learning service 的錯題本更新等）一眼可見。沒實作的公開方法一律 AttributeError。"""
from __future__ import annotations

import asyncio
import collections
import copy
import json
import time
from datetime import datetime
from typing import Any, Callable, Optional

from backend.store.db import (PARTICIPATION_VERBS, RESULT_MAX_BYTES, Conflict, Duplicate, StorageError,
                              UnitOfWork, _in_tx, npc_partition)


def _json(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))      # 與 SQLite 存取後的值一致


class _State:
    def __init__(self) -> None:
        self.sessions: dict[int, dict] = {}
        self.members: dict[int, dict[str, str]] = {}
        self.events: dict[int, list[dict]] = collections.defaultdict(list)
        self.lab_actions: dict[tuple, dict] = {}
        self.saves: dict[tuple[str, str], dict] = {}
        self.xp: list[dict] = []
        self.evidence: dict[tuple[str, str], dict] = {}
        self.replays: dict[int, dict] = {}
        self.results: list[dict] = []
        self.next_sid = 1


class MemoryUnitOfWork:
    """與 UnitOfWork 同名的建構器；每個建構器記下一個「套用到 _State」的函式。"""

    def __init__(self, db: "MemoryDatabase") -> None:
        self._db = db
        self.steps: list[Callable[[_State], None]] = []
        self.ops: list[tuple[str, str, tuple]] = []     # 只放 add_evidence 的語句（EvidenceRecorder 用來更新彙總快取）

    def execute(self, sql: str, params: tuple | list = ()) -> None:
        raise NotImplementedError("memory store does not run raw SQL: " + sql.split("(")[0].strip())

    guard = require = execute

    def save_expedition(self, username: str, pack_id: str, state: dict) -> None:
        state = _json(state)
        self.steps.append(lambda s: s.saves.__setitem__((username, pack_id), state))

    def delete_expedition_save(self, username: str, pack_id: str) -> None:
        self.steps.append(lambda s: s.saves.pop((username, pack_id), None))

    def add_xp(self, username: str, session_id: int | None, amount: int, reason_code: str) -> None:
        row = {"username": username, "session_id": session_id, "amount": amount, "reason_code": reason_code,
               "ts": self._db.clock()}
        self.steps.append(lambda s: s.xp.append(row))

    def log_event(self, session_id: int, username: str | None, type: str, payload: dict) -> None:
        payload = _json(payload)
        self.steps.append(lambda s: s.events[session_id].append(
            {"seq": len(s.events[session_id]) + 1, "username": username, "type": type, "payload": payload}))

    def record_lab_action(self, session_id: int, username: str, action_id: str, lab_id: str, action: str,
                          payload_hash: str, result: dict) -> None:
        if len(json.dumps(result, separators=(",", ":"), default=str).encode("utf-8")) > RESULT_MAX_BYTES:
            raise ValueError("result_json exceeds 8 KB")
        row = {"lab_id": lab_id, "action": action, "payload_hash": payload_hash, "result": _json(result),
               "created_at": self._db.clock()}
        key = (session_id, username, action_id)

        def step(s: _State) -> None:
            if key in s.lab_actions:
                raise Duplicate("INSERT INTO exp_lab_actions")
            s.lab_actions[key] = row
        self.steps.append(step)

    def save_session_result(self, session_id: int, username: str, mode: str, report: dict, stars: int, xp: int,
                            ended_at: datetime, visit_id: str = "") -> None:
        """visit_id 非空時同一趟第二次 → Duplicate（與 SQLite 的 guard 相同）。"""
        row = {"session_id": session_id, "username": username, "mode": mode, "report": _json(report),
               "stars": stars, "xp": xp, "ended_at": ended_at.isoformat(), "visit_id": visit_id}

        def step(s: _State) -> None:
            if visit_id and any(r["session_id"] == session_id and r["username"] == username
                                and r["visit_id"] == visit_id for r in s.results):
                raise Duplicate("INSERT INTO session_results")
            s.results.append(row)
        self.steps.append(step)

    def add_evidence(self, row: dict) -> None:
        probe = UnitOfWork(self._db)                  # 同一套欄位檢查，並拿到 EvidenceRecorder 要的語句
        probe.add_evidence(row)
        if not probe.ops:                             # 列數超限時略過的參與類動詞
            return
        self.ops.append(probe.ops[-1])
        key, stored = (row["username"], row["event_id"]), _json(row)

        def step(s: _State) -> None:
            if key in s.evidence:
                raise Duplicate("INSERT INTO expedition_evidence")
            s.evidence[key] = stored
        self.steps.append(step)


class _MemoryTransaction:
    def __init__(self, db: "MemoryDatabase") -> None:
        self._db = db

    async def __aenter__(self) -> MemoryUnitOfWork:
        if _in_tx.get():
            raise RuntimeError("nested transaction")
        self._token = _in_tx.set(True)
        self._tx = MemoryUnitOfWork(self._db)
        return self._tx

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        _in_tx.reset(self._token)
        if exc_type is None:
            t0 = time.perf_counter()
            try:
                self._db._commit_steps(self._tx.steps)
            finally:
                self._db.tx_ms.append((time.perf_counter() - t0) * 1000)
        return False


class MemoryDatabase:
    path = ":memory-double:"
    evidence_capped = False
    PARTICIPATION_VERBS = PARTICIPATION_VERBS

    def __init__(self, clock: Optional[Callable[[], float]] = None) -> None:
        self.clock = clock or time.time
        self._s = _State()
        self._fault = 0
        self._lost = 0
        self.tx_ms: collections.deque = collections.deque(maxlen=1000)
        self.events_dropped = 0
        self.event_batches = 0
        self.event_queue_max = 10_000

    # ---- 注入（與 Database 同名）
    def inject_fault(self, count: int = 1) -> None:
        self._fault += count

    def inject_lost_notice(self, count: int = 1) -> None:
        self._lost += count

    def transaction(self) -> _MemoryTransaction:
        return _MemoryTransaction(self)

    def transaction_uow(self) -> MemoryUnitOfWork:
        return MemoryUnitOfWork(self)

    def _commit_steps(self, steps: list) -> None:
        work = copy.deepcopy(self._s)
        for step in steps:
            step(work)                                # Duplicate／Conflict 照拋，複本丟掉
        if self._fault > 0:
            self._fault -= 1
            raise StorageError("injected storage fault")
        self._s = work
        if self._lost > 0:
            self._lost -= 1
            raise StorageError("injected: commit notice lost")

    def _write(self, fn) -> Any:
        """非交易的單筆寫入：同樣先寫複本再換上。"""
        work = copy.deepcopy(self._s)
        out = fn(work)
        self._s = work
        return out

    # ---- 生命週期
    async def init(self) -> None:
        return None

    async def close(self) -> None:
        return None

    def storage_low(self, min_free_mb: float) -> bool:
        return False

    async def purge(self, now: Optional[float] = None, **kw) -> dict:
        return {}

    # ---- events（記憶體沒有佇列：submit 直接寫）
    def submit_event(self, session_id: int, username: str | None, type: str, payload: dict) -> bool:
        ev = self._s.events[session_id]
        ev.append({"seq": len(ev) + 1, "username": username, "type": type, "payload": _json(payload)})
        return True

    @property
    def events_queued(self) -> int:
        return 0

    async def flush_events(self, timeout: Optional[float] = None) -> bool:
        return True

    async def log_event(self, session_id: int, username: str | None, type: str, payload: dict) -> None:
        self.submit_event(session_id, username, type, payload)

    async def events(self, session_id: int) -> list[dict]:
        return copy.deepcopy(self._s.events.get(session_id, []))

    # ---- 場次
    async def create_session(self, room_code: str, pack_id: str, settings: dict,
                             members: list[tuple[str, str]]) -> int:
        def fn(s: _State) -> int:
            sid = s.next_sid
            s.next_sid += 1
            s.sessions[sid] = {"room_code": room_code, "pack_id": pack_id, "settings": _json(settings)}
            s.members[sid] = {u: t for u, t in members}
            return sid
        return self._write(fn)

    async def add_session_member(self, session_id: int, username: str, team: str = "A") -> None:
        self._write(lambda s: s.members.setdefault(session_id, {}).setdefault(username, team))

    async def set_session_trial(self, session_id: int, trial: dict) -> None:
        self._write(lambda s: s.__dict__.setdefault("trials", {}).__setitem__(session_id, dict(trial)))

    async def get_session_trial(self, session_id: int):
        t = self._s.__dict__.get("trials", {}).get(session_id)
        return dict(t) if t is not None else None

    async def session_members(self, session_id: int) -> dict[str, str]:
        return dict(self._s.members.get(session_id, {}))

    async def end_session(self, session_id: int, reason: str) -> None:
        self._write(lambda s: s.sessions.get(session_id, {}).update(ended_at=self.clock(), end_reason=reason))

    async def save_replay(self, session_id: int, replay: dict) -> None:
        self._write(lambda s: s.replays.__setitem__(session_id, _json(replay)))

    async def replay(self, session_id: int) -> dict | None:
        return copy.deepcopy(self._s.replays.get(session_id))

    # ---- 經驗值
    async def add_xp(self, username: str, session_id: int | None, amount: int, reason_code: str) -> None:
        tx = MemoryUnitOfWork(self)
        tx.add_xp(username, session_id, amount, reason_code)
        self._write(lambda s: tx.steps[0](s))

    async def total_xp(self, username: str) -> int:
        return sum(r["amount"] for r in self._s.xp if r["username"] == username)

    async def xp_by_reason(self, username: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self._s.xp:
            if r["username"] == username:
                out[r["reason_code"]] = out.get(r["reason_code"], 0) + r["amount"]
        return out

    # ---- 實驗
    async def get_lab_action(self, session_id: int, username: str, action_id: str) -> Optional[dict]:
        row = self._s.lab_actions.get((session_id, username, action_id))
        return copy.deepcopy(row)

    async def evidence(self, username: str) -> list[dict]:
        return self.evidence_sync(username)

    def evidence_sync(self, username: str) -> list[dict]:
        rows = [copy.deepcopy(r) for (u, _), r in self._s.evidence.items() if u == username]
        return sorted(rows, key=lambda r: (r["occurred_at"], r["event_id"]))

    # ---- 存檔
    async def get_expedition_save(self, username: str, pack_id: str) -> dict | None:
        return copy.deepcopy(self._s.saves.get((username, pack_id)))

    async def save_expedition(self, username: str, pack_id: str, state: dict) -> None:
        state = _json(state)
        self._write(lambda s: s.saves.__setitem__((username, pack_id), state))

    async def npc_memory(self, username: str, source_pack_id: str) -> dict | None:
        return npc_partition(await self.get_expedition_save(username, source_pack_id), source_pack_id)

    async def list_expedition_saves(self, username: str) -> list[dict]:
        return [{"pack_id": p, "state": copy.deepcopy(st), "updated_at": None}
                for (u, p), st in self._s.saves.items() if u == username]

    async def delete_expedition_save(self, username: str, pack_id: str) -> None:
        self._write(lambda s: s.saves.pop((username, pack_id), None))

    # ---- 學習資料（實驗路徑只讀；記憶體替身裡永遠是空的）
    async def lessons(self, username: str) -> list[dict]:
        return []

    async def unresolved_lessons(self, username: str) -> list[dict]:
        return []

    async def lesson_attempts(self, lesson_id: int) -> list[dict]:
        return []

    async def mastery_list(self, username: str) -> list[dict]:
        return []

    async def stages(self, username: str) -> list[dict]:
        return []

    async def badges(self, username: str) -> dict[str, str]:
        return {}

    async def history(self, username: str) -> list[dict]:
        return []

    async def reports(self, username: str) -> list[dict]:
        rows = sorted((r for r in self._s.results if r["username"] == username),
                      key=lambda r: (r["ended_at"], r["session_id"]))
        return [{**copy.deepcopy(r["report"]), "session_id": r["session_id"], "ended_at": r["ended_at"]} for r in rows]
