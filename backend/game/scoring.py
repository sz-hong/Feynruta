"""計分（純函式）：信心校準分數（specs/expedition.md §5、game-rules §7）。"""
from __future__ import annotations

_CALIBRATION = {1: (1, 0), 2: (2, -1), 3: (3, -3)}


def calibration_points(level: int, success: bool) -> int:
    """押 1–3 的校準分數：答對 +1／+2／+3，答錯 0／−1／−3。"""
    if level not in _CALIBRATION:
        raise ValueError("level must be 1, 2 or 3")
    win, loss = _CALIBRATION[level]
    return win if success else loss
