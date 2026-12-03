"""由主題包產生固定的探險島（specs/expedition.md §3、§4）。

座標：x 向東、z 向南（與 3D 場景一致）。島從南邊的海灘往北爬：
第 i 區的南緣是 z = 30 − 28i，北緣（關卡）是南緣 − 26；最後一區的北邊是山頂。
同一個主題包每次都產生同一張地圖（亂數種子 = pack_id），存檔才能接續。
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Optional

from ...packs.schema import Pack

ZONE_DEPTH = 26          # 一區的南北長度
ZONE_STEP = 28           # 相鄰兩區南緣的距離（中間 2 單位是關卡）
SOUTH = 30.0             # 第一區的南緣
HALF_WIDTH = 22.0        # 島的東西半寬
SUMMIT_DEPTH = 18
MIN_GAP = 7.0            # 遭遇點之間的最小距離
BOSS_HP = 3
FINAL_BOSS_HP = 4
ZONE_THEMES = [          # (區域名稱, 關主名稱, 關卡)
    ("海灣村", "巨蟹守衛", "木門"),
    ("暮光森林", "夜梟", "吊橋"),
    ("日晷峽谷", "石像", "石階"),
    ("霧嶺", "風之狼", "雲梯"),
]


@dataclass
class Encounter:
    encounter_id: str
    zone: int                  # -1 = 山頂
    kind: str                  # villager / monster / cliff / flower / chest / scholar / boss
    x: float
    z: float
    concept_id: Optional[str] = None
    ref: dict = field(default_factory=dict)      # 題目來源（point_id、fog_ids、quiz_ids……）

    def public(self) -> dict:
        return {"encounter_id": self.encounter_id, "zone": self.zone, "kind": self.kind,
                "x": round(self.x, 2), "z": round(self.z, 2), "concept_id": self.concept_id}


@dataclass
class Zone:
    index: int
    concept_id: str
    title: str                 # 概念名稱
    name: str                  # 區域名稱
    boss_name: str
    gate: str
    south: float
    north: float               # 關卡的位置

    @property
    def entrance(self) -> tuple[float, float]:
        return 0.0, self.south - 2.0

    def public(self) -> dict:
        return {"index": self.index, "concept_id": self.concept_id, "title": self.title, "name": self.name,
                "boss_name": self.boss_name, "gate": self.gate, "south": self.south, "north": self.north}


@dataclass
class World:
    pack_id: str
    title: str
    zones: list[Zone]
    encounters: dict[str, Encounter]
    summit_north: float

    def zone_of_z(self, z: float) -> int:
        """回傳座標所在的區域；山頂回傳 len(zones)。"""
        for zn in self.zones:
            if z > zn.north:
                return zn.index
        return len(self.zones)

    def bounds(self) -> dict:
        return {"x0": -HALF_WIDTH, "x1": HALF_WIDTH, "z0": self.summit_north, "z1": SOUTH + 4}

    def public(self) -> dict:
        return {"pack_id": self.pack_id, "title": self.title, "bounds": self.bounds(),
                "zones": [z.public() for z in self.zones],
                "summit": {"south": self.zones[-1].north, "north": self.summit_north, "boss_name": "守塔者"},
                "encounters": [e.public() for e in self.encounters.values()]}

    def zone_encounters(self, zone: int) -> list[Encounter]:
        return [e for e in self.encounters.values() if e.zone == zone and e.kind not in ("boss",)]


def _seed(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def _place(rng: random.Random, zone: Zone, taken: list[tuple[float, float]], prefer: Optional[tuple] = None) -> tuple[float, float]:
    for attempt in range(400):
        if prefer is not None and attempt < 200:
            x = prefer[0] + rng.uniform(-6, 6)
            z = prefer[1] + rng.uniform(-5, 5)
        else:
            x = rng.uniform(-HALF_WIDTH + 4, HALF_WIDTH - 4)
            z = rng.uniform(zone.north + 8, zone.south - 5)
        if not (zone.north + 6 <= z <= zone.south - 4 and abs(x) <= HALF_WIDTH - 3):
            continue
        if all(math.hypot(x - a, z - b) >= MIN_GAP for a, b in taken):
            taken.append((x, z))
            return x, z
    x, z = rng.uniform(-HALF_WIDTH + 4, HALF_WIDTH - 4), rng.uniform(zone.north + 8, zone.south - 5)
    taken.append((x, z))
    return x, z


def build_world(pack: Pack) -> World:
    from .questions import auto_quiz, chain_steps   # 避免循環匯入

    rng = random.Random(_seed(pack.pack_id))
    concepts = list(pack.concepts)[:4]
    zones: list[Zone] = []
    for i, c in enumerate(concepts):
        south = SOUTH - ZONE_STEP * i
        name, boss, gate = ZONE_THEMES[i % len(ZONE_THEMES)]
        zones.append(Zone(i, c.concept_id, c.title, name, boss, gate, south, south - ZONE_DEPTH))
    encounters: dict[str, Encounter] = {}

    def add(e: Encounter) -> None:
        encounters[e.encounter_id] = e

    for zone, c in zip(zones, concepts):
        taken: list[tuple[float, float]] = [zone.entrance, (0.0, zone.north + 4)]
        village = (-10.0, zone.south - 7.0)
        if zone.index == 0:
            sx, sz = _place(rng, zone, taken, prefer=village)
            add(Encounter("scholar", 0, "scholar", sx, sz))
        # 村民：每人負責一個重點（最多 2 位）
        for k, p in enumerate(c.points[:2]):
            x, z = _place(rng, zone, taken, prefer=village)
            add(Encounter(f"z{zone.index}-villager-{k}", zone.index, "villager", x, z, c.concept_id, {"point_id": p.point_id}))
        # 怪物：迷霧講法（只用有 1 句錯的段落）
        fogs = [f.fog_id for f in c.fog if sum(s.is_error for s in f.sentences) == 1]
        for k in range(min(2, max(1, len(fogs)))):
            if not fogs:
                break
            x, z = _place(rng, zone, taken)
            add(Encounter(f"z{zone.index}-monster-{k}", zone.index, "monster", x, z, c.concept_id,
                          {"fog_ids": fogs[k:] + fogs[:k]}))
        # 遺跡（內部代號 cliff）：因果鏈
        if chain_steps(c):
            x, z = _place(rng, zone, taken)
            add(Encounter(f"z{zone.index}-cliff-0", zone.index, "cliff", x, z, c.concept_id, {}))
        # 奇花：快問快答
        quiz_ids = [q["quiz_id"] for q in auto_quiz(c)]
        for k in range(2):
            x, z = _place(rng, zone, taken)
            rot = quiz_ids[k:] + quiz_ids[:k]
            add(Encounter(f"z{zone.index}-flower-{k}", zone.index, "flower", x, z, c.concept_id, {"quiz_ids": rot}))
        # 寶箱：應用題；沒有時改放一朵奇花
        if c.scenarios:
            x, z = _place(rng, zone, taken)
            add(Encounter(f"z{zone.index}-chest-0", zone.index, "chest", x, z, c.concept_id,
                          {"scenario_ids": [s.scenario_id for s in c.scenarios]}))
        else:
            x, z = _place(rng, zone, taken)
            add(Encounter(f"z{zone.index}-flower-2", zone.index, "flower", x, z, c.concept_id,
                          {"quiz_ids": quiz_ids[2:] + quiz_ids[:2]}))
        add(Encounter(f"z{zone.index}-boss", zone.index, "boss", 0.0, zone.north + 4, c.concept_id, {"hp": BOSS_HP}))
    summit_south = zones[-1].north
    summit_north = summit_south - SUMMIT_DEPTH
    add(Encounter("summit-boss", -1, "boss", 0.0, summit_south - 9, None,
                  {"hp": FINAL_BOSS_HP, "concept_ids": [c.concept_id for c in concepts]}))
    return World(pack.pack_id, pack.title, zones, encounters, summit_north)
