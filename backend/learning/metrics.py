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
from typing import Iterable, Mapping, Optional

from backend.game.scoring import calibration_points

from .events import (FIRST_VERBS, INPUT_MODES, NON_ASSESSED_VERBS, SETTLE_VERBS, TRANSFER_VERBS, UNANSWERED_REASONS,
                     derive_flags, order_key, parse_time, readable)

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


def _in_scope(e: Mapping, pack_id, concept_id, point_id, since, until, visit_id=None) -> bool:
    if visit_id is not None and e.get("visit_id") != visit_id:
        return False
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


def _first_candidate(e: Mapping, fl: Optional[Mapping] = None) -> bool:
    """首答類分母的候選：is_first 的 predicted／answered，排除 AI 段落、重講與反問。fl：旗標（省略＝e["flags"]）。"""
    if fl is None:
        fl = e["flags"]
    return (e["verb"] in FIRST_VERBS and fl["is_first"] and not fl["ai_item"]
            and e.get("qtype") not in NON_FIRST_QTYPES)


def _repair_opportunity(e: Mapping, by_root: dict[str, list[dict]]) -> bool:
    """§3.2 修正機會：同一 root_id 的任一事件 stage_after = variant，或 answered.repair_offered。"""
    if e.get("repair_offered"):
        return True
    return any(x.get("stage_after") == "variant" for x in by_root.get(e["attempt_id"], ()))


def _memberships(derived: list[dict], flags: Optional[list] = None) -> dict[str, set]:
    """flags（可省略）：與 derived 對齊的旗標 mapping；給了就不讀 e["flags"]（learning.aggregate 的前綴路徑：
    derived 是常駐列本身，旗標放在旁邊，不建合併 dict）。兩種形式結果相同；這裡只讀不寫。"""
    by_root: dict[str, list[dict]] = {}
    for e in derived:
        if e["verb"] in SETTLE_VERBS:
            by_root.setdefault(e["root_id"], []).append(e)
    out: dict[str, set] = {}
    for i, e in enumerate(derived):
        if e["verb"] not in SETTLE_VERBS:
            continue
        fl = e["flags"] if flags is None else flags[i]
        if fl["ai_item"]:
            continue
        ms: set = set()
        if _first_candidate(e, fl):
            if fl["independent"]:
                ms.add("first")
                if e.get("confidence") == 3:
                    ms.add("sure_wrong")
            else:
                ms.add("supported")
            if e["verdict"] in ("wrong", "partial") and _repair_opportunity(e, by_root):
                ms.add("repair")
        if e["verb"] in TRANSFER_VERBS and fl["is_transfer"]:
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
                     since=None, until=None, visit_id: str | None = None) -> dict:
    """本人的 first／supported／repair／transfer／sure_wrong（§3.2）。

    events：本人的全部事件（衍生旗標需要完整歷史）；篩選條件套在「進分母的那筆事件」上
    （repair 依原題的 occurred_at，§6「分母歸首答所在的趟次」）。所有指標先排除 ai_item。"""
    derived = _derived(events, items)
    return metrics_from_derived(derived, _memberships(derived), pack_id=pack_id, concept_id=concept_id,
                                point_id=point_id, since=since, until=until, visit_id=visit_id)


def metrics_from_derived(derived: list[dict], member: Mapping[str, set], *, pack_id: str | None = None,
                         concept_id: str | None = None, point_id: str | None = None,
                         since=None, until=None, visit_id: str | None = None,
                         flags: Optional[list] = None) -> dict:
    """personal_metrics 的後半：derived 已帶 flags（依全序）、member 為 _memberships(derived)。
    learning.aggregate 以「本趟事件 + 增量旗標狀態」呼叫，結果與 personal_metrics(全部歷史) 相同。
    flags（可省略）：與 derived 對齊的旗標，見 _memberships。"""
    scope = [e for e in derived if e["event_id"] in member
             and _in_scope(e, pack_id, concept_id, point_id, since, until, visit_id)]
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
    pairs = zip(derived, flags) if flags is not None else ((e, e["flags"]) for e in derived)
    tr_out["assisted"] = sum(1 for e, fl in pairs if fl["transfer_assisted"]
                             and _in_scope(e, pack_id, concept_id, point_id, since, until, visit_id))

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
BASIS_MAX = 10      # §3.5（R-1）：依據只列最近 10 筆事件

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
        if e.get("point_id") and not e["flags"]["ai_item"] and e["verb"] not in NON_ASSESSED_VERBS:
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
                return {"template_id": rule, "point_id": pid, "basis": basis[-BASIS_MAX:]}
    return None


# ================================================================ §7 試玩指標

MIN_STRATUM_USERS = 5        # §6：分層不足 5 人不單獨報告
EFFECT_GAP = 0.10            # §7.3：10 個百分點
_EFFECTIVE = ("predicted", "manipulated", "observed", "answered")   # §7.2 有效動作（文字送出 = answered）
_EPS = 1e-9


def quantiles(values: Iterable[float]) -> dict:
    """{n, median, p90}：median 為一般中位數；p90 用最近秩法（第 ⌈0.9n⌉ 小）。沒有資料時兩者為 None。"""
    xs = sorted(values)
    n = len(xs)
    if not n:
        return {"n": 0, "median": None, "p90": None}
    mid = n // 2
    median = xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2
    return {"n": n, "median": round(median, 3), "p90": round(xs[max(0, math.ceil(0.9 * n) - 1)], 3)}


def _by_visit(events: Iterable[Mapping]) -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = {}
    for e in sorted((dict(x) for x in events), key=order_key):
        out.setdefault((e["username"], e["visit_id"]), []).append(e)
    return out


def _intervals(visit_events: list[dict], encounter_id: str) -> list[tuple[datetime, Optional[datetime]]]:
    """§7.1 停留：encounter_entered 到下一筆同遭遇的 encounter_left。沒有離開紀錄時截到 visit_ended
    或本趟最後一筆事件（SPEC-EVENT §3 visit_ended 缺漏的截尾規則）。"""
    end = _t(visit_events[-1]["occurred_at"])
    out: list[tuple[datetime, Optional[datetime]]] = []
    start: Optional[datetime] = None
    for e in visit_events:
        if e["verb"] == "encounter_entered" and e.get("encounter_id") == encounter_id and start is None:
            start = _t(e["occurred_at"])
        elif start is not None and ((e["verb"] == "encounter_left" and e.get("encounter_id") == encounter_id)
                                    or e["verb"] == "visit_ended"):
            out.append((start, _t(e["occurred_at"])))
            start = None
    if start is not None:
        out.append((start, end))
    return out


def _dwell(intervals, a: datetime, b: datetime) -> float:
    return sum(max(0.0, (min(e, b) - max(s, a)).total_seconds()) for s, e in intervals)


def contacts(events: Iterable[Mapping], villagers: Optional[set[str]] = None) -> list[dict]:
    """§7.1 接觸：每人每趟每遭遇第一筆 encounter_entered {resume: false}，並算出三分法與各段停留秒數。

    villagers：只計這些遭遇（None＝所有 encounter_entered）。回傳每個接觸一筆：
    {user, visit_id, encounter_id, entered_at, group_size, path, category ∈ submitted|observed|unsubmitted,
     skips, first_action_s, first_feedback_s, wait_s, done_s, arm, team_key, mixed}。"""
    out = []
    for (user, visit_id), evs in _by_visit(events).items():
        started = next((e for e in evs if e["verb"] == "visit_started"), {})
        seen: set[str] = set()
        for e in evs:
            enc = e.get("encounter_id")
            if (e["verb"] != "encounter_entered" or e.get("resume") or enc in seen
                    or (villagers is not None and enc not in villagers)):
                continue
            seen.add(enc)
            t0 = _t(e["occurred_at"])
            mine = [x for x in evs if x.get("encounter_id") == enc and _t(x["occurred_at"]) >= t0]
            # 結算事件寫在揭曉時，但 occurred_at 是鎖定時刻：也要納入
            mine += [x for x in evs if x.get("encounter_id") == enc and x["verb"] in SETTLE_VERBS and x not in mine]
            iv = _intervals(evs, enc)
            submitted = any(x["verb"] in FIRST_VERBS for x in mine)
            observing = any(x["verb"] == "revealed" and x.get("revealed_as") == "observing" for x in mine)
            category = "submitted" if submitted else "observed" if observing else "unsubmitted"

            def dwell_to(ts: Optional[datetime]) -> Optional[float]:
                return None if ts is None else round(_dwell(iv, t0, ts), 3)

            acts = [_t(x["occurred_at"]) for x in mine if x["verb"] in _EFFECTIVE]
            feedback = [_t(x["occurred_at"]) for x in mine if x["verb"] == "revealed" and x.get("revealed_as") == "locked"]
            feedback += [_t(x["settled_at"]) for x in mine if x["verb"] == "answered"]
            done = [_t(x["occurred_at"]) for x in mine if x["verb"] in SETTLE_VERBS and x.get("stage_after") == "done"]
            sizes = [x["group_size"] for x in mine if x.get("group_size")]
            group_size = sizes[0] if sizes else (1 if e.get("path") == "solo_lab" else None)
            wait = None
            locked = [x for x in mine if x["verb"] == "predicted"]
            if locked and group_size and group_size >= 2:
                lk = locked[0]
                rv = next((x for x in mine if x["verb"] == "revealed" and x.get("ready_at")), None)
                ready = _t(rv["ready_at"]) if rv else _t(lk["settled_at"])     # 無揭曉：以組關閉（結算）時刻
                wait = dwell_to(ready) - dwell_to(_t(lk["occurred_at"]))
            out.append({"user": user, "visit_id": visit_id, "encounter_id": enc, "entered_at": e["occurred_at"],
                        "path": e.get("path"), "group_size": group_size, "category": category,
                        "skips": [x["skip_reason"] for x in mine if x["verb"] == "skipped"],
                        "first_action_s": dwell_to(min(acts)) if acts else None,
                        "first_feedback_s": dwell_to(min(feedback)) if feedback else None,
                        "wait_s": wait, "done_s": dwell_to(min(done)) if done else None,
                        "arm": started.get("arm"), "team_key": started.get("team_key"),
                        "mixed": bool(started.get("mixed"))})
    return out


def playtest_summary(contact_rows: list[dict]) -> dict:
    """§7.2 意願與節奏（一組、一個試玩版本的接觸）。strata 是未遮蔽的原始分層，對外輸出前請經 suppress_small。"""
    n = len(contact_rows)

    def count(cat):
        return ratio(sum(c["category"] == cat for c in contact_rows), n)

    group = [c for c in contact_rows if (c["group_size"] or 0) >= 2]
    timeouts = sum(c["skips"].count("predict_timeout") for c in contact_rows)
    strata: dict = {}
    for c in contact_rows:
        s = strata.setdefault(c["group_size"], {"contacts": 0, "submitted": 0, "users": set()})
        s["contacts"] += 1
        s["submitted"] += c["category"] == "submitted"
        s["users"].add(c["user"])
    return {
        "contacts": n,
        "submitted": count("submitted"), "observed": count("observed"), "unsubmitted": count("unsubmitted"),
        "first_action": quantiles(c["first_action_s"] for c in contact_rows if c["first_action_s"] is not None),
        "first_feedback": quantiles(c["first_feedback_s"] for c in contact_rows if c["first_feedback_s"] is not None),
        "wait": quantiles(c["wait_s"] for c in contact_rows if c["wait_s"] is not None),
        "done": quantiles(c["done_s"] for c in contact_rows if c["done_s"] is not None),
        "timeouts": {"predict_timeout": timeouts,
                     "chose_observe": sum(c["skips"].count("chose_observe") for c in contact_rows),
                     "group_contacts": len(group),
                     "rate": round(timeouts / len(group), 2) if group else None},
        "strata": {k: {**v, "users": len(v["users"])} for k, v in strata.items()},
    }


def main_comparison(contact_rows: list[dict]) -> dict[str, list[dict]]:
    """§7.1 兩組：只取已登錄組別（arm）且非臨時混隊的接觸；混隊另列；未登錄者不進主要比較。"""
    out: dict[str, list[dict]] = {"lab": [], "text": [], "mixed": []}
    for c in contact_rows:
        if c["mixed"]:
            out["mixed"].append(c)
        elif c["arm"] in ("lab", "text"):
            out[c["arm"]].append(c)
    return out


def suppress_small(strata: Mapping, min_users: int = MIN_STRATUM_USERS) -> dict:
    """§6、PM Q14：分層不足 min_users 位不同玩家時不單獨報告（只併入總數）。"""
    return {k: (dict(v) if v.get("users", 0) >= min_users else {"suppressed": True}) for k, v in strata.items()}


def voluntary_extra(events: Iterable[Mapping], excluded_encounters: set[str]) -> dict:
    """§7.2 已可過關後自願再接一題：gate_reached 之後，同一趟又進入非關主、非老學者的遭遇並提交。

    分母：gate_reached（每人每趟每區 1 次）。提交：該遭遇的 predicted／answered（見交付報告：非教具題型
    在 P0 不寫結算事件，寶箱等提交需 W2 決定以何事件代表）。「又進入」：關門後 resume=false 的進入；
    resume=true（重新連線）只在該遭遇本趟關門前沒有進入過時才算（重連回到關門前就開始的遭遇不是又進入）。"""
    num = den = 0
    for (_, _), evs in _by_visit(events).items():
        gates = {}
        for e in evs:
            if e["verb"] == "gate_reached":
                gates.setdefault(e["zone"], e)
        for g in gates.values():
            den += 1
            tg = order_key(g)
            before = {e["encounter_id"] for e in evs if e["verb"] == "encounter_entered" and order_key(e) <= tg}
            entered = {e["encounter_id"] for e in evs if e["verb"] == "encounter_entered" and order_key(e) > tg
                       and e["encounter_id"] not in excluded_encounters
                       and (not e.get("resume") or e["encounter_id"] not in before)}
            if any(e["verb"] in FIRST_VERBS and e.get("encounter_id") in entered and order_key(e) > tg for e in evs):
                num += 1
    return ratio(num, den)


def _union_seconds(intervals: list[tuple[datetime, datetime]], since: Optional[datetime] = None) -> float:
    """區間聯集的秒數（重疊不重複計）；since：只計這個時刻之後的部分。"""
    total, cur_s, cur_e = 0.0, None, None
    for s_, e_ in sorted(intervals):
        if since is not None:
            s_ = max(s_, since)
            if e_ <= s_:
                continue
        if cur_e is None or s_ > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s_, e_
        else:
            cur_e = max(cur_e, e_)
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return total


def continuation_stats(events: Iterable[Mapping], continuation_labs: set[str]) -> dict:
    """§7.2 離組續做至離開的總歷時：本人在續做實例（P24）內的停留秒數；另列從本人提前揭曉
    到收尾的秒數；離線寬限期滿另列中斷（不當成已恢復）。continuation_labs：續做實例的 lab_id（W2 提供）。
    旗標開的 continue_solo（W4 整合裁定 I-6）與 P24 一樣以 left_reason=leave 離開，照同一規則計。

    §7「時間」：每人、每趟、每個續做實例一個樣本＝各段停留（encounter_entered 到下一筆本實例的
    encounter_left）的聯集秒數：離線不算，重新連線（resume）不另成樣本，沒有離開就再進入（新的登入取代
    半開的連線）的重疊不重複計。最後一段沒有離開，或最後的離開是 disconnect 且本趟寬限期滿結束：
    記中斷一次、不出樣本。揭曉到收尾：每個實例最多一個樣本＝第一筆揭曉之後的停留秒數。"""
    totals, wraps, interrupted = [], [], 0
    for (_, _), evs in _by_visit(events).items():
        ended_grace = any(e["verb"] == "visit_ended" and e.get("end_reason") == "grace_expired" for e in evs)
        stays: dict[tuple, list] = {}                 # (lab_id, encounter_id) → [(進入, 離開或 None)]
        last_leave: dict[tuple, Mapping] = {}
        open_: dict[tuple, datetime] = {}
        for e in evs:
            if e["verb"] == "encounter_entered" and e.get("lab_id") in continuation_labs:
                k = (e["lab_id"], e["encounter_id"])
                stays.setdefault(k, [])
                open_.setdefault(k, _t(e["occurred_at"]))       # 已在內（沒有離開）：重疊，不另起一段
            elif e["verb"] == "encounter_left":
                # I-6：continue_solo 同一時刻先寫原組的 encounter_left {leave, 原組 lab_id}；帶 lab_id 的離開只認本實例
                for k in [k for k in open_ if k[1] == e.get("encounter_id") and e.get("lab_id") in (None, k[0])]:
                    stays[k].append((open_.pop(k), _t(e["occurred_at"])))
                    last_leave[k] = e
        for k, iv in stays.items():
            leave = last_leave.get(k)
            if k in open_ or leave is None or (leave.get("left_reason") == "disconnect" and ended_grace):
                interrupted += 1
                continue
            totals.append(_union_seconds(iv))
            rv = next((x for x in evs if x["verb"] == "revealed" and x.get("lab_id") == k[0]), None)
            if rv is not None and _t(rv["occurred_at"]) <= max(b for _, b in iv):
                wraps.append(_union_seconds(iv, since=_t(rv["occurred_at"])))
    return {"total": quantiles(totals), "reveal_to_wrap": quantiles(wraps), "interrupted": interrupted}


def leave_latency(pairs: Iterable[tuple[str, str]], never_left: int = 0) -> dict:
    """§7.2 離開回應延遲（毫秒）：(Server 收到離開的時刻, 本人下一個合法互動被允許的時刻)。
    解除時刻不在事件欄位中，由 Server 端計時提供（W2）。另列至趟次結束仍未按離開的人數。"""
    ms = [(_t(b) - _t(a)).total_seconds() * 1000 for a, b in pairs]
    return {**quantiles(round(x, 3) for x in ms), "never_left": never_left}


# ---------------------------------------------------------------- §7.4 回訪、SPEC-JOURNEY §5

def return_visits(events: Iterable[Mapping], now: datetime, legacy: set[tuple[str, str]] = frozenset(),
                  window_h: tuple[float, float] = (24, 48)) -> dict:
    """次日回訪（預設 [24, 48) 小時）或第七日回訪（window_h = (168, 192)）。

    首次登島：本人 × 主題包最早的 visit_started；legacy 中的 (user, pack_id) 已有無版本舊報告，不算首次登島。
    分母：now ≥ 首次登島 + 窗口上界的首次登島者（不論首次的 entry_source）。每人每窗口只算一次，
    來源依窗口內第一趟的 entry_source。有 unknown 時自發回訪率為 None，區間 [self/分母, (self+unknown)/分母]。
    有效回訪：窗口內任一新趟的 first_action 也落在窗口內。"""
    lo_h, hi_h = window_h
    starts: dict[tuple[str, str], list[dict]] = {}
    firsts: dict[str, dict] = {}
    for e in sorted((dict(x) for x in events), key=order_key):
        if e["verb"] == "visit_started":
            starts.setdefault((e["username"], e["pack_id"]), []).append(e)
        elif e["verb"] == "first_action":
            firsts.setdefault(e["visit_id"], e)
    den = returned = effective = 0
    by_source = {"self": 0, "assigned": 0, "unknown": 0}
    for key, visits in starts.items():
        if key in legacy:
            continue
        first = _t(visits[0]["occurred_at"])
        if (now - first).total_seconds() < hi_h * 3600:
            continue
        den += 1
        lo, hi = first.timestamp() + lo_h * 3600, first.timestamp() + hi_h * 3600
        in_window = [v for v in visits[1:] if lo <= _t(v["occurred_at"]).timestamp() < hi]
        if not in_window:
            continue
        returned += 1
        by_source[in_window[0].get("entry_source", "unknown")] += 1
        if any(v["visit_id"] in firsts and lo <= _t(firsts[v["visit_id"]]["occurred_at"]).timestamp() < hi
               for v in in_window):
            effective += 1
    lo_rate = round(by_source["self"] / den, 2) if den else None
    hi_rate = round((by_source["self"] + by_source["unknown"]) / den, 2) if den else None
    return {"den": den, "returned": ratio(returned, den), "effective": ratio(effective, den),
            "by_source": by_source,
            "spontaneous": None if by_source["unknown"] or not den else ratio(by_source["self"], den),
            "spontaneous_interval": [lo_rate, hi_rate], "unknown_note": by_source["unknown"]}


def first_minute(events: Iterable[Mapping], now: datetime, window_s: float = 60.0) -> dict:
    """SPEC-JOURNEY §5、AC-JNY-01：進島 window_s 秒內有效行動率，與進島至首次行動時間。

    單位：每人每主題包首次登島的那一趟。first_action 在窗口內 → 分子與分母；趟次已結束或已滿窗口 →
    只進分母（納入提前離開者）；仍在進行且未滿窗口 → pending（另列，不進分母）。"""
    by_visit = _by_visit(events)
    seen: set[tuple[str, str]] = set()
    acted = den = pending = 0
    times = []
    for (user, visit_id), evs in sorted(by_visit.items(), key=lambda kv: order_key(kv[1][0])):
        start = next((e for e in evs if e["verb"] == "visit_started"), None)
        if start is None or (user, start["pack_id"]) in seen:
            continue
        seen.add((user, start["pack_id"]))
        t0 = _t(start["occurred_at"])
        fa = next((e for e in evs if e["verb"] == "first_action"), None)
        if fa is not None:
            times.append((_t(fa["occurred_at"]) - t0).total_seconds())
        ended = any(e["verb"] == "visit_ended" for e in evs)
        if not ended and (now - t0).total_seconds() < window_s:
            pending += 1
            continue
        den += 1
        if fa is not None and (_t(fa["occurred_at"]) - t0).total_seconds() < window_s:
            acted += 1
    return {"acted": ratio(acted, den), "pending": pending, "time_to_first_action": quantiles(times)}


# ---------------------------------------------------------------- §7.3 探針、不確定性、判讀

def probe_metrics(events: Iterable[Mapping], probe_items: set[str]) -> dict:
    """探針作答率 = probe_offered 中 probe_outcome = answered 的筆數 / probe_offered 筆數；
    探針正確率 = 探針的獨立首答中 ok 的筆數 / 探針的獨立首答數（partial 進分母；受助另列不進分母）。"""
    evs = [dict(e) for e in events]
    offered = [e for e in evs if e["verb"] == "probe_offered" and e.get("item_id") in probe_items]
    by_user: dict[str, list[dict]] = {}
    for e in evs:
        by_user.setdefault(e["username"], []).append(e)
    num = den = assisted = 0
    for user_events in by_user.values():
        derived = derive_flags(user_events)
        for e in derived:
            if e["verb"] in FIRST_VERBS and e.get("item_id") in probe_items and e["flags"]["is_first"]:
                if e["flags"]["independent"]:
                    den += 1
                    num += e["verdict"] == "ok"
                else:
                    assisted += 1
    return {"answer_rate": ratio(sum(e.get("probe_outcome") == "answered" for e in offered), len(offered)),
            "accuracy": ratio(num, den), "assisted": assisted}


def team_bootstrap_ci(units: Mapping[str, tuple[int, int]], n_boot: int = 2000, seed: int = 0,
                      alpha: float = 0.05) -> Optional[tuple[float, float]]:
    """以隊伍為重抽樣單位的 bootstrap 百分位區間（§7.3、PM Q14）。units：{team_key: (分子, 分母)}；
    統計量為合併比率 Σ分子 / Σ分母。固定種子可重現。"""
    teams = [v for v in units.values() if v[1] > 0]
    if not teams:
        return None
    rng = random.Random(seed)
    stats = []
    for _ in range(n_boot):
        pick = [teams[rng.randrange(len(teams))] for _ in teams]
        stats.append(sum(p[0] for p in pick) / sum(p[1] for p in pick))
    stats.sort()
    lo = stats[max(0, math.floor(alpha / 2 * n_boot))]
    hi = stats[min(n_boot - 1, math.ceil((1 - alpha / 2) * n_boot) - 1)]
    return (round(lo, 4), round(hi, 4))


def faster_but_transfer_drop(lab: Mapping, text: Mapping, prev_transfer: Optional[float] = None) -> dict:
    """§7.3 判讀。lab／text：{completion_median, probe_rate, transfer_rate, observe_unsub_rate}（未四捨五入）。

    - faster_invalid：操作版的觀摩加未提交離開比例比文字版高 ≥ 10 個百分點，「變快」不成立。
    - faster：操作版完成時間中位數較短，且 faster_invalid 不成立。
    - transfer_drop：操作版探針正確率比文字版低 ≥ 10 個百分點，或 transfer 比上一輪低 ≥ 10 個百分點。
    - pause_expansion：transfer_drop 成立即暫停擴大（未達門檻不代表沒有傷害，報告須寫「無法排除」）。"""
    invalid = lab["observe_unsub_rate"] - text["observe_unsub_rate"] >= EFFECT_GAP - _EPS
    faster = lab["completion_median"] < text["completion_median"] and not invalid
    drop = text["probe_rate"] - lab["probe_rate"] >= EFFECT_GAP - _EPS
    if prev_transfer is not None and prev_transfer - lab["transfer_rate"] >= EFFECT_GAP - _EPS:
        drop = True
    return {"faster": faster, "transfer_drop": drop, "pause_expansion": drop, "faster_invalid": invalid}


# ---------------------------------------------------------------- §7.7 合作功能的試玩指標（W4 PM-2）

COOP_FLAGS = ("lab_roles", "lab_continue_solo", "strategy_registry_enabled", "cross_pack_recall")
_BUCKETS = ("on", "off", "unknown", "mixed")
_LAB_MEMBER_VERBS = ("predicted", "skipped", "revealed")
_NON_OPERATOR_ACTS = ("observed", "provided_evidence", "revised")


def _visit_features(events: list[dict]) -> dict[tuple[str, str], Optional[frozenset]]:
    """(username, visit_id) → 本趟開啟的旗標；visit_started 沒有 features（P0、舊資料）→ None（未知）。"""
    out: dict[tuple[str, str], Optional[frozenset]] = {}
    for e in events:
        k = (e["username"], e["visit_id"])
        if e["verb"] == "visit_started":
            out[k] = frozenset(e["features"]) if e.get("features") is not None else None
        else:
            out.setdefault(k, None)
    return out


def _side(feats: Optional[frozenset], flag: str) -> str:
    return "unknown" if feats is None else ("on" if flag in feats else "off")


def coop_trial_metrics(events: Iterable[Mapping], items: Mapping | None = None) -> dict:
    """§7.7：{flag: {"on"|"off"|"unknown"|"mixed": {non_operator, resume_wait, no_typing, transfer}}}。

    events：所有試玩玩家的事件（Server 端彙總，輸出不含帳號）。實驗層級的 (a)(b) 取組員各趟旗標，
    不一致時歸「mixed」；個人層級的 (c)(d) 依本人該趟的旗標。"""
    evs, _ = readable(events)
    evs = sorted(evs, key=order_key)
    feats = _visit_features(evs)
    by_user: dict[str, list[dict]] = {}
    for e in evs:
        by_user.setdefault(e["username"], []).append(e)
    derived = {u: _derived(x, items) for u, x in by_user.items()}
    member = {u: _memberships(d) for u, d in derived.items()}

    labs: dict[str, dict] = {}
    for e in evs:
        lid = e.get("lab_id")
        if not lid:
            continue
        lb = labs.setdefault(lid, {"members": {}, "size": None, "ops": [], "acts": set(), "revealed": False})
        if e["verb"] in _LAB_MEMBER_VERBS:
            lb["members"].setdefault(e["username"], feats.get((e["username"], e["visit_id"])))
            if e.get("group_size"):
                lb["size"] = max(lb["size"] or 0, e["group_size"])
        if e["verb"] == "manipulated":
            lb["ops"].append(e)
        if e["verb"] in _NON_OPERATOR_ACTS:
            lb["acts"].add(e["username"])
        if e["verb"] == "revealed":
            lb["revealed"] = True

    out: dict = {}
    for flag in COOP_FLAGS:
        acc = {b: {"na": [0, 0], "by_size": {}, "waits": [], "unresumed": 0, "nt": [0, 0], "tr": [0, 0, 0]}
               for b in _BUCKETS}
        for lb in labs.values():
            sides = {_side(f, flag) for f in lb["members"].values()}
            b = sides.pop() if len(sides) == 1 else ("mixed" if sides else None)
            if b is None:
                continue
            a = acc[b]
            if (lb["size"] or 1) >= 2:                                       # (a)
                operators = {o["username"] for o in lb["ops"]}
                for u in lb["members"]:
                    if u in operators:
                        continue
                    hit = int(u in lb["acts"])
                    a["na"][0] += hit
                    a["na"][1] += 1
                    cell = a["by_size"].setdefault(lb["size"], [0, 0])
                    cell[0] += hit
                    cell[1] += 1
            prev = None                                                       # (b)
            for o in lb["ops"]:
                if prev is not None and o["username"] != prev["username"]:
                    a["waits"].append((_t(o["occurred_at"]) - _t(prev["occurred_at"])).total_seconds())
                prev = o
            if lb["ops"] and not lb["revealed"]:
                a["unresumed"] += 1
        for u, d in derived.items():                                          # (c)(d)
            for e in d:
                if e["verb"] not in SETTLE_VERBS or e["flags"]["ai_item"]:
                    continue
                a = acc[_side(feats.get((u, e["visit_id"])), flag)]
                a["nt"][0] += int(e.get("modality") == "operate")
                a["nt"][1] += 1
                if e["verb"] in TRANSFER_VERBS and "transfer" in member[u].get(e["event_id"], ()):
                    a["tr"][0] += int(e["verdict"] == "ok")
                    a["tr"][1] += 1
                if e["verb"] in TRANSFER_VERBS and e["flags"]["transfer_assisted"]:
                    a["tr"][2] += 1
        out[flag] = {b: {
            "non_operator": {**ratio(*a["na"]),
                             "by_group_size": {k: ratio(*v) for k, v in sorted(a["by_size"].items())}},
            "resume_wait": {**quantiles(a["waits"]), "unresumed": a["unresumed"]},
            "no_typing": ratio(*a["nt"]),
            "transfer": {**ratio(*a["tr"][:2]), "assisted": a["tr"][2]},
        } for b, a in acc.items()}
    return out


# ---------------------------------------------------------------- §7.8 關主作答方式、未作答與免打字（W5 G08、G11）

TYPING_FREE_SCOPES = ("seed", "pack")


def _check_typing_free(tf) -> Optional[dict]:
    """開局的免打字檢查（contract §G.5；backend-core 存在 sessions.settings_json["typing_free"]）：
    {ok: bool, gaps: [{zone（-1 = 山頂關主）, reason, scope ∈ {seed, pack}}], teacher_notes?: [str]}。"""
    if tf is None:
        return None
    if not (isinstance(tf, Mapping) and {"ok", "gaps"} <= set(tf) <= {"ok", "gaps", "teacher_notes"}
            and isinstance(tf["ok"], bool) and isinstance(tf["gaps"], list)):
        raise ValueError("typing_free must be {ok: bool, gaps: list, teacher_notes?: list}")
    notes = tf.get("teacher_notes", [])
    if not (isinstance(notes, list) and all(isinstance(n, str) for n in notes)):
        raise ValueError("typing_free teacher_notes must be a list of strings")
    gaps = []
    for g in tf["gaps"]:
        if not (isinstance(g, Mapping) and set(g) == {"zone", "reason", "scope"} and isinstance(g["zone"], int)
                and not isinstance(g["zone"], bool) and isinstance(g["reason"], str) and g["reason"]
                and g["scope"] in TYPING_FREE_SCOPES):
            raise ValueError("typing_free gap must be {zone: int, reason: str, scope: seed|pack}")
        gaps.append({"zone": g["zone"], "reason": g["reason"], "scope": g["scope"]})
    out = {"ok": tf["ok"], "gaps": gaps}
    if "teacher_notes" in tf:
        out["teacher_notes"] = list(notes)
    return out


def _verdict_row() -> dict:
    return {"answered": 0, "ok": 0, "partial": 0, "wrong": 0}


def boss_round_report(events: Iterable[Mapping], typing_free: Optional[Mapping] = None) -> dict:
    """SPEC-EXP-LEARN §7.8：講解依輸入方式分列（缺 input_mode 讀 text）、組句（操作推理）另列、
    未作答三種原因與選擇畫面開啟毫秒、關主缺題、隊友等離線者的額外毫秒（W6-5 b）、迷霧怪追問的結果次數、免打字檢查（原樣帶入，形狀不符丟 ValueError）。
    不進個人分析；未作答與缺題不影響任何個人指標。"""
    kept, _ = readable(events)
    explain = {m: _verdict_row() for m in INPUT_MODES}
    compose = _verdict_row()
    unanswered: dict[str, list] = {r: [] for r in UNANSWERED_REASONS}
    counts = {r: 0 for r in UNANSWERED_REASONS}
    shortage: list[str] = []
    waits: list[float] = []
    monster = {o: 0 for o in ("answered", "skipped", "left")}
    for e in sorted(kept, key=order_key):
        verb = e["verb"]
        if verb == "followup_offered" and e.get("asker") == "monster":     # 追問次數；不進任何重點
            monster[e["followup_outcome"]] += 1
            continue
        if verb == "answered" and e.get("origin") != "ai" and e.get("qtype") not in NON_FIRST_QTYPES:
            if e.get("answer_kind") == "compose":
                row = compose
            elif e.get("modality") == "text":
                row = explain[e.get("input_mode") or "text"]
            else:
                continue
            row["answered"] += 1
            row[e["verdict"] if e["verdict"] in ("ok", "partial") else "wrong"] += 1
        elif verb == "unanswered":
            counts[e["unanswered_reason"]] += 1
            if e.get("mode_open_ms") is not None:
                unanswered[e["unanswered_reason"]].append(float(e["mode_open_ms"]))
        elif verb == "boss_material_shortage":
            shortage.append(e["encounter_id"])
        elif verb == "boss_waited":                      # W6-5 b：每位等待的隊友每回合一筆
            waits.append(float(e["offline_wait_ms"]))
    return {"explain": explain, "compose": compose,
            "unanswered": {r: {"n": counts[r], "mode_open_ms": quantiles(unanswered[r])} for r in UNANSWERED_REASONS},
            "material_shortage": {"n": len(shortage), "encounters": sorted(set(shortage))},
            "monster_followups": monster,
            "offline_wait": {"n": len(waits), "ms": quantiles(waits)},
            "typing_free": _check_typing_free(typing_free)}
