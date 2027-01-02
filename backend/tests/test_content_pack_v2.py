"""主題包 v2 schema 與載入驗證（specs/content-pack.md §1–§1.10、§3；AC-EXT-02a、02b、02c）。

全部用固定資料，不依賴亂數；錯誤一律 PackError 並指出檔案與欄位路徑。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path

import pytest

from backend.game.expedition.world import build_world
from backend.packs.loader import PackError, load_packs, pack_revision

PACK_FILE = Path("content/packs/jh-science-seasons.json")
PACK_NAME = PACK_FILE.name
SA = 2            # solar-altitude 在 concepts 的索引
# 現行一般房的世界指紋：seed 0..199 與 None（以 pack_id 為種子）的 public() 與 ref，於 v2 實作前在 HEAD 計算
GENERAL_ROOM_FINGERPRINT = "fb38f5ec02f9880f6cb79b3fa71f24e6701488024956bf3dbda00ce8b4471cef"


def v2() -> dict:
    return json.loads(PACK_FILE.read_text(encoding="utf-8"))


def v1_from(d: dict) -> dict:
    """把 v2 檔還原成原版 v1：去掉 format_version、activities、rubrics、variants。"""
    d = copy.deepcopy(d)
    d.pop("format_version", None)
    d.pop("rubrics", None)
    d.pop("variants", None)
    for c in d["concepts"]:
        c.pop("activities", None)
    return d


def write(tmp_path: Path, d: dict, name: str = PACK_NAME) -> Path:
    (tmp_path / name).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def load_err(tmp_path: Path, d: dict) -> str:
    write(tmp_path, d)
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    return str(exc.value)


def act(d: dict) -> dict:
    return d["concepts"][SA]["activities"][0]


def rubric(d: dict) -> dict:
    return d["rubrics"][0]


def variant(d: dict, vid: str) -> dict:
    return next(v for v in d["variants"] if v["variant_id"] == vid)


def fingerprint(pack, **kw) -> str:
    h = hashlib.sha256()
    for s in list(range(200)) + [None]:
        w = build_world(pack, s, **kw)
        h.update(json.dumps([w.public(), [(e.encounter_id, e.ref) for e in w.encounters.values()]],
                            sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()


# ---------------------------------------------------------------------- AC-EXT-02c：範例載入

def test_ac_ext_02c_example_pack_loads():
    """AC-EXT-02c：§1.2 範例載入成功；未寫 elite、review 的段落為 false、approved；origin 預設 pack。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack.format_version == 2
    c = pack.concept("solar-altitude")
    a = c.activities[0]
    assert (a.item_id, a.point_id, a.model, a.model_version) == ("sa-p2-flagpole", "p2", "solar_shadow", 1)
    assert a.variant_ids == ["sa-p2-bamboo", "sa-p2-two-poles"]
    assert pack.rubric("shadow_comparison_v1").predict.answer == "inside"
    assert pack.variant("sa-p2-probe-mast").probe is True
    for concept in pack.concepts:
        for f in concept.fog:
            assert f.elite is False
            assert f.review == "approved"
            assert f.origin == "pack"
    assert pack.activity("sa-p2-flagpole") is a
    assert pack.activity_for("solar-altitude", "p2") is a
    assert pack.activity_for("solar-altitude", "p1") is None


def test_ac_ext_02c_fog_review_follows_pack_status(tmp_path):
    """AC-EXT-02c／§1.8：review 預設跟隨包的 status：reviewed → approved，其他 → pending；明寫者照寫。"""
    d = v2()
    d["status"] = "draft"
    d["concepts"][0]["fog"][0]["review"] = "approved"
    d["concepts"][0]["fog"][1]["elite"] = True
    d["concepts"][0]["fog"][1]["source"] = "課本 第 1 章"
    pack = load_packs(str(write(tmp_path, d)))["jh-science-seasons"]
    fog = pack.concepts[0].fog
    assert fog[0].review == "approved"
    assert fog[1].review == "pending" and fog[1].elite is True and fog[1].source == "課本 第 1 章"


def _inj_answer_outside(d): rubric(d)["predict"]["answer"] = "outside"
def _inj_tolerance_band(d): act(d)["parameters"]["on_tolerance"] = 0.5        # ε = 0.5，|L−R| = 1.155 ∈ (ε, 3ε)
def _inj_predict_partial(d): rubric(d)["predict"]["partial_rule"] = "fair_pair_only"
def _inj_numeric_only(d): variant(d, "sa-p2-bamboo")["variant_kind"] = ["numeric"]
def _inj_variant_other_point(d): variant(d, "sa-p2-bamboo")["point_id"] = "p3"
def _inj_fair_pair_unknown(d): rubric(d)["evidence"]["fair_pairs"][0] = ["std@a30", "std@a45"]
def _inj_pre_reveal_spoiler(d): act(d)["lines"][0]["text"] = "影子會變短喔。"
def _inj_hint_pre_spoiler(d): act(d)["hint_pre"] = "看看影子尖端在圈內還是圈外。"
def _inj_fog_origin_ai(d): d["concepts"][SA]["fog"][1]["origin"] = "ai"
def _inj_probe_in_variant_ids(d): act(d)["variant_ids"].append("sa-p2-probe-mast")


@pytest.mark.parametrize("mutate, where", [
    (_inj_answer_outside, ["rubrics[0].predict.answer"]),
    (_inj_tolerance_band, ["concepts[2].activities[0]", "parameters.on_tolerance"]),
    (_inj_predict_partial, ["rubrics[0].predict.partial_rule"]),
    (_inj_numeric_only, ["variants[0]", "variant_kind"]),
    (_inj_variant_other_point, ["concepts[2].activities[0].variant_ids[0]", "sa-p2-bamboo"]),
    (_inj_fair_pair_unknown, ["rubrics[0].evidence.fair_pairs[0]", "std@a45"]),
    (_inj_pre_reveal_spoiler, ["concepts[2].activities[0]", "lines[0]", "短"]),
    (_inj_hint_pre_spoiler, ["concepts[2].activities[0]", "hint_pre"]),
    (_inj_fog_origin_ai, ["concepts[2].fog[1].origin", "f2"]),
    (_inj_probe_in_variant_ids, ["concepts[2].activities[0].variant_ids[2]", "sa-p2-probe-mast"]),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_ac_ext_02c_injections_rejected(tmp_path, mutate, where):
    """AC-EXT-02c：每個注入各自 PackError，訊息含檔名與欄位路徑。"""
    d = v2()
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg


def test_ac_ext_02c_bad_pack_blocks_server_start(tmp_path, monkeypatch):
    """AC-EXT-02c：壞包時伺服器不開房（Hub 建立即失敗，不以半份題庫啟動）。"""
    from backend.config import Settings
    from backend.main import Hub
    d = v2()
    _inj_answer_outside(d)
    write(tmp_path, d)
    settings = Settings(packs_dir=str(tmp_path), db_path=str(tmp_path / "x.db"))
    with pytest.raises(PackError):
        Hub(settings)


# ---------------------------------------------------------------------- AC-EXT-02b：各種壞包

def _bad_wrong_point(d): act(d)["point_id"] = "p9"
def _bad_cyclic_variant(d): variant(d, "sa-p2-bamboo")["variant_ids"] = ["sa-p2-two-poles"]
def _bad_unknown_model(d): act(d)["model"] = "no_such_model"     # evidence_cards 已於 W4 登錄
def _bad_model_version(d): act(d)["model_version"] = 2
def _bad_format(d): d["format_version"] = 3
def _bad_path_id(d): act(d)["effect_id"] = "../../etc/passwd"
def _bad_url_id(d): act(d)["context_id"] = "https://example.com/x"
def _bad_missing_source(d): act(d)["source"] = ""
def _bad_v1_with_activities(d): d["format_version"] = 1
def _bad_interaction(d): act(d)["interactions"] = ["manipulate", "investigate"]
def _bad_cooperation(d): act(d)["cooperation"] = "roles"
def _bad_strategy(d): act(d)["strategy_ids"] = ["probe"]       # 沒有一種可在關閉 AI 時完成


@pytest.mark.parametrize("mutate, where", [
    (_bad_wrong_point, ["concepts[2].activities[0].point_id", "p9"]),
    (_bad_cyclic_variant, ["variants[0].variant_ids"]),
    (_bad_unknown_model, ["concepts[2].activities[0].model"]),
    (_bad_model_version, ["concepts[2].activities[0].model_version"]),
    (_bad_format, ["format_version"]),
    (_bad_path_id, ["concepts[2].activities[0].effect_id"]),
    (_bad_url_id, ["concepts[2].activities[0].context_id"]),
    (_bad_missing_source, ["concepts[2].activities[0].source"]),
    (_bad_v1_with_activities, ["format_version"]),
    (_bad_interaction, ["concepts[2].activities[0].interactions"]),
    (_bad_cooperation, ["concepts[2].activities[0].cooperation"]),
    (_bad_strategy, ["concepts[2].activities[0]", "strategy_ids"]),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_ac_ext_02b_bad_packs_report_location(tmp_path, mutate, where):
    """AC-EXT-02b：錯誤重點、循環變式、未知模型、越界路徑、未知格式等各自報出位置。"""
    d = v2()
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg


def test_ac_ext_02b_duplicate_pack_id_no_partial(tmp_path):
    """AC-EXT-02b：同名包報錯，且不回傳半份題庫。"""
    d = v2()
    write(tmp_path, d, "a.json")
    write(tmp_path, d, "b.json")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "duplicate pack_id" in str(exc.value) and "b.json" in str(exc.value)


def test_ac_ext_02b_one_bad_pack_fails_whole_load(tmp_path):
    """AC-EXT-02b：一份壞包讓整次載入失敗（不發布部分包）。"""
    good = v2()
    bad = v2()
    bad["pack_id"] = "other"
    _bad_wrong_point(bad)
    write(tmp_path, good, "a.json")
    write(tmp_path, bad, "z.json")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "z.json" in str(exc.value)


# ---------------------------------------------------------------------- §1.3、§1.5–§1.7、§1.10 其他載入檢查

def _poles_too_many(d):
    act(d)["parameters"]["poles"] += [{"pole_id": f"x{i}", "label": "桿", "height": 1} for i in range(2)]
def _pole_height_nan(d): act(d)["parameters"]["poles"][0]["height"] = -1
def _subject_revealed(d): act(d)["parameters"]["subject_pole"] = "tall"
def _angles_not_increasing(d): act(d)["parameters"]["angles"][1]["deg"] = 10
def _angle_out_of_range(d): act(d)["parameters"]["angles"][-1]["deg"] = 90
def _path_not_ending_noon(d): act(d)["parameters"]["path"] = ["a15", "a30", "a45"]
def _path_without_morning(d): act(d)["parameters"]["path"] = ["a15", "a45", "a60"]
def _path_decreasing(d): act(d)["parameters"]["path"] = ["a30", "a15", "a45", "a60"]
def _morning_after_noon(d):
    p = act(d)["parameters"]
    p["morning"], p["noon"], p["path"] = "a60", "a30", ["a60", "a30"]
def _predict_choices_ids(d): act(d)["predict_choices"][2]["choice_id"] = "far"
def _obs_unknown_pole(d): act(d)["evidence"]["observation_ids"][3] = "mast@a60"
def _cards_dup(d): act(d)["evidence"]["cards"][1]["card_id"] = "c_sun_higher"
def _line_event_dup(d): act(d)["lines"][2]["event"] = "reveal_ok"
def _line_pre_reveal_flag(d): act(d)["lines"][1]["after_reveal_only"] = False
def _line_too_long(d): act(d)["lines"][1]["text"] = "長" * 41
def _line_placeholder(d): act(d)["lines"][1]["text"] = "你好 {name}"
def _line_shows_answer(d): act(d)["lines"][1]["text"] = "答案是晨線內。"
def _line_shows_variant_answer(d): act(d)["lines"][8]["text"] = "答案是0.9 公尺那次"
def _rubric_missing(d): act(d)["rubric_id"] = "nope_v1"
def _rubric_item_mismatch(d): rubric(d)["item_id"] = "sa-p2-other"
def _sequence_unknown_card(d): rubric(d)["evidence"]["sequence"] = ["c_sun_higher", "c_nope"]
def _distractor_wrong_kind(d): rubric(d)["evidence"]["distractors"][0]["kind"] = "same_angle"
def _pairs_not_covered(d): rubric(d)["evidence"]["distractors"].pop()
def _distractor_unknown_line(d): rubric(d)["evidence"]["distractors"][0]["template_id"] = "ev_nope"
def _rubric_variant_missing(d): del rubric(d)["variants"]["sa-p2-two-poles"]
def _variant_answer_unknown(d): rubric(d)["variants"]["sa-p2-bamboo"]["answer"] = ["b_99"]
def _variant_reuses_choice_id(d): variant(d, "sa-p2-bamboo")["choices"][0]["choice_id"] = "inside"
def _variant_copies_prompt(d): variant(d, "sa-p2-bamboo")["prompt"] = d["concepts"][SA]["scenarios"][0]["prompt"]
def _variant_unknown(d): act(d)["variant_ids"][0] = "sa-p2-ghost"
def _variant_kind_dup(d): variant(d, "sa-p2-bamboo")["variant_kind"] = ["reverse", "reverse"]
def _probe_copies_activity_prompt(d): variant(d, "sa-p2-probe-mast")["prompt"] = act(d)["prompt"]
def _probe_shares_context(d): variant(d, "sa-p2-probe-mast")["context_id"] = "flagpole-box"
def _probe_numeric_only(d): variant(d, "sa-p2-probe-mast")["variant_kind"] = ["numeric"]
def _dup_item_id(d): act(d)["evidence"]["item_id"] = "sa-p2-bamboo"
def _spoiler_ref_unknown(d): act(d)["spoiler_refs"]["scenario_ids"] = ["s9"]
def _rubric_correction_empty(d): rubric(d)["predict"]["source"] = ""


@pytest.mark.parametrize("mutate, where", [
    (_poles_too_many, ["parameters.poles"]),
    (_pole_height_nan, ["parameters.poles[0].height"]),
    (_subject_revealed, ["parameters.subject_pole"]),
    (_angles_not_increasing, ["parameters.angles"]),
    (_angle_out_of_range, ["parameters.angles[4].deg"]),
    (_path_not_ending_noon, ["parameters.path"]),
    (_path_without_morning, ["parameters.path"]),
    (_path_decreasing, ["parameters.path"]),
    (_morning_after_noon, ["parameters.morning"]),
    (_predict_choices_ids, ["predict_choices"]),
    (_obs_unknown_pole, ["evidence.observation_ids[3]"]),
    (_cards_dup, ["evidence.cards"]),
    (_line_event_dup, ["lines[2]"]),
    (_line_pre_reveal_flag, ["lines[1].after_reveal_only"]),
    (_line_too_long, ["lines[1].text"]),
    (_line_placeholder, ["lines[1].text"]),
    (_line_shows_answer, ["lines[1]", "晨線內"]),
    (_line_shows_variant_answer, ["lines[8]", "0.9 公尺那次"]),
    (_rubric_missing, ["concepts[2].activities[0].rubric_id"]),
    (_rubric_item_mismatch, ["rubrics[0].item_id"]),
    (_sequence_unknown_card, ["rubrics[0].evidence.sequence"]),
    (_distractor_wrong_kind, ["rubrics[0].evidence.distractors[0].kind"]),
    (_pairs_not_covered, ["rubrics[0].evidence", "std@a60", "tall@a60"]),
    (_distractor_unknown_line, ["rubrics[0].evidence.distractors[0].template_id"]),
    (_rubric_variant_missing, ["rubrics[0].variants", "sa-p2-two-poles"]),
    (_variant_answer_unknown, ["rubrics[0].variants.sa-p2-bamboo.answer"]),
    (_variant_reuses_choice_id, ["variants[0].choices", "inside"]),
    (_variant_copies_prompt, ["variants[0].prompt"]),
    (_variant_unknown, ["concepts[2].activities[0].variant_ids[0]", "sa-p2-ghost"]),
    (_variant_kind_dup, ["variants[0].variant_kind"]),
    (_probe_copies_activity_prompt, ["variants[2].prompt"]),
    (_probe_shares_context, ["variants[2].context_id"]),
    (_probe_numeric_only, ["variants[2]", "variant_kind"]),
    (_dup_item_id, ["sa-p2-bamboo", "duplicate"]),
    (_spoiler_ref_unknown, ["spoiler_refs.scenario_ids", "s9"]),
    (_rubric_correction_empty, ["rubrics[0].predict.source"]),
], ids=lambda x: getattr(x, "__name__", "where"))
def test_pack_v2_semantic_checks(tmp_path, mutate, where):
    """SPEC-PACK §1.3、§1.5、§1.6、§1.7、§1.10、§3：違反即 PackError，含欄位路徑。"""
    d = v2()
    mutate(d)
    msg = load_err(tmp_path, d)
    assert PACK_NAME in msg
    for frag in where:
        assert frag in msg, msg


# ---------------------------------------------------------------------- AC-EXT-02a：舊包相容、分檔與摘要

def test_ac_ext_02a_v1_pack_loads_unchanged(tmp_path):
    """AC-EXT-02a：原版（無 format_version）視為 1，照舊載入；一般房的島與現行完全相同。"""
    pack = load_packs(str(write(tmp_path, v1_from(v2()))))["jh-science-seasons"]
    assert pack.format_version == 1
    assert len(pack.concepts) == 3 and all(c.activities == [] for c in pack.concepts)
    assert pack.rubrics == [] and pack.variants == []
    assert fingerprint(pack) == GENERAL_ROOM_FINGERPRINT


def test_ac_ext_02a_v2_general_room_unchanged():
    """AC-EXT-02a、02d：v2 包在一般房（不掛活動）產生的島與現行完全相同。"""
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert fingerprint(pack) == GENERAL_ROOM_FINGERPRINT


def _split(d: dict, root: Path) -> Path:
    """把單檔拆成 §2 的分檔：manifest、concepts、misconceptions、activities、assessment。"""
    root.mkdir(parents=True)
    d = copy.deepcopy(d)
    manifest = {k: d[k] for k in ("format_version", "pack_id", "title", "status", "chapters")}
    mis, acts = {}, {}
    for c in d["concepts"]:
        mis[c["concept_id"]] = c.pop("misconceptions")
        if c.get("activities"):
            acts[c["concept_id"]] = c.pop("activities")
    files = {"manifest.json": manifest, "concepts.json": d["concepts"], "misconceptions.json": mis,
             "activities.json": acts, "assessment.json": {"rubrics": d["rubrics"], "variants": d["variants"]}}
    for name, data in files.items():
        (root / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return root


def test_ac_ext_02a_split_equals_single(tmp_path):
    """AC-EXT-02a：新版單檔與等價分檔的活動、摘要與固定種子選題一致。"""
    (tmp_path / "a").mkdir()
    single = load_packs(str(write(tmp_path / "a", v2())))
    split_dir = tmp_path / "b"
    split_dir.mkdir()
    _split(v2(), split_dir / "seasons")
    split = load_packs(str(split_dir))
    a, b = single["jh-science-seasons"], split["jh-science-seasons"]
    assert a.model_dump() == b.model_dump()
    assert pack_revision(a) == pack_revision(b)
    assert len(pack_revision(a)) == 64
    for seed in (0, 7, 12345):
        wa, wb = build_world(a, seed, activities=True), build_world(b, seed, activities=True)
        assert [(e.encounter_id, e.ref) for e in wa.encounters.values()] == \
               [(e.encounter_id, e.ref) for e in wb.encounters.values()]


def test_ac_ext_02a_revision_changes_with_rubric():
    """AC-EXT-02a、§3：修改判準會改變摘要；摘要是固定鍵序的 SHA-256。"""
    d = v2()
    from backend.packs.schema import Pack
    base = pack_revision(Pack.model_validate(d))
    d2 = copy.deepcopy(d)
    d2["rubrics"][0]["predict"]["correction"] += "。"
    assert pack_revision(Pack.model_validate(d2)) != base
    same = Pack.model_validate(json.loads(json.dumps(d, ensure_ascii=False, indent=4)))
    assert pack_revision(same) == base


def test_ac_ext_02a_split_double_declaration_rejected(tmp_path):
    """§2：同一欄位不可同時在兩處宣告。"""
    root = _split(v2(), tmp_path / "seasons")
    concepts = json.loads((root / "concepts.json").read_text(encoding="utf-8"))
    concepts[SA]["activities"] = []
    concepts[SA]["misconceptions"] = []
    (root / "concepts.json").write_text(json.dumps(concepts, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "seasons" in str(exc.value) and "misconceptions" in str(exc.value)


def test_ac_ext_02b_split_path_escape_rejected(tmp_path):
    """AC-EXT-02b：分檔目錄內指向目錄外的連結（越界路徑）被拒。"""
    root = _split(v2(), tmp_path / "packs" / "seasons")
    outside = tmp_path / "outside.json"
    (root / "assessment.json").rename(outside)
    os.symlink(outside, root / "assessment.json")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path / "packs"))
    assert "assessment.json" in str(exc.value) and "outside" in str(exc.value)


def test_ac_ext_02b_split_unknown_file_rejected(tmp_path):
    """AC-EXT-02b：分檔目錄的未知檔案（含可執行設定）被拒，不執行。"""
    root = _split(v2(), tmp_path / "seasons")
    (root / "hook.py").write_text("print('x')", encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "hook.py" in str(exc.value)


def test_ac_ext_02b_split_and_single_same_name(tmp_path):
    """AC-EXT-02b：單檔與分檔同名包報錯。"""
    write(tmp_path, v2())
    _split(v2(), tmp_path / "seasons")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "duplicate pack_id" in str(exc.value)


def test_shadow_lengths_from_model_match_table():
    """AC-EXT-02c：std@a30、std@a60 影長與 1/tan 誤差 ≤ 0.01（經載入後的參數計算）。"""
    from backend.game.expedition import solar
    pack = load_packs("content/packs")["jh-science-seasons"]
    m = solar.SolarShadow(pack.activity("sa-p2-flagpole").parameters)
    assert abs(m.length("std", "a30") - 1 / math.tan(math.radians(30))) <= 0.01
    assert abs(m.length("std", "a60") - 1 / math.tan(math.radians(60))) <= 0.01
