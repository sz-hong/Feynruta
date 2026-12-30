"""challenge() 新契約（修正 sz-hong/Feynruta#73）。

規格：specs/interfaces.md §5.4 `challenge`、specs/data-model.md §2.1 複習輪次、
specs/expedition-sync.md §2.6、specs/expedition-learning.md §4 與 §8（AC-EAI-13c-1～3）。
純函式：每筆作答直接給 occurred_at，不用時鐘。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.learning.review import (REVIEW_XP, apply_challenge, challenge, current_round, d1_end_of,
                                     lesson_due)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def _entry(created=T0, **kw):
    e = {"id": 1, "created_at": created, "due_d1": created + DAY, "due_d7": created + 7 * DAY,
         "d1_end": created + 7 * DAY, "d1_done": False, "resolved_at": None}
    e.update(kw)
    return e


# ---------------------------------------------------------------- 基本契約（interfaces §5.4）

def test_before_due_d1_returns_none():
    assert challenge(_entry(), [], True, T0 + DAY - timedelta(seconds=1)) is None


def test_resolved_returns_none():
    assert challenge(_entry(resolved_at=T0 + 8 * DAY), [], True, T0 + 9 * DAY) is None


def test_d1_window_success():
    r = challenge(_entry(), [], True, T0 + DAY)
    assert r == {"attempt": {"round_no": 1, "window": "d1", "success": 1, "xp": REVIEW_XP},
                 "fields": {"d1_done": 1}, "flipped": False}


def test_d1_window_failure_marks_done_without_xp():
    r = challenge(_entry(), [], False, T0 + 3 * DAY)
    assert r["attempt"] == {"round_no": 1, "window": "d1", "success": 0, "xp": 0}
    assert r["fields"] == {"d1_done": 1}


def test_d1_already_attempted_returns_none():
    assert challenge(_entry(), [{"round_no": 1, "window": "d1", "success": 1}], True, T0 + 2 * DAY) is None
    assert challenge(_entry(d1_done=True), [], True, T0 + 2 * DAY) is None


def test_d7_success_flips():
    t = T0 + 7 * DAY
    r = challenge(_entry(d1_done=True), [], True, t)
    assert r == {"attempt": {"round_no": 1, "window": "d7", "success": 1, "xp": REVIEW_XP},
                 "fields": {"resolved_at": t}, "flipped": True}


def test_d7_failure_postpones_and_sets_d1_done():
    """data-model §2.1：D7 失敗同時寫 due_d7 = t + 7 天與 d1_done = 1（退版保護）。"""
    t = T0 + 8 * DAY
    r = challenge(_entry(), [], False, t)
    assert r == {"attempt": {"round_no": 1, "window": "d7", "success": 0, "xp": 0},
                 "fields": {"due_d7": t + 7 * DAY, "d1_done": 1}, "flipped": False}


def test_round_k_counts_previous_d7_failures():
    attempts = [{"round_no": 1, "window": "d7", "success": 0}, {"round_no": 2, "window": "d7", "success": 0}]
    r = challenge(_entry(due_d7=T0 + 21 * DAY, d1_done=True), attempts, True, T0 + 21 * DAY)
    assert r["attempt"]["round_no"] == 3 and r["flipped"] is True
    assert current_round(attempts) == 3


def test_gap_between_rounds_returns_none_issue_73():
    """#73：錯過 D1、D7 失敗後，在新的 due_d7 之前作答不得落入 D1 分支補發 XP。"""
    e = _entry(due_d7=T0 + 15 * DAY, d1_done=True)
    attempts = [{"round_no": 1, "window": "d7", "success": 0}]
    assert challenge(e, attempts, True, T0 + 10 * DAY) is None
    # 即使快取 d1_done 為 0（舊版寫的列），上界仍是不變的 d1_end
    assert challenge(_entry(due_d7=T0 + 15 * DAY), [], True, T0 + 10 * DAY) is None


def test_d1_upper_bound_is_d1_end_not_postponed_due_d7():
    e = _entry(due_d7=T0 + 20 * DAY)     # 曾延後
    assert challenge(e, [], True, T0 + 7 * DAY) is None
    assert challenge(e, [], True, T0 + 7 * DAY - timedelta(seconds=1))["attempt"]["window"] == "d1"


def test_missing_d1_end_reads_created_at_plus_7_days():
    e = _entry(d1_end=None, due_d7=T0 + 20 * DAY)
    assert d1_end_of(e) == T0 + 7 * DAY
    assert challenge(e, [], True, T0 + 8 * DAY) is None
    e.pop("d1_end")
    assert d1_end_of(e) == T0 + 7 * DAY


def test_lesson_due_uses_new_rule():
    """data-model §2.1 讀取：未結案，且（t ∈ [due_d1, d1_end) 且 d1_done = 0），或 t ≥ due_d7。"""
    e = _entry(due_d7=T0 + 15 * DAY)
    assert not lesson_due(e, T0 + DAY - timedelta(seconds=1))
    assert lesson_due(e, T0 + DAY)
    assert not lesson_due(e, T0 + 10 * DAY)
    assert lesson_due(e, T0 + 15 * DAY)
    assert not lesson_due({**e, "d1_done": True}, T0 + 2 * DAY)
    assert not lesson_due({**e, "resolved_at": T0}, T0 + 20 * DAY)


# ---------------------------------------------------------------- 舊呼叫點的相容包裝

def test_legacy_three_arg_call_still_supported():
    r = challenge(_entry(), True, T0 + DAY)
    assert r == {"d1_done": True, "xp": REVIEW_XP, "flipped": False}
    assert challenge(_entry(), True, T0) == {"xp": 0, "flipped": False}


def test_legacy_call_fixes_issue_73_reproduction():
    """issue #73 的重現步驟：舊呼叫方式也不再補發第 1 天 XP。"""
    e = {"created_at": T0, "due_d1": T0 + DAY, "due_d7": T0 + 7 * DAY, "d1_done": False, "resolved_at": None}
    r = challenge(e, False, T0 + 8 * DAY)
    e.update({k: v for k, v in r.items() if k not in ("xp", "flipped")})
    assert e["due_d7"] == T0 + 15 * DAY
    assert challenge(e, True, T0 + 10 * DAY) == {"xp": 0, "flipped": False}


# ---------------------------------------------------------------- AC-EAI-13c-1～3（純計算）

def _run(entry, attempts, success, t, source="expedition", key=None):
    entry, attempts, out = apply_challenge(entry, attempts, success, t, source, key or f"{source}:{t.isoformat()}")
    return entry, attempts, out


def test_ac_eai_13c_1_rounds_and_resend():
    e, att = _entry(), []
    # due_d1 − 1 秒提示後修正：受助作答不是合格作答，呼叫端不呼叫；即使呼叫，也在窗口之前
    assert challenge(e, att, True, T0 + DAY - timedelta(seconds=1)) is None
    e, att, o1 = _run(e, att, True, T0 + DAY, key="att_a:answered:1")
    assert o1["attempt"] == {"round_no": 1, "window": "d1", "success": 1, "xp": 4}
    e, att, o2 = _run(e, att, False, T0 + 7 * DAY, key="att_b:predicted:1")
    assert o2["attempt"] == {"round_no": 1, "window": "d7", "success": 0, "xp": 0}
    assert e["due_d7"] == T0 + 14 * DAY and current_round(att) == 2
    assert e["due_d1"] == T0 + DAY and e["d1_end"] == T0 + 7 * DAY    # due_d7 舊值不保留在其他欄位
    # 重送：同 source_key 不新增、不重發
    e2, att2, o3 = _run(e, att, False, T0 + 7 * DAY, key="att_b:predicted:1")
    assert o3 is None and att2 == att and e2 == e
    d1 = [a for a in att if a["window"] == "d1"]
    d7 = [a for a in att if a["window"] == "d7"]
    assert (sum(a["success"] for a in d1), len(d1)) == (1, 1)
    assert (sum(a["success"] for a in d7), len(d7)) == (0, 1)
    assert sum(a["xp"] for a in att) == 4


def test_ac_eai_13c_2_d7_fail_then_day_11_is_not_d1():
    e, att = _entry(), []
    e, att, o = _run(e, att, False, T0 + 8 * DAY, source="daily", key="9:u:d1")
    assert o["attempt"] == {"round_no": 1, "window": "d7", "success": 0, "xp": 0}
    assert e["due_d7"] == T0 + 15 * DAY and current_round(att) == 2
    e, att, o = _run(e, att, True, T0 + 11 * DAY)
    assert o is None                       # 不是 D1，也未到第 2 輪到期
    assert not any(a["window"] == "d1" for a in att)
    e, att, o = _run(e, att, True, T0 + 15 * DAY)
    assert o["attempt"] == {"round_no": 2, "window": "d7", "success": 1, "xp": 4} and o["flipped"]
    assert e["resolved_at"] == T0 + 15 * DAY
    assert sum(a["xp"] for a in att) == 4 and current_round(att) == 2


def test_ac_eai_13c_3_daily_and_expedition_same_day():
    # (i)
    e, att = _entry(), []
    e, att, o = _run(e, att, True, T0 + DAY + timedelta(hours=9), source="daily", key="1:u:d1")
    assert o["attempt"]["window"] == "d1" and o["attempt"]["xp"] == 4
    e, att, o = _run(e, att, True, T0 + DAY + timedelta(hours=15))
    assert o is None and sum(a["xp"] for a in att) == 4 and current_round(att) == 1
    # (ii)
    e, att = _entry(id=2), []
    e, att, o = _run(e, att, False, T0 + 7 * DAY + timedelta(hours=9), source="daily", key="2:u:d1")
    assert o["attempt"]["window"] == "d7" and e["due_d7"] == T0 + 14 * DAY + timedelta(hours=9)
    e, att, o = _run(e, att, True, T0 + 7 * DAY + timedelta(hours=15))
    assert o is None and sum(a["xp"] for a in att) == 0 and current_round(att) == 2
    # (iii) 依 occurred_at（due_d1 − 10 秒）判定，不用離島結算時間（due_d1 + 1 小時）
    e = _entry(id=3)
    assert challenge(e, [], True, T0 + DAY - timedelta(seconds=10)) is None
    assert challenge(e, [], True, T0 + DAY + timedelta(hours=2))["attempt"]["window"] == "d1"   # D1 窗口仍開著


def test_primary_key_collision_counts_only_first_commit():
    """data-model §2.1：主鍵 (lesson_id, round_no, window) 已存在時不覆寫，後到者只算一般練習。"""
    e = _entry()
    _, att, _ = _run(e, [], True, T0 + DAY, source="daily", key="1:u:d2")
    # 探險端拿到的是舊 entry（交易交錯），但 attempts 已含 (1, d1)
    e2, att2, o = _run(e, att, True, T0 + DAY, key="att_x:predicted:1")
    assert o is None and len(att2) == 1 and att2[0]["source"] == "daily"


# ---------------------------------------------------------------- AC-SYNC-06c（退版保護，純函式模擬舊版）

def _legacy_challenge(entry, success, now):
    """現行 review.py:31-41（新契約前）的原樣複本，用來模擬退版。"""
    if entry.get("resolved_at") is not None or now < entry["due_d1"]:
        return {"xp": 0, "flipped": False}
    if now < entry["due_d7"]:
        if entry.get("d1_done"):
            return {"xp": 0, "flipped": False}
        return {"d1_done": True, "xp": REVIEW_XP if success else 0, "flipped": False}
    if success:
        return {"resolved_at": now, "xp": REVIEW_XP, "flipped": True}
    return {"due_d7": now + timedelta(days=7), "xp": 0, "flipped": False}


def _legacy_daily_due(e, now):
    """現行 service.py:34 的到期判斷。"""
    return (e["due_d1"] <= now and not e["d1_done"]) or e["due_d7"] <= now


def test_ac_sync_06c_rows_written_by_new_version_are_safe_under_old_version():
    created = datetime(2026, 12, 1, tzinfo=timezone.utc)
    e, att = _entry(created=created), []
    e, att, o = _run(e, att, False, datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert o["attempt"]["window"] == "d7"
    assert e["due_d7"] == datetime(2026, 12, 15, tzinfo=timezone.utc) and e["d1_done"] == 1
    xp = []
    t10 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert not _legacy_daily_due(e, t10)                          # 沒有提早出題
    r = _legacy_challenge(e, True, t10)
    assert r["xp"] == 0                                           # 沒有補發
    e.update({k: v for k, v in r.items() if k not in ("xp", "flipped")})
    xp.append(r["xp"])
    t15 = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert _legacy_daily_due(e, t15)
    r = _legacy_challenge(e, True, t15)
    assert r["xp"] == 4 and r["flipped"]
    xp.append(r["xp"])
    assert xp == [0, 4]


# ---------------------------------------------------------------- AC-SYNC-06d（砲戰、吹牛大會保留挑戰；同輪只發一次）

def test_ac_sync_06d_naval_then_bluff_then_daily_same_round_once():
    e, att = _entry(), []
    day = T0 + 2 * DAY
    e, att, o = _run(e, att, True, day + timedelta(hours=1), source="naval", key="5:u:c1:p1")
    assert o["attempt"]["xp"] == 4
    e, att, o = _run(e, att, True, day + timedelta(hours=2), source="bluff", key="6:u:c1:p1")
    assert o is None
    e, att, o = _run(e, att, True, day + timedelta(hours=3), source="daily", key="7:u:d1")
    assert o is None
    assert [(a["round_no"], a["window"], a["source"]) for a in att] == [(1, "d1", "naval")]
    assert sum(a["xp"] for a in att) == 4


def test_ac_sync_06d_bluff_only():
    e, att, o = _run(_entry(), [], True, T0 + 2 * DAY, source="bluff", key="6:u:c1:p1")
    assert o["attempt"]["xp"] == 4 and att[0]["source"] == "bluff"


def test_apply_challenge_rejects_unknown_source():
    with pytest.raises(ValueError):
        apply_challenge(_entry(), [], True, T0 + DAY, "chat", "x")
