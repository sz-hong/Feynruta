"""由主題包產生探險島（specs/expedition.md §3、§4）。

座標：x 向東、z 向南（與 3D 場景一致）。島從南邊的海灘往北爬：
第 i 區的南緣是 z = 30 − 28i，北緣（關卡）是南緣 − 26；最後一區的北邊是山頂。

每開一座新島就抽一張地圖範本（MAPS）與亂數種子：
- 地圖範本決定道路的彎法、海岸線、湖泊與山丘、村莊的位置、各區的風景順序，以及每一區固定的**事件點**。
- 每一區的事件用抽的：每種事件至少一個（奇花至少兩朵），其餘的事件點隨機補上，所以同一個事件點每次可能是不同的事件。
- 同一個種子一定產生同一座島（斷線重連、同一場次的其他玩家看到的都一樣）。
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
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
ZONE_THEMES = [          # (區域名稱, 關主名稱, 關卡)；索引就是 Client 的風景（沙灘、森林、峽谷、霧嶺）
    ("海灣村", "巨蟹守衛", "木門"),
    ("暮光森林", "夜梟", "吊橋"),
    ("日晷峽谷", "石像", "石階"),
    ("霧嶺", "風之狼", "雲梯"),
]
SLOT_LO, SLOT_HI = 4.0, 20.0     # 事件點離區域南緣的距離（入口在 2、關主在 22）
SLOT_X = HALF_WIDTH - 3          # 事件點的 |x| 上限
SLOTS_PER_ZONE = 8
LAKE_GAP = 2.5                   # 事件點與湖岸的最小距離
PATH_GAP = 2.0                   # 事件點與道路中線的最小距離

# 每種事件在一區裡最少、最多幾個（還要看主題包有沒有題目）；其餘的事件點依權重抽
KIND_MIN = {"villager": 1, "monster": 1, "cliff": 1, "flower": 2, "chest": 1}
KIND_MAX = {"villager": 3, "monster": 3, "cliff": 1, "flower": 4, "chest": 2}
KIND_WEIGHT = {"villager": 2, "monster": 2, "cliff": 0, "flower": 3, "chest": 1}
VARIANTS = {"villager": 3, "monster": 3, "cliff": 2, "flower": 3, "chest": 3}   # 每種事件的模型樣式數（Client 依 variant 選）


@dataclass(frozen=True)
class MapTemplate:
    """一張地圖範本。湖泊、山丘以「區域內座標」表示：(x, d, r[, h])，d = 離區域南緣的距離。
    layouts[i % len(layouts)] 是第 i 區的地形；themes[i] 是第 i 區的風景（ZONE_THEMES 的索引）。"""
    map_id: str
    name: str
    path: tuple[float, float, float, float, float, float]    # 道路中線 x = a1·sin(z·f1 + p1) + a2·sin(z·f2 + p2)
    coast: tuple[float, float]                                # 海岸線起伏的幅度、雜訊偏移
    village: tuple[float, float]                              # 第一區村莊（老學者）的 (x, d)
    themes: tuple[int, int, int, int]
    layouts: tuple[dict, ...]                                 # {"lakes": ((x, d, r), ...), "hills": ((x, d, r, h), ...)}

    def path_x(self, z: float) -> float:
        a1, f1, p1, a2, f2, p2 = self.path
        return a1 * math.sin(z * f1 + p1) + a2 * math.sin(z * f2 + p2)


MAPS: tuple[MapTemplate, ...] = (
    MapTemplate("crescent", "新月灣", (3.5, 0.11, 0.0, 1.2, 0.27, 1.0), (5.0, 3.3), (-10.0, 7.0), (0, 1, 2, 3), (
        {"lakes": (), "hills": ((-14.0, 14.0, 5.0, 1.4),)},
        {"lakes": ((13.0, 12.0, 2.6),), "hills": ((-12.0, 9.0, 4.5, 1.2),)},
    )),
    MapTemplate("twinlakes", "雙湖島", (1.6, 0.09, 0.6, 0.8, 0.31, 2.0), (3.5, 8.1), (10.0, 6.5), (0, 2, 1, 3), (
        {"lakes": ((-12.0, 12.0, 3.6), (12.5, 15.0, 3.0)), "hills": ()},
        {"lakes": ((-13.0, 9.5, 3.0), (11.0, 13.5, 3.6)), "hills": ((-6.0, 18.0, 3.5, 0.9),)},
    )),
    MapTemplate("serpent", "蛇行島", (6.0, 0.17, 0.4, 1.0, 0.41, 0.0), (6.0, 1.7), (-11.0, 6.0), (0, 1, 3, 2), (
        {"lakes": (), "hills": ((-13.0, 9.0, 4.0, 1.6), (13.0, 17.0, 4.0, 1.6))},
        {"lakes": ((-15.0, 16.0, 2.4),), "hills": ((14.0, 8.0, 4.5, 1.8),)},
    )),
    MapTemplate("marsh", "沼澤島", (3.0, 0.14, 1.3, 1.4, 0.33, 0.5), (4.0, 12.6), (9.0, 6.0), (0, 3, 2, 1), (
        {"lakes": ((-15.0, 8.5, 2.2), (-7.0, 17.5, 2.0), (15.0, 13.0, 2.4)), "hills": ()},
        {"lakes": ((-14.0, 15.0, 2.4), (8.5, 8.0, 1.8), (15.0, 17.0, 2.0)), "hills": ()},
    )),
    MapTemplate("plateau", "台地島", (2.5, 0.12, 2.2, 1.0, 0.23, 0.3), (5.5, 21.4), (-9.0, 7.0), (0, 2, 3, 1), (
        {"lakes": (), "hills": ((-13.0, 12.0, 6.0, 2.4), (14.0, 10.0, 5.0, 2.0))},
        {"lakes": ((13.0, 15.0, 2.8),), "hills": ((-12.0, 11.0, 6.0, 2.6),)},
    )),
)
MAP_IDS = tuple(m.map_id for m in MAPS)


@dataclass
class Encounter:
    encounter_id: str
    zone: int                  # -1 = 山頂
    kind: str                  # villager / monster / cliff / flower / chest / scholar / boss
    x: float
    z: float
    concept_id: Optional[str] = None
    ref: dict = field(default_factory=dict)      # 題目來源（point_id、fog_ids、quiz_ids……）
    variant: int = 0                             # 模型樣式
    lab: bool = False                            # 擴充房：這位村民掛了活動

    def public(self) -> dict:
        out = {"encounter_id": self.encounter_id, "zone": self.zone, "kind": self.kind,
               "x": round(self.x, 2), "z": round(self.z, 2), "concept_id": self.concept_id, "variant": self.variant}
        if self.lab:     # protocol.md EXP_WORLD（技術主管補，W2）：只有布林，不送 activity_id、題目或答案
            out["lab"] = True
        return out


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
    theme: int = 0             # 風景（ZONE_THEMES 的索引）

    @property
    def entrance(self) -> tuple[float, float]:
        return 0.0, self.south - 2.0

    def public(self) -> dict:
        return {"index": self.index, "concept_id": self.concept_id, "title": self.title, "name": self.name,
                "boss_name": self.boss_name, "gate": self.gate, "south": self.south, "north": self.north, "theme": self.theme}


@dataclass
class World:
    pack_id: str
    title: str
    zones: list[Zone]
    encounters: dict[str, Encounter]
    summit_north: float
    seed: int = 0
    template: MapTemplate = MAPS[0]
    # 擴充房（build_world(..., activities=True)）才有：掛上活動的村民與這座島的洩答排除（specs/content-pack.md §1.9）
    activities: dict[str, str] = field(default_factory=dict)                    # encounter_id → 活動 item_id
    excluded: dict[str, dict[str, frozenset]] = field(default_factory=dict)     # concept_id → {scenario_ids, quiz_ids, fog_ids}
    spoiler_terms: dict[str, tuple[str, ...]] = field(default_factory=dict)     # concept_id → 該島活動的 spoiler_terms

    def screen_ai_fogs(self, concept_id: str, segments, judge=None) -> list:
        """§1.9.6、SPEC-AI §1.1 第 8 條：活動所在的島上，含 spoiler_terms 的 AI 迷霧段落不出現。
        判定程式失敗或逾時（judge 丟出例外）時回傳空串列，由呼叫端退回主題包段落。沒有活動的概念原樣回傳。"""
        terms = self.spoiler_terms.get(concept_id)
        if not terms:
            return list(segments)
        judge = judge or fog_leaks
        try:
            return [seg for seg in segments if not judge(seg, terms)]
        except Exception:     # noqa: BLE001  無法可靠判定就不冒險出題
            return []

    def zone_of_z(self, z: float) -> int:
        """回傳座標所在的區域；山頂回傳 len(zones)。"""
        for zn in self.zones:
            if z > zn.north:
                return zn.index
        return len(self.zones)

    def bounds(self) -> dict:
        return {"x0": -HALF_WIDTH, "x1": HALF_WIDTH, "z0": self.summit_north, "z1": SOUTH + 4}

    def lakes(self) -> list[dict]:
        return [{"x": x, "z": zn.south - d, "r": r} for zn in self.zones for x, d, r in _layout(self.template, zn.index)["lakes"]]

    def hills(self) -> list[dict]:
        return [{"x": x, "z": zn.south - d, "r": r, "h": h}
                for zn in self.zones for x, d, r, h in _layout(self.template, zn.index)["hills"]]

    def map_public(self) -> dict:
        t = self.template
        vx, vd = t.village
        return {"map_id": t.map_id, "name": t.name, "seed": self.seed, "path": list(t.path), "coast": list(t.coast),
                "village": {"x": vx, "z": self.zones[0].south - vd}, "lakes": self.lakes(), "hills": self.hills()}

    def public(self) -> dict:
        return {"pack_id": self.pack_id, "title": self.title, "bounds": self.bounds(), "map": self.map_public(),
                "zones": [z.public() for z in self.zones],
                "summit": {"south": self.zones[-1].north, "north": self.summit_north, "boss_name": "守塔者"},
                "encounters": [e.public() for e in self.encounters.values()]}

    def zone_encounters(self, zone: int) -> list[Encounter]:
        return [e for e in self.encounters.values() if e.zone == zone and e.kind not in ("boss",)]


def fog_leaks(segment, terms) -> bool:
    """迷霧段落（句子或「為什麼錯」選項）是否寫出任一 spoiler_terms。"""
    texts = [x.text for x in segment.sentences] + list(segment.reason_choices)
    return any(term in text for term in terms for text in texts)


def _seed(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def _layout(t: MapTemplate, zone: int) -> dict:
    return t.layouts[zone % len(t.layouts)]


def template_for(seed: int) -> MapTemplate:
    return MAPS[seed % len(MAPS)]


def new_seed(rng: Optional[random.Random] = None) -> int:
    """開一座新島：隨機的種子（種子 mod 地圖數 = 地圖範本）。"""
    return (rng or random.SystemRandom()).getrandbits(31)


@lru_cache(maxsize=None)
def zone_slots(map_id: str, zone: int) -> tuple[tuple[float, float], ...]:
    """這張地圖第 zone 區固定的事件點（區域內座標 (x, d)）。

    用固定的種子從候選點裡挑「離已選的點最遠」的點（best-candidate），避開入口、關主、湖、道路與村莊，
    點與點至少相隔 MIN_GAP。同一張地圖的同一區永遠是同一組事件點。
    """
    t = next(m for m in MAPS if m.map_id == map_id)
    lay = _layout(t, zone)
    south = SOUTH - ZONE_STEP * zone
    rng = random.Random(_seed(f"{map_id}/{zone}"))
    taken: list[tuple[float, float]] = [(0.0, 2.0), (0.0, 22.0)]
    if zone == 0:
        taken.append(t.village)

    def ok(x: float, d: float) -> bool:
        if any(math.hypot(x - lx, d - ld) < lr + LAKE_GAP for lx, ld, lr in lay["lakes"]):
            return False
        return abs(x - t.path_x(south - d)) >= PATH_GAP

    slots: list[tuple[float, float]] = []
    for _ in range(SLOTS_PER_ZONE):
        best, best_d = None, 0.0
        for _ in range(300):
            x, d = rng.uniform(-SLOT_X, SLOT_X), rng.uniform(SLOT_LO, SLOT_HI)
            if not ok(x, d):
                continue
            gap = min(math.hypot(x - a, d - b) for a, b in taken + slots)
            if gap >= MIN_GAP and gap > best_d:
                best, best_d = (round(x, 2), round(d, 2)), gap
        if best is None:
            break
        slots.append(best)
    return tuple(slots)


def _draw_kinds(rng: random.Random, caps: dict[str, int], n_slots: int) -> list[str]:
    """抽這一區的事件：每種至少 KIND_MIN 個（有題目才算），再依權重補到 6–8 個。
    村民的下限是 caps["villager"]（＝重點數，最多 3 位；D1，Human 2026-12-07 決定），多出來的村民擠掉權重補位的事件；
    事件點不夠時先保住村民下限和各事件的保底，再減少奇花。"""
    kinds: list[str] = []
    for k, cap in caps.items():
        low = cap if k == "villager" else KIND_MIN[k]
        kinds += [k] * min(cap, low)
    while len(kinds) > n_slots and "flower" in kinds:
        kinds.remove("flower")
    want = min(n_slots, sum(caps.values()), max(len(kinds), rng.randint(6, 8)))
    while len(kinds) < want:
        pool = [k for k, cap in caps.items() if kinds.count(k) < cap and KIND_WEIGHT[k] > 0]
        if not pool:
            break
        kinds.append(rng.choices(pool, weights=[KIND_WEIGHT[k] for k in pool])[0])
    rng.shuffle(kinds)
    return kinds


def _caps(c, fogs: list, quiz_ids: list, scen_ids: list) -> dict[str, int]:
    from .questions import chain_steps   # 避免循環匯入

    caps = {"villager": min(KIND_MAX["villager"], len(c.points)),
            "monster": min(KIND_MAX["monster"], len(fogs)),
            "cliff": KIND_MAX["cliff"] if chain_steps(c) else 0,
            "flower": KIND_MAX["flower"] if quiz_ids else 0,
            "chest": min(KIND_MAX["chest"], len(scen_ids))}
    return {k: v for k, v in caps.items() if v > 0}


def _hosted(c, kinds: list[str]) -> list:
    """這區抽到的村民（第 k 位問第 k 個重點）中，有活動的重點各掛第一個活動（§1.9.1）。"""
    out = []
    for k in range(kinds.count("villager")):
        a = next((a for a in c.activities if a.point_id == c.points[k].point_id), None)
        if a is not None:
            out.append((k, a))
    return out


def build_world(pack: Pack, seed: Optional[int] = None, *, activities: bool = False) -> World:
    """產生一座島。seed 決定地圖範本與事件；沒給就用 pack_id（固定的島，給工具與測試用）。

    activities=True 是擴充房：抽到的村民若問的是有活動的重點，就掛上該活動（ref.activity_id），
    並把活動的 spoiler_refs 從這整座島的寶箱、奇花、迷霧怪輪替排除；排除後某類沒有題目，該區此類上限為 0
    （specs/content-pack.md §1.9）。沒掛上任何活動時，結果與一般房完全相同。"""
    from .questions import auto_quiz, pack_fog_ids   # 避免循環匯入

    if seed is None:
        seed = _seed(pack.pack_id) & 0x7FFFFFFF
    t = template_for(seed)
    rng = random.Random(seed)
    concepts = list(pack.concepts)[:4]
    zones: list[Zone] = []
    for i, c in enumerate(concepts):
        south = SOUTH - ZONE_STEP * i
        theme = t.themes[i % len(t.themes)]
        name, boss, gate = ZONE_THEMES[theme]
        zones.append(Zone(i, c.concept_id, c.title, name, boss, gate, south, south - ZONE_DEPTH, theme))
    encounters: dict[str, Encounter] = {}
    hosted_items: dict[str, str] = {}
    excluded: dict[str, dict[str, frozenset]] = {}
    spoiler_terms: dict[str, tuple[str, ...]] = {}

    def add(e: Encounter) -> None:
        encounters[e.encounter_id] = e

    for zone, c in zip(zones, concepts):
        if zone.index == 0:
            vx, vd = t.village
            add(Encounter("scholar", 0, "scholar", vx, zone.south - vd))
        fogs = pack_fog_ids(c)                 # §1.8：pending 段落不上正式島
        quiz_ids = [q["quiz_id"] for q in auto_quiz(c)]
        scen_ids = [s.scenario_id for s in c.scenarios]
        caps = _caps(c, fogs, quiz_ids, scen_ids)
        slots = list(zone_slots(t.map_id, zone.index))
        rng.shuffle(slots)
        state = rng.getstate()
        kinds = _draw_kinds(rng, caps, len(slots))
        hosted = _hosted(c, kinds) if activities else []
        if hosted:
            ex = {"scenario_ids": set(), "quiz_ids": set(), "fog_ids": set()}
            for _, a in hosted:
                for key in ex:
                    ex[key].update(getattr(a.spoiler_refs, key))
            fogs = [f for f in fogs if f not in ex["fog_ids"]]
            quiz_ids = [q for q in quiz_ids if q not in ex["quiz_ids"]]
            scen_ids = [s for s in scen_ids if s not in ex["scenario_ids"]]
            caps2 = _caps(c, fogs, quiz_ids, scen_ids)
            if caps2 != caps:                  # 題目變少：同一亂數狀態重抽，用盡的類型上限為 0
                rng.setstate(state)
                kinds = _draw_kinds(rng, caps2, len(slots))
            excluded[c.concept_id] = {k: frozenset(v) for k, v in ex.items()}
            terms: list[str] = []
            for _, a in hosted:
                terms += [x for x in a.spoiler_terms if x not in terms]
            spoiler_terms[c.concept_id] = tuple(terms)
            hosted = _hosted(c, kinds)
        acts = dict(hosted)
        count: dict[str, int] = {}
        for kind, (x, d) in zip(kinds, slots):
            k = count.get(kind, 0)
            count[kind] = k + 1
            rot = lambda ids: ids[k % len(ids):] + ids[:k % len(ids)]   # noqa: E731  第 k 個從第 k 題開始輪
            ref = {"villager": lambda: {"point_id": c.points[k].point_id},
                   "monster": lambda: {"fog_ids": rot(fogs)},
                   "cliff": lambda: {},
                   "flower": lambda: {"quiz_ids": rot(quiz_ids)},
                   "chest": lambda: {"scenario_ids": rot(scen_ids)}}[kind]()
            eid = f"z{zone.index}-{kind}-{k}"
            if kind == "villager" and k in acts:
                ref["activity_id"] = acts[k].item_id
                hosted_items[eid] = acts[k].item_id
            add(Encounter(eid, zone.index, kind, x, round(zone.south - d, 2), c.concept_id, ref,
                          rng.randrange(VARIANTS[kind]), lab=eid in hosted_items))
        add(Encounter(f"z{zone.index}-boss", zone.index, "boss", 0.0, zone.north + 4, c.concept_id, {"hp": BOSS_HP}))
    summit_south = zones[-1].north
    summit_north = summit_south - SUMMIT_DEPTH
    add(Encounter("summit-boss", -1, "boss", 0.0, summit_south - 9, None,
                  {"hp": FINAL_BOSS_HP, "concept_ids": [c.concept_id for c in concepts]}))
    return World(pack.pack_id, pack.title, zones, encounters, summit_north, seed, t,
                 hosted_items, excluded, spoiler_terms)
