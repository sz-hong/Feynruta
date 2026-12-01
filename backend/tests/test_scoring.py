"""interfaces §2.6 每一列；FR-SCORE-1、FR-SCORE-3。

# spec: interfaces §6 只取代 §2.7、§3、§4.3–4.7、§5，不含 §2.6，所以 scoring.py 的純函式維持 §2.6 的定義；
# v8 築橋類的實際計分（紅旗 ◐ 0、why 卡非深層 +1 等）在 test_machine*.py 以 xp_items 驗證（§6.4）。
"""
import pytest

from backend.game.scoring import (
    PointStatus,
    brightness_max,
    calibration_points,
    chain_brightness,
    chain_xp,
    clamp_total_xp,
    flag_brightness,
    flag_xp,
    point_brightness,
    question_xp,
    stars,
)
from shared.protocol import DEEP_CARDS, Card, Verdict


@pytest.mark.parametrize("level,success,expected", [
    (1, True, 1), (1, False, 0), (2, True, 2), (2, False, -1), (3, True, 3), (3, False, -3),
])
def test_calibration_points(level, success, expected):
    assert calibration_points(level, success) == expected


def _ev(level, p):
    return p * calibration_points(level, True) + (1 - p) * calibration_points(level, False)


@pytest.mark.parametrize("p,best", [
    (0.0, 1), (0.2, 1), (0.4, 1), (0.49, 1), (0.51, 2), (0.6, 2), (0.65, 2), (0.67, 3), (0.8, 3), (1.0, 3),
])
def test_calibration_is_proper(p, best):
    """誠實回報信心時期望分數最大：p < .5 押 1；.5 < p < 2/3 押 2；p > 2/3 押 3。"""
    evs = {lvl: _ev(lvl, p) for lvl in (1, 2, 3)}
    assert max(evs, key=evs.get) == best
    assert all(evs[best] > evs[o] for o in evs if o != best)


def test_calibration_thresholds_are_ties():
    assert _ev(1, 0.5) == pytest.approx(_ev(2, 0.5))
    assert _ev(2, 2 / 3) == pytest.approx(_ev(3, 2 / 3))


@pytest.mark.parametrize("status,expected", [
    (PointStatus.INITIAL_OK, 3), (PointStatus.HINT_OK, 2), (PointStatus.REPAIRED_WITH_WHY, 2),
    (PointStatus.REPAIRED, 1), (PointStatus.NONE, 0),
])
def test_point_brightness(status, expected):
    assert point_brightness(status) == expected


def test_hint_never_loses_to_wrong_then_repair():
    assert point_brightness(PointStatus.HINT_OK) >= point_brightness(PointStatus.REPAIRED_WITH_WHY)


@pytest.mark.parametrize("v,b,x", [
    (Verdict.OK, 1, 2), (Verdict.PARTIAL, 0, 1), (Verdict.WRONG, 0, 0),
    (Verdict.IRRELEVANT, 0, 0), (Verdict.PENDING, 0, 0),
])
def test_chain(v, b, x):
    assert chain_brightness(v) == b
    assert chain_xp(v) == x


@pytest.mark.parametrize("v,b,x", [
    (Verdict.WRONG, 1, 2), (Verdict.PARTIAL, 0, 1), (Verdict.OK, -1, -1),
    (Verdict.IRRELEVANT, -1, -1), (Verdict.PENDING, 0, 0),
])
def test_flags(v, b, x):
    assert flag_brightness(v) == b
    assert flag_xp(v) == x


BASIC_CARDS = [c for c in Card if c not in DEEP_CARDS]


@pytest.mark.parametrize("card", list(Card))
def test_question_unanswered_is_zero(card):
    assert question_xp(card, False, None) == 0
    assert question_xp(card, False, True) == 0


@pytest.mark.parametrize("card", list(Card))
def test_question_m1_unjudged_is_one(card):
    assert question_xp(card, True, None) == 1


@pytest.mark.parametrize("card", sorted(DEEP_CARDS, key=lambda c: c.value))
def test_question_deep(card):
    assert question_xp(card, True, True) == 2
    assert question_xp(card, True, False) == 0


@pytest.mark.parametrize("card", BASIC_CARDS)
def test_question_basic(card):
    assert question_xp(card, True, True) == 1


def test_brightness_max():
    # 1 概念 × 2 隊（各 3 重點），2v2：4 真人 × 1 概念
    assert brightness_max([3, 3], 4) == 3 * 6 + 4
    assert brightness_max([3, 3, 4, 4], 4) == 3 * 14 + 4
    assert brightness_max([], 0) == 0


@pytest.mark.parametrize("b,m,s", [
    (20, 20, 3), (18, 20, 3), (17.9, 20, 2), (14, 20, 2), (13.9, 20, 1), (10, 20, 1),
    (9.9, 20, 0), (0, 20, 0), (-3, 20, 0), (5, 0, 0), (0, 0, 0),
])
def test_stars(b, m, s):
    assert stars(b, m) == s


def test_clamp_total_xp():
    assert clamp_total_xp([]) == 0
    assert clamp_total_xp([3, -1]) == 2
    assert clamp_total_xp([-1, -1, -1]) == 0
    assert clamp_total_xp([2, -1, -1, -1]) == 0
