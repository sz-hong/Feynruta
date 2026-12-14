"""提前洩答的排除（specs/content-pack.md §1.9；specs/ai.md §1.1 第 8 條；AC-EXT-02d）。

擴充房以 build_world(..., activities=True) 建島；一般房不給參數，結果與現行完全相同。
"""
from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest

from backend.game.expedition.questions import boss_round_question, boss_round_type
from backend.game.expedition.world import build_world
from backend.packs.schema import FogSegment, Pack

SEEDS = list(range(60))
SA = "solar-altitude"


def _dict() -> dict:
    return json.loads(Path("content/packs/jh-science-seasons.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pack() -> Pack:
    return Pack.model_validate(_dict())


def _refs(world) -> list:
    return [(e.encounter_id, e.kind, e.x, e.z, e.variant, e.ref) for e in world.encounters.values()]


def _zone_ids(world, concept_id, key):
    out = set()
    for e in world.encounters.values():
        if e.concept_id == concept_id:
            out.update(e.ref.get(key, []))
    return out


def _boss_items(pack, world, concept_ids, rounds=120):
    """模擬關主戰（單人與合作 offset）逐回合出的題，回傳 (qtype, 題目指紋) 清單。"""
    rng = random.Random(4242)
    out, last = [], None
    for r in range(rounds):
        cid, qtype = boss_round_type(pack, concept_ids, r, last, rng, exclude=world.excluded)
        last = qtype
        for offset in (0, 1, 2):
            q, key = boss_round_question(pack, cid, qtype, r, rng, offset=offset, exclude=world.excluded)
            if qtype == "fog":
                out.append((cid, qtype, tuple(s["text"] for s in q["sentences"])))
            elif qtype in ("quiz", "scenario"):
                out.append((cid, qtype, q["prompt"]))
    return out


def test_ac_ext_02d_activity_villager_and_island_pool(pack):
    """AC-EXT-02d：擴充房掛活動的村民存在時，solar-altitude 區所有寶箱、迷霧怪輪替不出現 s1、f2。"""
    for seed in SEEDS:
        w = build_world(pack, seed, activities=True)
        hosts = [e for e in w.encounters.values() if e.ref.get("activity_id")]
        assert [(e.zone, e.kind, e.ref["point_id"], e.ref["activity_id"]) for e in hosts] == \
               [(2, "villager", "p2", "sa-p2-flagpole")]
        assert hosts[0].encounter_id == "z2-villager-1"
        assert w.activities == {"z2-villager-1": "sa-p2-flagpole"}
        assert w.excluded == {SA: {"scenario_ids": frozenset({"s1"}), "quiz_ids": frozenset(),
                                   "fog_ids": frozenset({"f2"})}}
        assert "s1" not in _zone_ids(w, SA, "scenario_ids")
        assert "f2" not in _zone_ids(w, SA, "fog_ids")
        # 其他區不受影響：仍可出現自己的 s1、f2
        assert any("s1" in e.ref.get("scenario_ids", []) for e in w.encounters.values() if e.concept_id != SA)


def test_ac_ext_02d_boss_pool_excludes_spoilers(pack):
    """AC-EXT-02d：區域關主與最終關主（含合作 offset）每回合題都不出現 s1、f2。"""
    c = pack.concept(SA)
    s1 = next(s.prompt for s in c.scenarios if s.scenario_id == "s1")
    f2 = tuple(s.text for f in c.fog if f.fog_id == "f2" for s in f.sentences)
    for seed in (0, 1, 2):
        w = build_world(pack, seed, activities=True)
        for ids in ([SA], [z.concept_id for z in w.zones]):
            items = _boss_items(pack, w, ids)
            sa = [x for x in items if x[0] == SA]
            assert sa, "solar-altitude 關主有出題"
            assert all(x[2] != s1 for x in sa)
            assert all(x[2] != f2 for x in sa)
            assert any(x[1] == "scenario" for x in sa) and any(x[1] == "fog" for x in sa)


def test_ac_ext_02d_general_room_boss_unchanged(pack):
    """AC-EXT-02d：一般房（exclude=None 或空）關主題與現行完全相同（同種子同順序）。"""
    def run(exclude_kw):
        rng = random.Random(99)
        out, last = [], None
        for r in range(80):
            cid, qtype = boss_round_type(pack, [z.concept_id for z in pack.concepts], r, last, rng, **exclude_kw)
            last = qtype
            q, _ = boss_round_question(pack, cid, qtype, r, rng, offset=r % 3, **exclude_kw)
            out.append((cid, qtype, q))
        return out
    base = run({})
    assert run({"exclude": None}) == base
    assert run({"exclude": build_world(pack, 0).excluded}) == base
    assert build_world(pack, 0).excluded == {}
    assert build_world(pack, 0).activities == {}


def test_ac_ext_02d_general_room_world_unchanged(pack):
    """AC-EXT-02d：同種子的一般房與現行完全相同（不受 v2 欄位影響）。"""
    v1 = Pack.model_validate({k: v for k, v in _dict().items() if k not in ("format_version", "rubrics", "variants")}
                             | {"concepts": [{k: v for k, v in c.items() if k != "activities"} for c in _dict()["concepts"]]})
    for seed in SEEDS:
        assert _refs(build_world(pack, seed)) == _refs(build_world(v1, seed))


def test_ac_ext_02d_no_villager_seed_identical():
    """AC-EXT-02d：沒抽到該村民（活動在 p4，村民最多 3 位只到 p3）時，擴充房與一般房完全相同，不套用排除。"""
    d = _dict()
    a = d["concepts"][2]["activities"][0]
    a["point_id"] = "p4"
    for v in d["variants"]:
        v["point_id"] = "p4"
    p = Pack.model_validate(d)
    for seed in SEEDS:
        w = build_world(p, seed, activities=True)
        assert w.activities == {} and w.excluded == {}
        assert _refs(w) == _refs(build_world(p, seed))


def test_ac_ext_02d_reproducible(pack):
    """§1.9.2：只依島判定，同種子可重現。"""
    for seed in (3, 17, 2024):
        assert _refs(build_world(pack, seed, activities=True)) == _refs(build_world(pack, seed, activities=True))


def test_ac_ext_02d_exhausted_pool_cap_zero():
    """§1.9.3：排除後該區某種遭遇沒有題目時，上限為 0、改抽其他類型；關主也不再抽該題型。"""
    d = _dict()
    d["concepts"][2]["activities"][0]["spoiler_refs"] = {"scenario_ids": ["s1", "s2"], "quiz_ids": [],
                                                         "fog_ids": ["f1", "f2"]}
    p = Pack.model_validate(d)
    for seed in SEEDS:
        w = build_world(p, seed, activities=True)
        kinds = [e.kind for e in w.encounters.values() if e.zone == 2]
        assert "chest" not in kinds and "monster" not in kinds
        assert w.activities == {"z2-villager-1": "sa-p2-flagpole"}
        assert kinds.count("villager") == 3
    w = build_world(p, 0, activities=True)
    items = _boss_items(p, w, [SA])
    assert items and all(x[1] == "quiz" for x in items)


# ---------------------------------------------------------------------- AI 迷霧段落（§1.9.6；SPEC-AI §1.1 第 8 條）

def _seg(fog_id: str, texts: list[str]) -> FogSegment:
    return FogSegment(fog_id=fog_id, sentences=[{"id": f"s{i}", "text": t, "is_error": i == 0, "misconception": "m2"}
                                                for i, t in enumerate(texts)],
                      reason_choices=["甲", "乙", "丙"], correct_choice=1, origin="ai")


def test_ac_ext_02d_ai_fog_screen(pack):
    """§1.9.6：擴充房活動所在的島，含 spoiler_terms 的 AI 段落排除；其他概念與一般房照舊。"""
    leak = _seg("ai-solar-altitude-0", ["早上的太陽高度角最大。", "高度角越大，影子越短。", "陽光是直線前進的。"])
    clean = _seg("ai-solar-altitude-1", ["早上的太陽高度角最大。", "太陽高度角是光線與地面的夾角。", "陽光是直線前進的。"])
    reason_leak = _seg("ai-solar-altitude-2", ["早上的太陽高度角最大。", "太陽從東邊升起。", "陽光是直線前進的。"])
    reason_leak.reason_choices[0] = "正午最高"
    w = build_world(pack, 0, activities=True)
    assert w.screen_ai_fogs(SA, [leak, clean, reason_leak]) == [clean]
    assert w.screen_ai_fogs("day-length", [leak, clean]) == [leak, clean]
    general = build_world(pack, 0)
    assert general.screen_ai_fogs(SA, [leak, clean]) == [leak, clean]


def test_ac_ext_02d_ai_fog_screen_fallback_on_failure(pack):
    """§1.9.6：判定程式失敗或逾時時，該島該重點迷霧退回主題包段落（AI 段落一律不用）。"""
    clean = _seg("ai-solar-altitude-1", ["早上的太陽高度角最大。", "太陽高度角是光線與地面的夾角。", "陽光是直線前進的。"])
    w = build_world(pack, 0, activities=True)

    def boom(_seg, _terms):
        raise TimeoutError("judge timeout")

    assert w.screen_ai_fogs(SA, [clean], judge=boom) == []
    # 其他沒有活動的概念不需判定，judge 不被呼叫
    assert w.screen_ai_fogs("day-length", [clean], judge=boom) == [clean]
