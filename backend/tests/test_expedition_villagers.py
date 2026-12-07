"""D1（Human 2026-12-07 決定；specs/expedition.md §4）：每區的村民數至少等於該概念的重點數，最多 3 位。

事件總數仍是 6–8，各事件的保底與上限不變；開門條件不變（那些測試沒有改）。
"""
from __future__ import annotations

from collections import Counter

from backend.game.expedition.world import KIND_MAX, KIND_MIN, build_world
from backend.tests.test_expedition import seasons  # noqa: F401（seasons 是 fixture）


def test_each_zone_has_a_villager_per_point_over_200_islands(seasons):
    concepts = list(seasons.concepts)[:4]
    for seed in range(200):
        w = build_world(seasons, seed)
        for zone, c in zip(w.zones, concepts):
            kinds = Counter(e.kind for e in w.encounters.values() if e.zone == zone.index and e.kind not in ("scholar", "boss"))
            n = sum(kinds.values())
            assert kinds["villager"] >= min(KIND_MAX["villager"], len(c.points)), (seed, zone.index, kinds)
            assert 6 <= n <= 8, (seed, zone.index, kinds)
            for k, cnt in kinds.items():
                assert cnt <= KIND_MAX[k], (seed, zone.index, kinds)
            for k in ("monster", "cliff", "chest"):
                assert kinds[k] >= KIND_MIN[k], (seed, zone.index, kinds)
            assert kinds["flower"] >= KIND_MIN["flower"], (seed, zone.index, kinds)


def test_old_save_with_missing_encounter_ids_still_loads(seasons):
    import random
    from backend.game.expedition.game import ExpeditionGame
    from backend.tests.test_expedition import Clock
    g = ExpeditionGame(seasons, "alice", judge="manual", rng=random.Random(7), clock=Clock())
    save = {"x": 0, "z": 0, "hp": 7, "lights": 4, "peak": 4, "done": ["z0-flower-3", "z0-villager-0", "z9-gone-0"],
            "zone_lights": {"0": 4}, "attempts": {"z9-gone-0": 2}, "bosses": [], "log": []}
    out = g.add_player("alice", save)
    p = g.players["alice"]
    assert out and p.lights == 4 and p.zone_lights == {0: 4}
    st = g._state(p)                                        # 不存在的 id 不會讓狀態或進度壞掉
    assert st["lights"] == 4
    assert g._boss_ready(p, 0) in (True, False)
