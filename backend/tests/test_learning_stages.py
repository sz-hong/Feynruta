"""interfaces §6.8 stages.py：next_stage(stage, recent)（game-rules v8 §10：只有新手／熟練）。"""
from __future__ import annotations

import inspect

import pytest

from backend.learning.stages import STAGES, next_stage

HIGH = [(3, 3), (4, 4), (3, 3)]          # 100%
SEVENTY = [(4, 3), (3, 2), (3, 2)]       # 7/10 = 70%
MID = [(4, 2), (3, 2), (3, 2)]           # 6/10 = 60%
FIFTY = [(4, 2), (3, 2), (3, 1)]         # 5/10 = 50%
LOW = [(4, 1), (3, 1), (3, 2)]           # 4/10 = 40%


def test_stages_constant():
    assert STAGES == ["novice", "expert"]


def test_no_probe_parameter():
    params = list(inspect.signature(next_stage).parameters)
    assert params[:2] == ["stage", "recent"]
    assert "probe_passed" not in params


@pytest.mark.parametrize("stage", ["novice", "expert"])
@pytest.mark.parametrize("recent", [[], [(3, 0)], [(3, 3), (3, 3)], [(3, 0), (3, 0)]])
def test_fewer_than_three_unchanged(stage, recent):
    assert next_stage(stage, recent) == stage


@pytest.mark.parametrize("recent", [[], [(3, 3)], [(3, 3), (3, 3)]])
def test_legacy_transition_treated_as_novice_when_short(recent):
    # spec §6.8：「不足 3 筆 → 不變（transition 視為 novice）」
    assert next_stage("transition", recent) == "novice"


@pytest.mark.parametrize("recent", [HIGH, SEVENTY])
def test_novice_promotes_to_expert(recent):
    assert next_stage("novice", recent) == "expert"


@pytest.mark.parametrize("recent", [MID, FIFTY])
def test_novice_mid_unchanged(recent):
    assert next_stage("novice", recent) == "novice"


def test_novice_low_stays_novice():
    assert next_stage("novice", LOW) == "novice"
    assert next_stage("novice", [(3, 0), (3, 0), (3, 0)]) == "novice"


@pytest.mark.parametrize("recent", [HIGH, SEVENTY, MID, FIFTY])
def test_expert_stays(recent):
    assert next_stage("expert", recent) == "expert"


def test_expert_low_demotes_to_novice():
    assert next_stage("expert", LOW) == "novice"
    assert next_stage("expert", [(3, 0), (3, 0), (3, 0)]) == "novice"


def test_legacy_transition_with_enough_results():
    # spec: §6.8 只在「不足 3 筆」一句寫 transition 視為 novice；我們把它套用到所有情況（v8 沒有 transition），
    # 所以 50%–70% 時「不變」＝ novice。
    assert next_stage("transition", HIGH) == "expert"
    assert next_stage("transition", LOW) == "novice"
    assert next_stage("transition", MID) == "novice"


def test_rate_is_pooled_not_averaged():
    # Σ講對 / Σ負責：(6/6, 0/1, 0/1) 合計 6/8 = 75%（平均為 33%）
    assert next_stage("novice", [(6, 6), (1, 0), (1, 0)]) == "expert"
    # (1/1, 0/4, 0/1) 合計 1/6 ≈ 17%（平均為 33%）
    assert next_stage("expert", [(1, 1), (4, 0), (1, 0)]) == "novice"


@pytest.mark.parametrize("stage", ["novice", "expert"])
def test_result_is_valid_stage(stage):
    for recent in (HIGH, SEVENTY, MID, FIFTY, LOW):
        assert next_stage(stage, recent) in STAGES
