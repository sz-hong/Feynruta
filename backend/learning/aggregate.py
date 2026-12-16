"""每位玩家的增量學習彙總（SPEC-EXP-LEARN §6「增量彙總」；ADR-0001 §10；QA DEFECT-6）。

問題：登島（learning ctx）與離島（record_report 的 analysis）每次都讀本人的全部證據、從頭推導旗標，
成本隨歷史線性成長。這裡改成每個 Hub 一份記憶體快取，第一次登島時從資料庫載入一次，之後只在
**交易提交成功後**併入這筆交易寫入的證據列。

正確性（結果與全量重算相同）：
- 原始事實仍是 ``expedition_evidence`` 的列。快取只是它的函數；重新啟動 = 空快取 = 重新載入。
- 只在 commit 之後併入（``LearningHistory.committed``）。交易回滾（StorageError、Duplicate、Conflict）
  時快取不動；Conflict 之後的重讀不需要重讀證據。
- 增量摺疊只在「各趟的事件依時間成塊、不交錯」時成立（SPEC-EVENT §4 的旗標依趟次起點與全序）。
  偵測到不成立（遲到的舊趟結算、同一時刻的起點、(attempt_id, verb) 重複…）就從快取內的原始列重建；
  原始資料本身交錯時退回全量計算（``build_analysis``），一樣精確，只是比較慢。
- 退休清理（purge）刪除舊證據後，Hub 呼叫 ``invalidate()``，下次登島重新載入。

成本：已載入後，登島 O(1)（不讀證據）；``analysis`` 為 O(本趟事件 + 上一趟尾段 + 這個主題包的概念數)，
不隨歷史長度成長。"""
from __future__ import annotations

import asyncio
import sqlite3
import weakref
from collections import OrderedDict
from typing import Iterable, Mapping, Optional

from .analysis import ANALYSIS_MAX_BYTES, assemble_analysis, build_analysis, pack_items, point_order
from .events import (FIRST_VERBS, SCHEMA_VERSION, SETTLE_UNIQUE, SETTLE_VERBS, TRANSFER_VERBS, VERBS, order_key,
                     parse_time, readable, row_to_event)
from .metrics import NON_FIRST_QTYPES, _RULES, _memberships, metrics_from_derived

__all__ = ["LearningHistory", "UserHistory", "EvidenceRecorder"]


class _Violation(Exception):
    """這筆事件不能增量併入（順序或趟次交錯）。"""


def _db_order(e: Mapping) -> tuple:
    """db.evidence 的排序：ORDER BY occurred_at, event_id（文字）。"""
    return (e["occurred_at"], e["event_id"])


def _keys(e: Mapping) -> list[tuple]:
    """readable() 的去重鍵。"""
    keys = [("pk", e.get("event_id"))]
    if e.get("verb") in SETTLE_UNIQUE:
        keys.append(("u", e.get("attempt_id"), e["verb"]))
    return keys


def _supported(e: Mapping) -> bool:
    return e.get("schema_version") == SCHEMA_VERSION and e.get("verb") in VERBS


# ---------------------------------------------------------------- 旗標狀態（events.derive_flags 的增量版）

class _Flags:
    """derive_flags 走到某個前綴時的狀態。parent 給定時為寫入時複製的覆蓋層（不改 parent）。"""

    __slots__ = ("parent", "exposed", "first_seen", "pc_seen", "point_ctx", "visits", "last_visit",
                 "start", "watermark")

    def __init__(self, parent: Optional["_Flags"] = None) -> None:
        self.parent = parent
        self.exposed: dict = {}          # item_id → 最早曝光的 visit_id（結算的 item_id 或 covers_item_ids）
        self.first_seen: set = set()     # 已有首答類動詞的 item_id
        self.pc_seen: set = set()        # (point_id, context_id)，非 AI 結算
        self.point_ctx: dict = {}        # point_id → frozenset(context_id)
        self.visits: set = set()
        if parent is None:
            self.last_visit, self.start, self.watermark = None, None, None
        else:
            self.last_visit, self.start, self.watermark = parent.last_visit, parent.start, parent.watermark

    def _get(self, name: str, key):
        s = self
        while s is not None:
            d = getattr(s, name)
            if key in d:
                return d[key] if isinstance(d, dict) else True
            s = s.parent
        return None

    def fold(self, e: Mapping, items: Mapping) -> dict:
        """併入一筆事件（必須依 order_key 遞增），回傳它的 flags；不成立時拋 _Violation。"""
        key = order_key(e)
        if self.watermark is not None and key <= self.watermark:
            raise _Violation("order")
        v = e["visit_id"]
        t = parse_time(e["occurred_at"])
        if v != self.last_visit:
            if self._get("visits", v):
                raise _Violation("visit interleaved")
            if self.start is not None and t <= self.start:
                raise _Violation("visit start tie")
            self.visits.add(v)
            self.last_visit, self.start = v, t
        if e["verb"] == "visit_started":
            self.start = t                                  # _visit_starts：visit_started 優先
        self.watermark = key
        verb = e["verb"]
        ai = e.get("origin") == "ai"
        f = {"seen_before": False, "independent": False, "is_first": False, "is_transfer": False,
             "transfer_assisted": False, "ai_item": ai}
        if verb in SETTLE_VERBS:
            item = e.get("item_id")
            first_visit = self._get("exposed", item)
            f["seen_before"] = first_visit is not None and first_visit != v
            f["independent"] = not e.get("assistance") and not f["seen_before"]
            if verb in FIRST_VERBS and not self._get("first_seen", item):
                f["is_first"] = True
                self.first_seen.add(item)
            pid, ctx = e.get("point_id"), e.get("context_id")
            if verb in TRANSFER_VERBS and not ai:
                kinds = set((items.get(item) or {}).get("variant_kind") or ())
                others = (self._get("point_ctx", pid) or frozenset()) - {ctx}
                cand = not self._get("pc_seen", (pid, ctx)) and bool(others) and bool(kinds & {"reverse", "control"})
                f["is_transfer"] = cand and f["independent"]
                f["transfer_assisted"] = cand and not f["independent"]
            if not ai:
                self.pc_seen.add((pid, ctx))
                self.point_ctx[pid] = (self._get("point_ctx", pid) or frozenset()) | {ctx}
            self._expose(item, v)
        for c in e.get("covers_item_ids") or ():
            self._expose(c, v)
        return f

    def _expose(self, item, v) -> None:
        if self._get("exposed", item) is None:
            self.exposed[item] = v


# ---------------------------------------------------------------- 下一步的逐重點狀態（metrics.next_step 的增量版）

_EMPTY_POINT = ((), (), False, (), (), False)      # sure_wrong 命中、supported 命中、有首答、參與、獨立答對、有遷移


class _Partition:
    """一個 (pack_id, concept_id) 的事件子序列：next_step 依這個子序列自己推導旗標。"""

    __slots__ = ("flags", "points", "parent")

    def __init__(self, parent: Optional["_Partition"] = None) -> None:
        self.parent = parent
        self.flags = _Flags(parent.flags if parent else None)
        self.points: dict = {}

    def point(self, pid) -> tuple:
        s = self
        while s is not None:
            if pid in s.points:
                return s.points[pid]
            s = s.parent
        return _EMPTY_POINT

    def fold(self, e: Mapping, items: Mapping) -> None:
        f = self.flags.fold(e, items)
        pid = e.get("point_id")
        if not pid or f["ai_item"]:
            return
        sw, sup, has_first, part, oks, has_tr = self.point(pid)
        verb = e["verb"]
        first = (verb in SETTLE_VERBS and verb in FIRST_VERBS and f["is_first"]
                 and e.get("qtype") not in NON_FIRST_QTYPES and f["independent"])
        indep_ok = verb in TRANSFER_VERBS and f["independent"] and e["verdict"] == "ok"
        if indep_ok:                                  # 「之後有獨立答對」：先前的命中都不再成立
            sw, sup = (), ()
            oks = oks + (e["event_id"],)
        if first and e.get("confidence") == 3 and e["verdict"] == "wrong":
            sw = sw + (e["event_id"],)
        if verb in TRANSFER_VERBS and not f["independent"]:
            sup = sup + (e["event_id"],)
        if verb not in SETTLE_VERBS:
            part = part + (e["event_id"],)
        self.points[pid] = (sw, sup, has_first or first, part, oks, has_tr or f["is_transfer"])

    def next_step(self, pts: list[str], due_points: set[str]) -> Optional[dict]:
        for rule in _RULES:
            for pid in pts:
                sw, sup, has_first, part, oks, has_tr = self.point(pid)
                if rule == "next.lesson_due":
                    basis = [] if pid in due_points else None
                elif rule == "next.sure_wrong":
                    basis = list(sw) or None
                elif rule == "next.supported":
                    basis = list(sup) or None
                elif rule == "next.try_yourself":
                    basis = None if has_first else (list(part) or None)
                else:
                    basis = list(oks) if oks and not has_tr else None
                if basis is not None:
                    return {"template_id": rule, "point_id": pid, "basis": basis}
        return None


class _Fold:
    """已封存各趟的摺疊結果：全域旗標（指標用）＋各 (pack, concept) 子序列（下一步用）。"""

    __slots__ = ("flags", "parts", "parent")

    def __init__(self, parent: Optional["_Fold"] = None) -> None:
        self.parent = parent
        self.flags = _Flags(parent.flags if parent else None)
        self.parts: dict = {}

    def part(self, key) -> _Partition:
        p = self.parts.get(key)
        if p is None:
            base = self.parent.part_or_none(key) if self.parent else None
            p = self.parts[key] = _Partition(base)
        return p

    def part_or_none(self, key) -> Optional[_Partition]:
        s = self
        while s is not None:
            if key in s.parts:
                return s.parts[key]
            s = s.parent
        return None

    def fold(self, e: Mapping, items_of) -> dict:
        f = self.flags.fold(e, items_of(e.get("pack_id")))
        self.part((e.get("pack_id"), e.get("concept_id"))).fold(e, items_of(e.get("pack_id")))
        return f


# ---------------------------------------------------------------- 每位玩家

class UserHistory:
    """一位玩家已提交的證據（原始列）＋增量摺疊。由 LearningHistory 建立；遊戲與 record_report 持有同一個物件。"""

    def __init__(self, owner: "LearningHistory", user: str) -> None:
        self._owner = owner
        self.user = user
        self.stats = {"loaded_rows": 0, "folded": 0, "rebuilds": 0, "full_recomputes": 0}
        self._reset([])

    def _reset(self, rows: list[dict]) -> None:
        self.rows: list[dict] = []           # 已提交的事件（row_to_event 後，未去重），依併入順序
        self._keys: dict = {}                 # readable 去重鍵 → visit_id
        self._by_visit: dict[str, list] = {}
        self._unsealed: list[dict] = []       # 尚未併入封存狀態的列
        self._tail: Optional[str] = None      # 最新一趟（最大 order_key 的事件所屬）：不封存
        self._latest = None
        self._dirty = False
        self._raw_only = False                # 原始資料交錯：一律全量計算
        self.reload_needed = False
        self._sealed = _Fold()
        for e in rows:
            self._add(e)

    # ---- 寫入端
    def _add(self, e: dict) -> None:
        self.rows.append(e)
        if not _supported(e):
            return
        for k in _keys(e):
            if k in self._keys:
                self._dirty = True            # (attempt_id, verb) 重複：readable 依 DB 順序取第一筆，重建
            else:
                self._keys[k] = e["visit_id"]
        self._by_visit.setdefault(e["visit_id"], []).append(e)
        self._unsealed.append(e)
        k = order_key(e)
        if self._latest is None or k > self._latest:
            self._latest, self._tail = k, e["visit_id"]

    def events(self) -> list[dict]:
        """與 load_history(db, user) 相同的事件清單（DB 順序、readable 去重）。全量路徑使用。"""
        kept, _ = readable(sorted(self.rows, key=_db_order))
        return kept

    # ---- 封存
    def _items_of(self, pack_id) -> Mapping:
        return self._owner.items_for(pack_id)

    def _rebuild(self) -> None:
        self.stats["rebuilds"] += 1
        evs = self.events()
        fold = _Fold()
        try:
            for e in sorted((e for e in evs if e["visit_id"] != self._tail), key=order_key):
                fold.fold(e, self._items_of)
                self.stats["folded"] += 1
        except _Violation:
            self._raw_only, self._sealed = True, None
        else:
            self._sealed, self._raw_only = fold, False
        self._unsealed = [e for e in evs if e["visit_id"] == self._tail]
        self._dirty = False

    def _sync(self) -> None:
        """把尾段以外、尚未封存的列併入封存狀態。O(新列數)。"""
        if self._dirty or (self._sealed is not None and self._tail is not None
                           and self._sealed.flags._get("visits", self._tail)):
            self._rebuild()
            return
        if self._raw_only:
            self._unsealed = []
            return
        new = [e for e in self._unsealed if e["visit_id"] != self._tail]
        if not new:
            return
        try:
            for e in sorted(new, key=order_key):
                self._sealed.fold(e, self._items_of)
                self.stats["folded"] += 1
        except _Violation:
            self._rebuild()
            return
        self._unsealed = [e for e in self._unsealed if e["visit_id"] == self._tail]

    # ---- 讀取端
    def analysis(self, pack, visit_events: Iterable[Mapping] = (), *, visit_id: Optional[str],
                 due_points: Iterable[tuple[str, str]] = (),
                 max_bytes: Optional[int] = ANALYSIS_MAX_BYTES) -> dict:
        """等於 ``build_analysis(load_history(db, user) + visit_events, items=pack_items(pack),
        point_order=point_order(pack), due_points=due_points, pack_id=pack.pack_id, visit_id=visit_id,
        max_bytes=max_bytes)``，但只處理本趟事件與增量狀態。"""
        visit_events = list(visit_events)
        try:
            return self._incremental(pack, visit_events, visit_id, set(due_points), max_bytes)
        except _Violation:
            self.stats["full_recomputes"] += 1
            return build_analysis(self.events() + visit_events, items=pack_items(pack),
                                  point_order=point_order(pack), due_points=due_points, pack_id=pack.pack_id,
                                  visit_id=visit_id, max_bytes=max_bytes)

    def _incremental(self, pack, visit_events, visit_id, due, max_bytes) -> dict:
        self._sync()
        if self._raw_only or self._sealed is None or not visit_id:
            raise _Violation("raw")
        pid_pack = pack.pack_id
        items = pack_items(pack)
        if items != self._items_of(pid_pack):
            raise _Violation("pack items differ from the cache's pack")
        committed = sorted(self._by_visit.get(visit_id, ()), key=_db_order)
        E, _ = readable(committed + visit_events)
        for e in E:
            if e.get("username") != self.user or e.get("visit_id") != visit_id:
                raise _Violation("foreign event")
            if any(self._keys.get(k, visit_id) != visit_id for k in _keys(e)):
                raise _Violation("key shared with another visit")
        base = _Fold(self._sealed)
        if self._sealed.flags._get("visits", visit_id):
            raise _Violation("visit already sealed")
        if self._tail is not None and self._tail != visit_id:
            tail_events, _ = readable(sorted(self._by_visit.get(self._tail, ()), key=_db_order))
            for e in sorted(tail_events, key=order_key):
                base.fold(e, self._items_of)
        derived = []
        for e in sorted(E, key=order_key):
            f = base.fold(e, lambda p: items if p == pid_pack else self._items_of(p))
            derived.append({**e, "flags": f})
        self.stats["folded"] += len(derived)
        member = _memberships(derived)
        scoped = [e for e in E if e.get("pack_id") == pid_pack]
        kw = {"pack_id": pid_pack, "visit_id": visit_id}

        def next_for(cid, pts, due_pts):
            part = base.part_or_none((pid_pack, cid))
            return (part or _Partition()).next_step(pts, due_pts)

        return assemble_analysis(
            scoped, point_order(pack), due,
            metrics_for=lambda cid=None, pid=None: metrics_from_derived(derived, member, concept_id=cid,
                                                                         point_id=pid, **kw),
            next_for=next_for, max_bytes=max_bytes)


# ---------------------------------------------------------------- Hub 端：快取與交易錄製

class EvidenceRecorder:
    """包住 UnitOfWork：照常轉交所有語句，另外記下真正加進交易的證據語句（add_evidence 可能略過參與類動詞）。"""

    def __init__(self, tx) -> None:
        self._tx = tx
        self.evidence_ops: list[tuple[str, tuple]] = []

    def add_evidence(self, row: dict) -> None:
        n = len(self._tx.ops)
        self._tx.add_evidence(row)
        if len(self._tx.ops) > n:
            _, sql, params = self._tx.ops[-1]
            self.evidence_ops.append((sql, params))

    def __getattr__(self, name):
        return getattr(self._tx, name)


def _mirror_ddl() -> str:
    from backend.store import db as store

    for step in store.M1_STEPS:
        if isinstance(step, str) and "TABLE IF NOT EXISTS expedition_evidence" in step:
            return step
    raise RuntimeError("expedition_evidence DDL not found")


class LearningHistory:
    """每個 Hub 一份。``handle(db, user)`` 回傳 UserHistory（第一次讀 db.evidence，之後不讀）。

    記憶體：最近使用的 max_users 位常駐；被遊戲或報告持有的 UserHistory 透過弱參照仍會收到新提交的列。"""

    def __init__(self, packs: Optional[Mapping] = None, *, max_users: int = 256) -> None:
        self._packs = packs if packs is not None else {}
        self._items: dict = {}
        self._lru: OrderedDict = OrderedDict()
        self._live: "weakref.WeakValueDictionary[str, UserHistory]" = weakref.WeakValueDictionary()
        self._loads: dict[str, asyncio.Future] = {}
        self._buffer: dict[str, list] = {}
        self.max_users = max_users
        self._mirror = sqlite3.connect(":memory:", check_same_thread=False)
        self._mirror.row_factory = sqlite3.Row
        self._mirror.execute(_mirror_ddl())

    def items_for(self, pack_id) -> Mapping:
        if pack_id not in self._items:
            pack = self._packs.get(pack_id)
            self._items[pack_id] = pack_items(pack) if pack is not None else {}
        return self._items[pack_id]

    async def handle(self, db, user: str) -> UserHistory:
        h = self._live.get(user)
        if h is None or h.reload_needed:
            fut = self._loads.get(user)
            if fut is not None:
                return await asyncio.shield(fut)
            fut = self._loads[user] = asyncio.get_running_loop().create_future()
            self._buffer[user] = []
            try:
                rows = await db.evidence(user)
                evs = [row_to_event(r) for r in rows]
                seen = {e.get("event_id") for e in evs}
                evs += [e for e in self._buffer[user] if e.get("event_id") not in seen]   # 讀取期間提交的列
                if h is None:
                    h = UserHistory(self, user)
                h._reset(evs)
                h.stats["loaded_rows"] += len(rows)
                self._live[user] = h
                fut.set_result(h)
            except BaseException as exc:
                fut.set_exception(exc)
                fut.exception()                   # 已取用，避免「未取用的例外」警告
                raise
            finally:
                self._buffer.pop(user, None)
                self._loads.pop(user, None)
        h._sync()                                  # 封存上一趟以前的新列：O(上次登島以後提交的列)
        self._lru[user] = h
        self._lru.move_to_end(user)
        while len(self._lru) > self.max_users:
            self._lru.popitem(last=False)
        return h

    def recorder(self, tx) -> EvidenceRecorder:
        return EvidenceRecorder(tx)

    def committed(self, rec: EvidenceRecorder) -> None:
        """交易 commit 成功之後呼叫一次（失敗、回滾都不要呼叫）。"""
        for sql, params in rec.evidence_ops:
            try:
                self._mirror.execute("DELETE FROM expedition_evidence")
                self._mirror.execute(sql, params)
                row = self._mirror.execute("SELECT * FROM expedition_evidence").fetchone()
            except sqlite3.Error:
                self.invalidate()                     # 表結構不同：放棄快取，下次重新載入
                return
            if row is None:
                continue
            e = row_to_event(row)
            user = e.get("username")
            if user in self._buffer:
                self._buffer[user].append(e)          # 載入中：載入完成時併入（舊物件稍後整份換新）
                continue
            h = self._live.get(user)
            if h is not None:
                h._add(e)

    def invalidate(self, user: Optional[str] = None) -> None:
        """證據被刪除（purge）或來源不明的寫入之後呼叫：下次 handle() 重新讀取，並就地換新
        （遊戲手上的同一個 UserHistory 物件也跟著更新）。"""
        for u in ([user] if user is not None else list(self._live.keys())):
            h = self._live.get(u)
            if h is not None:
                h.reload_needed = True
