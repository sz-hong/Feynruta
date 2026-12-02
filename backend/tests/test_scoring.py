"""信心校準分數（specs/expedition.md §5、game-rules §7）：押 1–3 的得失，誠實回報信心最划算。"""
import pytest

from backend.game.scoring import calibration_points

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


def test_level_out_of_range():
    with pytest.raises(ValueError):
        calibration_points(4, True)
