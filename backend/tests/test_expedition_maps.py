"""隨機地圖與事件（specs/expedition.md §3、§10）：每開一座新島就抽一張地圖範本；
每一區的事件點固定，但哪個事件點放哪種事件是抽的，每種事件至少一個。換島時保留成長、事件重來。"""
from __future__ import annotations

import math
import random
from collections import Counter
from pathlib import Path

import pytest

from backend.game.expedition import ExpeditionGame, build_world
from backend.game.expedition.game import Player
from backend.game.expedition.world import (
    HALF_WIDTH, KIND_MIN, MAPS, MIN_GAP, SLOTS_PER_ZONE, VARIANTS, ZONE_THEMES, template_for, zone_slots,
)
from backend.packs.loader import load_packs
from backend.tests.test_expedition import Clock, play

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def seasons():
    return load_packs(str(ROOT / "content" / "packs"))["jh-science-seasons"]


def seed_for(map_id: str, k: int = 0) -> int:
    i = [m.map_id for m in MAPS].index(map_id)
    return i + len(MAPS) * (k + 1)


# ---------------------------------------------------------------------- 地圖範本

def test_there_are_several_maps_with_distinct_names():
    assert len(MAPS) >= 5
    assert len({m.map_id for m in MAPS}) == len(MAPS) and len({m.name for m in MAPS}) == len(MAPS)
    assert all(m.themes[0] == 0 for m in MAPS)                # 第一區一定是海灘村莊（碼頭、老學者）
    assert all(sorted(m.themes) == [0, 1, 2, 3] for m in MAPS)


@pytest.mark.parametrize("tpl", MAPS, ids=lambda m: m.map_id)
@pytest.mark.parametrize("zone", range(4))
def test_every_zone_has_fixed_slots_that_are_reachable(tpl, zone):
    slots = zone_slots(tpl.map_id, zone)
    assert len(slots) == SLOTS_PER_ZONE and slots == zone_slots(tpl.map_id, zone)   # 固定的事件點
    lay = tpl.layouts[zone % len(tpl.layouts)]
    south = 30 - 28 * zone
    others = [(0.0, 2.0), (0.0, 22.0)] + ([tpl.village] if zone == 0 else [])   # 入口、關主、老學者
    for i, (x, d) in enumerate(slots):
        assert abs(x) <= HALF_WIDTH - 3 and 4 <= d <= 20
        assert all(math.hypot(x - lx, d - ld) >= lr + 2.5 for lx, ld, lr in lay["lakes"])   # 不在湖裡
        assert abs(x - tpl.path_x(south - d)) >= 2.0                                       # 不擋在路中間
        for a, b in others + list(slots[i + 1:]):
            assert math.hypot(x - a, d - b) >= MIN_GAP - 1e-6


@pytest.mark.parametrize("tpl", MAPS, ids=lambda m: m.map_id)
def test_lakes_stay_on_the_island_and_off_the_road(tpl):
    for zone in range(4):
        south = 30 - 28 * zone
        for x, d, r in tpl.layouts[zone % len(tpl.layouts)]["lakes"]:
            assert abs(x) + r <= HALF_WIDTH - 1 and 6 <= d - r and d + r <= 21     # 不碰海岸、入口與關卡
            for dd in (d - r, d, d + r):
                assert abs(x - tpl.path_x(south - dd)) >= r + 1.5
        if zone == 0:
            vx, vd = tpl.village
            assert all(math.hypot(vx - x, vd - d) >= r + 4 for x, d, r in tpl.layouts[0]["lakes"])


# ---------------------------------------------------------------------- 抽事件

def test_same_seed_same_island_and_seeds_cover_every_map(seasons):
    a, b = build_world(seasons, 1234), build_world(seasons, 1234)
    assert a.public() == b.public()
    assert {build_world(seasons, s).template.map_id for s in range(len(MAPS))} == {m.map_id for m in MAPS}
    assert template_for(1234).map_id == a.public()["map"]["map_id"]


def test_each_zone_draws_every_kind_at_least_once(seasons):
    for seed in range(60):
        w = build_world(seasons, seed)
        slots = {zn.index: {(x, round(zn.south - d, 2)) for x, d in zone_slots(w.template.map_id, zn.index)} for zn in w.zones}
        for zn in w.zones:
            encs = [e for e in w.zone_encounters(zn.index) if e.kind != "scholar"]
            kinds = Counter(e.kind for e in encs)
            assert 6 <= len(encs) <= 8
            for k, n in KIND_MIN.items():
                assert kinds[k] >= n, (seed, zn.index, kinds)            # 季節包每種題目都有
            assert kinds["cliff"] == 1
            assert {(e.x, e.z) for e in encs} <= slots[zn.index]          # 都在固定的事件點上
            assert len({e.ref.get("point_id") for e in encs if e.kind == "villager"}) == kinds["villager"]
            assert all(0 <= e.variant < VARIANTS[e.kind] for e in encs)
            assert zn.name == ZONE_THEMES[zn.theme][0]


def test_a_slot_holds_different_events_on_different_islands(seasons):
    seen: dict[tuple, set] = {}
    for k in range(30):
        w = build_world(seasons, seed_for("crescent", k))
        for e in w.zone_encounters(0):
            seen.setdefault((e.x, e.z), set()).add(e.kind)
    assert any(len(kinds) >= 3 for kinds in seen.values())


def test_pack_with_few_questions_still_builds(pack):
    for seed in range(20):
        w = build_world(pack, seed)
        for zn in w.zones:
            encs = [e for e in w.zone_encounters(zn.index) if e.kind != "scholar"]
            assert 1 <= len(encs) <= 8 and len({e.encounter_id for e in encs}) == len(encs)


def test_world_message_carries_the_map(seasons):
    pub = build_world(seasons, seed_for("twinlakes")).public()
    m = pub["map"]
    assert m["map_id"] == "twinlakes" and m["name"] == "雙湖島" and len(m["path"]) == 6
    assert m["lakes"] and all({"x", "z", "r"} <= set(lk) for lk in m["lakes"])
    assert {"x", "z"} <= set(m["village"]) and all("theme" in z for z in pub["zones"])
    assert all("variant" in e for e in pub["encounters"])


# ---------------------------------------------------------------------- 新島與存檔

def test_each_new_island_draws_a_new_map(seasons):
    seeds = {ExpeditionGame(seasons, "alice").world.seed for _ in range(8)}
    assert len(seeds) > 1
    a = ExpeditionGame(seasons, "alice", rng=random.Random(3)).world
    b = ExpeditionGame(seasons, "alice", rng=random.Random(3)).world
    assert a.public() == b.public()                                     # 測試可以固定亂數


def test_new_island_keeps_growth_but_restarts_events(seasons):
    g = ExpeditionGame(seasons, "alice", rng=random.Random(7), clock=Clock())
    g.add_player("alice")
    play(g, "alice", "z0-cliff-0", level=1)
    play(g, "alice", "z0-flower-0", level=2)
    p = g.players["alice"]
    p.bosses.add("z0-boss")
    p.items["map"] = 2
    saved = p.save()
    assert saved["island"] == g.world.seed and saved["ruin_zones"] == [0]
    # 同一座島（斷線後重新加入）：事件進度還在
    g.remove_player("alice")
    g.add_player("alice", saved)
    assert "z0-flower-0" in g.players["alice"].done
    # 另一座新島：成長保留、事件重來
    g2 = ExpeditionGame(seasons, "alice", rng=random.Random(8), clock=Clock())
    assert g2.world.seed != g.world.seed
    g2.add_player("alice", saved)
    q = g2.players["alice"]
    assert q.done == set() and q.attempts == {}
    assert q.lights == p.lights and q.items["map"] == 2 and q.bosses == {"z0-boss"} and q.hp_max == p.hp_max
    assert g2.frontier(q) == 1 and g2.exploration(q)["done"] == 0
    assert g2._welcome("alice")[0].message["payload"]["first_visit"] is False


def test_ruin_bonus_counts_once_per_zone_across_islands(seasons):
    g = ExpeditionGame(seasons, "alice", rng=random.Random(7), clock=Clock())
    g.add_player("alice")
    play(g, "alice", "z0-cliff-0", level=1)
    saved = g.players["alice"].save()
    g2 = ExpeditionGame(seasons, "alice", rng=random.Random(9), clock=Clock())
    g2.add_player("alice", saved)
    q = g2.players["alice"]
    q.hp = 5
    res = play(g2, "alice", "z0-cliff-0", level=1)
    assert res["completed"] and res["reward"] == {"heal": 2}            # 這一區已經拿過上限加成
    assert q.hp_max == 11 and q.hp == 7


def test_old_save_without_island_fields_still_loads(seasons):
    old = {"lights": 12, "done": ["z0-cliff-0", "z1-cliff-0", "z0-flower-0"], "bosses": ["z0-boss"], "hp": 9}
    p = Player.load("alice", old)
    assert p.ruin_zones == {0, 1} and p.hp_max == 10 + 1 + 2
    g = ExpeditionGame(seasons, "alice", rng=random.Random(1), clock=Clock())
    g.add_player("alice", old)
    assert g.players["alice"].done == set() and g.players["alice"].ruin_zones == {0, 1}
