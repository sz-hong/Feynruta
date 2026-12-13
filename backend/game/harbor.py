"""港口（大廳）裡的船（protocol §4.4、interfaces §8）。

每個在大廳的玩家有一艘船：進入港口時出現、移動時同步給其他人、進入場次或離線時消失。
這裡只記位置與節流，不涉及遊戲規則；傳輸由 Hub 負責。

定時合併廣播（v13）：移動不再一筆一筆轉送（N 人同時開船是 N² 則訊息），只把船標成「有變動」；
Hub 每 FLUSH_SEC 呼叫一次 flush()，把這段時間內動過的船合成一則 BOAT_BATCH 送給港口裡每個人。

回港位置（v12.2，RUN-uxredesign-005 P3）：離開港口（進入場次）時記住船位，只存在記憶體；
回來時把船放在剛才那座島旁邊、登島提示範圍外約一個船身，船頭朝外。這次登入第一次進港、
離線之後，或伺服器重啟後，才用 spawn_point。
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
FLUSH_SEC = 0.1              # 合併廣播的間隔（Client 約每 0.1 秒送一次 BOAT_MOVE）
SPAWN_Z = 15.0

# 港口裡的島（與 client/web/js/screens/lobby.js 的 ISLANDS、obstacles() 一致）：(x, z, 半徑)
ISLANDS = (
    (-29.0, -12.0, 3.9),   # 探險港
    (-23.0, -33.0, 3.9),   # 海盜酒館
    (29.0, -12.0, 3.9),    # 每日一橋
    (26.0, 9.0, 3.9),      # 獎章島
    (-26.0, 9.0, 3.9),     # 砲戰海域
    (11.5, 0.0, 5.6),      # 圖書塔
    (-11.5, 0.0, 5.6),     # 規則燈塔
)
BOAT_R = 1.1               # 船的碰撞半徑（client/web/js/harbor.js）
NEAR = 3.2                 # 離岸這麼近會出現「按 Enter 登島」（client/web/js/harbor.js）
BOAT_LEN = 2.2
RETURN_REACH = NEAR + 1.0  # 離開時船離岸超過這個距離（例如從港口選單進入），就不算「在某座島旁邊」，原地放回


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _hash(s: str) -> int:
    h = 7
    for ch in s:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h


def return_point(x: float, z: float, heading: float) -> tuple[float, float, float]:
    """回港位置：最近那座島的「島中心 → 船」方向往外推到登島提示範圍外約一個船身，船頭朝外。"""
    best = min(ISLANDS, key=lambda it: math.hypot(x - it[0], z - it[1]) - it[2])
    cx, cz, r = best
    dx, dz = x - cx, z - cz
    dist = math.hypot(dx, dz)
    if dist - r - BOAT_R > RETURN_REACH:
        return _clamp(x, X_MIN, X_MAX), _clamp(z, Z_MIN, Z_MAX), heading
    if dist < 1e-6:
        dx, dz, dist = 0.0, 1.0, 1.0     # 剛好在島中心（不該發生）：往南放
    out = r + BOAT_R + NEAR + BOAT_LEN * 0.5 + 0.3
    base = math.atan2(dz, dx)
    first = None
    # 從原本的方向開始，沿著這座島左右各轉，找一個「還是離這座島最近、也不在別座島登島範圍內」的位置
    for k in range(0, 19):
        a = base + (k + 1) // 2 * (math.pi / 18) * (1 if k % 2 else -1)
        ux, uz = math.cos(a), math.sin(a)
        nx, nz = _clamp(cx + ux * out, X_MIN, X_MAX), _clamp(cz + uz * out, Z_MIN, Z_MAX)
        own = math.hypot(nx - cx, nz - cz) - r - BOAT_R
        clear = all(math.hypot(nx - ox, nz - oz) - orr - BOAT_R > max(NEAR + 0.3, own)
                    for ox, oz, orr in ISLANDS if (ox, oz) != (cx, cz))
        spot = (nx, nz, math.atan2(-uz, ux))    # 船頭是模型的 +x；朝 (ux, uz) 時 heading = atan2(-uz, ux)
        if first is None:
            first = spot
        if clear and own > NEAR:
            return spot
    return first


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
        self.last: dict[str, tuple[float, float, float]] = {}   # 離開港口時的船位（只在記憶體）
        self.dirty: set[str] = set()                              # 上次 flush 之後動過的船

    def others(self, user: str) -> list[str]:
        return [u for u in self.boats if u != user]

    def enter(self, user: str) -> tuple[dict, list[tuple[list[str], dict]]]:
        """進入港口；回傳（給本人的快照, [(收件人, 訊息)]）。已經在港口時不重複廣播。"""
        boat = self.boats.get(user)
        out: list[tuple[list[str], dict]] = []
        if boat is None:
            prev = self.last.pop(user, None)
            x, z, heading = return_point(*prev) if prev else spawn_point(user)
            boat = self.boats[user] = Boat(user, x, z, heading)
            out.append((self.others(user), server_message("BOAT_UPDATE", {**boat.public(), "joined": True})))
        return {"me": boat.public(), "boats": [b.public() for b in self.boats.values()]}, out

    def move(self, user: str, x: float, z: float, heading: float) -> bool:
        """更新船位並標成有變動（不立刻廣播）；回傳這次移動有沒有被接受。"""
        boat = self.boats.get(user)
        if boat is None:
            return False
        now = self.clock()
        if now - boat.last_move < MIN_INTERVAL:
            return False
        boat.last_move = now
        boat.x, boat.z = _clamp(x, X_MIN, X_MAX), _clamp(z, Z_MIN, Z_MAX)
        boat.heading = math.remainder(heading, 2 * math.pi)
        self.dirty.add(user)
        return True

    def flush(self) -> Optional[tuple[list[str], dict]]:
        """把上次之後動過的船合成一則 BOAT_BATCH，送給港口裡每個人（Client 略過自己的船）；沒人動就回 None。"""
        moved = [self.boats[u].public() for u in self.dirty if u in self.boats]
        self.dirty.clear()
        if not moved or len(self.boats) < 2:
            return None
        return list(self.boats), server_message("BOAT_BATCH", {"boats": moved})

    def leave(self, user: str, remember: bool = True) -> list[tuple[list[str], dict]]:
        """離開港口。remember=True（進入場次）記住船位，回港時放回那座島旁邊；離線時傳 False。"""
        boat = self.boats.pop(user, None)
        self.dirty.discard(user)
        if not remember:
            self.last.pop(user, None)
        if boat is None:
            return []
        if remember:
            self.last[user] = (boat.x, boat.z, boat.heading)
        return [(list(self.boats), server_message("BOAT_LEFT", {"user": user}))]
