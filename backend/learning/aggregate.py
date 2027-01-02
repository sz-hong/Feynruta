"""每位玩家的增量學習彙總（SPEC-EXP-LEARN §6「增量彙總」；ADR-0001 §10；QA DEFECT-6）。

問題：登島（learning ctx）與離島（record_report 的 analysis）每次都讀本人的全部證據、從頭推導旗標，
成本隨歷史線性成長。這裡改成每個 Hub 一份記憶體快取，第一次登島時從資料庫載入一次，之後只在
**交易提交成功後**併入這筆交易寫入的證據列。

正確性（結果與全量重算相同）：
- 原始事實仍是 ``expedition_evidence`` 的列。快取只是它的函數；重新啟動 = 空快取 = 重新載入。
- 只在 commit 之後併入（``LearningHistory.committed``）。交易回滾（StorageError、Duplicate、Conflict）
  時快取不動；Conflict 之後的重讀不需要重讀證據。
- 增量摺疊只在「各趟的事件依時間成塊、不交錯」時成立（SPEC-EVENT §4 的旗標依趟次起點與全序）。
  只常駐最近 RESIDENT_VISITS 趟的原始列（R-1），更早的折進彙總；視窗內的遲到列只重摺視窗，
  需要更舊原始列時回資料庫重建；原始資料本身交錯時退回全量計算（``build_analysis``），一樣精確。
- 退休清理（purge）刪除舊證據後，Hub 呼叫 ``invalidate()``，下次登島重新載入。

成本：已載入後，登島 O(1)（不讀證據）；``analysis`` 為 O(本趟事件 + 上一趟尾段 + 這個主題包的概念數)，
不隨歷史長度成長。"""
from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import sys
import time
import weakref
from collections import OrderedDict
from typing import Iterable, Mapping, Optional

from .analysis import ANALYSIS_MAX_BYTES, assemble_analysis, build_analysis, pack_items, point_order
from .events import (FIRST_VERBS, NON_ASSESSED_VERBS, SCHEMA_VERSION, SETTLE_UNIQUE, SETTLE_VERBS, TRANSFER_VERBS, VERBS, order_key,
                     first_key, parse_time, readable, row_to_event)
from .director import DirectorView, SureWrong, build_director_view, is_director_followup
from .metrics import BASIS_MAX, NON_FIRST_QTYPES, _RULES, _memberships, metrics_from_derived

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


def _readable_keys(e: Mapping) -> list[tuple]:
    """events.readable() 的去重鍵（含 username）。"""
    keys = [("pk", e.get("username"), e.get("event_id"))]
    if e.get("verb") in SETTLE_UNIQUE:
        keys.append(("u", e.get("username"), e.get("attempt_id"), e["verb"]))
    return keys


# ---------------------------------------------------------------- 常駐列的精簡（W5r 記憶體）

_FLAG_NAMES = ("seen_before", "independent", "is_first", "is_transfer", "transfer_assisted", "ai_item")
_FLAG_TUPLES: dict = {}    # 旗標組合 → 唯一的 tuple（六個布林：至多 64 種）
_FLAG_DICTS: dict = {}     # 旗標組合 → 合併時複製的 dict 樣板（不外流）


def _flag_tuple(f: Mapping) -> tuple:
    t = tuple(f[k] for k in _FLAG_NAMES)
    got = _FLAG_TUPLES.get(t)
    if got is None:
        if len(_FLAG_TUPLES) >= 4096:     # 旗標不是布林（不會發生）：不共用，照樣正確
            return t
        got = _FLAG_TUPLES[t] = t
        _FLAG_DICTS[t] = dict(zip(_FLAG_NAMES, t))
    return got


def _merge(e: Mapping, t: tuple) -> dict:
    """合併形式（全量路徑的 ``{**e, "flags": f}``）：每次都是新的 dict 與新的 flags dict。"""
    fd = _FLAG_DICTS.get(t)
    return {**e, "flags": fd.copy() if fd is not None else dict(zip(_FLAG_NAMES, t))}


# 值會在列之間重複的欄位（趟次、主題包、題目、動詞與判定等）；event_id、時間是唯一的，不 intern。
_INTERN_VALUES = frozenset({
    "username", "visit_id", "pack_id", "pack_revision", "concept_id", "point_id", "item_id", "context_id",
    "verb", "verdict", "judge", "origin", "modality", "qtype", "path", "stage_after", "stage_before",
    "entry_source", "root_id", "attempt_id", "encounter_id", "lab_id", "npc_id", "model_version", "kind",
    "reason", "mode", "source", "variant_kind", "lesson_id"})


def _compact(e: Mapping) -> dict:
    """常駐列：鍵與重複的字串值 intern（不同交易的列共用同一個字串物件），清單內的短字串也 intern。
    值與型別都不變（list 仍是 list），所以 ``rows`` 的讀取端與全量路徑看到的內容相同。"""
    out: dict = {}
    for k, v in e.items():
        if type(k) is str:
            k = sys.intern(k)
        if type(v) is str:
            if k in _INTERN_VALUES and len(v) <= 128:
                v = sys.intern(v)
        elif type(v) is list:
            v = [sys.intern(x) if type(x) is str and len(x) <= 128 else x for x in v]
        out[k] = v
    return out


class _Prefix:
    """本趟已提交事件的摺疊前綴（W5 效能：一趟的成本不再是長度的平方）。

    只含**已提交**的列（``_win`` 裡的本趟列，或本趟還沒有列時的上一趟），工作副本裡的事件
    （LabPlan 還沒提交、之後可能丟棄）每次都在一層臨時覆蓋上重摺，永遠不進這裡。
    ``ov`` 是私有的 _Fold，只在延伸時改它；每次讀取都在 ``_Fold(ov)`` 的覆蓋層上摺工作副本，
    所以讀取端拿不到、也改不到這裡的狀態。

    W5r 記憶體：每筆事件只有 ``_win`` 裡的那一個 dict。``rows``／``events`` 是參照它們的清單（兩種順序），
    旗標是旁邊共用的不可變 tuple（``flags``）；需要合併形式的讀取（analysis）才當場以 ``merged()`` 建立，
    每次都是新的 dict，導演視角不建。"""

    __slots__ = ("visit_id", "pack_id", "gen", "tail", "tail_len", "n", "ov", "rows", "flags", "events", "last",
                 "__weakref__")

    def __init__(self, visit_id, pack_id, gen, tail, tail_len, ov) -> None:
        self.visit_id, self.pack_id, self.gen = visit_id, pack_id, gen
        self.tail, self.tail_len = tail, tail_len     # 本趟還沒有已提交的列時：依附的上一趟與它的列數
        self.n = 0                                    # 已摺進的本趟已提交列數（_win[visit_id] 的前 n 筆）
        self.ov = ov
        self.rows: list = []                          # _win 的列本身，依 order_key
        self.flags: list = []                         # 與 rows 對齊的旗標 tuple（_flag_tuple，共用）
        self.events: list = []                        # 同一批列，readable 的順序（_db_order）
        self.last = ov.flags.watermark                # 已摺進的最大 order_key

    def merged(self) -> list:
        """依 order_key 的合併形式（等於全量路徑的 derived 前段）。"""
        return [_merge(e, t) for e, t in zip(self.rows, self.flags)]

    @property
    def derived(self) -> list:
        return self.merged()

    @property
    def seen(self) -> set:
        """readable 的去重鍵（＝這些列在 UserHistory._keys 裡對應本趟的鍵，加上 username）。"""
        return {k for e in self.rows for k in _readable_keys(e)}


# ---------------------------------------------------------------- 旗標狀態（events.derive_flags 的增量版）

class _Bloom:
    """已折進彙總的 visit_id（R-1：常駐量不隨趟數成長）。誤判只會讓那一筆走「回資料庫重建」，結果仍精確。"""

    __slots__ = ("bits",)
    SIZE = 1 << 15                       # 4 KB

    def __init__(self) -> None:
        self.bits = bytearray(self.SIZE // 8)

    def _idx(self, key):
        h = hashlib.blake2b(str(key).encode(), digest_size=12).digest()
        return [int.from_bytes(h[i:i + 4], "little") % self.SIZE for i in (0, 4, 8)]

    def add(self, key) -> None:
        for i in self._idx(key):
            self.bits[i >> 3] |= 1 << (i & 7)

    def __contains__(self, key) -> bool:
        return all(self.bits[i >> 3] & (1 << (i & 7)) for i in self._idx(key))


class _Flags:
    """derive_flags 走到某個前綴時的狀態。parent 給定時為寫入時複製的覆蓋層（不改 parent）。
    track_visits=False（各概念的子序列）：不記趟次；趟次交錯由全域狀態先偵測（子序列必然也成塊）。"""

    __slots__ = ("parent", "exposed", "first_seen", "pc_seen", "point_ctx", "visits", "last_visit",
                 "start", "watermark")

    def __init__(self, parent: Optional["_Flags"] = None, track_visits: bool = True) -> None:
        self.parent = parent
        self.exposed: dict = {}          # item_id → 最早曝光的 visit_id（結算的 item_id 或 covers_item_ids）
        self.first_seen: set = set()     # 已有首答類動詞的首答鍵（item_id，或村民情境共用的 npc:{npc_id}）
        self.pc_seen: set = set()        # (point_id, context_id)，非 AI 結算
        self.point_ctx: dict = {}        # point_id → frozenset(context_id)
        self.visits = (set() if parent is not None else _Bloom()) if track_visits else None
        if parent is None:
            self.last_visit, self.start, self.watermark = None, None, None
        else:
            self.last_visit, self.start, self.watermark = parent.last_visit, parent.start, parent.watermark

    def _get(self, name: str, key):
        s = self
        while s is not None:
            d = getattr(s, name)
            if d is not None and key in d:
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
            if self.visits is not None and self._get("visits", v):
                raise _Violation("visit interleaved")
            if self.start is not None and t <= self.start:
                raise _Violation("visit start tie")
            if self.visits is not None:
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
            fk = first_key(item, items)
            if verb in FIRST_VERBS and not self._get("first_seen", fk):
                f["is_first"] = True
                self.first_seen.add(fk)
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

_EMPTY_POINT = ((), (), False, (), (), False, frozenset())
# sure_wrong 命中、supported 命中、有首答、參與、獨立答對、有遷移、已結算的 item_id（SureWrong.items；上限＝題數）


class _Partition:
    """一個 (pack_id, concept_id) 的事件子序列：next_step 依這個子序列自己推導旗標。"""

    __slots__ = ("flags", "points", "parent", "firsts", "fups")

    def __init__(self, parent: Optional["_Partition"] = None) -> None:
        self.parent = parent
        self.flags = _Flags(parent.flags if parent else None, track_visits=False)
        self.points: dict = {}
        self.firsts: Optional[tuple] = None          # 導演：最近兩次正式首答（None＝沿用上一層）
        self.fups: Optional[tuple] = None            # 導演：最近兩次 followup_offered

    def _attr(self, name: str) -> tuple:
        s = self
        while s is not None:
            v = getattr(s, name)
            if v is not None:
                return v
            s = s.parent
        return ()

    def point(self, pid) -> tuple:
        s = self
        while s is not None:
            if pid in s.points:
                return s.points[pid]
            s = s.parent
        return _EMPTY_POINT

    def fold(self, e: Mapping, items: Mapping) -> None:
        if is_director_followup(e):                  # 導演第 3 列（裁定 1、3）；迷霧怪追問不進（W5 G08）
            self.fups = (self._attr("fups") + ((e["event_id"], e["followup_outcome"], e["point_id"]),))[-2:]
        if e["verb"] in NON_ASSESSED_VERBS:          # 不評量（SPEC-EVENT §3，X-7）：不影響旗標，也不是參與
            return
        f = self.flags.fold(e, items)
        if (e["verb"] in FIRST_VERBS and f["is_first"] and not f["ai_item"]
                and e.get("qtype") not in NON_FIRST_QTYPES):          # 導演第 1、2、4 列的「正式首答」
            self.firsts = (self._attr("firsts") + ((e["event_id"], e["verdict"], f["independent"],
                                                    e["point_id"]),))[-2:]
        pid = e.get("point_id")
        if not pid or f["ai_item"]:
            return
        sw, sup, has_first, part, oks, has_tr, its = self.point(pid)
        verb = e["verb"]
        iid = e.get("item_id")
        if verb in SETTLE_VERBS and iid not in its:   # None＝有不知道是哪一題的舊列（W6-R12：歷程不明）
            its = its | {iid}                          # 寫入時複製：上一層的集合不動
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
        n = BASIS_MAX                                  # 依據只列最近幾筆（§3.5），常駐狀態不隨歷史成長
        self.points[pid] = (sw[-n:], sup[-n:], has_first or first, part[-n:], oks[-n:], has_tr or f["is_transfer"],
                            its)

    def director_view(self, pack_id: str, concept_id: str, pts: list[str], due_points: set[str]) -> DirectorView:
        sw = []
        for pid in pts:
            pt = self.point(pid)
            if pt[0]:
                ctx = frozenset(self.flags._get("point_ctx", pid) or ()) - {None}
                sw.append(SureWrong(pid, tuple(pt[0]), ctx, pt[6] - {None}, None not in pt[6]))
        return DirectorView(pack_id, concept_id, tuple(sw), self._attr("firsts"), self._attr("fups"),
                            self.next_step(pts, due_points))

    def next_step(self, pts: list[str], due_points: set[str]) -> Optional[dict]:
        for rule in _RULES:
            for pid in pts:
                sw, sup, has_first, part, oks, has_tr, _ = self.point(pid)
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

PREFIX_IDLE_S = 120.0      # 本趟前綴閒置這麼久沒被讀取就丟掉（可重建；W5r）
RESIDENT_VISITS = 3        # 常駐原始列的最近趟數（含最新一趟）；更早的趟折進彙總（§6「增量彙總」R-1）


def _read_evidence_sync(db, user: str) -> list[dict]:
    """需要較舊原始列的重建（analysis 是同步函式）：Database.evidence_sync（與 db.evidence 相同，走它的唯讀連線）。"""
    return db.evidence_sync(user)


class UserHistory:
    """一位玩家的增量彙總（R-1：常駐量有上限）。

    - ``_base``：最近 RESIDENT_VISITS 趟以前的所有事件折成的彙總（不留原始列）。
    - ``_win``：最近幾趟的原始列（依趟次先後）；``rows`` 是它們的清單（/debug/stats 的常駐列數）。
    - 新的一趟出現時，最舊的一趟折進 ``_base``、丟掉原始列。
    - 視窗內的遲到列（舊趟的延後結算）只重摺視窗；視窗外的遲到列、時間交錯等需要更舊原始列的情況，
      重建時回資料庫讀（``handle`` 用 db.evidence；``analysis`` 用同一個查詢的同步唯讀連線）。"""

    def __init__(self, owner: "LearningHistory", user: str) -> None:
        self._owner = owner
        self.user = user
        self._db = None
        self.stats = {"loaded_rows": 0, "folded": 0, "rebuilds": 0, "full_recomputes": 0, "db_reads": 0}
        self.reload_needed = False
        self._used = owner._clock()           # 最後一次讀取用到前綴的時間（閒置清掃用）
        self._clear()

    def release(self) -> None:
        """丟掉本趟前綴（可重建）；離島、房間結束、閒置時。下一次讀取從 _sealed 重建，結果相同。"""
        self._prefix = None

    def _clear(self) -> None:
        self._base = _Fold()
        self._win: "OrderedDict[str, list]" = OrderedDict()
        self._keys: dict = {}                 # 常駐列的 readable 去重鍵 → visit_id
        self._sealed: Optional[_Fold] = None  # _base ＋ 視窗內最新一趟以外的趟（延遲計算）
        self._latest = None
        self._needs_db = False                # 要回資料庫重建
        self._raw_only = False                # 原始資料本身交錯：一律全量計算（每次讀資料庫）
        self._gen = getattr(self, "_gen", 0) + 1   # 結構改變（_base、_sealed、視窗）的世代；_Prefix 依此失效
        self._prefix: Optional[_Prefix] = None

    @property
    def rows(self) -> list[dict]:
        return [e for evs in self._win.values() for e in evs]

    @property
    def _tail(self) -> Optional[str]:
        return next(reversed(self._win), None)

    def _items_of(self, pack_id) -> Mapping:
        return self._owner.items_for(pack_id)

    # ---- 載入與重建（全量：只在第一次、清理之後、或需要更舊原始列時）
    def _load(self, events: list[dict]) -> None:
        self._clear()
        kept, _ = readable(sorted(events, key=_db_order))
        kept = [_compact(e) for e in kept]
        blocks: list[tuple[str, list]] = []
        for e in sorted(kept, key=order_key):
            if blocks and blocks[-1][0] == e["visit_id"]:
                blocks[-1][1].append(e)
            else:
                blocks.append((e["visit_id"], [e]))
        if len({v for v, _ in blocks}) != len(blocks):
            self._raw_only = True             # 某一趟的事件和別趟交錯：不能增量
            return
        keep = blocks[-self._owner.resident_visits:] if blocks else []
        try:
            for _, evs in blocks[:len(blocks) - len(keep)]:
                for e in evs:
                    self._base.fold(e, self._items_of)
                    self.stats["folded"] += 1
        except _Violation:
            self._clear()
            self._raw_only = True
            return
        for v, evs in keep:
            self._win[v] = []
            for e in evs:
                self._win[v].append(e)
                for k in _keys(e):
                    self._keys[k] = v
        self._latest = order_key(kept and max(kept, key=order_key)) if kept else None

    def _reload_sync(self) -> None:
        if self._db is None:
            raise RuntimeError("no database to rebuild from")
        rows = _read_evidence_sync(self._db, self.user)
        self.stats["db_reads"] += 1
        self.stats["rebuilds"] += 1
        self._load([row_to_event(r) for r in rows])

    # ---- 寫入端（commit 之後）
    def _add(self, e: dict) -> None:
        if not _supported(e) or self._raw_only or self._needs_db or self.reload_needed:
            return                            # 不支援的列 readable 本來就略過；其他情況下次重建時會讀到
        e = _compact(e)
        v = e["visit_id"]
        if v != self._tail:
            self._gen += 1                    # 只有「最新一趟多一列」不改結構（_Prefix 自己依列數延伸）
            self._prefix = None               # 已失效：馬上放掉（不等下一次讀取），不留住將要封存的列
        if any(k in self._keys for k in _keys(e)):
            self._needs_db = True             # 重複鍵：readable 依資料庫順序取第一筆，交給重建
            self._gen += 1
            self._prefix = None
            return
        k = order_key(e)
        if v in self._win:
            if v != self._tail:
                self._sealed = None           # 視窗內舊趟的遲到列：只重摺視窗（記一次 rebuild，不讀資料庫）
                self.stats["rebuilds"] += 1
        elif self._base.flags._get("visits", v) or (self._latest is not None and k <= self._latest):
            self._needs_db = True             # 視窗外的舊趟，或時間在已知事件之前的新趟：需要更舊的原始列
            return
        else:
            self._win[v] = []                 # 新的一趟
            self._sealed = None
            while len(self._win) > self._owner.resident_visits:
                old, evs = self._win.popitem(last=False)
                try:
                    for x in sorted(evs, key=order_key):
                        self._base.fold(x, self._items_of)
                        self.stats["folded"] += 1
                except _Violation:
                    self._needs_db = True
                    return
                for x in evs:
                    for kk in _keys(x):
                        self._keys.pop(kk, None)
        self._win[v].append(e)
        for kk in _keys(e):
            self._keys[kk] = v
        if self._latest is None or k > self._latest:
            self._latest = k

    def _sealed_fold(self) -> _Fold:
        if self._sealed is None:
            s = _Fold(self._base)
            older = [e for v, evs in self._win.items() if v != self._tail for e in evs]
            for e in sorted(older, key=order_key):
                s.fold(e, self._items_of)     # _Violation 往上拋
            self.stats["folded"] += len(older)
            self._sealed = s
        return self._sealed

    # ---- 讀取端
    def analysis(self, pack, visit_events: Iterable[Mapping] = (), *, visit_id: Optional[str],
                 due_points: Iterable[tuple[str, str]] = (),
                 max_bytes: Optional[int] = ANALYSIS_MAX_BYTES) -> dict:
        """等於 ``build_analysis(load_history(db, user) + visit_events, items=pack_items(pack),
        point_order=point_order(pack), due_points=due_points, pack_id=pack.pack_id, visit_id=visit_id,
        max_bytes=max_bytes)``，但只處理最近幾趟與本趟的事件。"""
        visit_events = list(visit_events)
        if self._needs_db or self.reload_needed:
            self._reload_sync()
            self.reload_needed = False
        try:
            return self._incremental(pack, visit_events, visit_id, set(due_points), max_bytes)
        except _Violation:
            self.stats["full_recomputes"] += 1
            rows = _read_evidence_sync(self._db, self.user) if self._db is not None else []
            self.stats["db_reads"] += 1
            history, _ = readable(row_to_event(r) for r in rows)
            return build_analysis(history + visit_events, items=pack_items(pack),
                                  point_order=point_order(pack), due_points=due_points, pack_id=pack.pack_id,
                                  visit_id=visit_id, max_bytes=max_bytes)

    def director_view(self, pack, visit_events: Iterable[Mapping] = (), *, visit_id: Optional[str],
                      concept_id: str, due_points: Iterable[str] = ()) -> DirectorView:
        """等於 ``director.build_director_view(load_history(db, user) + visit_events, pack_id=pack.pack_id,
        concept_id=concept_id, point_order=point_order(pack)[concept_id], due_points=due_points,
        items=pack_items(pack))``（W4；SPEC-EXP-AI §3.4）。due_points：本概念有到期錯題的重點。"""
        visit_events = list(visit_events)
        pts = point_order(pack).get(concept_id, [])
        if self._needs_db or self.reload_needed:
            self._reload_sync()
            self.reload_needed = False
        try:
            ov, _, _, _ = self._fold_all(pack, visit_events, visit_id, want_derived=False)
            part = ov.part_or_none((pack.pack_id, concept_id)) or _Partition()
            return part.director_view(pack.pack_id, concept_id, pts, set(due_points))
        except _Violation:
            self.stats["full_recomputes"] += 1
            rows = _read_evidence_sync(self._db, self.user) if self._db is not None else []
            self.stats["db_reads"] += 1
            history, _ = readable(row_to_event(r) for r in rows)
            return build_director_view(history + visit_events, pack_id=pack.pack_id, concept_id=concept_id,
                                       point_order=pts, due_points=due_points, items=pack_items(pack))

    def _incremental(self, pack, visit_events, visit_id, due, max_bytes) -> dict:
        ov, derived, flags, E = self._fold_all(pack, visit_events, visit_id)
        pid_pack = pack.pack_id
        member = _memberships(derived, flags)
        scoped = [e for e in E if e.get("pack_id") == pid_pack]
        kw = {"pack_id": pid_pack, "visit_id": visit_id}

        def next_for(cid, pts, due_pts):
            part = ov.part_or_none((pid_pack, cid))
            return (part or _Partition()).next_step(pts, due_pts)

        return assemble_analysis(
            scoped, point_order(pack), due,
            metrics_for=lambda cid=None, pid=None: metrics_from_derived(derived, member, concept_id=cid,
                                                                         point_id=pid, flags=flags, **kw),
            next_for=next_for, max_bytes=max_bytes)

    def _fold_all(self, pack, visit_events, visit_id, want_derived: bool = True) -> tuple:
        """全部已提交的事件＋本趟事件摺成一個 _Fold；回傳 (fold, derived, flags, 本趟事件)。

        全量路徑：derived 是合併形式（每筆帶 "flags"），flags 為 None。前綴路徑：derived 是事件本身
        （常駐列與工作副本的複本，依 order_key），flags 是對齊的唯讀旗標 mapping——metrics 的
        ``_memberships``／``metrics_from_derived`` 兩種形式都收、結果相同，所以不必每次建合併 dict。
        want_derived=False（導演視角）：derived、flags 為 None。"""
        if self._raw_only or not visit_id:
            raise _Violation("raw")
        pid_pack = pack.pack_id
        items = pack_items(pack)
        if items != self._items_of(pid_pack):
            raise _Violation("pack items differ from the cache's pack")
        if self._base.flags._get("visits", visit_id):
            raise _Violation("visit already folded")
        if self._prefix_enabled and (visit_id not in self._win or visit_id == self._tail):
            got = self._fold_current(pid_pack, items, visit_events, visit_id, want_derived)
            if got is not None:
                return got
        return self._fold_all_full(pid_pack, items, visit_events, visit_id)

    _prefix_enabled = True                    # 測試用：False＝每次都走下面的全量路徑（比對用）

    def _fold_all_full(self, pid_pack, items, visit_events, visit_id) -> tuple:
        committed = sorted(self._win.get(visit_id, ()), key=_db_order)
        E, _ = readable(committed + visit_events)
        for e in E:
            if e.get("username") != self.user or e.get("visit_id") != visit_id:
                raise _Violation("foreign event")
            if any(self._keys.get(k, visit_id) != visit_id for k in _keys(e)):
                raise _Violation("key shared with another visit")
        items_of = (lambda p: items if p == pid_pack else self._items_of(p))
        visits = list(self._win)
        if visit_id in self._win and visit_id != self._tail:
            ov = _Fold(self._base)                         # 視窗內較舊的一趟：從 _base 依序重摺
            before = visits[:visits.index(visit_id)]
            after = visits[visits.index(visit_id) + 1:]
            for e in sorted((x for v in before for x in self._win[v]), key=order_key):
                ov.fold(e, items_of)
        else:
            ov = _Fold(self._sealed_fold())
            after = []
            if self._tail is not None and self._tail != visit_id:
                for e in sorted(self._win[self._tail], key=order_key):
                    ov.fold(e, items_of)
                self.stats["folded"] += len(self._win[self._tail])
        derived = []
        for e in sorted(E, key=order_key):
            derived.append({**e, "flags": ov.fold(e, items_of)})
        self.stats["folded"] += len(derived)
        for e in sorted((x for v in after for x in self._win[v]), key=order_key):
            ov.fold(e, items_of)                           # 之後的趟只影響「下一步」與導演的逐概念狀態
        return ov, derived, None, E

    def _prefix_for(self, pid_pack, items_of, visit_id) -> _Prefix:
        """本趟的 _Prefix：仍有效就延伸到目前的已提交列，否則從 _sealed 重建。延伸只在新列接在已摺前綴之後
        （order_key 遞增）時進行；否則整份重建（＝全量路徑的摺疊）。摺疊途中拋 _Violation 時丟掉它。"""
        tail = self._tail
        current = visit_id == tail
        committed = self._win[visit_id] if current else ()
        pc = self._prefix
        if pc is not None and (pc.visit_id != visit_id or pc.pack_id != pid_pack or pc.gen != self._gen
                               or (current and (pc.tail is not None or pc.n > len(committed)))
                               or (not current and (pc.tail != tail
                                                    or pc.tail_len != len(self._win.get(tail, ()))))):
            pc = None
        new = sorted(committed[pc.n:] if pc is not None else committed, key=order_key)
        if pc is not None and new and pc.last is not None and order_key(new[0]) <= pc.last:
            pc = None                                      # 已提交的列不是接在前綴之後：重建
            new = sorted(committed, key=order_key)
        self._prefix = None
        if pc is None:
            ov = _Fold(self._sealed_fold())
            if not current and tail is not None:           # 本趟還沒有已提交的列：上一趟接在 _sealed 之後
                for e in sorted(self._win[tail], key=order_key):
                    ov.fold(e, items_of)
                self.stats["folded"] += len(self._win[tail])
            self.stats["prefix_builds"] = self.stats.get("prefix_builds", 0) + 1
            pc = _Prefix(visit_id, pid_pack, self._gen, None if current else tail,
                         len(self._win.get(tail, ())) if not current else 0, ov)
        for e in new:                                      # _Violation 往上拋；pc 已不在 self._prefix
            f = pc.ov.fold(e, items_of)
            pc.rows.append(e)                              # _win 的列本身（不複製）
            pc.flags.append(_flag_tuple(f))
            pc.last = pc.ov.flags.watermark
        self.stats["folded"] += len(new)
        if new:
            rows = sorted(new, key=_db_order)
            if pc.events and _db_order(rows[0]) < _db_order(pc.events[-1]):
                pc.events = sorted(pc.events + rows, key=_db_order)
            else:
                pc.events.extend(rows)
        pc.n = len(committed)
        self._prefix = pc
        self._used = self._owner._clock()
        return pc

    def _fold_current(self, pid_pack, items, visit_events, visit_id, want_derived: bool = True) -> Optional[tuple]:
        """最新一趟（或還沒有已提交列的新一趟）：已提交的前綴用 _Prefix，工作副本只在臨時覆蓋層上摺。
        工作副本有早於前綴末端的事件（遲到、亂序）時回 None，交給全量路徑。結果與 _fold_all_full 相同。"""
        items_of = (lambda p: items if p == pid_pack else self._items_of(p))
        pc = self._prefix_for(pid_pack, items_of, visit_id)
        user, keys_of = self.user, self._keys
        seen: set = set()                                  # 工作副本之間的去重鍵
        extra = []                                         # readable(已提交 + 工作副本) 中工作副本留下的部分
        # readable(已提交 + 工作副本) 的去重：已提交的本趟列的 readable 鍵 ＝ 本人、且 _keys 對應到本趟
        # （pc 有效時 pc.n == 本趟已提交列數）；工作副本之間用 seen。最常見的「已提交」先判斷。
        for e in visit_events:
            if e.get("schema_version") != SCHEMA_VERSION:
                continue
            verb = e.get("verb")
            if verb not in VERBS:
                continue
            uname, eid = e.get("username"), e.get("event_id")
            mine = uname == user
            if mine and keys_of.get(("pk", eid)) == visit_id:
                continue
            pk = ("pk", uname, eid)
            if verb in SETTLE_UNIQUE:
                aid = e.get("attempt_id")
                uk = ("u", uname, aid, verb)
                if pk in seen or uk in seen or (mine and keys_of.get(("u", aid, verb)) == visit_id):
                    continue
                seen.add(uk)
            elif pk in seen:
                continue
            seen.add(pk)
            extra.append(dict(e))
        for e in extra:
            if e.get("username") != self.user or e.get("visit_id") != visit_id:
                raise _Violation("foreign event")
            if any(self._keys.get(k, visit_id) != visit_id for k in _keys(e)):
                raise _Violation("key shared with another visit")
        tail_sorted = sorted(extra, key=order_key)
        if tail_sorted and pc.last is not None and order_key(tail_sorted[0]) <= pc.last:
            return None
        ov = _Fold(pc.ov)                                  # 臨時覆蓋層：不改 pc.ov
        tail_f = [ov.fold(e, items_of) for e in tail_sorted]
        self.stats["folded"] += len(tail_sorted)
        if not want_derived:
            return ov, None, None, pc.events + extra
        flags = [_FLAG_DICTS.get(t) or dict(zip(_FLAG_NAMES, t)) for t in pc.flags] + tail_f
        return ov, pc.rows + tail_sorted, flags, pc.events + extra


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

    def __init__(self, packs: Optional[Mapping] = None, *, max_users: int = 256,
                 resident_visits: int = RESIDENT_VISITS, clock=time.monotonic,
                 prefix_idle_s: float = PREFIX_IDLE_S) -> None:
        self.resident_visits = max(1, resident_visits)
        self._clock = clock
        self.prefix_idle_s = prefix_idle_s
        self._next_sweep = clock()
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
        if h is None or h.reload_needed or h._needs_db:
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
                else:
                    h.stats["rebuilds"] += 1
                h._db = db
                h._load(evs)
                h.reload_needed = False
                h.stats["loaded_rows"] += len(rows)
                h.stats["db_reads"] += 1
                self._live[user] = h
                fut.set_result(h)
            except BaseException as exc:
                fut.set_exception(exc)
                fut.exception()                   # 已取用，避免「未取用的例外」警告
                raise
            finally:
                self._buffer.pop(user, None)
                self._loads.pop(user, None)
        h._db = db
        self._lru[user] = h
        self._lru.move_to_end(user)
        while len(self._lru) > self.max_users:
            self._lru.popitem(last=False)
        self._maybe_sweep()
        return h

    def release(self, user: str, *, evict: bool = False) -> None:
        """離島或房間結束：丟掉這位玩家的本趟前綴（可重建）。evict=True 另外放掉 LRU 的強參照——遊戲還持有
        UserHistory 時它照常收到提交；都放掉之後下次登島重新讀取。不認識的玩家：無事。"""
        h = self._live.get(user)
        if h is not None:
            h.release()
        if evict:
            self._lru.pop(user, None)

    def sweep(self) -> None:
        """丟掉閒置超過 prefix_idle_s 的前綴（handle／committed 每秒至多自動做一次）。"""
        now = self._clock()
        for h in list(self._live.values()):
            if h._prefix is not None and now - h._used > self.prefix_idle_s:
                h._prefix = None

    def _maybe_sweep(self) -> None:
        now = self._clock()
        if now >= self._next_sweep:
            self._next_sweep = now + min(1.0, self.prefix_idle_s / 4)
            self.sweep()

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
        self._maybe_sweep()

    def invalidate(self, user: Optional[str] = None) -> None:
        """證據被刪除（purge）或來源不明的寫入之後呼叫：下次 handle() 重新讀取，並就地換新
        （遊戲手上的同一個 UserHistory 物件也跟著更新）。"""
        for u in ([user] if user is not None else list(self._live.keys())):
            h = self._live.get(u)
            if h is not None:
                h.reload_needed = True
