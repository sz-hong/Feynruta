"""interfaces §5.4、§6.8 badges.py：BADGES、evaluate、progress（game-rules v8 §8）。

v8：`fog_hunter` 的 stats 鍵改為 `fog_hits`；`author`（出題人）換成 `daily`（每日一橋，`daily_days` 3／10／30）。
"""
from __future__ import annotations

import pytest

from backend.learning.badges import BADGES, evaluate, progress

NAMES = {
    "sharpshooter": "準星",
    "architect": "閉卷建築師",
    "causal": "因果大師",
    "digger": "深掘者",
    "hawkeye": "鷹眼",
    "fog_hunter": "迷霧獵人",
    "flag_accuracy": "插旗準確",
    "rebuilder": "重建者",
    "guardian": "長橋守護者",
    "flipper": "錯題翻轉",
    "daily": "每日一橋",
    "all_lit": "全島通明",
}

# code -> (stats 鍵, [銅, 銀, 金])
COUNT_BADGES = {
    "architect": ("points_first_ok", [10, 40, 100]),
    "causal": ("chain_ok", [5, 20, 50]),
    "digger": ("deep_questions", [10, 40, 100]),
    "hawkeye": ("flag_hits", [5, 20, 50]),
    "fog_hunter": ("fog_hits", [5, 20, 50]),
    "rebuilder": ("repairs_ok", [3, 10, 25]),
    "guardian": ("long_intervals", [3, 10, 25]),
    "flipper": ("flips", [1, 5, 15]),
    "daily": ("daily_days", [3, 10, 30]),
}

TIERS = ["bronze", "silver", "gold"]


def tier(stats, code):
    return evaluate(stats).get(code)


# ======================================================================
# BADGES table
# ======================================================================

def test_badges_table():
    assert set(BADGES) == set(NAMES)
    for code, name in NAMES.items():
        assert BADGES[code]["name"] == name
        assert "tiers" in BADGES[code]
    for code, (_, th) in COUNT_BADGES.items():
        assert list(BADGES[code]["tiers"]) == th
    assert BADGES["all_lit"]["tiers"] is None


# ======================================================================
# evaluate: count badges
# ======================================================================

@pytest.mark.parametrize("code", sorted(COUNT_BADGES))
def test_count_badge_thresholds(code):
    key, (b, s, g) = COUNT_BADGES[code]
    cases = [(0, None), (b - 1, None), (b, "bronze"), (s - 1, "bronze"), (s, "silver"),
             (g - 1, "silver"), (g, "gold"), (g + 50, "gold")]
    for value, expected in cases:
        assert tier({key: value}, code) == expected, (code, value)


@pytest.mark.parametrize("value,expected", [(0, None), (1, "single"), (7, "single")])
def test_all_lit(value, expected):
    assert tier({"three_star_sessions": value}, "all_lit") == expected


def test_evaluate_only_counts_its_own_key():
    got = evaluate({"chain_ok": 5})
    assert got.get("causal") == "bronze"
    for code in NAMES:
        if code != "causal":
            assert got.get(code) is None


def test_evaluate_values_are_valid_tiers():
    stats = {"points_first_ok": 100, "three_star_sessions": 1, "flips": 6}
    got = evaluate(stats)
    for code, t in got.items():
        assert code in NAMES
        assert t is None or t in ("bronze", "silver", "gold", "single")
    assert got["architect"] == "gold" and got["all_lit"] == "single" and got["flipper"] == "silver"


# ======================================================================
# evaluate: sharpshooter（最近 10／20／40 次平均 ≥ 1.5，次數不足不算）
# ======================================================================

@pytest.mark.parametrize("cal,expected", [
    ([], None),
    ([3] * 9, None),                         # 次數不足 10
    ([2] * 10, "bronze"),
    ([1, 2] * 5, "bronze"),                  # 平均恰 1.5
    ([1, 2, 1, 2, 1, 2, 1, 2, 1, 1], None),  # 1.4
    ([3] * 19, "bronze"),                    # 不足 20
    ([-3] * 10 + [3] * 10, "bronze"),        # 最近 10 = 3；最近 20 = 0
    ([2] * 20, "silver"),
    ([3] * 39, "silver"),
    ([2] * 40, "gold"),
    ([-3] * 40 + [2] * 40, "gold"),          # 只看最近 40
    ([3] * 10 + [-3] * 10, None),            # 最近 10 = −3；最近 20 = 0
    ([0] * 40, None),
])
def test_sharpshooter(cal, expected):
    assert tier({"calibration": cal}, "sharpshooter") == expected


def test_sharpshooter_uses_most_recent():
    # 舊到新：最後 10 次很好、更早很差
    assert tier({"calibration": [-3] * 30 + [3] * 10}, "sharpshooter") == "bronze"
    # 最後 10 次很差
    assert tier({"calibration": [3] * 20 + [-3] * 10}, "sharpshooter") is None


# ======================================================================
# evaluate: flag_accuracy（最近 20 面插中率 ≥ 60%／70%／80%，不足 20 面不算）
# ======================================================================

def flags(hits, total=20):
    return [True] * hits + [False] * (total - hits)


@pytest.mark.parametrize("fl,expected", [
    ([], None),
    ([True] * 19, None),
    (flags(11), None),       # 55%
    (flags(12), "bronze"),   # 60%
    (flags(13), "bronze"),
    (flags(14), "silver"),   # 70%
    (flags(15), "silver"),
    (flags(16), "gold"),     # 80%
    ([True] * 20, "gold"),
])
def test_flag_accuracy(fl, expected):
    assert tier({"flags": fl}, "flag_accuracy") == expected


def test_flag_accuracy_uses_last_20():
    assert tier({"flags": [False] * 30 + [True] * 20}, "flag_accuracy") == "gold"
    assert tier({"flags": [True] * 30 + [False] * 20}, "flag_accuracy") is None
    # 最近 20 面：前 8 面錯、後 12 面中 → 60%
    assert tier({"flags": [True] * 10 + [False] * 8 + [True] * 12}, "flag_accuracy") == "bronze"


# ======================================================================
# missing keys
# ======================================================================

def test_missing_keys_default_zero():
    got = evaluate({})
    for code in NAMES:
        assert got.get(code) is None


# ======================================================================
# progress
# ======================================================================

def _by_code(items):
    return {it["code"]: it for it in items}


def test_progress_shape_empty_stats():
    items = progress({})
    assert isinstance(items, list) and len(items) == 12
    by = _by_code(items)
    assert set(by) == set(NAMES)
    for code, it in by.items():
        assert {"code", "name", "tier", "value", "next"} <= set(it)
        assert it["name"] == NAMES[code]
        assert it["tier"] is None
    for code, (_, th) in COUNT_BADGES.items():
        assert by[code]["value"] == 0
        assert by[code]["next"] == th[0]


@pytest.mark.parametrize("code", sorted(COUNT_BADGES))
def test_progress_count_badges(code):
    key, (b, s, g) = COUNT_BADGES[code]
    it = _by_code(progress({key: b + 1}))[code]
    assert it["tier"] == "bronze" and it["value"] == b + 1 and it["next"] == s
    it = _by_code(progress({key: s}))[code]
    assert it["tier"] == "silver" and it["value"] == s and it["next"] == g
    it = _by_code(progress({key: g + 3}))[code]
    assert it["tier"] == "gold" and it["value"] == g + 3 and it["next"] is None


def test_progress_tier_matches_evaluate():
    stats = {"points_first_ok": 45, "chain_ok": 4, "calibration": [2] * 20, "flags": flags(14),
             "three_star_sessions": 2, "flips": 1}
    ev = evaluate(stats)
    for it in progress(stats):
        assert it["tier"] == ev.get(it["code"])


def test_sharpshooter_tiers_are_cumulative():
    # spec: 「逐階判定，高階必須先達成低階」
    assert tier({"calibration": [3] * 30 + [-3] * 10}, "sharpshooter") is None   # 最近 40 平均 1.5，但最近 10 為 −3
    assert tier({"calibration": [3] * 10 + [1] * 10}, "sharpshooter") is None    # 最近 20 平均 2，但最近 10 為 1
    assert tier({"calibration": [-3] * 20 + [3] * 20}, "sharpshooter") == "silver"


# ======================================================================
# v8 changes
# ======================================================================

def test_author_badge_removed():
    assert "author" not in BADGES
    assert "author" not in _by_code(progress({}))


def test_fog_hunter_ignores_old_key():
    # spec §6.8：鍵改為 fog_hits；舊鍵 fog_hits_with_why 不再計入
    assert tier({"fog_hits_with_why": 50}, "fog_hunter") is None
    assert tier({"fog_hits": 5}, "fog_hunter") == "bronze"


@pytest.mark.parametrize("days,expected", [(0, None), (2, None), (3, "bronze"), (9, "bronze"), (10, "silver"),
                                           (29, "silver"), (30, "gold"), (365, "gold")])
def test_daily_badge(days, expected):
    assert tier({"daily_days": days}, "daily") == expected


def test_daily_progress():
    it = _by_code(progress({"daily_days": 4}))["daily"]
    assert it["name"] == "每日一橋" and it["tier"] == "bronze" and it["value"] == 4 and it["next"] == 10


def test_twelve_badges():
    assert len(BADGES) == 12


def test_count_badges_are_nested():
    # game-rules v8 §8：高階必須先達成低階；計數型獎章門檻遞增，所以達到金一定也達到銅、銀
    for code, (key, th) in COUNT_BADGES.items():
        assert th == sorted(th), code
        assert tier({key: th[2]}, code) == "gold"
