"""interfaces §5.4、§6.8 review.py：next_mastery、lesson_candidates、challenge（時間一律由參數傳入）。

game-rules v8 §6：錯題本（築橋類押 2–3 箱但講錯）、第 1／7 天再挑戰；間隔 1 → 3 → 7 → 14 → 30 天。
v8：learning_report 的重點只有 `bet`（取代 `bet_pre`／`bet_post`）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.learning.review import INTERVALS, challenge, lesson_candidates, next_mastery

NOW = datetime(2026, 3, 10, 9, 30, tzinfo=timezone.utc)
CREATED = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
D1 = CREATED + timedelta(days=1)
D7 = CREATED + timedelta(days=7)


def test_intervals():
    assert INTERVALS == [1, 3, 7, 14, 30]


# ======================================================================
# next_mastery
# ======================================================================

@pytest.mark.parametrize("success", [True, False])
def test_first_time_level_zero(success):
    level, due = next_mastery(None, success, NOW)
    assert level == 0
    assert due == NOW + timedelta(days=1)


@pytest.mark.parametrize("level,new_level,days", [
    (0, 1, 3),
    (1, 2, 7),
    (2, 3, 14),
    (3, 4, 30),
    (4, 4, 30),  # min(level+1, 4)
])
def test_success_moves_up(level, new_level, days):
    lv, due = next_mastery(level, True, NOW)
    assert lv == new_level
    assert due == NOW + timedelta(days=days)


@pytest.mark.parametrize("level", [0, 1, 2, 3, 4])
def test_failure_resets(level):
    lv, due = next_mastery(level, False, NOW)
    assert lv == 0
    assert due == NOW + timedelta(days=1)


def test_due_uses_given_now_not_wall_clock():
    past = datetime(2020, 5, 5, 0, 0, tzinfo=timezone.utc)
    _, due = next_mastery(1, True, past)
    assert due == datetime(2020, 5, 12, 0, 0, tzinfo=timezone.utc)


# ======================================================================
# lesson_candidates
# ======================================================================

def _pt(pid, bet, success, wrong_text=None, correction=None, sampled=False):
    return {"point_id": pid, "bet": bet, "sampled": sampled, "success": success,
            "hinted": False, "wrong_text": wrong_text, "correction": correction, "repaired": False}


def _report(concepts, mode="bridge"):
    return {"mode": mode, "stars": 0, "xp": 0, "concepts": concepts,
            "calibration": [], "flags": [],
            "counts": {"points_first_ok": 0, "chain_ok": 0, "deep_questions": 0, "flag_hits": 0,
                       "repairs_ok": 0}}


def test_lesson_candidates_selects_bet_ge_2_and_failed():
    rep = _report([
        {"concept_id": "c1", "chapter_id": "ch1", "stage": "novice", "chain_ok": True, "points": [
            _pt("p1", 3, False, "錯的說法一", "正確一"),   # ✓ 候選
            _pt("p2", 2, False, "錯的說法二", "正確二"),   # ✓ 候選
            _pt("p3", 1, False, "錯的說法三", "正確三"),   # 押 1：不收
            _pt("p4", 3, True),                           # 成功：不收
            _pt("p5", None, False),                       # 沒押（單一押注的非抽查重點）：不收
        ]},
        {"concept_id": "c2", "chapter_id": "ch1", "stage": "novice", "chain_ok": False, "points": [
            _pt("p1", 2, False, None, None),              # ✓ 候選（漏講，沒有錯句）
            _pt("p2", 2, True),
        ]},
    ])
    got = lesson_candidates(rep)
    key = sorted((c["concept_id"], c["point_id"]) for c in got)
    assert key == [("c1", "p1"), ("c1", "p2"), ("c2", "p1")]
    by = {(c["concept_id"], c["point_id"]): c for c in got}
    assert by[("c1", "p1")] == {"concept_id": "c1", "point_id": "p1", "quote": "錯的說法一",
                                "correction": "正確一", "bet_level": 3}
    assert by[("c1", "p2")]["bet_level"] == 2
    assert by[("c1", "p2")]["quote"] == "錯的說法二"
    assert by[("c2", "p1")]["quote"] is None
    assert by[("c2", "p1")]["bet_level"] == 2


def test_lesson_candidates_single_bet_uses_sampled_bet():
    # 熟練（single）：抽查重點的 bet 為那一個押注，其他為 None（不收）
    rep = _report([{"concept_id": "c1", "chapter_id": "ch1", "stage": "expert", "chain_ok": True, "points": [
        _pt("p1", 3, False, "錯", "對", sampled=True),
        _pt("p2", None, False, "錯二", "對二", sampled=False),
        _pt("p3", 3, True, sampled=True),
    ]}], mode="solo")
    got = lesson_candidates(rep)
    assert [(c["concept_id"], c["point_id"], c["bet_level"]) for c in got] == [("c1", "p1", 3)]


def test_lesson_candidates_ignores_legacy_bet_pre():
    # spec §6.8：欄位 bet_level 取 bet；舊的 bet_pre 不再使用
    pt = _pt("p1", 1, False, "錯", "對")
    pt["bet_pre"] = 3
    assert lesson_candidates(_report([{"concept_id": "c1", "chapter_id": "ch1", "stage": "novice",
                                       "chain_ok": True, "points": [pt]}])) == []


def test_lesson_candidates_empty():
    assert lesson_candidates(_report([])) == []
    rep = _report([{"concept_id": "c1", "chapter_id": "ch1", "stage": "novice", "chain_ok": True,
                    "points": [_pt("p1", 3, True), _pt("p2", 1, False)]}])
    assert lesson_candidates(rep) == []


# ======================================================================
# challenge
# ======================================================================

def _entry(**kw):
    e = {"created_at": CREATED, "due_d1": D1, "due_d7": D7, "d1_done": False, "resolved_at": None}
    e.update(kw)
    return e


def _changed(entry, res):
    """回傳中除了 xp／flipped 以外、值與原本不同的欄位。"""
    return {k: v for k, v in res.items() if k not in ("xp", "flipped") and entry.get(k, object()) != v}


@pytest.mark.parametrize("success", [True, False])
def test_challenge_before_d1_no_change(success):
    e = _entry()
    now = CREATED + timedelta(hours=12)
    res = challenge(e, success, now)
    assert res["xp"] == 0
    assert res["flipped"] is False
    assert _changed(e, res) == {}


def test_challenge_d1_success():
    e = _entry()
    now = D1 + timedelta(hours=3)
    res = challenge(e, True, now)
    assert res["d1_done"] is True
    assert res["xp"] == 4
    assert res["flipped"] is False
    assert res.get("resolved_at") is None


def test_challenge_d1_failure_marks_done_without_xp():
    # spec: 「due_d1 ≤ now < due_d7 且未做過第 1 天 → d1_done=True，成功 xp 4」（失敗也標記 d1_done）
    e = _entry()
    res = challenge(e, False, D1 + timedelta(days=2))
    assert res["d1_done"] is True
    assert res["xp"] == 0
    assert res["flipped"] is False


def test_challenge_d1_boundary_inclusive():
    res = challenge(_entry(), True, D1)
    assert res["d1_done"] is True and res["xp"] == 4


def test_challenge_d1_already_done_gives_nothing():
    # spec 沒有列出此分支；最字面的讀法：第 1 天已做過、尚未到第 7 天 → 不給光點、不翻轉
    e = _entry(d1_done=True)
    res = challenge(e, True, D1 + timedelta(days=1))
    assert res["xp"] == 0
    assert res["flipped"] is False


def test_challenge_d7_success_flips():
    e = _entry(d1_done=True)
    now = D7 + timedelta(hours=5)
    res = challenge(e, True, now)
    assert res["resolved_at"] == now
    assert res["xp"] == 4
    assert res["flipped"] is True


def test_challenge_d7_boundary_inclusive():
    res = challenge(_entry(d1_done=True), True, D7)
    assert res["flipped"] is True and res["xp"] == 4 and res["resolved_at"] == D7


def test_challenge_d7_success_even_if_d1_skipped():
    res = challenge(_entry(d1_done=False), True, D7 + timedelta(days=3))
    assert res["flipped"] is True and res["xp"] == 4


def test_challenge_d7_failure_postpones():
    e = _entry(d1_done=True)
    now = D7 + timedelta(days=2, hours=1)
    res = challenge(e, False, now)
    assert res["due_d7"] == now + timedelta(days=7)
    assert res["xp"] == 0
    assert res["flipped"] is False
    assert res.get("resolved_at") is None


@pytest.mark.parametrize("success", [True, False])
def test_postponed_d7_never_reopens_skipped_d1(success):
    e = _entry()
    assert challenge(e, True, D7 - timedelta(microseconds=1))["d1_done"]
    e.update(_changed(e, challenge(e, False, D7)))
    assert e["due_d7"] == D7 + timedelta(days=7)
    for now in (D7, D7 + timedelta(days=3), e["due_d7"] - timedelta(microseconds=1)):
        assert challenge(e, success, now) == {"xp": 0, "flipped": False}
    assert challenge(e, True, e["due_d7"]) == {"resolved_at": e["due_d7"], "xp": 4, "flipped": True}
