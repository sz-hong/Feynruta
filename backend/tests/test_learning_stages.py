"""interfaces §5.4 stages.py：next_stage（game-rules §10.2）。"""
from __future__ import annotations

import pytest

from backend.learning.stages import STAGES, next_stage

HIGH = [(3, 3), (4, 4), (3, 3)]          # 100%
SEVENTY = [(4, 3), (3, 2), (3, 2)]       # 7/10 = 70%
MID = [(4, 2), (3, 2), (3, 2)]           # 6/10 = 60%
FIFTY = [(4, 2), (3, 2), (3, 1)]         # 5/10 = 50%
LOW = [(4, 1), (3, 1), (3, 2)]           # 4/10 = 40%


def test_stages_constant():
    assert STAGES == ["novice", "transition", "expert"]


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("recent", [[], [(3, 0)], [(3, 3), (3, 3)], [(3, 0), (3, 0)]])
def test_fewer_than_three_unchanged(stage, recent):
    assert next_stage(stage, recent, True) == stage
    assert next_stage(stage, recent, False) == stage


@pytest.mark.parametrize("recent", [HIGH, SEVENTY])
@pytest.mark.parametrize("probe", [True, False])
def test_novice_promotes_to_transition(recent, probe):
    assert next_stage("novice", recent, probe) == "transition"


def test_novice_does_not_jump_to_expert():
    assert next_stage("novice", HIGH, True) == "transition"


@pytest.mark.parametrize("recent", [MID, FIFTY])
def test_novice_mid_unchanged(recent):
    assert next_stage("novice", recent, False) == "novice"


def test_novice_low_stays_novice():
    assert next_stage("novice", LOW, False) == "novice"
    assert next_stage("novice", [(3, 0), (3, 0), (3, 0)], True) == "novice"


@pytest.mark.parametrize("recent", [HIGH, SEVENTY])
def test_transition_needs_probe(recent):
    assert next_stage("transition", recent, False) == "transition"
    assert next_stage("transition", recent, True) == "expert"


@pytest.mark.parametrize("recent", [MID, FIFTY])
@pytest.mark.parametrize("probe", [True, False])
def test_transition_mid_unchanged(recent, probe):
    assert next_stage("transition", recent, probe) == "transition"


@pytest.mark.parametrize("probe", [True, False])
def test_transition_low_demotes(probe):
    assert next_stage("transition", LOW, probe) == "novice"


@pytest.mark.parametrize("recent", [HIGH, SEVENTY, MID, FIFTY])
@pytest.mark.parametrize("probe", [True, False])
def test_expert_stays(recent, probe):
    assert next_stage("expert", recent, probe) == "expert"


@pytest.mark.parametrize("probe", [True, False])
def test_expert_low_demotes_one_level(probe):
    assert next_stage("expert", LOW, probe) == "transition"


def test_rate_is_pooled_not_averaged():
    # Σ講對 / Σ負責：(1/1 + 0/4 + 0/1) 的平均為 33%，合計為 1/6 ≈ 17%；(6/6, 0/1, 0/1) 合計 6/8 = 75%
    assert next_stage("novice", [(6, 6), (1, 0), (1, 0)], False) == "transition"
    assert next_stage("transition", [(1, 1), (4, 0), (1, 0)], False) == "novice"
