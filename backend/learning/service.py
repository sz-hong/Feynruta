"""場次結束後的學習紀錄與查詢（specs/interfaces.md §5.6、§6.8）。"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from . import badges as badge_rules
from .review import INTERVALS, REVIEW_XP, challenge, d1_end_of, lesson_candidates, lesson_due, next_mastery
from .stages import next_stage

LONG_INTERVAL_LEVEL = INTERVALS.index(14)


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


async def record_report(db, pack, user: str, report: dict, session_id: int, now: datetime) -> dict:
    """寫入一個人的一份學習報告（一場遊戲，或探險的一趟），回傳 LEARNING_UPDATE 的內容。"""
    xp_awarded: list[dict] = []
    lesson_added = 0
    stage_changes: list[dict] = []
    await db.save_session_result(session_id, user, report["mode"], report, report["stars"], report["xp"], now)
    if report["mode"] == "daily":
        xp_awarded += await _record_daily(db, pack, user, report, now)
    chapters = []
    for c in report["concepts"]:
        cid = c["concept_id"]
        assigned = len(c["points"])
        first_ok = sum(1 for p in c["points"] if p["success"])
        all_ok = assigned > 0 and first_ok == assigned
        ok_by_point = {p["point_id"]: p["success"] for p in c["points"]}
        await db.add_concept_result(user, session_id, pack.pack_id, c["chapter_id"], cid, assigned, first_ok, now)
        if c["chapter_id"] not in chapters:
            chapters.append(c["chapter_id"])
        # 間隔複習：到期的概念全對 → +4
        mastery = await db.get_mastery(user, pack.pack_id, cid)
        if mastery is not None and mastery[1] <= now and all_ok:
            xp_awarded.append({"reason": "review", "amount": REVIEW_XP})
        level, due = next_mastery(mastery[0] if mastery else None, all_ok, now)
        await db.set_mastery(user, pack.pack_id, cid, level, due)
        # 錯題再挑戰（只看本人這次負責的重點）
        for entry in await db.open_lessons(user, pack.pack_id, cid):
            if entry["point_id"] not in ok_by_point:
                continue
            result = challenge(entry, ok_by_point[entry["point_id"]], now)
            fields = {k: v for k, v in result.items() if k not in ("xp", "flipped")}
            if fields:
                await db.update_lesson(entry["id"], fields)
            if result["xp"]:
                xp_awarded.append({"reason": "review", "amount": result["xp"]})   # 複習光點一律記為 review
    # 新錯題
    open_points = set()
    for cid in {c["concept_id"] for c in report.get("concepts", [])}:
        open_points |= {(cid, e["point_id"]) for e in await db.open_lessons(user, pack.pack_id, cid)}
    for cand in lesson_candidates(report):
        if (cand["concept_id"], cand["point_id"]) in open_points:   # 這個重點已經在錯題本裡：不重複加入
            continue
        await db.add_lesson(user, pack.pack_id, cand["concept_id"], cand["point_id"], cand["quote"],
                            cand["correction"], cand["bet_level"], now,
                            now + timedelta(days=1), now + timedelta(days=7))
        lesson_added += 1
    for amount in xp_awarded:
        await db.add_xp(user, session_id, amount["amount"], amount["reason"])
    # 階段（新手／熟練）
    for chapter in chapters:
        stage, _ = await db.get_stage(user, pack.pack_id, chapter)
        stage = "expert" if stage == "expert" else "novice"
        recent = await db.recent_concept_results(user, pack.pack_id, chapter, 3)
        new = next_stage(stage, recent)
        if new != stage:
            stage_changes.append({"pack_id": pack.pack_id, "chapter_id": chapter, "from": stage, "to": new})
        await db.set_stage(user, pack.pack_id, chapter, new, False)
    # 獎章
    stats = await user_stats(db, user)
    earned = await db.badges(user)
    new_badges = []
    for code, tier in badge_rules.evaluate(stats).items():
        if _rank(tier) > _rank(earned.get(code)):
            await db.set_badge(user, code, tier, now)
            new_badges.append({"code": code, "name": badge_rules.BADGES[code]["name"], "tier": tier})
    return {"xp_awarded": xp_awarded, "new_badges": new_badges,
            "lesson_added": lesson_added, "stage_changes": stage_changes}


async def _record_daily(db, pack, user: str, report: dict, now: datetime) -> list[dict]:
    """每日一橋：錯題再挑戰、到期概念的複習加給與排程（interfaces §6.8）。"""
    awarded: list[dict] = []
    lessons = {e["id"]: e for e in await db.lessons(user)}
    for it in report["daily"]["items"]:
        ok = it["verdict"] == "ok"
        if it["kind"] == "lesson" and it.get("lesson_id") in lessons:
            entry = lessons[it["lesson_id"]]
            res = challenge(entry, ok, now)
            fields = {k: v for k, v in res.items() if k not in ("xp", "flipped")}
            if fields:
                await db.update_lesson(entry["id"], fields)
            if res["xp"]:
                awarded.append({"reason": "review", "amount": res["xp"]})
        elif it["kind"] == "concept":
            mastery = await db.get_mastery(user, pack.pack_id, it["concept_id"])
            if mastery is not None and mastery[1] <= now and ok:
                awarded.append({"reason": "review", "amount": REVIEW_XP})
            level, due = next_mastery(mastery[0] if mastery else None, ok, now)
            await db.set_mastery(user, pack.pack_id, it["concept_id"], level, due)
    return awarded


def _rank(tier) -> int:
    return {None: 0, "bronze": 1, "single": 1, "silver": 2, "gold": 3}.get(tier, 0)


async def user_stats(db, user: str) -> dict:
    stats: dict = {"calibration": [], "flags": [], "three_star_sessions": 0}
    daily_days: set[str] = set()
    for r in await db.reports(user):
        stats["calibration"] += r.get("calibration", [])
        stats["flags"] += r.get("flags", [])
        stats["three_star_sessions"] += int(r.get("stars") == 3 and r.get("mode") in ("bridge", "solo", "expedition"))
        if r.get("mode") == "daily" and r.get("ended_at"):
            daily_days.add(str(r["ended_at"])[:10])
        for k, v in r.get("counts", {}).items():
            stats[k] = stats.get(k, 0) + v
    stats["daily_days"] = len(daily_days)
    stats["long_intervals"] = sum(1 for m in await db.mastery_list(user) if m["interval_level"] >= LONG_INTERVAL_LEVEL)
    stats["flips"] = sum(1 for e in await db.lessons(user) if e["resolved_at"] is not None)
    return stats


async def history(db, user: str) -> list[dict]:
    return await db.history(user)


SKILLS = ("talk", "fog", "chain", "quiz", "scenario", "peer")
VERDICT_SCORE = {"ok": 1.0, "partial": 0.5}


def mastery_level(answered: int, rate: float, interval_level: int) -> str:
    """開放式學習者模型（Bull & Kay, 2007、2013）的四級：答過的題數、答對率、間隔複習走到哪一級。"""
    if answered == 0:
        return "new"
    if rate >= 0.8 and answered >= 3 and interval_level >= 1:
        return "mastered"
    if rate >= 0.5:
        return "growing"
    return "sprout"


async def learner_model(db, user: str, now: datetime) -> dict:
    """圖書塔的學習者模型（expedition §9.2）：每個概念的掌握度，與六種題型各自的答對率。

    概念：探險每一題（航海日誌）與其他模式每個重點的成敗加總；答對 1、部分答對 0.5。
    題型：只看探險的航海日誌（講、拆、因果鏈、快問快答、應用、互問）。"""
    pack_of = {h["session_id"]: h["pack_id"] for h in await db.history(user)}
    concepts: dict[tuple[str, str], dict] = {}
    skills = {q: [0, 0.0] for q in SKILLS}

    def tally(pack_id, cid, score):
        c = concepts.setdefault((pack_id, cid), {"answered": 0, "correct": 0.0})
        c["answered"] += 1
        c["correct"] += score

    for r in await db.reports(user):
        pack_id = (r.get("expedition") or {}).get("pack_id") or pack_of.get(r["session_id"], "")
        if r.get("log") is not None:
            for v in r["log"]:
                if v.get("qtype") in ("retell", "followup"):   # 村民的再講一次與反問（expedition §4.2）：不算進答對率
                    continue
                score = VERDICT_SCORE.get(v.get("verdict"), 0.0)
                if v.get("qtype") in skills:
                    skills[v["qtype"]][0] += 1
                    skills[v["qtype"]][1] += score
                if v.get("concept_id"):
                    tally(pack_id, v["concept_id"], score)
        else:
            for c in r.get("concepts", []):
                for pt in c.get("points", []):
                    tally(pack_id, c["concept_id"], 1.0 if pt.get("success") else 0.0)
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
                    "level": mastery_level(c["answered"], rate, lvl)})
    return {"concepts": out,
            "skills": [{"qtype": q, "answered": n, "rate": round(sc / n, 2) if n else None}
                       for q, (n, sc) in skills.items()]}


async def profile(db, user: str, now: datetime) -> dict:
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
        "learner_model": await learner_model(db, user, now),
        "expedition_saves": [_save_summary(r) for r in await db.list_expedition_saves(user)],
    }


def _save_summary(row: dict) -> dict:
    """探險存檔的摘要（大廳出航時選「繼續上次進度」或「開新的一局」用；specs/expedition.md §10）。"""
    st = row["state"] or {}
    return {"pack_id": row["pack_id"], "updated_at": row["updated_at"], "bosses": len(st.get("bosses") or []),
            "lights": int(st.get("lights", 0)), "peak": int(st.get("peak", st.get("lights", 0))),
            "cleared": bool(st.get("cleared", False))}


async def review(db, user: str, now: datetime) -> dict:
    lessons = []
    for e in await db.lessons(user):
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
                for m in await db.mastery_list(user) if m["next_due"] <= now]
    return {"lessons": lessons, "concepts_due": concepts}


async def replay(db, session_id: int, user: str) -> dict:
    data = await db.replay(session_id)
    members = await db.session_members(session_id)
    if data is None:
        # 島嶼探險沒有整場的重播：回傳本人在這座島上每一趟的航海日誌（expedition §9）
        visits = [r for r in await db.reports(user) if r["session_id"] == session_id and r.get("mode") == "expedition"]
        if not visits:
            raise KeyError(session_id)
        if user not in members:
            raise PermissionError(session_id)
        return {"mode": "expedition", "visits": [
            {"ended_at": v["ended_at"], "stars": v.get("stars", 0), "xp": v.get("xp", 0),
             "expedition": v.get("expedition", {}), "log": v.get("log", [])} for v in visits]}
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
