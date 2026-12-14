"""錯題本與間隔複習（game-rules §6；interfaces §5.4）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

INTERVALS = [1, 3, 7, 14, 30]   # 天
REVIEW_XP = 4


def next_mastery(level: Optional[int], success: bool, now: datetime) -> tuple[int, datetime]:
    if level is None or not success:
        new = 0
    else:
        new = min(level + 1, len(INTERVALS) - 1)
    return new, now + timedelta(days=INTERVALS[new])


def lesson_candidates(report: dict) -> list[dict]:
    """押 2–3 卻沒講對的重點。同一個重點在一份報告裡只算一次（保留最後一次的說法）。"""
    out: dict[tuple, dict] = {}
    for c in report.get("concepts", []):
        for p in c.get("points", []):
            if (p.get("bet") or 0) >= 2 and not p.get("success"):
                out[(c["concept_id"], p["point_id"])] = {"concept_id": c["concept_id"], "point_id": p["point_id"],
                            "quote": p.get("wrong_text"), "correction": p.get("correction"),
                            "bet_level": p["bet"]}
    return list(out.values())


def lesson_due(entry: dict, now: datetime) -> str:
    """第 1 天的窗口固定在建立後的第一週，第 7 天失敗只延後下一次挑戰。"""
    if entry.get("resolved_at") is not None or now < entry["due_d1"]:
        return "waiting"
    if now >= entry["due_d7"]:
        return "d7"
    if not entry.get("d1_done") and now < entry["created_at"] + timedelta(days=7):
        return "d1"
    return "waiting"


def challenge(entry: dict, success: bool, now: datetime) -> dict:
    """回傳要更新的欄位，外加 xp 與 flipped。"""
    due = lesson_due(entry, now)
    if due == "waiting":
        return {"xp": 0, "flipped": False}
    if due == "d1":
        return {"d1_done": True, "xp": REVIEW_XP if success else 0, "flipped": False}
    if success:
        return {"resolved_at": now, "xp": REVIEW_XP, "flipped": True}
    return {"due_d7": now + timedelta(days=7), "xp": 0, "flipped": False}
