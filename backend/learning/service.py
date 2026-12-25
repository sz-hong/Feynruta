"""場次結束後的學習紀錄與查詢（specs/interfaces.md §5.6、§6.8）。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from backend.store.db import Conflict, Duplicate

from . import badges as badge_rules
from . import report_agg
from .review import INTERVALS, REVIEW_XP, challenge, d1_end_of, lesson_candidates, lesson_due, next_mastery
from .stages import next_stage
from .events import order_key, parse_time
from .analysis import build_analysis, load_history, pack_items, point_order
from .events import readable, row_to_event
from .metrics import metric_membership, review_outcome
from .stats import SKILLS, VERDICT_SCORE, report_tallies  # noqa: F401  （SKILLS、VERDICT_SCORE 沿用原名匯出）

log = logging.getLogger(__name__)
LONG_INTERVAL_LEVEL = INTERVALS.index(14)
PROFILE_PAGE = 64
REPORT_AGG_PAGE = 64          # 彙總重建：每批解壓的報告數（在執行緒；批與批之間讓出事件迴圈）


MAX_DAILY = 5
MIN_DAILY = 3


async def daily_items(db, pack, user: str, now: datetime, rng: random.Random) -> list[dict]:
    """每日一橋的題目（interfaces §6.8）：到期錯題 → 到期概念 → 不足 3 題時補練習題，最多 5 題。"""
    known = {c.concept_id for c in pack.concepts}
    items: list[dict] = []
    used: set[tuple[str, str]] = set()

    def add(kind, cid, pid, lesson_id=None):
        items.append({"item_id": f"d{len(items) + 1}", "kind": kind, "concept_id": cid, "point_id": pid,
                      "lesson_id": lesson_id})
        used.add((cid, pid))

    for e in await db.lessons(user):
        if len(items) >= MAX_DAILY:
            break
        if e["pack_id"] != pack.pack_id or e["resolved_at"] is not None or e["concept_id"] not in known:
            continue
        if lesson_due(e, now) and (e["concept_id"], e["point_id"]) not in used:
            add("lesson", e["concept_id"], e["point_id"], e["id"])
    for m in await db.mastery_list(user):
        if len(items) >= MAX_DAILY:
            break
        if m["pack_id"] != pack.pack_id or m["concept_id"] not in known or m["next_due"] > now:
            continue
        points = [p.point_id for p in pack.concept(m["concept_id"]).points
                  if (m["concept_id"], p.point_id) not in used]
        if points:
            add("concept", m["concept_id"], rng.choice(points))
    if len(items) < MIN_DAILY:
        played = [m["concept_id"] for m in await db.mastery_list(user)
                  if m["pack_id"] == pack.pack_id and m["concept_id"] in known]
        source = played or [c.concept_id for c in pack.concepts]
        pool = [(cid, p.point_id) for cid in source for p in pack.concept(cid).points if (cid, p.point_id) not in used]
        rng.shuffle(pool)
        for cid, pid in pool[:MIN_DAILY - len(items)]:
            add("practice", cid, pid)
    return items


async def record_session(db, pack, game, session_id: int, now: datetime) -> dict[str, dict]:
    reports = game.learning_report()
    await db.save_replay(session_id, game.replay_data())
    updates: dict[str, dict] = {}
    for user, report in reports.items():
        updates[user] = await record_report(db, pack, user, report, session_id, now)
    return updates


_SOURCE_OF_MODE = {"naval": "naval", "fib": "bluff", "expedition": "expedition"}   # SPEC-EXP-SYNC §2.6
_LESSON_FIELDS = ("d1_done", "due_d7", "resolved_at")


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _agg_capable(db) -> bool:
    return hasattr(db, "report_agg_state") and hasattr(db, "report_page_sync")


async def load_report_agg(db, user: str, *, persist: bool = False) -> "report_agg.ReportAgg":
    """本人的報告彙總（QA W5）：彙總列的版本與 session_results 指紋（份數、最大 rowid）都相符就只讀這一列；
    否則（舊資料庫第一次、規則或版本改變、彙總以外的寫入或刪除）分批重建：每批在執行緒讀出並解壓，
    批與批之間回到事件迴圈。record_report 不在這裡寫回（由它自己的交易 put_report_agg 寫）；
    persist=True（GET /me/profile 等唯讀路徑）時以 store_report_agg 有條件寫回，免得每次瀏覽都重建。"""
    agg = await _fresh_report_agg(db, user)
    if agg is not None:
        return agg
    agg = report_agg.ReportAgg()
    after = None
    max_rowid = 0                                       # 指紋用所有列的最大 rowid（排序最後一列不一定最大）
    while True:
        page = await asyncio.to_thread(db.report_page_sync, user, after, REPORT_AGG_PAGE)
        if page:
            after = page[-1]["_key"]
            max_rowid = max(max_rowid, max(r["_key"][2] for r in page))
            report_agg.rebuild_chunk(agg, page)
        if len(page) < REPORT_AGG_PAGE:
            break
    if persist:
        await _persist_report_agg(db, user, agg, max_rowid)
    return agg


async def _fresh_report_agg(db, user: str) -> Optional["report_agg.ReportAgg"]:
    """彙總列仍有效就回傳，否則 None。"""
    st = await db.report_agg_state(user)
    row = st["row"]
    if (row is not None and row["version"] == report_agg.VERSION and row["n_reports"] == st["count"]
            and row["max_rowid"] == st["max_rowid"]):
        return report_agg.ReportAgg.loads(row["agg_json"])
    return None


async def _persist_report_agg(db, user: str, agg: "report_agg.ReportAgg", max_rowid: int) -> None:
    """有條件寫回（指紋仍相符才寫，見 UnitOfWork.store_report_agg）。寫入失敗不影響讀取結果。"""
    try:
        async with db.transaction() as tx:
            tx.store_report_agg(user, report_agg.VERSION, agg.n, max_rowid, agg.dumps())
    except Exception:                                   # 只是快取；下次需要時再重建
        log.warning("report aggregate write-back failed for one user", exc_info=True)


async def _read_state(db, pack_id: str, user: str, chapters: list[str], with_history: bool = False) -> dict:
    """交易前讀好 record_report 需要的一切（SPEC-EXP-SYNC §2.3「讀取」）。交易區塊內不能讀。
    報告：可用彙總的資料庫只讀 report_agg（一列）；否則（測試用的記憶體資料庫）照舊讀全部報告。
    錯題本：可用時只讀未結案的列，已結案的只取筆數（resolved_lessons，獎章的 flips 用）。"""
    split = hasattr(db, "unresolved_lessons") and hasattr(db, "resolved_lesson_count")
    lessons = await db.unresolved_lessons(user) if split else await db.lessons(user)
    attempts = {e["id"]: await db.lesson_attempts(e["id"]) for e in lessons if e["resolved_at"] is None}
    stages = {}
    recent = {}
    for ch in chapters:
        stages[ch] = (await db.get_stage(user, pack_id, ch))[0]
        recent[ch] = await db.recent_concept_results(user, pack_id, ch, 3)
    return {"lessons": lessons, "attempts": attempts, "mastery_list": await db.mastery_list(user),
            "stages": stages, "recent": recent, "badges": await db.badges(user),
            **({"resolved_lessons": await db.resolved_lesson_count(user)} if split else {}),
            **({"report_agg": await load_report_agg(db, user)} if _agg_capable(db)
               else {"reports": await db.reports(user)}),
            "history": await load_history(db, user) if with_history else []}


def _retrieval_events(evidence) -> list[dict]:
    """§4.3：可觸發再提取的結算事件：predicted／answered、assistance 為空、origin = pack（不看 seen_before）。"""
    out = []
    for e in sorted((dict(x) for x in evidence), key=order_key):
        if (e.get("verb") in ("predicted", "answered") and not e.get("assistance") and e.get("origin") == "pack"
                and e.get("qtype") not in ("retell", "followup") and e.get("point_id")):
            out.append(e)
    return out


def _plan_report(pack, user: str, report: dict, session_id: int, now: datetime, st: dict, *, visit_id: str,
                 expansion: bool, evidence) -> tuple[list, dict]:
    """依讀好的狀態算出整筆交易的語句（ops：tx → None）與 LEARNING_UPDATE。純計算，不碰資料庫。"""
    pid_pack = pack.pack_id
    ops: list = []
    update = {"xp_awarded": [], "new_badges": [], "lesson_added": 0, "stage_changes": []}
    xp = update["xp_awarded"]
    if evidence is not None and report.get("summary_version") is not None and visit_id:
        # §6：本趟的 analysis 存進報告的 expedition（重播保留當時結果；只有本人讀得到自己的報告）
        due = {(e["concept_id"], e["point_id"]) for e in st["lessons"]
               if e["pack_id"] == pid_pack and lesson_due(e, now)}
        view = st.get("history_view")
        if view is not None:                          # 增量彙總（§6；等於下一行的全量重算）
            analysis = view.analysis(pack, evidence, visit_id=visit_id, due_points=due)
        else:
            analysis = build_analysis(list(st.get("history", ())) + list(evidence), items=pack_items(pack),
                                      point_order=point_order(pack), due_points=due, pack_id=pid_pack,
                                      visit_id=visit_id)
        report = {**report, "expedition": {**(report.get("expedition") or {}), "analysis": analysis}}
    ops.append(lambda tx: tx.save_session_result(session_id, user, report["mode"], report, report["stars"],
                                                 report["xp"], now, visit_id))
    current = {**report, "session_id": session_id, "ended_at": _iso(now)}
    new_agg = None
    if st.get("report_agg") is not None:                # 緊接在插入之後（put_report_agg 依 last_insert_rowid）
        new_agg = st["report_agg"].copy().add(current)
        agg_json = new_agg.dumps()
        ops.append(lambda tx: tx.put_report_agg(user, report_agg.VERSION, new_agg.n, agg_json))
    if report.get("kind") == "participation":          # §5.2：參與摘要只寫報告本身
        return ops, update
    lessons = {e["id"]: dict(e) for e in st["lessons"]}
    attempts = {lid: list(a) for lid, a in st["attempts"].items()}
    mastery = {(m["pack_id"], m["concept_id"]): dict(m) for m in st["mastery_list"]}
    versioned = report.get("summary_version") is not None

    def open_lesson(cid, pid):
        return next((e for e in lessons.values() if e["resolved_at"] is None and e["pack_id"] == pid_pack
                     and e["concept_id"] == cid and e["point_id"] == pid), None)

    def try_challenge(entry, success: bool, t: datetime, source: Optional[str], key: str) -> None:
        """source 為 None：lesson_attempts 的 source 列舉以外的舊模式（築橋類），照新規則更新錯題快取與 XP，
        但不寫嘗試列（表上 CHECK 不允許），維持現行行為。"""
        att = attempts.setdefault(entry["id"], [])
        if source is not None and any(a["source"] == source and a["source_key"] == key for a in att):
            return                                        # 同一事件重送：不寫、不重發
        res = challenge(entry, att, success, t)
        if res is None:
            return
        a, fields = res["attempt"], res["fields"]
        lid = entry["id"]
        if source is not None:
            ops.append(lambda tx, a=a: tx.add_lesson_attempt(lid, a["round_no"], a["window"], bool(a["success"]),
                                                             t, source, key, a["xp"], now))
        cols = [k for k in _LESSON_FIELDS if k in fields]
        vals = [(_iso(fields[k]) if isinstance(fields[k], datetime) else int(fields[k])) for k in cols]
        ops.append(lambda tx: tx.execute("UPDATE lesson_book SET " + ", ".join(f"{k}=?" for k in cols)
                                         + " WHERE id=?", (*vals, lid)))
        entry.update({k: (bool(v) if k == "d1_done" else v) for k, v in fields.items()})
        att.append({**a, "source": source, "source_key": key})
        if a["xp"]:
            xp.append({"reason": "review", "amount": a["xp"]})

    def update_mastery(cid: str, ok: bool) -> None:
        m = mastery.get((pid_pack, cid))
        if m is not None and m["next_due"] <= now and ok:
            xp.append({"reason": "review", "amount": REVIEW_XP})
        level, due = next_mastery(m["interval_level"] if m else None, ok, now)
        mastery[(pid_pack, cid)] = {"pack_id": pid_pack, "concept_id": cid, "interval_level": level, "next_due": due}
        ops.append(lambda tx: tx.execute("INSERT OR REPLACE INTO concept_mastery VALUES (?,?,?,?,?)",
                                         (user, pid_pack, cid, level, _iso(due))))

    # 每日一橋（interfaces §6.8）：錯題題目走新契約，source = daily
    if report["mode"] == "daily":
        for it in report["daily"]["items"]:
            ok = it["verdict"] == "ok"
            if it["kind"] == "lesson":
                entry = lessons.get(it.get("lesson_id"))
                if entry is not None and entry["resolved_at"] is None:
                    try_challenge(entry, ok, now, "daily", f"{session_id}:{user}:{it['item_id']}")
            elif it["kind"] == "concept":
                update_mastery(it["concept_id"], ok)
    # 探險的合格結算事件：依事件的 occurred_at 與 event_id（SPEC-EXP-SYNC §2.6）
    covered: set[tuple] = set()
    if evidence is not None:
        for e in evidence:
            if e.get("verb") in ("predicted", "answered", "revised", "provided_evidence"):
                covered.add((e.get("concept_id"), e.get("point_id")))
        # 擴充房：教具與文字入口結算事件的嘗試只在結算交易寫（settlement_lesson_ops／apply_lesson_ops），
        # 這裡不再寫，免得 UNIQUE (source, source_key) 讓整份報告被當成重送；一般房照舊（§2.6，W2 補充）
        for e in ([] if expansion else _retrieval_events(evidence)):
            entry = open_lesson(e["concept_id"], e["point_id"])
            if entry is not None:
                try_challenge(entry, e["verdict"] == "ok", parse_time(e["occurred_at"]), "expedition", e["event_id"])
    outcome = review_outcome(evidence) if (versioned and evidence is not None) else None
    chapters: list[str] = []
    recent = {ch: list(v) for ch, v in st["recent"].items()}
    source = _SOURCE_OF_MODE.get(report["mode"])
    # AC-SYNC-06d（PM Q12）：砲戰、吹牛大會的 lesson_checks＝本人每一筆已判定作答，依作答時刻走 challenge()；
    # 有這個欄位的報告，錯題再挑戰只看它，concepts 只管掌握度、錯題本等其他計分（與現行相同）。
    checks = report.get("lesson_checks") if source in ("naval", "bluff") else None
    if isinstance(checks, list):
        timed = sorted(((now - timedelta(seconds=float(c.get("ago_s") or 0)), i, c)
                        for i, c in enumerate(checks) if isinstance(c, dict)), key=lambda x: (x[0], x[1]))
        for t, _, c in timed:
            cid, pid = c.get("concept_id"), c.get("point_id")
            entry = open_lesson(cid, pid) if cid and pid else None
            if entry is not None:
                try_challenge(entry, bool(c.get("success")), t, source, f"{session_id}:{user}:{cid}:{pid}")
    for c in report["concepts"]:
        cid, ch = c["concept_id"], c["chapter_id"]
        # SPEC-AI §1.1 第 2 條（AC-AI-02）：origin = ai 的重點不進掌握度、階段的分子分母，也不挑戰錯題
        points = [p for p in c["points"] if p.get("origin") != "ai"]
        if c["points"] and not points:
            continue                                      # 只有 AI 段落：這個概念本趟沒有評量依據
        assigned = len(points)
        first_ok = sum(1 for p in points if p["success"])
        ok_by_point: dict[str, bool] = {}
        for p in points:
            if versioned:
                ok_by_point.setdefault(p["point_id"], p["success"])     # §5.2：新版取第一筆
            else:
                ok_by_point[p["point_id"]] = p["success"]
        ops.append(lambda tx, cid=cid, ch=ch, n=assigned, k=first_ok: tx.execute(
            "INSERT INTO concept_results VALUES (?,?,?,?,?,?,?,?)", (user, session_id, pid_pack, ch, cid, n, k,
                                                                      _iso(now))))
        recent.setdefault(ch, [])
        recent[ch].insert(0, (assigned, first_ok))
        if ch not in chapters:
            chapters.append(ch)
        if outcome is None:
            update_mastery(cid, assigned > 0 and first_ok == assigned)
        elif cid in outcome:                              # §4.5：只依獨立首答；沒有就不改間隔
            update_mastery(cid, outcome[cid])
        for pid, ok in ok_by_point.items():
            if isinstance(checks, list):
                break                                     # 已由 lesson_checks 判定（用作答時刻）
            if source == "expedition" and (cid, pid) in covered:
                continue                                  # 已由事件判定（用作答時刻）
            entry = open_lesson(cid, pid)
            if entry is None:
                continue
            key = (f"{session_id}:{user}:{cid}:{pid}" if source != "expedition"
                   else f"{session_id}:{user}:{visit_id or 'legacy'}:{cid}:{pid}")
            try_challenge(entry, ok, now, source, key)
    # 新錯題（§4.1、§5.2）：partial 在擴充房不建；origin = ai 一律不建；同一重點不重複
    filtered = {**report, "concepts": [
        {**c, "points": [p for p in c["points"] if p.get("origin") != "ai"
                         and not (expansion and p.get("verdict") == "partial")]} for c in report["concepts"]]}
    next_id = -1
    for cand in lesson_candidates(filtered):
        if open_lesson(cand["concept_id"], cand["point_id"]) is not None:
            continue
        due1, due7 = now + timedelta(days=1), now + timedelta(days=7)
        ops.append(lambda tx, cand=cand, due1=due1, due7=due7: tx.execute(
            "INSERT INTO lesson_book (username, pack_id, concept_id, point_id, quote, correction, bet_level, "
            "created_at, due_d1, due_d7, d1_end) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (user, pid_pack, cand["concept_id"], cand["point_id"], cand["quote"], cand["correction"],
             cand["bet_level"], _iso(now), _iso(due1), _iso(due7), _iso(due7))))
        lessons[next_id] = {"id": next_id, "pack_id": pid_pack, "concept_id": cand["concept_id"],
                            "point_id": cand["point_id"], "resolved_at": None}
        next_id -= 1
        update["lesson_added"] += 1
    for item in xp:
        ops.append(lambda tx, item=item: tx.add_xp(user, session_id, item["amount"], item["reason"]))
    # 階段（新手／熟練）
    for ch in chapters:
        stage = st["stages"].get(ch, "novice")
        stage = "expert" if stage == "expert" else "novice"
        new = next_stage(stage, recent[ch][:3])
        if new != stage:
            update["stage_changes"].append({"pack_id": pid_pack, "chapter_id": ch, "from": stage, "to": new})
        ops.append(lambda tx, ch=ch, new=new: tx.execute("INSERT OR REPLACE INTO chapter_stage VALUES (?,?,?,?,?)",
                                                         (user, pid_pack, ch, new, 0)))
    # 獎章：以「寫入後」的狀態計算（在記憶體模擬）
    if new_agg is not None:
        stats = _stats_with(new_agg, list(mastery.values()), list(lessons.values()), st.get("resolved_lessons", 0))
    else:
        stats = _stats_from(st["reports"] + [current], list(mastery.values()), list(lessons.values()))
    for code, tier in badge_rules.evaluate(stats).items():
        if _rank(tier) > _rank(st["badges"].get(code)):
            ops.append(lambda tx, code=code, tier=tier: tx.execute(
                "INSERT OR REPLACE INTO user_badges VALUES (?,?,?,?)", (user, code, tier, _iso(now))))
            update["new_badges"].append({"code": code, "name": badge_rules.BADGES[code]["name"], "tier": tier})
    return ops, update


async def record_report(db, pack, user: str, report: dict, session_id: int, now: datetime, *,
                        visit_id: Optional[str] = None, lock=None, extra: Optional[Callable] = None,
                        expansion: bool = False, evidence=None, history=None) -> Optional[dict]:
    """寫入一個人的一份學習報告（一場遊戲，或探險的一趟），回傳 LEARNING_UPDATE 的內容；已寫過回 None。

    SPEC-EXP-SYNC §2.3：所有寫入（session_results、concept_results、concept_mastery、lesson_book、
    lesson_attempts、user_badges、XP，以及 extra(tx) 加入的存檔與探險 XP）合成單一交易；第一條是
    session_results 的 guard（visit_id 去重；探險用 Player.visit_id，其他模式用 s{session_id}）。
    讀取在交易前完成；lock（Hub.user_lock(user)）包住「讀 → 寫」。lesson_attempts 主鍵衝突（Conflict）
    或並行寫入的 (source, source_key)（Duplicate）時重讀重做一次；仍衝突就讓例外上拋（呼叫端回 STORAGE_RETRY）。

    expansion：擴充房（partial 不建錯題，PM Q11）。evidence：本趟的事件（dict，已去重）；有新版報告時用來
    依 occurred_at 做再挑戰（§4.3）並決定間隔複習（§4.5）。history：Hub 的 ``learning.aggregate.LearningHistory``；
    給定時 analysis 走增量彙總、不讀全部證據（§6「增量彙總」）；None 時照舊讀 load_history。"""
    if visit_id is None:
        visit_id = report.get("visit_id") or ("" if report["mode"] == "expedition" else f"s{session_id}")
    chapters = list(dict.fromkeys(c["chapter_id"] for c in report.get("concepts", [])))
    async with (lock if lock is not None else contextlib.nullcontext()):
        for attempt in range(2):
            st = await _read_state(db, pack.pack_id, user, chapters,
                                   with_history=evidence is not None and history is None)
            if evidence is not None and history is not None:
                st["history_view"] = await history.handle(db, user)
            ops, update = _plan_report(pack, user, report, session_id, now, st, visit_id=visit_id,
                                       expansion=expansion, evidence=evidence)
            try:
                async with db.transaction() as tx:
                    for op in ops:
                        op(tx)
                    if extra is not None:
                        extra(tx)
                return update
            except Duplicate:
                if attempt:
                    return None                        # 同一趟已寫過（§2.3）：整筆不寫、不送第二則 LEARNING_UPDATE
            except Conflict:
                if attempt:
                    raise
    return None


def _rank(tier) -> int:
    return {None: 0, "bronze": 1, "single": 1, "silver": 2, "gold": 3}.get(tier, 0)


def _stats_from(reports: list[dict], mastery_list: list[dict], lessons: list[dict]) -> dict:
    stats: dict = {"calibration": [], "flags": [], "three_star_sessions": 0}
    daily_days: set[str] = set()
    for r in reports:
        stats["calibration"] += r.get("calibration", [])
        stats["flags"] += r.get("flags", [])
        stats["three_star_sessions"] += int(r.get("stars") == 3 and r.get("mode") in ("bridge", "solo", "expedition"))
        if r.get("mode") == "daily" and r.get("ended_at"):
            daily_days.add(str(r["ended_at"])[:10])
        for k, v in r.get("counts", {}).items():
            stats[k] = stats.get(k, 0) + v
    stats["daily_days"] = len(daily_days)
    stats["long_intervals"] = sum(1 for m in mastery_list if m["interval_level"] >= LONG_INTERVAL_LEVEL)
    stats["flips"] = sum(1 for e in lessons if e["resolved_at"] is not None)
    return stats


def _stats_with(agg: "report_agg.ReportAgg", mastery_list: list[dict], lessons: list[dict],
                resolved_base: int = 0) -> dict:
    """同 _stats_from，報告的部分取自彙總。lessons 只含未結案（或全部）時，resolved_base 是未列入的已結案筆數。"""
    stats = agg.report_stats()
    stats["long_intervals"] = sum(1 for m in mastery_list if m["interval_level"] >= LONG_INTERVAL_LEVEL)
    stats["flips"] = resolved_base + sum(1 for e in lessons if e["resolved_at"] is not None)
    return stats


async def user_stats(db, user: str) -> dict:
    if _agg_capable(db):
        lessons = await db.lessons(user) if not hasattr(db, "resolved_lesson_count") else []
        base = await db.resolved_lesson_count(user) if hasattr(db, "resolved_lesson_count") else 0
        return _stats_with(await load_report_agg(db, user, persist=True), await db.mastery_list(user), lessons,
                           base)
    return _stats_from(await db.reports(user), await db.mastery_list(user), await db.lessons(user))


async def history(db, user: str) -> list[dict]:
    return await db.history(user)




def mastery_level(answered: int, rate: float, interval_level: int) -> str:
    """開放式學習者模型（Bull & Kay, 2007、2013）的四級：答過的題數、答對率、間隔複習走到哪一級。"""
    if answered == 0:
        return "new"
    if rate >= 0.8 and answered >= 3 and interval_level >= 1:
        return "mastered"
    if rate >= 0.5:
        return "growing"
    return "sprout"


async def learner_model(db, user: str, now: datetime, packs: Optional[dict] = None) -> dict:
    """圖書塔的學習者模型（expedition §9.2）：每個概念的掌握度，與六種題型各自的答對率。

    概念：探險每一題與其他模式每個重點的成敗加總；答對 1、部分答對 0.5。
    題型：探險的六種題型（講、拆、因果鏈、快問快答、應用、互問）。
    來源（SPEC-EXP-LEARN §5.1，#74）：新版報告讀不截斷的 stats；舊報告讀 log，並以 legacy、
    legacy_log_capped 標示「含舊版紀錄」與「舊報告超過 200 題的部分無法回補」。"""
    pack_of = {h["session_id"]: h["pack_id"] for h in await db.history(user)}
    concepts: dict[tuple[str, str], dict] = {}
    skills = {q: [0, 0.0] for q in SKILLS}
    legacy_keys: set[tuple[str, str]] = set()
    capped = False
    # SPEC-EVENT §5：該趟有 evidence 就讀 evidence（只讀本人的列）
    history = await load_history(db, user) if hasattr(db, "evidence") else []
    by_visit: dict[str, list[dict]] = {}
    for e in history:
        by_visit.setdefault(e["visit_id"], []).append(e)
    first_ids = {k for k, v in metric_membership(history).items() if "first" in v} if history else set()

    # SPEC-EXP-LEARN §5.1（#74）：有版本讀 stats（W2 起加 evidence），無版本才讀 log；每份報告只走一條路徑
    for r in await db.reports(user):
        pack_id = (r.get("expedition") or {}).get("pack_id") or pack_of.get(r["session_id"], "")
        t = report_tallies(r, by_visit.get(r.get("visit_id") or ""), first_ids)
        capped = capped or t["capped"]
        for cid, (n, score) in t["concepts"].items():
            c = concepts.setdefault((pack_id, cid), {"answered": 0, "correct": 0.0})
            c["answered"] += n
            c["correct"] += score
            if t["legacy"]:
                legacy_keys.add((pack_id, cid))
        for q, (n, score) in t["skills"].items():
            skills[q][0] += n
            skills[q][1] += score
    mastery = {(m["pack_id"], m["concept_id"]): m for m in await db.mastery_list(user)}
    open_lessons: dict[tuple[str, str], int] = {}
    for e in await db.lessons(user):
        if e["resolved_at"] is None:
            k = (e["pack_id"], e["concept_id"])
            open_lessons[k] = open_lessons.get(k, 0) + 1
    out = []
    for key in sorted(set(concepts) | set(mastery)):
        c = concepts.get(key, {"answered": 0, "correct": 0.0})
        m = mastery.get(key)
        rate = round(c["correct"] / c["answered"], 2) if c["answered"] else 0.0
        lvl = m["interval_level"] if m else 0
        out.append({"pack_id": key[0], "concept_id": key[1], "answered": c["answered"], "rate": rate,
                    "interval_level": lvl, "next_due": m["next_due"].isoformat() if m else None,
                    "due": bool(m and m["next_due"] <= now), "open_lessons": open_lessons.get(key, 0),
                    "level": mastery_level(c["answered"], rate, lvl), "legacy": key in legacy_keys})
    # 跨趟、依概念的個人分析（§6 GET /me/profile 的 expedition_analysis）：完整明細、不截斷
    analysis = {}
    lessons = await db.lessons(user)
    for pk in sorted({e["pack_id"] for e in history}):
        pack = (packs or {}).get(pk)
        due = {(e["concept_id"], e["point_id"]) for e in lessons if e["pack_id"] == pk and lesson_due(e, now)}
        analysis[pk] = build_analysis(history, items=pack_items(pack) if pack else None,
                                      point_order=point_order(pack) if pack else None, due_points=due,
                                      pack_id=pk, max_bytes=None)
    return {"concepts": out, "legacy_log_capped": capped, "expedition_analysis": analysis,
            "skills": [{"qtype": q, "answered": n, "rate": round(sc / n, 2) if n else None}
                       for q, (n, sc) in skills.items()]}


EVIDENCE_PAGE = 512                       # GET /me/profile：證據每頁列數（在執行緒讀）
_PROFILE_INFLIGHT: dict[tuple, "asyncio.Task"] = {}


def _paged_capable(db) -> bool:
    return all(hasattr(db, m) for m in ("report_page_sync", "evidence_page_sync", "history_sync",
                                        "report_agg_state", "unresolved_lessons", "transaction"))


async def profile(db, user: str, now: datetime, packs: Optional[dict] = None) -> dict:
    """GET /me/profile（QA W5）。輸出與 _profile_full 相同，但整段歷史（證據、全部報告）分頁在執行緒讀出、
    解壓與加總，頁與頁之間回到事件迴圈；獎章讀報告彙總（過期時用同一輪讀到的報告重建並有條件寫回）。
    同一人同時的多個請求共用同一次計算（各自 await，不互相取消）。"""
    if not _paged_capable(db):
        return await _profile_full(db, user, now, packs)
    key = (id(db), user)
    task = _PROFILE_INFLIGHT.get(key)
    if task is None:
        task = asyncio.ensure_future(_profile_paged(db, user, now, packs))
        _PROFILE_INFLIGHT[key] = task
        task.add_done_callback(lambda t, key=key: _PROFILE_INFLIGHT.pop(key, None) if
                               _PROFILE_INFLIGHT.get(key) is t else None)
    return await asyncio.shield(task)


def _history_prep(rows: list[dict]) -> tuple[list[dict], dict, set]:
    """（執行緒）證據列 → 去重後的事件、依趟分組、首答 event_id 集合（同 learner_model）。"""
    history, _ = readable(row_to_event(r) for r in rows)
    by_visit: dict[str, list[dict]] = {}
    for e in history:
        by_visit.setdefault(e["visit_id"], []).append(e)
    first_ids = {k for k, v in metric_membership(history).items() if "first" in v} if history else set()
    return history, by_visit, first_ids


async def _paged_evidence(db, user: str) -> list[dict]:
    rows: list[dict] = []
    after = None
    while True:
        page = await asyncio.to_thread(db.evidence_page_sync, user, after, EVIDENCE_PAGE)
        rows += page
        if len(page) < EVIDENCE_PAGE:
            return rows
        after = (page[-1]["occurred_at"], page[-1]["event_id"])


async def _profile_paged(db, user: str, now: datetime, packs: Optional[dict]) -> dict:
    hist_rows = await asyncio.to_thread(db.history_sync, user)
    pack_of = {h["session_id"]: h["pack_id"] for h in hist_rows}
    history, by_visit, first_ids = await asyncio.to_thread(_history_prep, await _paged_evidence(db, user))
    agg = await _fresh_report_agg(db, user)
    rebuild = report_agg.ReportAgg() if agg is None else None

    def page_work(after):
        """（執行緒）一頁報告：解壓、校準曲線點、learner_model 的逐份貢獻；需要時順便重建彙總。"""
        page = db.report_page_sync(user, after, PROFILE_PAGE)
        curve, tallies = [], []
        for r in page:
            cal = r.get("calibration", [])
            if cal:
                curve.append({"session_id": r["session_id"], "ended_at": r["ended_at"],
                              "average": round(sum(cal) / len(cal), 2)})
            pid = (r.get("expedition") or {}).get("pack_id") or pack_of.get(r["session_id"], "")
            tallies.append((pid, report_tallies(r, by_visit.get(r.get("visit_id") or ""), first_ids)))
        if rebuild is not None:
            report_agg.rebuild_chunk(rebuild, page)
        top = max((r["_key"][2] for r in page), default=0)
        return (page[-1]["_key"] if page else None), len(page), curve, tallies, top

    curve: list[dict] = []
    concepts: dict[tuple[str, str], dict] = {}
    skills = {q: [0, 0.0] for q in SKILLS}
    legacy_keys: set[tuple[str, str]] = set()
    capped = False
    after = None
    max_rowid = 0                                       # 指紋用所有列的最大 rowid（排序最後一列不一定最大）
    while True:
        last, n, cpts, tallies, top = await asyncio.to_thread(page_work, after)
        max_rowid = max(max_rowid, top)
        curve += cpts
        for pack_id, t in tallies:                     # 與 learner_model 相同的加總順序
            capped = capped or t["capped"]
            for cid, (k, score) in t["concepts"].items():
                c = concepts.setdefault((pack_id, cid), {"answered": 0, "correct": 0.0})
                c["answered"] += k
                c["correct"] += score
                if t["legacy"]:
                    legacy_keys.add((pack_id, cid))
            for q, (k, score) in t["skills"].items():
                skills[q][0] += k
                skills[q][1] += score
        if last is not None:
            after = last
        if n < PROFILE_PAGE:
            break
    if rebuild is not None:
        agg = rebuild
        await _persist_report_agg(db, user, agg, max_rowid)
    mastery_list = await db.mastery_list(user)
    lessons = await db.unresolved_lessons(user)          # 已結案的列在這裡都用不到（同 review）
    stats = _stats_with(agg, mastery_list, [], await db.resolved_lesson_count(user))
    rv = _review_from(lessons, mastery_list, now)
    mode_counts: dict[str, int] = {}
    for h in hist_rows:
        mode_counts[h["mode"]] = mode_counts.get(h["mode"], 0) + 1
    mastery = {(m["pack_id"], m["concept_id"]): m for m in mastery_list}
    open_lessons: dict[tuple[str, str], int] = {}
    for e in lessons:
        k = (e["pack_id"], e["concept_id"])
        open_lessons[k] = open_lessons.get(k, 0) + 1
    out = []
    for key in sorted(set(concepts) | set(mastery)):
        c = concepts.get(key, {"answered": 0, "correct": 0.0})
        m = mastery.get(key)
        rate = round(c["correct"] / c["answered"], 2) if c["answered"] else 0.0
        lvl = m["interval_level"] if m else 0
        out.append({"pack_id": key[0], "concept_id": key[1], "answered": c["answered"], "rate": rate,
                    "interval_level": lvl, "next_due": m["next_due"].isoformat() if m else None,
                    "due": bool(m and m["next_due"] <= now), "open_lessons": open_lessons.get(key, 0),
                    "level": mastery_level(c["answered"], rate, lvl), "legacy": key in legacy_keys})

    def analyses():
        res = {}
        for pk in sorted({e["pack_id"] for e in history}):
            pack = (packs or {}).get(pk)
            due = {(e["concept_id"], e["point_id"]) for e in lessons if e["pack_id"] == pk and lesson_due(e, now)}
            res[pk] = build_analysis(history, items=pack_items(pack) if pack else None,
                                     point_order=point_order(pack) if pack else None, due_points=due,
                                     pack_id=pk, max_bytes=None)
        return res
    model = {"concepts": out, "legacy_log_capped": capped, "expedition_analysis": await asyncio.to_thread(analyses),
             "skills": [{"qtype": q, "answered": n, "rate": round(sc / n, 2) if n else None}
                        for q, (n, sc) in skills.items()]}
    return {
        "mode_counts": mode_counts,
        "total_xp": await db.total_xp(user),
        "xp_by_reason": await db.xp_by_reason(user),
        "calibration_curve": curve,
        "badges": badge_rules.progress(stats),
        "stages": await db.stages(user),
        "due_reviews": sum(1 for e in rv["lessons"] if e["due"] != "waiting") + len(rv["concepts_due"]),
        "learner_model": model,
        "expedition_saves": [_save_summary(r) for r in await db.list_expedition_saves(user) if _has_progress(r)],
    }


async def _profile_full(db, user: str, now: datetime, packs: Optional[dict] = None) -> dict:
    curve = []
    for r in await db.reports(user):
        cal = r.get("calibration", [])
        if cal:
            curve.append({"session_id": r["session_id"], "ended_at": r["ended_at"],
                          "average": round(sum(cal) / len(cal), 2)})
    rv = await review(db, user, now)
    mode_counts: dict[str, int] = {}
    for h in await db.history(user):
        mode_counts[h["mode"]] = mode_counts.get(h["mode"], 0) + 1
    return {
        "mode_counts": mode_counts,
        "total_xp": await db.total_xp(user),
        "xp_by_reason": await db.xp_by_reason(user),
        "calibration_curve": curve,
        "badges": badge_rules.progress(await user_stats(db, user)),
        "stages": await db.stages(user),
        "due_reviews": sum(1 for e in rv["lessons"] if e["due"] != "waiting") + len(rv["concepts_due"]),
        "learner_model": await learner_model(db, user, now, packs),
        "expedition_saves": [_save_summary(r) for r in await db.list_expedition_saves(user) if _has_progress(r)],
    }


def _has_progress(row: dict) -> bool:
    """開新的一局後、島還沒存檔前，存檔只剩本人的已見歷程（eai_v1）：沒有進度可以繼續，不列出。"""
    return bool(set(row["state"] or {}) - {"eai_v1"})


def _save_summary(row: dict) -> dict:
    """探險存檔的摘要（大廳出航時選「繼續上次進度」或「開新的一局」用；specs/expedition.md §10）。"""
    st = row["state"] or {}
    return {"pack_id": row["pack_id"], "updated_at": row["updated_at"], "bosses": len(st.get("bosses") or []),
            "lights": int(st.get("lights", 0)), "peak": int(st.get("peak", st.get("lights", 0))),
            "cleared": bool(st.get("cleared", False))}


async def review(db, user: str, now: datetime) -> dict:
    rows = await (db.unresolved_lessons(user) if hasattr(db, "unresolved_lessons") else db.lessons(user))
    return _review_from(rows, await db.mastery_list(user), now)


def _review_from(lesson_rows: list[dict], mastery_list: list[dict], now: datetime) -> dict:
    lessons = []
    for e in lesson_rows:
        if e["resolved_at"] is not None:
            continue
        # data-model §2.1：D1 窗口的上界是不變的 d1_end；輪次之間的空檔為 waiting
        due = ("waiting" if not lesson_due(e, now) else "d7" if now >= e["due_d7"]
               else "d1" if now < d1_end_of(e) else "waiting")
        lessons.append({"id": e["id"], "pack_id": e["pack_id"], "concept_id": e["concept_id"],
                        "point_id": e["point_id"], "quote": e["quote"], "correction": e["correction"],
                        "bet_level": e["bet_level"], "due": due,
                        "due_d1": e["due_d1"].isoformat(), "due_d7": e["due_d7"].isoformat()})
    concepts = [{"pack_id": m["pack_id"], "concept_id": m["concept_id"], "next_due": m["next_due"].isoformat()}
                for m in mastery_list if m["next_due"] <= now]
    return {"lessons": lessons, "concepts_due": concepts}


async def replay(db, session_id: int, user: str) -> dict:
    """同 _replay_full；探險重播只讀本人那一場的報告列（reports_for_session），不讀全部報告。"""
    if not hasattr(db, "reports_for_session"):
        return await _replay_full(db, session_id, user)
    data = await db.replay(session_id)
    if data is not None:
        return await _replay_full(db, session_id, user)
    members = await db.session_members(session_id)
    visits = [r for r in await db.reports_for_session(user, session_id) if r.get("mode") == "expedition"]
    if not visits:
        raise KeyError(session_id)
    if user not in members:
        raise PermissionError(session_id)
    return _expedition_replay(visits)


def _expedition_replay(visits: list[dict]) -> dict:
    return {"mode": "expedition", "visits": [
        {"ended_at": v["ended_at"], "stars": v.get("stars", 0), "xp": v.get("xp", 0),
         "expedition": v.get("expedition", {}), "log": v.get("log", [])} for v in visits]}


async def _replay_full(db, session_id: int, user: str) -> dict:
    data = await db.replay(session_id)
    members = await db.session_members(session_id)
    if data is None:
        # 島嶼探險沒有整場的重播：回傳本人在這座島上每一趟的航海日誌（expedition §9）
        visits = [r for r in await db.reports(user) if r["session_id"] == session_id and r.get("mode") == "expedition"]
        if not visits:
            raise KeyError(session_id)
        if user not in members:
            raise PermissionError(session_id)
        return _expedition_replay(visits)
    if user not in members:
        raise PermissionError(session_id)
    team = members[user]
    if data.get("mode") == "daily":
        return data
    for c in data.get("concepts", []):
        for t, stones in c.get("bridges", {}).items():
            if t != team:
                for st in stones:
                    st.pop("author", None)
    return data
