"""計分（純函式，specs/interfaces.md §2.6、game-rules §7）。"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from shared.protocol import DEEP_CARDS, Card, Verdict


class PointStatus(str, Enum):
    INITIAL_OK = "INITIAL_OK"
    HINT_OK = "HINT_OK"
    REPAIRED_WITH_WHY = "REPAIRED_WITH_WHY"
    REPAIRED = "REPAIRED"
    NONE = "NONE"


_CALIBRATION = {1: (1, 0), 2: (2, -1), 3: (3, -3)}


def calibration_points(level: int, success: bool) -> int:
    if level not in _CALIBRATION:
        raise ValueError("level must be 1, 2 or 3")
    win, loss = _CALIBRATION[level]
    return win if success else loss


_POINT_BRIGHTNESS = {
    PointStatus.INITIAL_OK: 3,
    PointStatus.HINT_OK: 2,
    PointStatus.REPAIRED_WITH_WHY: 2,
    PointStatus.REPAIRED: 1,
    PointStatus.NONE: 0,
}


def point_brightness(status: PointStatus) -> int:
    return _POINT_BRIGHTNESS[PointStatus(status)]


def chain_brightness(verdict: Verdict) -> int:
    return 1 if Verdict(verdict) == Verdict.OK else 0


def chain_xp(verdict: Verdict) -> int:
    v = Verdict(verdict)
    if v == Verdict.OK:
        return 2
    if v == Verdict.PARTIAL:
        return 1
    return 0


def flag_brightness(verdict: Verdict) -> int:
    v = Verdict(verdict)
    if v == Verdict.WRONG:
        return 1
    if v in (Verdict.OK, Verdict.IRRELEVANT):
        return -1
    return 0


def flag_xp(verdict: Verdict) -> int:
    v = Verdict(verdict)
    if v == Verdict.WRONG:
        return 2
    if v == Verdict.PARTIAL:
        return 1
    if v in (Verdict.OK, Verdict.IRRELEVANT):
        return -1
    return 0


def question_xp(card: Card, answered: bool, deep_ok: Optional[bool]) -> int:
    if not answered:
        return 0
    if deep_ok is None:
        return 1
    if Card(card) in DEEP_CARDS:
        return 2 if deep_ok else 0
    return 1


def brightness_max(points_per_bridge: list[int], chain_slots: int) -> int:
    return 3 * sum(points_per_bridge) + chain_slots


def stars(brightness: float, maximum: float) -> int:
    if maximum <= 0:
        return 0
    ratio = brightness / maximum
    if ratio >= 0.9:
        return 3
    if ratio >= 0.7:
        return 2
    if ratio >= 0.5:
        return 1
    return 0


def clamp_total_xp(items: list[int]) -> int:
    return max(0, sum(items))
