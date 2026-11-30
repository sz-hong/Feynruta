"""12 枚獎章（game-rules §8；interfaces §5.4）。"""
from __future__ import annotations

from typing import Optional

TIERS = ["bronze", "silver", "gold"]

BADGES: dict[str, dict] = {
    "sharpshooter": {"name": "準星", "key": "calibration", "tiers": [10, 20, 40], "kind": "recent_avg"},
    "architect": {"name": "閉卷建築師", "key": "points_first_ok", "tiers": [10, 40, 100], "kind": "count"},
    "causal": {"name": "因果大師", "key": "chain_ok", "tiers": [5, 20, 50], "kind": "count"},
    "digger": {"name": "深掘者", "key": "deep_questions", "tiers": [10, 40, 100], "kind": "count"},
    "hawkeye": {"name": "鷹眼", "key": "flag_hits", "tiers": [5, 20, 50], "kind": "count"},
    "fog_hunter": {"name": "迷霧獵人", "key": "fog_hits_with_why", "tiers": [5, 20, 50], "kind": "count"},
    "flag_accuracy": {"name": "插旗準確", "key": "flags", "tiers": [0.6, 0.7, 0.8], "kind": "recent_rate"},
    "rebuilder": {"name": "重建者", "key": "repairs_ok", "tiers": [3, 10, 25], "kind": "count"},
    "guardian": {"name": "長橋守護者", "key": "long_intervals", "tiers": [3, 10, 25], "kind": "count"},
    "flipper": {"name": "錯題翻轉", "key": "flips", "tiers": [1, 5, 15], "kind": "count"},
    "author": {"name": "出題人", "key": "approved_items", "tiers": [1, 5, 15], "kind": "count"},
    "all_lit": {"name": "全島通明", "key": "three_star_sessions", "tiers": None, "kind": "single"},
}
CALIBRATION_TARGET = 1.5
FLAG_WINDOW = 20


def _tier(code: str, stats: dict) -> tuple[Optional[str], float, Optional[float]]:
    """回傳 (tier, 目前數值, 下一個門檻)。"""
    b = BADGES[code]
    value = stats.get(b["key"])
    if b["kind"] == "single":
        n = int(value or 0)
        return ("single" if n >= 1 else None), n, (None if n >= 1 else 1)
    if b["kind"] == "count":
        n = int(value or 0)
        tier = None
        for name, threshold in zip(TIERS, b["tiers"]):
            if n >= threshold:
                tier = name
        nxt = next((t for t in b["tiers"] if n < t), None)
        return tier, n, nxt
    seq = list(value or [])
    if b["kind"] == "recent_avg":
        tier, nxt = None, None
        for name, window in zip(TIERS, b["tiers"]):    # 逐階：高階必須先達成低階
            if len(seq) >= window and sum(seq[-window:]) / window >= CALIBRATION_TARGET:
                tier = name
            else:
                nxt = window
                break
        current = sum(seq[-10:]) / len(seq[-10:]) if seq else 0.0
        return tier, round(current, 2), nxt
    # recent_rate：最近 20 面插中率
    if len(seq) < FLAG_WINDOW:
        return None, (sum(seq) / len(seq) if seq else 0.0), b["tiers"][0]
    rate = sum(1 for x in seq[-FLAG_WINDOW:] if x) / FLAG_WINDOW
    tier = None
    for name, threshold in zip(TIERS, b["tiers"]):
        if rate >= threshold:
            tier = name
    nxt = next((t for t in b["tiers"] if rate < t), None)
    return tier, round(rate, 2), nxt


def evaluate(stats: dict) -> dict[str, str]:
    out = {}
    for code in BADGES:
        tier = _tier(code, stats)[0]
        if tier:
            out[code] = tier
    return out


def progress(stats: dict) -> list[dict]:
    out = []
    for code, b in BADGES.items():
        tier, value, nxt = _tier(code, stats)
        out.append({"code": code, "name": b["name"], "tier": tier, "value": value, "next": nxt})
    return out
