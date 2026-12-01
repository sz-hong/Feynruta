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
    out = []
    for c in report.get("concepts", []):
        for p in c.get("points", []):
            if (p.get("bet_pre") or 0) >= 2 and not p.get("success"):
                out.append({"concept_id": c["concept_id"], "point_id": p["point_id"],
                            "quote": p.get("wrong_text"), "correction": p.get("correction"),
                            "bet_level": p["bet_pre"]})
    return out


def challenge(entry: dict, success: bool, now: datetime) -> dict:
    """回傳要更新的欄位，外加 xp 與 flipped。"""
    if entry.get("resolved_at") is not None or now < entry["due_d1"]:
        return {"xp": 0, "flipped": False}
    if now < entry["due_d7"]:
        if entry.get("d1_done"):
            return {"xp": 0, "flipped": False}
        return {"d1_done": True, "xp": REVIEW_XP if success else 0, "flipped": False}
    if success:
        return {"resolved_at": now, "xp": REVIEW_XP, "flipped": True}
    return {"due_d7": now + timedelta(days=7), "xp": 0, "flipped": False}
