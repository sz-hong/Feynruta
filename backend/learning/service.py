"""場次結束後的學習紀錄與查詢（specs/interfaces.md §5.6）。"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import badges as badge_rules
from .review import INTERVALS, REVIEW_XP, challenge, lesson_candidates, next_mastery
from .stages import next_stage

LONG_INTERVAL_LEVEL = INTERVALS.index(14)


async def record_session(db, pack, game, session_id: int, now: datetime) -> dict[str, dict]:
    reports = game.learning_report()
    await db.save_replay(session_id, game.replay_data())
    updates: dict[str, dict] = {}
    for user, report in reports.items():
        xp_awarded: list[dict] = []
        lesson_added = 0
        stage_changes: list[dict] = []
        await db.save_session_result(session_id, user, report["mode"], report, report["stars"], report["xp"], now)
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
                    xp_awarded.append({"reason": "lesson_flip" if result["flipped"] else "lesson", "amount": result["xp"]})
        # 新錯題
        for cand in lesson_candidates(report):
            await db.add_lesson(user, pack.pack_id, cand["concept_id"], cand["point_id"], cand["quote"],
                                cand["correction"], cand["bet_level"], now,
                                now + timedelta(days=1), now + timedelta(days=7))
            lesson_added += 1
        for amount in xp_awarded:
            await db.add_xp(user, session_id, amount["amount"], amount["reason"])
        # 階段
        for chapter in chapters:
            stage, probe_passed = await db.get_stage(user, pack.pack_id, chapter)
            if report["probe"] and stage == "transition":
                sampled = [p for c in report["concepts"] if c["chapter_id"] == chapter
                           for p in c["points"] if p["sampled"]]
                if sampled and all(p["success"] for p in sampled):
                    probe_passed = True
            recent = await db.recent_concept_results(user, pack.pack_id, chapter, 3)
            new = next_stage(stage, recent, probe_passed)
            if new != stage:
                stage_changes.append({"pack_id": pack.pack_id, "chapter_id": chapter, "from": stage, "to": new})
            await db.set_stage(user, pack.pack_id, chapter, new, probe_passed)
        # 獎章
        stats = await user_stats(db, user)
        earned = await db.badges(user)
        new_badges = []
        for code, tier in badge_rules.evaluate(stats).items():
            if _rank(tier) > _rank(earned.get(code)):
                await db.set_badge(user, code, tier, now)
                new_badges.append({"code": code, "name": badge_rules.BADGES[code]["name"], "tier": tier})
        updates[user] = {"xp_awarded": xp_awarded, "new_badges": new_badges,
                         "lesson_added": lesson_added, "stage_changes": stage_changes}
    return updates


def _rank(tier) -> int:
    return {None: 0, "bronze": 1, "single": 1, "silver": 2, "gold": 3}.get(tier, 0)


async def user_stats(db, user: str) -> dict:
    stats: dict = {"calibration": [], "flags": [], "three_star_sessions": 0}
    for r in await db.reports(user):
        stats["calibration"] += r.get("calibration", [])
        stats["flags"] += r.get("flags", [])
        stats["three_star_sessions"] += int(r.get("stars") == 3)
        for k, v in r.get("counts", {}).items():
            stats[k] = stats.get(k, 0) + v
    stats["long_intervals"] = sum(1 for m in await db.mastery_list(user) if m["interval_level"] >= LONG_INTERVAL_LEVEL)
    stats["flips"] = sum(1 for e in await db.lessons(user) if e["resolved_at"] is not None)
    stats["approved_items"] = 0
    return stats


async def history(db, user: str) -> list[dict]:
    return await db.history(user)


async def profile(db, user: str, now: datetime) -> dict:
    curve = []
    for r in await db.reports(user):
        cal = r.get("calibration", [])
        if cal:
            curve.append({"session_id": r["session_id"], "ended_at": r["ended_at"],
                          "average": round(sum(cal) / len(cal), 2)})
    rv = await review(db, user, now)
    return {
        "total_xp": await db.total_xp(user),
        "xp_by_reason": await db.xp_by_reason(user),
        "calibration_curve": curve,
        "badges": badge_rules.progress(await user_stats(db, user)),
        "stages": await db.stages(user),
        "due_reviews": sum(1 for e in rv["lessons"] if e["due"] != "waiting") + len(rv["concepts_due"]),
    }


async def review(db, user: str, now: datetime) -> dict:
    lessons = []
    for e in await db.lessons(user):
        if e["resolved_at"] is not None:
            continue
        due = "waiting" if now < e["due_d1"] else ("d1" if now < e["due_d7"] else "d7")
        if due == "d1" and e["d1_done"]:
            due = "waiting"
        lessons.append({"id": e["id"], "pack_id": e["pack_id"], "concept_id": e["concept_id"],
                        "point_id": e["point_id"], "quote": e["quote"], "correction": e["correction"],
                        "bet_level": e["bet_level"], "due": due,
                        "due_d1": e["due_d1"].isoformat(), "due_d7": e["due_d7"].isoformat()})
    concepts = [{"pack_id": m["pack_id"], "concept_id": m["concept_id"], "next_due": m["next_due"].isoformat()}
                for m in await db.mastery_list(user) if m["next_due"] <= now]
    return {"lessons": lessons, "concepts_due": concepts}


async def replay(db, session_id: int, user: str) -> dict:
    data = await db.replay(session_id)
    if data is None:
        raise KeyError(session_id)
    members = await db.session_members(session_id)
    if user not in members:
        raise PermissionError(session_id)
    team = members[user]
    for c in data.get("concepts", []):
        for t, stones in c.get("bridges", {}).items():
            if t != team:
                for st in stones:
                    st.pop("author", None)
    return data
