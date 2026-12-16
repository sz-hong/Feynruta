"""活動模型登錄表與 ActivityLab 介面（specs/activity-system.md §1、AC-EXT-01a、01b；docs/plans/w4-content.md §1.1、§1.3；
docs/plans/w4-rulings.md §1.3 boss_category）。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Optional

import pytest
from pydantic import BaseModel, ConfigDict, Field

from backend.packs import registry as reg_mod
from backend.packs.loader import PackError, load_packs, pack_revision
from backend.packs.registry import (ActivityLab, ControlInfo, ModelSpec, Registry, RegistryError, boss_category,
                                    boss_types, default_registry)
from backend.packs.schema import Pack

PACK = Path("content/packs/jh-science-seasons.json")
SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"   # e41056e 上的季節包摘要


def _dict() -> dict:
    return json.loads(PACK.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- 測試替身模型 toy_counter

class _ToyParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[str] = Field(min_length=2)


class _ToyEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str
    prompt: str


class _ToyEvidenceKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str
    answer: str


class _ToyLab:
    def __init__(self, pack, item_id):
        self.activity = pack.activity(item_id)
        self.rubric = pack.rubric(self.activity.rubric_id)
        self.item_id = item_id
        steps = tuple(self.activity.parameters.steps)
        self.control = ControlInfo("dial", steps, steps[0], steps[-1])

    def initial_value(self): return self.control.initial
    def reveal_value(self): return self.control.reveal
    def can_move_to(self, value_id): return value_id in self.control.values
    def reveals(self, value_id, seen=frozenset()): return value_id == self.control.reveal
    def view(self, phase, value_id=None, seen=frozenset()): return {"steps": list(self.control.values)}
    def public_item(self, revealed): return {"item_id": self.item_id}
    def grade_predict(self, choice_id): return "ok" if choice_id == self.rubric.predict.answer else "wrong"
    def predict_correction(self): return {"correction": "", "source": ""}
    def grade_evidence(self, choice_ids): raise NotImplementedError
    def demo(self, kept_pair=None): return {}
    def matches_demo(self, demo, choice_ids): return False
    def next_variant(self, seen): return None
    def public_variant(self, variant_id): return {}
    def grade_variant(self, variant_id, choice_ids): raise NotImplementedError
    def line(self, event, revealed): return None
    def hint(self, stage): return ""
    @property
    def evidence_item_id(self): return self.activity.evidence.item_id
    @property
    def effect_id(self): return self.activity.effect_id
    @property
    def context_id(self): return self.activity.context_id
    @property
    def roles(self): return ("operator",)


def _toy_validate_rubric(pack, concept, activity, rubric, ri):
    if rubric.predict.answer not in {c.choice_id for c in activity.predict_choices}:
        raise ValueError(f"rubrics[{ri}].predict.answer: unknown choice")


TOY = ModelSpec(name="toy_counter", version=1, renderer_id="toy", params_schema=_ToyParams,
                evidence_schema=_ToyEvidence, evidence_key_schema=_ToyEvidenceKey,
                line_events=("locked", "reveal_ok"), pre_reveal_events=("locked",),
                interactions=frozenset({"manipulate"}), roles=("operator",),
                validate_activity=lambda a: None, validate_rubric=_toy_validate_rubric, build=_ToyLab)


def _toy_pack() -> dict:
    d = _dict()
    c = d["concepts"][0]
    c["activities"] = [{
        "item_id": "toy-1", "point_id": "p1", "context_id": "toy-ctx", "npc_id": "toy-npc",
        "model": "toy_counter", "model_version": 1, "cooperation": "solo", "interactions": ["manipulate"],
        "strategy_ids": ["inquiry"], "prompt": "轉轉看。", "parameters": {"steps": ["x1", "x2", "x3"]},
        "predict_choices": [{"choice_id": "up", "text": "上"}, {"choice_id": "down", "text": "下"}],
        "evidence": {"item_id": "toy-ev", "prompt": "選一個。"}, "variant_ids": ["toy-v"],
        "rubric_id": "toy_v1", "hint_pre": "先看刻度。", "spoiler_refs": {}, "spoiler_terms": [], "lines": [],
        "effect_id": "toy-effect", "source": "測試"}]
    d["rubrics"].append({"rubric_id": "toy_v1", "version": 1, "item_id": "toy-1",
                         "predict": {"answer": "up", "partial_rule": None, "correction": "往上。", "source": "測試"},
                         "evidence": {"item_id": "toy-ev", "answer": "x2"},
                         "variants": {"toy-v": {"answer": ["tv_a"], "correction": "甲。", "source": "測試"}}})
    d["variants"].append({"variant_id": "toy-v", "concept_id": c["concept_id"], "point_id": "p1",
                          "variant_kind": ["reverse"], "prompt": "反過來想想看哪個？",
                          "choices": [{"choice_id": "tv_a", "text": "甲"}, {"choice_id": "tv_b", "text": "乙"}],
                          "source": "測試"})
    return d


# ---------------------------------------------------------------------- AC-EXT-01b：登錄、重複、凍結

def test_ac_ext_01b_default_registry_has_solar_and_is_frozen():
    """AC-EXT-01b：預設登錄表含 solar_shadow v1，啟動後凍結，不能再登錄。"""
    reg = default_registry()
    assert reg.has("solar_shadow", 1)
    assert reg.get("solar_shadow", 1).renderer_id == "solar_shadow"
    with pytest.raises(RegistryError):
        reg.register(TOY)
    with pytest.raises(KeyError):
        reg.get("solar_shadow", 2)


def test_ac_ext_01b_toy_model_registers_and_runs(tmp_path):
    """AC-EXT-01b：新登錄表注入測試模型，教材可載入、可獨立建出 ActivityLab；預設登錄表不受影響。"""
    reg = Registry()
    reg.register(default_registry().get("solar_shadow", 1))
    reg.register(TOY)
    (tmp_path / "p.json").write_text(json.dumps(_toy_pack(), ensure_ascii=False), encoding="utf-8")
    pack = load_packs(str(tmp_path), registry=reg)["jh-science-seasons"]
    lab = reg.build(pack, "toy-1")
    assert isinstance(lab, ActivityLab)
    assert lab.control == ControlInfo("dial", ("x1", "x2", "x3"), "x1", "x3")
    assert lab.reveals("x3") and not lab.reveals("x2")
    assert lab.grade_predict("up") == "ok"
    assert reg.supports(pack)
    # 預設登錄表不認得 toy_counter：PackError 指出 model 欄位
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path))
    assert "concepts[0].activities[0].model" in str(exc.value) and "toy_counter" in str(exc.value)
    assert not default_registry().has("toy_counter", 1)


def test_ac_ext_01b_duplicate_registration_rejected():
    """AC-EXT-01b：重複登錄同一版本被拒；不同版本可並存。"""
    reg = Registry()
    reg.register(TOY)
    with pytest.raises(RegistryError):
        reg.register(TOY)
    reg.register(ModelSpec(**{**TOY.__dict__, "version": 2}))
    assert reg.has("toy_counter", 1) and reg.has("toy_counter", 2)
    reg.freeze()
    with pytest.raises(RegistryError):
        reg.register(ModelSpec(**{**TOY.__dict__, "version": 3}))


def test_ac_ext_01b_model_param_errors_keep_paths(tmp_path):
    """AC-EXT-01b、AC-EXT-02b：泛化後各模型的參數與判準錯誤仍指出欄位路徑。"""
    reg = Registry()
    reg.register(TOY)
    d = _toy_pack()
    d["concepts"][0]["activities"][0]["parameters"]["steps"] = ["only"]
    d.pop("format_version")
    d["format_version"] = 2
    d["concepts"][2].pop("activities")
    d["rubrics"] = [r for r in d["rubrics"] if r["rubric_id"] == "toy_v1"]
    d["variants"] = [v for v in d["variants"] if v["variant_id"] == "toy-v"]
    (tmp_path / "p.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path), registry=reg)
    assert "concepts[0].activities[0].parameters.steps" in str(exc.value)
    d["concepts"][0]["activities"][0]["parameters"]["steps"] = ["a", "b"]
    d["rubrics"][0]["evidence"]["extra"] = 1
    (tmp_path / "p.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path), registry=reg)
    assert "rubrics[0].evidence.extra" in str(exc.value)
    d["rubrics"][0]["evidence"].pop("extra")
    d["concepts"][0]["activities"][0]["interactions"] = ["manipulate", "compare"]
    (tmp_path / "p.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_packs(str(tmp_path), registry=reg)
    assert "concepts[0].activities[0].interactions" in str(exc.value) and "compare" in str(exc.value)


def test_ac_ext_01b_seasons_revision_unchanged():
    """AC-EXT-01b：登錄表泛化不改季節包的 pack_revision（存檔鍵與 pending 不失效）。"""
    assert pack_revision(load_packs("content/packs")["jh-science-seasons"]) == SEASONS_REVISION


def test_registry_supports_pack():
    reg = default_registry()
    assert reg.supports(load_packs("content/packs")["jh-science-seasons"])
    d = _dict()
    for k in ("format_version", "rubrics", "variants"):
        d.pop(k)
    for c in d["concepts"]:
        c.pop("activities", None)
    assert not reg.supports(Pack.model_validate(d))


# ---------------------------------------------------------------------- ActivityLab：solar 轉接（w4-content §1.3）

@pytest.fixture(scope="module")
def solar_lab():
    return default_registry().build(load_packs("content/packs")["jh-science-seasons"], "sa-p2-flagpole")


def test_solar_is_activity_lab(solar_lab):
    """w4-content §1.3：solar 實作 ActivityLab；lab-engine 不必知道 sun／morning／noon。"""
    assert isinstance(solar_lab, ActivityLab)
    assert solar_lab.control == ControlInfo("sun", ("a15", "a30", "a45", "a60"), "a30", "a60")
    assert (solar_lab.initial_value(), solar_lab.reveal_value()) == ("a30", "a60")
    assert solar_lab.can_move_to("a45") and not solar_lab.can_move_to("a75")
    assert solar_lab.reveals("a60") and not solar_lab.reveals("a45", frozenset({"a15", "a30", "a45"}))
    assert (solar_lab.evidence_item_id, solar_lab.effect_id, solar_lab.context_id) == \
           ("sa-p2-ev", "builder-awning", "flagpole-box")
    assert solar_lab.roles == ("operator", "observer", "verifier", "explainer")


@pytest.mark.parametrize("phase, value, expect", [
    ("forming", None, {"shadows": [{"pole_id": "std", "length": 1.73}]}),
    ("predict", "a30", {"shadows": [{"pole_id": "std", "length": 1.73}]}),
    ("operate", "a45", {"shadows": [{"pole_id": "std", "length": 1.0}]}),
    ("operate", None, {"shadows": [{"pole_id": "std", "length": 1.73}]}),
    ("revealed", "a60", {"shadows": [{"pole_id": "std", "length": 0.58}, {"pole_id": "tall", "length": 1.15}],
                         "observations": [{"obs_id": "std@a30", "length": 1.73}, {"obs_id": "std@a60", "length": 0.58},
                                          {"obs_id": "tall@a30", "length": 3.46}, {"obs_id": "tall@a60", "length": 1.15}]}),
    ("closed", "a45", {"shadows": [{"pole_id": "std", "length": 1.0}, {"pole_id": "tall", "length": 2.0}]}),
    ("closed", "a75", {"shadows": [{"pole_id": "std", "length": 1.73}]}),
])
def test_solar_view_matches_p0_projection(solar_lab, phase, value, expect):
    """w4-content §1.3：view() 與 P0 lab._lab_public 的 shadows／observations 投影逐欄相同（SPEC-EXP-LAB §3.1）。"""
    assert solar_lab.view(phase, value) == expect


# ---------------------------------------------------------------------- 關主題型分類（w4-rulings §1.2 G-7）

def test_boss_category_mapping():
    """w4-rulings G-7：三類題型 recall／contradiction／apply 對照既有 BOSS_TYPES。"""
    from backend.game.expedition.questions import BOSS_TYPES
    assert {q: boss_category(q) for q in BOSS_TYPES} == {
        "talk": "recall", "quiz": "recall", "fog": "contradiction", "scenario": "apply", "chain": "apply"}
    assert boss_types("recall") == ("talk", "quiz")
    assert boss_types("contradiction") == ("fog",)
    assert boss_types("apply") == ("chain", "scenario")
    assert reg_mod.BOSS_CATEGORIES == ("recall", "contradiction", "apply")
    with pytest.raises(KeyError):
        boss_category("nope")
