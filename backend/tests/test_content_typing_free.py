"""AC-JNY-04、G08 §D、§G.5：開局免打字路徑檢查（SPEC-PACK §1.14）。

`typing_free(pack, world, features) -> {ok, gaps: [{zone, reason, scope}]}` 是純函式：
- 依實際種子建出的 world、實際主題包與實際開啟的功能；沒開的功能（組句、擴充房活動、語音）一律不算；
- 每區：排除洩答題後的非文字遭遇（迷霧怪、遺跡、奇花、寶箱，擴充房再加掛活動的村民）≥ 開門門檻；
- 關主（各區與守塔者 zone = -1）：講解回合要有免打字作法（組句開啟：有核可組句或改抽），且非文字題型至少兩種可輪替；
- scope：`seed` 表示換種子可能就夠，`pack` 表示這個包在這組功能下怎樣都不夠；
- 不改 world、不耗亂數，不影響遊戲。"""
from __future__ import annotations

import json

from backend.game.expedition.game import BOSS_MIN_DONE
from backend.game.expedition.world import build_world
from backend.packs.loader import load_packs, pack_revision
from backend.packs.typing_free import REASONS, teacher_notes, typing_free

SEASONS_FEATURES = {"exp_ai", "boss_explain_modes"}


def seasons():
    return load_packs("content/packs")["jh-science-seasons"]


def thin_pack(tmp_path, *, compose: str | None):
    """只剩奇花與講解：沒有因果鏈、寶箱，迷霧段落不可用（2 句錯）。compose: approved／pending／None。"""
    d = json.loads(open("content/packs/test/compose-test.json", encoding="utf-8").read())
    c = d["concepts"][0]
    c["chain"], c["scenarios"] = [], []
    for f in c["fog"]:
        f["stage"] = "expert"
        f["sentences"][0]["is_error"] = True
    p = c["points"][0]
    if compose is None:
        del p["compose"]
    elif compose == "pending":
        p["compose"]["status"] = "pending"
        del p["compose"]["reviewer"]
    (tmp_path / "t.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))["dev-compose-test"]


def gaps(report):
    return {(g["zone"], g["reason"], g["scope"]) for g in report["gaps"]}


def test_jny04_seasons_ok_with_compose_modes_on():
    pack = seasons()
    for seed in (1, 7, 12345):
        world = build_world(pack, seed, activities=True)
        assert typing_free(pack, world, SEASONS_FEATURES) == {"ok": True, "gaps": []}


def test_g5_boss_talk_needs_text_when_modes_off():
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    rep = typing_free(pack, world, {"exp_ai"})
    assert rep["ok"] is False
    assert gaps(rep) == {(z, "boss_talk_needs_text", "pack") for z in (0, 1, 2, -1)}


def test_g5_shape_and_reason_keys():
    pack = seasons()
    rep = typing_free(pack, build_world(pack, 7, activities=True), set())
    json.dumps(rep)
    assert set(rep) == {"ok", "gaps"}
    for g in rep["gaps"]:
        assert set(g) == {"zone", "reason", "scope"} and g["reason"] in REASONS and g["scope"] in ("seed", "pack")


def test_g5_pure_no_side_effects():
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    before, rev = json.dumps(world.public(), sort_keys=True), pack_revision(pack)
    a = typing_free(pack, world, SEASONS_FEATURES)
    assert typing_free(pack, world, SEASONS_FEATURES) == a
    assert json.dumps(world.public(), sort_keys=True) == before and pack_revision(pack) == rev


def test_g5_zone_short_is_seed_scope():
    """這次種子的這一區非文字遭遇不夠，但這個包換種子可能夠 → scope seed。"""
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    z0 = [e for e in world.zone_encounters(0) if e.kind in ("monster", "cliff", "flower", "chest")]
    for e in z0[BOSS_MIN_DONE - 1:]:
        del world.encounters[e.encounter_id]
    rep = typing_free(pack, world, SEASONS_FEATURES)
    assert gaps(rep) == {(0, "zone_nontext_short", "seed")}


def test_g5_lab_villager_counts_only_when_feature_on():
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    hosted = [eid for eid in world.activities if world.encounters[eid].zone == 2]
    assert hosted
    rest = [e for e in world.zone_encounters(2) if e.kind in ("monster", "cliff", "flower", "chest")]
    for e in rest[BOSS_MIN_DONE - len(hosted):]:
        del world.encounters[e.encounter_id]
    assert typing_free(pack, world, SEASONS_FEATURES)["ok"] is True
    assert (2, "zone_nontext_short", "seed") in gaps(typing_free(pack, world, {"boss_explain_modes"}))


def test_g5_boss_shortage_pack_scope(tmp_path):
    pack = thin_pack(tmp_path, compose=None)
    world = build_world(pack, 3)
    rep = typing_free(pack, world, {"boss_explain_modes"})
    assert gaps(rep) == {(0, "boss_material_shortage", "pack"), (-1, "boss_material_shortage", "pack")}


def test_g2_approved_compose_fills_boss_and_pending_does_not(tmp_path):
    pack = thin_pack(tmp_path, compose="approved")
    world = build_world(pack, 3)
    assert typing_free(pack, world, {"boss_explain_modes"}) == {"ok": True, "gaps": []}
    off = typing_free(pack, world, set())           # 組句沒開：不算
    assert (0, "boss_talk_needs_text", "pack") in gaps(off)
    pending = thin_pack(tmp_path, compose="pending")
    assert (0, "boss_material_shortage", "pack") in gaps(typing_free(pending, build_world(pending, 3),
                                                                      {"boss_explain_modes"}))


def test_g5_voice_never_counts():
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    assert typing_free(pack, world, {"exp_ai", "voice"}) == typing_free(pack, world, {"exp_ai"})


def test_g5_teacher_notes():
    pack = seasons()
    world = build_world(pack, 7, activities=True)
    assert teacher_notes(typing_free(pack, world, SEASONS_FEATURES), world) == []   # 檢查通過也不宣稱「支援」
    notes = teacher_notes(typing_free(pack, world, {"exp_ai"}), world)
    assert notes[0] == "本局不支援全程免打字"
    assert len(notes) == 5 and any(world.zones[0].name in n for n in notes) and any("守塔者" in n for n in notes)
    assert all(REASONS["boss_talk_needs_text"] in n for n in notes[1:])
