"""新手、過渡、熟練的升降（game-rules §10.2；interfaces §5.4）。"""
from __future__ import annotations

STAGES = ["novice", "transition", "expert"]
WINDOW = 3


def next_stage(stage: str, recent: list[tuple[int, int]], probe_passed: bool) -> str:
    if len(recent) < WINDOW:
        return stage
    assigned = sum(a for a, _ in recent[:WINDOW])
    ok = sum(k for _, k in recent[:WINDOW])
    if assigned <= 0:
        return stage
    rate = ok / assigned
    idx = STAGES.index(stage) if stage in STAGES else 0
    if rate < 0.5:
        return STAGES[max(0, idx - 1)]
    if stage == "novice" and rate >= 0.7:
        return "transition"
    if stage == "transition" and rate >= 0.7 and probe_passed:
        return "expert"
    return stage
