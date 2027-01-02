"""個人分析的對外入口（純函式）與 lesson_attempts 的結算時寫入。

規格：specs/expedition-learning.md §3（五項指標、下一步）、§4.3（再提取）、§6（顯示、大小預算、隱私）；
specs/expedition-sync.md §2.6、§7.3（lesson_attempts 寫在揭曉結算交易內）。

lab-engine 在 game.py 呼叫：
- ``build_analysis(history + visit_events, items=pack_items(pack), point_order=point_order(pack),
  due_points=..., pack_id=..., visit_id=p.visit_id)`` → 放進本人的 EXP_LOG、EXP_CLEAR 與報告
  ``expedition.analysis``（只送本人）。history 由 Hub 在登島時以 ``load_history(db, user)`` 讀好交給遊戲。
- ``settlement_lesson_ops(lessons, attempts_by_lesson, settled_events)``（交易前，資料由 Hub 讀好）與
  ``apply_lesson_ops(tx, user, session_id, ops, recorded_at)``（結算交易內）。"""
from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Iterable, Mapping, Optional

from .events import NON_ASSESSED_VERBS, order_key, parse_time, readable, row_to_event
from .metrics import METRICS, next_step, personal_metrics
from .review import challenge

ANALYSIS_VERSION = 1
ANALYSIS_MAX_BYTES = 16 * 1024          # §6：每則 analysis ≤ 16 KB（JSON 序列化後）


# ---------------------------------------------------------------- 主題包中繼資料

def pack_items(pack) -> dict[str, dict]:
    """{item_id: {"variant_kind", "probe", "first_key"?}}：is_transfer（PM Q3）與探針需要。包層 variants 的
    item_id = variant_id。村民表（SPEC-PACK villagers）列出的同一村民各情境活動共用首答鍵 ``npc:{npc_id}``
    （SPEC-EVENT §4 is_first，G02 待決 3）；沒有村民表時不加，首答鍵就是 item_id。"""
    out: dict[str, dict] = {}
    for v in getattr(pack, "variants", None) or ():
        out[v.variant_id] = {"variant_kind": list(v.variant_kind), "probe": bool(v.probe)}
    villagers = {v.npc_id: set(v.context_ids) for v in getattr(pack, "villagers", None) or ()}
    if villagers:
        for _, a in pack.activities():
            if a.context_id in villagers.get(getattr(a, "npc_id", None), ()):
                out.setdefault(a.item_id, {})["first_key"] = f"npc:{a.npc_id}"
    return out


def point_order(pack) -> dict[str, list[str]]:
    """{concept_id: [point_id...]}，依主題包順序（§3.5「主題包中排序最前的重點」）。"""
    return {c.concept_id: [p.point_id for p in c.points] for c in getattr(pack, "concepts", ())}


async def load_history(db, user: str) -> list[dict]:
    """本人的全部證據（去重、略過不支援的紀錄），供衍生旗標使用。只讀本人的列。"""
    kept, _ = readable(row_to_event(r) for r in await db.evidence(user))
    return kept


# ---------------------------------------------------------------- build_analysis

def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _all_metric_dicts(a: dict):
    yield a["overall"]
    for c in a["concepts"]:
        yield c["metrics"]
        for p in c.get("points", ()):
            yield p["metrics"]


def build_analysis(events: Iterable[Mapping], *, items: Optional[Mapping] = None,
                   point_order: Optional[Mapping[str, list[str]]] = None,
                   due_points: Iterable[tuple[str, str]] = (), pack_id: Optional[str] = None,
                   visit_id: Optional[str] = None, max_bytes: Optional[int] = ANALYSIS_MAX_BYTES) -> dict:
    """本人的個人分析（§3.2 五項指標、§3.5 下一步）。

    events：本人的全部事件（含更早的趟次，衍生旗標需要）；visit_id 給定時指標只計該趟（EXP_CLEAR、重播），
    否則跨趟（圖書塔）。下一步一律依本人在該概念的全部紀錄。due_points：{(concept_id, point_id)} 有已到期、
    未結案錯題的重點。回傳 {version, overall, concepts: [{concept_id, metrics, next, points: [...]}], truncated}。
    超過 max_bytes 時依序省略：重點明細 → sure_wrong.by_confidence → supported.sources；五項指標的
    num／den／rate 永遠保留，並設 truncated: true（§6）。max_bytes=None 不截斷（GET /me/profile 的完整明細）。"""
    evs, _ = readable(events)
    users = {e["username"] for e in evs}
    if len(users) > 1:
        raise ValueError("build_analysis expects events of one user")
    in_pack = [e for e in evs if pack_id is None or e.get("pack_id") == pack_id]
    scoped = [e for e in in_pack if visit_id is None or e.get("visit_id") == visit_id]
    kw = {"pack_id": pack_id, "visit_id": visit_id}
    return assemble_analysis(
        scoped, point_order, due_points,
        metrics_for=lambda cid=None, pid=None: personal_metrics(evs, items, concept_id=cid, point_id=pid, **kw),
        next_for=lambda cid, pts, due_pts: next_step(pts, [e for e in in_pack if e.get("concept_id") == cid],
                                                     due_points=due_pts, items=items),
        max_bytes=max_bytes)


def assemble_analysis(scoped: list[dict], point_order: Optional[Mapping[str, list[str]]],
                      due_points: Iterable[tuple[str, str]], *, metrics_for, next_for,
                      max_bytes: Optional[int]) -> dict:
    """build_analysis 的組裝與截斷（§6）。scoped：進入顯示範圍的事件（依輸入順序）；
    metrics_for(cid=None, pid=None) → 五項指標；next_for(cid, pts, due_pts) → 下一步。
    learning.aggregate 以增量狀態提供這兩個函式，組裝規則共用，輸出與 build_analysis 相同。"""
    order = {k: list(v) for k, v in (point_order or {}).items()}
    due = set(due_points)
    scoped = [e for e in scoped if e.get("verb") not in NON_ASSESSED_VERBS]     # SPEC-EVENT §3（X-7）
    concept_ids = list(dict.fromkeys(
        [c for c in order if any(e.get("concept_id") == c for e in scoped) or any(d[0] == c for d in due)]
        + sorted({e["concept_id"] for e in scoped if e.get("concept_id") and e.get("origin") != "ai"}
                 | {d[0] for d in due})))
    concepts = []
    for cid in concept_ids:
        seen_pts = [e["point_id"] for e in scoped if e.get("concept_id") == cid and e.get("point_id")]
        pts = list(dict.fromkeys(order.get(cid, []) + sorted(set(seen_pts) | {d[1] for d in due if d[0] == cid})))
        concepts.append({
            "concept_id": cid,
            "metrics": metrics_for(cid),
            "next": next_for(cid, pts, {d[1] for d in due if d[0] == cid}),
            "points": [{"point_id": p, "metrics": metrics_for(cid, p)} for p in dict.fromkeys(seen_pts)],
        })
    out = {"version": ANALYSIS_VERSION, "overall": metrics_for(), "concepts": concepts, "truncated": False}
    if max_bytes is None or _size(out) <= max_bytes:
        return out
    out = copy.deepcopy(out)
    out["truncated"] = True
    for c in out["concepts"]:
        c.pop("points", None)
    if _size(out) <= max_bytes:
        return out
    for m in _all_metric_dicts(out):
        m["sure_wrong"].pop("by_confidence", None)
    if _size(out) <= max_bytes:
        return out
    for m in _all_metric_dicts(out):
        m["supported"].pop("sources", None)
    return out


assert set(METRICS) == {"first", "supported", "repair", "transfer", "sure_wrong"}


# ---------------------------------------------------------------- 結算時的 lesson_attempts（SPEC-EXP-SYNC §2.6）

def _qualifies(e: Mapping) -> bool:
    """§4.3：本人 assistance 為空、origin = pack 的 predicted／answered（不看 seen_before）。"""
    return (e.get("verb") in ("predicted", "answered") and not e.get("assistance") and e.get("origin") == "pack"
            and e.get("qtype") not in ("retell", "followup") and bool(e.get("point_id")))


_LESSON_TIMES = ("created_at", "due_d1", "due_d7", "d1_end", "resolved_at")


def _lesson_times(e: Mapping) -> dict:
    """快取列的時間欄可能是 ISO 字串（遊戲在同一趟稍早自己補進快取的錯題）；一律轉成 datetime。"""
    out = dict(e)
    for k in _LESSON_TIMES:
        if isinstance(out.get(k), str):
            out[k] = parse_time(out[k])
    return out


def settlement_lesson_ops(lessons: Iterable[Mapping], attempts_by_lesson: Mapping[int, list],
                          events: Iterable[Mapping]) -> list[dict]:
    """依結算事件（依 occurred_at）算出要寫的 lesson_attempts 與錯題快取更新。純計算。

    lessons：本人的錯題本列（db.lessons；None／空 = 沒有錯題）；attempts_by_lesson：{lesson_id: db.lesson_attempts(id)}，
    缺少的 lesson_id 視為還沒有嘗試（例如同一趟稍早才建立的錯題）。擴充房的結算事件只由這裡寫嘗試（§2.6）。
    回傳 [{lesson_id, attempt: {round_no, window, success, xp}, fields, flipped, occurred_at, source, source_key}]，
    交給 apply_lesson_ops 在同一筆結算交易內寫入。同一事件（source_key）已寫過的不再產生動作。"""
    book = [_lesson_times(e) for e in (lessons or ()) if e.get("resolved_at") is None]
    attempts = {lid: list(a) for lid, a in (attempts_by_lesson or {}).items()}
    ops = []
    for e in sorted((dict(x) for x in events if _qualifies(x)), key=order_key):
        entry = next((x for x in book if x["resolved_at"] is None and x["pack_id"] == e["pack_id"]
                      and x["concept_id"] == e["concept_id"] and x["point_id"] == e["point_id"]), None)
        if entry is None:
            continue
        att = attempts.setdefault(entry["id"], [])
        if any(a.get("source") == "expedition" and a.get("source_key") == e["event_id"] for a in att):
            continue
        t = parse_time(e["occurred_at"])
        res = challenge(entry, att, e["verdict"] == "ok", t)
        if res is None:
            continue
        entry.update({k: (bool(v) if k == "d1_done" else v) for k, v in res["fields"].items()})
        att.append({**res["attempt"], "source": "expedition", "source_key": e["event_id"]})
        ops.append({"lesson_id": entry["id"], **res, "occurred_at": t, "source": "expedition",
                    "source_key": e["event_id"]})
    return ops


def apply_lesson_ops(tx, user: str, session_id: int, ops: list[dict], recorded_at: datetime) -> None:
    """把 settlement_lesson_ops 的結果加進交易：lesson_attempts（Duplicate／Conflict 依 tx 規則）、
    lesson_book 快取、複習 XP（reason review）。"""
    from .service import _iso      # 與 record_report 同一種時間格式

    for op in ops:
        a = op["attempt"]
        tx.add_lesson_attempt(op["lesson_id"], a["round_no"], a["window"], bool(a["success"]), op["occurred_at"],
                              op["source"], op["source_key"], a["xp"], recorded_at)
        cols = [k for k in ("d1_done", "due_d7", "resolved_at") if k in op["fields"]]
        vals = [(_iso(op["fields"][k]) if isinstance(op["fields"][k], datetime) else int(op["fields"][k]))
                for k in cols]
        tx.execute("UPDATE lesson_book SET " + ", ".join(f"{k}=?" for k in cols) + " WHERE id=?",
                   (*vals, op["lesson_id"]))
        if a["xp"]:
            tx.add_xp(user, session_id, a["xp"], "review")


def fold_lesson_ops(lessons: list[dict], attempts_by_lesson: dict, ops: list[dict]) -> None:
    """commit 成功之後，把 apply_lesson_ops 寫入的內容併回登島時載入的錯題快取（就地更新）。
    結果與重讀 db.lessons／db.lesson_attempts 相同（SPEC-EXP-LEARN §6「增量彙總」）；失敗、回滾時不要呼叫。"""
    book = {e["id"]: e for e in lessons}
    for op in ops:
        attempts_by_lesson.setdefault(op["lesson_id"], []).append(
            {"lesson_id": op["lesson_id"], **op["attempt"], "occurred_at": op["occurred_at"],
             "source": op["source"], "source_key": op["source_key"]})
        entry = book.get(op["lesson_id"])
        if entry is not None:
            entry.update({k: (bool(v) if k == "d1_done" else v) for k, v in op["fields"].items()})
