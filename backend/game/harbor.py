"""港口（大廳）裡的船（protocol §4.4、interfaces §8）。

每個在大廳的玩家有一艘船：進入港口時出現、移動時同步給其他人、進入場次或離線時消失。
這裡只記位置與節流，不涉及遊戲規則；傳輸由 Hub 負責。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from shared.protocol import server_message

# 海面範圍（與 client/web/js/screens/lobby.js 的 SEA 一致）
X_MIN, X_MAX = -50.0, 50.0
Z_MIN, Z_MAX = -50.0, 24.0
MIN_INTERVAL = 0.05          # 每人每秒最多處理 20 次移動，多的直接略過
SPAWN_Z = 15.0


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _hash(s: str) -> int:
    h = 7
    for ch in s:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h


def spawn_point(user: str) -> tuple[float, float, float]:
    """依帳號決定出生點（港口南側一排），同一個人每次出現在差不多的位置。"""
    h = _hash(user)
    x = -14.0 + (h % 15) * 2.0
    z = SPAWN_Z + ((h // 15) % 3) * 1.5
    return x, z, math.pi / 2           # 船頭朝北（-z）；船頭是模型的 +x，heading 是繞 y 軸的角度


@dataclass
class Boat:
    user: str
    x: float
    z: float
    heading: float
    last_move: float = field(default=0.0)

    def public(self) -> dict:
        return {"user": self.user, "x": round(self.x, 2), "z": round(self.z, 2), "heading": round(self.heading, 3)}


class Harbor:
    def __init__(self, clock: Optional[Callable[[], float]] = None) -> None:
        self.clock = clock or time.monotonic
        self.boats: dict[str, Boat] = {}

    def others(self, user: str) -> list[str]:
        return [u for u in self.boats if u != user]

    def enter(self, user: str) -> tuple[dict, list[tuple[list[str], dict]]]:
        """進入港口；回傳（給本人的快照, [(收件人, 訊息)]）。已經在港口時不重複廣播。"""
        boat = self.boats.get(user)
        out: list[tuple[list[str], dict]] = []
        if boat is None:
            x, z, heading = spawn_point(user)
            boat = self.boats[user] = Boat(user, x, z, heading)
            out.append((self.others(user), server_message("BOAT_UPDATE", {**boat.public(), "joined": True})))
        return {"me": boat.public(), "boats": [b.public() for b in self.boats.values()]}, out

    def move(self, user: str, x: float, z: float, heading: float) -> list[tuple[list[str], dict]]:
        boat = self.boats.get(user)
        if boat is None:
            return []
        now = self.clock()
        if now - boat.last_move < MIN_INTERVAL:
            return []
        boat.last_move = now
        boat.x, boat.z = _clamp(x, X_MIN, X_MAX), _clamp(z, Z_MIN, Z_MAX)
        boat.heading = math.remainder(heading, 2 * math.pi)
        return [(self.others(user), server_message("BOAT_UPDATE", boat.public()))]

    def leave(self, user: str) -> list[tuple[list[str], dict]]:
        if self.boats.pop(user, None) is None:
            return []
        return [(list(self.boats), server_message("BOAT_LEFT", {"user": user}))]
