"""個人學習指標與試玩指標（純函式）。

規格：specs/expedition-learning.md（SPEC-EXP-LEARN）§2 個人證據、§3.2 五項指標、§3.3 重疊矩陣、
§3.5 下一步、§4.1 建錯題、§4.5 間隔複習、§7 試玩指標；specs/player-journey.md §5（AC-JNY-01、05）。

輸入一律是事件 dict（SPEC-EVENT），先經 events.readable() 去重與略過不支援的紀錄；本模組內部再呼叫
events.derive_flags()。時間只取事件的 occurred_at／settled_at／ready_at，不讀時鐘；需要「現在」的函式
由參數傳入。"""
from __future__ import annotations

import math
import random
from datetime import datetime
from typing import Callable, Iterable, Mapping, Optional

from backend.game.scoring import calibration_points

from .events import FIRST_VERBS, SETTLE_VERBS, TRANSFER_VERBS, derive_flags, order_key, parse_time

METRICS = ("first", "supported", "repair", "transfer", "sure_wrong")
NON_FIRST_QTYPES = ("retell", "followup")     # 重講與反問不是首答（§8 AC-EAI-13b：反問不進任何分母）


# ---------------------------------------------------------------- 共用

def ratio(num: int, den: int) -> dict:
    """{num, den, rate}：rate 取兩位小數；分母為 0 時 rate = None（§3.2）。比較請用 num/den 的原值。"""
    return {"num": num, "den": den, "rate": round(num / den, 2) if den else None}


def _t(value: str) -> datetime:
    return parse_time(value)


def _derived(events: Iterable[Mapping], items) -> list[dict]:
    return derive_flags(events, items or {})


def _in_scope(e: Mapping, pack_id, concept_id, point_id, since, until) -> bool:
    if pack_id is not None and e.get("pack_id") != pack_id:
        return False
    if concept_id is not None and e.get("concept_id") != concept_id:
        return False
    if point_id is not None and e.get("point_id") != point_id:
        return False
    t = _t(e["occurred_at"])
    if since is not None and t < (_t(since) if isinstance(since, str) else since):
        return False
    if until is not None and t >= (_t(until) if isinstance(until, str) else until):
        return False
    return True


def _first_candidate(e: Mapping) -> bool:
    """首答類分母的候選：is_first 的 predicted／answered，排除 AI 段落、重講與反問。"""
    return (e["verb"] in FIRST_VERBS and e["flags"]["is_first"] and not e["flags"]["ai_item"]
            and e.get("qtype") not in NON_FIRST_QTYPES)


def _repair_opportunity(e: Mapping, by_root: dict[str, list[dict]]) -> bool:
    """§3.2 修正機會：同一 root_id 的任一事件 stage_after = variant，或 answered.repair_offered。"""
    if e.get("repair_offered"):
        return True
    return any(x.get("stage_after") == "variant" for x in by_root.get(e["attempt_id"], ()))


def _memberships(derived: list[dict]) -> dict[str, set]:
    by_root: dict[str, list[dict]] = {}
    for e in derived:
        if e["verb"] in SETTLE_VERBS:
            by_root.setdefault(e["root_id"], []).append(e)
    out: dict[str, set] = {}
    for e in derived:
        if e["verb"] not in SETTLE_VERBS or e["flags"]["ai_item"]:
            continue
        ms: set = set()
        if _first_candidate(e):
            if e["flags"]["independent"]:
                ms.add("first")
                if e.get("confidence") == 3:
                    ms.add("sure_wrong")
            else:
                ms.add("supported")
            if e["verdict"] in ("wrong", "partial") and _repair_opportunity(e, by_root):
                ms.add("repair")
        if e["verb"] in TRANSFER_VERBS and e["flags"]["is_transfer"]:
            ms.add("transfer")
        out[e["event_id"]] = ms
    return out


def metric_membership(events: Iterable[Mapping], items: Mapping | None = None) -> dict[str, set]:
    """每筆結算事件進了哪些指標的分母（repair 記在原題上）。用來驗證 §3.3 重疊矩陣。"""
    return _memberships(_derived(events, items))


# §3.3：「exclusive」同一筆事件不會同時在兩者的分母；「subset」(a, b) 表示 b 的分母 ⊂ a 的分母；
# 「overlap」可同時計入。d1／d7 來自 lesson_attempts，與事件分母無交集問題，不列在這裡。
OVERLAP: dict[tuple[str, str], str] = {
    ("first", "supported"): "exclusive",
    ("first", "repair"): "overlap",
    ("first", "transfer"): "overlap",
    ("first", "sure_wrong"): "subset",
    ("supported", "repair"): "overlap",
    ("supported", "transfer"): "exclusive",
    ("supported", "sure_wrong"): "exclusive",
    ("repair", "transfer"): "overlap",
    ("repair", "sure_wrong"): "overlap",
    ("transfer", "sure_wrong"): "overlap",
}


# ---------------------------------------------------------------- §3.2 五項指標

def personal_metrics(events: Iterable[Mapping], items: Mapping | None = None, *, pack_id: str | None = None,
                     concept_id: str | None = None, point_id: str | None = None,
                     since=None, until=None) -> dict:
    """本人的 first／supported／repair／transfer／sure_wrong（§3.2）。

    events：本人的全部事件（衍生旗標需要完整歷史）；篩選條件套在「進分母的那筆事件」上
    （repair 依原題的 occurred_at，§6「分母歸首答所在的趟次」）。所有指標先排除 ai_item。"""
    derived = _derived(events, items)
    member = _memberships(derived)
    scope = [e for e in derived if e["event_id"] in member
             and _in_scope(e, pack_id, concept_id, point_id, since, until)]
    by_root: dict[str, list[dict]] = {}
    for e in derived:
        if e["verb"] == "revised":
            by_root.setdefault(e["root_id"], []).append(e)

    def has(e, name):
        return name in member[e["event_id"]]

    first = [e for e in scope if has(e, "first")]
    first_out = ratio(sum(e["verdict"] == "ok" for e in first), len(first))
    first_out["partial"] = sum(e["verdict"] == "partial" for e in first)
    first_out["by_modality"] = {
        mod: ratio(sum(e["verdict"] == "ok" for e in first if e.get("modality") == mod),
                   sum(1 for e in first if e.get("modality") == mod)) for mod in ("operate", "text")}

    sup = [e for e in scope if has(e, "supported")]
    sup_out = ratio(sum(e["verdict"] == "ok" for e in sup), len(sup))
    sources: dict[str, int] = {}
    for e in sup:
        for tag in e.get("assistance") or ():
            sources[tag] = sources.get(tag, 0) + 1
    sup_out["sources"] = sources

    rep = [e for e in scope if has(e, "repair")]
    fixed = sum(1 for e in rep if any(r["verdict"] == "ok" for r in by_root.get(e["attempt_id"], ())))
    rep_out = ratio(fixed, len(rep))
    rep_out["unattempted"] = sum(1 for e in rep if not by_root.get(e["attempt_id"]))

    tr = [e for e in scope if has(e, "transfer")]
    tr_out = ratio(sum(e["verdict"] == "ok" for e in tr), len(tr))
    tr_out["assisted"] = sum(1 for e in derived if e["flags"]["transfer_assisted"]
                             and _in_scope(e, pack_id, concept_id, point_id, since, until))

    sw = [e for e in scope if has(e, "sure_wrong")]
    sw_out = ratio(sum(e["verdict"] == "wrong" for e in sw), len(sw))
    by_conf = {}
    for level in (1, 2, 3):
        rows = [e for e in first if e.get("confidence") == level]
        oks = sum(e["verdict"] == "ok" for e in rows)
        cal = [calibration_points(level, e["verdict"] == "ok") for e in rows]
        by_conf[level] = {"count": len(rows), "ok": oks, "partial": sum(e["verdict"] == "partial" for e in rows),
                          "wrong": sum(e["verdict"] == "wrong" for e in rows),
                          "rate": round(oks / len(rows), 2) if rows else None,
                          "calibration": round(sum(cal) / len(cal), 2) if cal else None}
    sw_out["by_confidence"] = by_conf
    return {"first": first_out, "supported": sup_out, "repair": rep_out, "transfer": tr_out, "sure_wrong": sw_out}


def concept_score(events: Iterable[Mapping], concept_id: str, items: Mapping | None = None) -> dict:
    """概念地圖的新資料（§3.4）：只把獨立首答納入答題數與加權答對率（ok 1、partial 0.5）。"""
    derived = _derived(events, items)
    member = _memberships(derived)
    rows = [e for e in derived if "first" in member.get(e["event_id"], ()) and e.get("concept_id") == concept_id]
    score = sum({"ok": 1.0, "partial": 0.5}.get(e["verdict"], 0.0) for e in rows)
    return {"answered": len(rows), "score": score, "rate": round(score / len(rows), 2) if rows else None}


# ---------------------------------------------------------------- §4.1 建錯題、§4.5 間隔複習

def lesson_candidates_from_events(events: Iterable[Mapping], items: Mapping | None = None) -> list[dict]:
    """新版個人正式首答（含操作預測）confidence ∈ {2, 3} 且 verdict = wrong → 錯題候選（§4.1）。

    partial 不建錯題；origin = ai 不建；依 (pack, concept, point) 去重，保留最早一筆；created_at 取該結算事件的
    occurred_at。「正式首答」依 is_first 判定，不論是否受助（見交付報告的待決問題）。"""
    out: dict[tuple, dict] = {}
    for e in _derived(events, items):
        if not _first_candidate(e) or e["verdict"] != "wrong" or e.get("confidence") not in (2, 3):
            continue
        key = (e["pack_id"], e["concept_id"], e["point_id"])
        out.setdefault(key, {"pack_id": e["pack_id"], "concept_id": e["concept_id"], "point_id": e["point_id"],
                             "bet_level": e["confidence"], "created_at": e["occurred_at"],
                             "source_event_id": e["event_id"]})
    return list(out.values())


def review_outcome(visit_events: Iterable[Mapping], items: Mapping | None = None) -> dict[str, bool]:
    """§4.5：本趟每個概念，依每個重點第一筆「獨立首答」的結果決定 all_ok。
    沒有獨立首答的概念不出現在結果中（不改間隔、階段或複習 XP）。"""
    derived = _derived(visit_events, items)
    member = _memberships(derived)
    firsts: dict[str, dict[str, str]] = {}
    for e in derived:                                    # derived 已依時間排序
        if "first" in member.get(e["event_id"], ()):
            firsts.setdefault(e["concept_id"], {}).setdefault(e["point_id"], e["verdict"])
    return {cid: all(v == "ok" for v in pts.values()) for cid, pts in firsts.items()}


# ---------------------------------------------------------------- §3.5 下一步

NEXT_TEMPLATES: dict[str, str] = {
    "next.lesson_due": "錯題本有一題到了再挑戰的時間，去試試看能不能自己答出來。",
    "next.sure_wrong": "上次你很有把握的那一題，結果和預想不同。換個情境再驗證一次吧。",
    "next.supported": "上次用了提示才完成。這次試著不看提示，自己做一次。",
    "next.try_yourself": "你看過大家怎麼做了，下次輪到你自己放旗預測看看。",
    "next.transfer": "你已經能在原本的情境答對，換一個新情境試試同一個道理。",
}
_RULES = ("next.lesson_due", "next.sure_wrong", "next.supported", "next.try_yourself", "next.transfer")


def next_step(point_order: list[str], events: Iterable[Mapping], due_points: set[str],
              items: Mapping | None = None) -> Optional[dict]:
    """一個概念只回一個建議（§3.5）：依規則順序取第一個成立者；同一級取 point_order 最前的重點。

    point_order：本概念在主題包中的重點順序。events：本人在本概念的事件。
    due_points：有「已到期、未結案」錯題的重點（由錯題本與 review.lesson_due 算出）。
    回傳 {template_id, point_id, basis: [event_id...]} 或 None。可進入的任務由呼叫端依 template_id 決定。"""
    derived = _derived(events, items)
    member = _memberships(derived)
    by_point: dict[str, list[dict]] = {}
    for e in derived:
        if e.get("point_id") and not e["flags"]["ai_item"]:
            by_point.setdefault(e["point_id"], []).append(e)

    def indep_ok_after(evs, t0):
        return [e for e in evs if e["verb"] in TRANSFER_VERBS and e["flags"]["independent"]
                and e["verdict"] == "ok" and order_key(e) > t0]

    def check(rule, pid) -> Optional[list[str]]:
        evs = by_point.get(pid, [])
        if rule == "next.lesson_due":
            return [] if pid in due_points else None
        if rule == "next.sure_wrong":
            hits = [e for e in evs if "sure_wrong" in member.get(e["event_id"], ()) and e["verdict"] == "wrong"
                    and not indep_ok_after(evs, order_key(e))]
            return [e["event_id"] for e in hits] or None
        if rule == "next.supported":
            hits = [e for e in evs if e["verb"] in TRANSFER_VERBS and not e["flags"]["independent"]
                    and not indep_ok_after(evs, order_key(e))]
            return [e["event_id"] for e in hits] or None
        if rule == "next.try_yourself":
            if any("first" in member.get(e["event_id"], ()) for e in evs):
                return None
            part = [e for e in evs if e["verb"] not in SETTLE_VERBS]
            return [e["event_id"] for e in part] or None
        if rule == "next.transfer":
            oks = [e for e in evs if e["verb"] in TRANSFER_VERBS and e["flags"]["independent"] and e["verdict"] == "ok"]
            if oks and not any(e["flags"]["is_transfer"] for e in evs):
                return [e["event_id"] for e in oks]
            return None
        raise AssertionError(rule)

    for rule in _RULES:
        for pid in point_order:
            basis = check(rule, pid)
            if basis is not None:
                return {"template_id": rule, "point_id": pid, "basis": basis}
    return None
