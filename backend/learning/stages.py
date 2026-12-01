"""新手與熟練的升降（規則 v8 §10；interfaces §6.8）。"""
from __future__ import annotations

STAGES = ["novice", "expert"]
WINDOW = 3


def next_stage(stage: str, recent: list[tuple[int, int]]) -> str:
    """recent：該章節最近 3 個概念的 (負責重點數, 一次講對數)，新到舊。"""
    stage = "expert" if stage == "expert" else "novice"     # 舊資料的 transition 視為 novice
    if len(recent) < WINDOW:
        return stage
    assigned = sum(a for a, _ in recent[:WINDOW])
    ok = sum(k for _, k in recent[:WINDOW])
    if assigned <= 0:
        return stage
    rate = ok / assigned
    if rate < 0.5:
        return "novice"
    if rate >= 0.7:
        return "expert"
    return stage
