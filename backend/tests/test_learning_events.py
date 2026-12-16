"""學習事件模型與衍生旗標（SPEC-EVENT §2–§5；SPEC-EXP-SYNC §1 event_id）。

AC-EXT-04b（讀取端略過未知動詞與新主版本）、AC-EXT-04c（assistance 的計算部分）、
SPEC-EVENT §4 的 seen_before／independent／is_first／is_transfer（含 PM Q3）／ai_item。"""
from __future__ import annotations

import pytest

from backend.learning.events import (EventError, assistance_at, derive_flags, make_event_id,
                                     normalize_assistance, readable, validate_event)
from backend.tests.learning_builders import Visit, at, att, lab, vid


# ---------------------------------------------------------------- event_id（SPEC-EXP-SYNC §1）

def test_event_id_formats():
    a, v, lb = att(1), vid(1), lab(1)
    assert make_event_id("predicted", attempt_id=a) == f"{a}:predicted:1"
    assert make_event_id("provided_evidence", attempt_id=a, seq=3) == f"{a}:provided_evidence:3"
    assert make_event_id("visit_started", visit_id=v) == f"{v}:visit_started"
    assert make_event_id("gate_reached", visit_id=v, zone=2) == f"{v}:gate_reached:2"
    assert make_event_id("revealed", lab_id=lb) == f"{lb}:revealed"
    assert make_event_id("encounter_entered", visit_id=v, seq=12) == f"{v}:encounter_entered:12"
    assert len(make_event_id("encounter_entered", visit_id=v, seq=999999)) <= 64


def test_event_id_rejects_missing_keys_and_long_seq():
    with pytest.raises(EventError):
        make_event_id("predicted", visit_id=vid(1))
    with pytest.raises(EventError):
        make_event_id("hint_used", visit_id=vid(1), seq=1_000_000)
    with pytest.raises(EventError):
        make_event_id("teleported", visit_id=vid(1))


# ---------------------------------------------------------------- 欄位驗證（SPEC-EVENT §2、§3）

def _valid_predicted():
    v = Visit("amy", 1)
    return v.predicted(10, 1, "ok", 3, assistance=["peer", "hint", "hint"])


def test_valid_settlement_event_normalizes_assistance():
    e = validate_event(_valid_predicted())
    assert e["assistance"] == ["hint", "peer"]          # 去重後排序


def test_normalize_assistance_rejects_unknown_tags():
    assert normalize_assistance(["reveal", "answer", "reveal"]) == ["answer", "reveal"]
    for bad in (["voice"], ["chat"]):                  # apprentice 自 W4 起接受（裁定 X-5）
        with pytest.raises(EventError):
            normalize_assistance(bad)


@pytest.mark.parametrize("field,value", [
    ("confidence", 4), ("verdict", "half"), ("judge", "teacher"), ("modality", "voice"), ("path", "lab"),
    ("qtype", "fog"), ("origin", "web"), ("group_size", 5), ("t_ms", -1), ("schema_version", 2),
    ("occurred_at", "2026-01-01T00:00:00Z"), ("strategy_id", "s1"), ("stage", "thinking"),
    ("choice_ids", ["a", "b"]),          # 預測只有 1 個選項
])
def test_invalid_field_values_rejected(field, value):
    e = _valid_predicted()
    e[field] = value
    with pytest.raises(EventError):
        validate_event(e)


@pytest.mark.parametrize("field", ["settled_at", "attempt_id", "root_id", "confidence", "verdict", "assistance",
                                   "judge", "item_id", "context_id", "origin", "point_id", "path", "model"])
def test_settlement_required_fields(field):
    e = _valid_predicted()
    e.pop(field)
    with pytest.raises(EventError):
        validate_event(e)


def test_extra_fields_forbidden_and_verb_specific_fields_scoped():
    e = _valid_predicted()
    e["answer_text"] = "影子變短"                       # 自由文字不進事件
    with pytest.raises(EventError):
        validate_event(e)
    e = _valid_predicted()
    e["skip_reason"] = "chose_observe"                 # 不屬於 predicted
    with pytest.raises(EventError):
        validate_event(e)


def test_event_id_must_match_keys():
    e = _valid_predicted()
    e["event_id"] = f"{att(9)}:predicted:1"
    with pytest.raises(EventError):
        validate_event(e)


def test_id_formats_strict():
    e = _valid_predicted()
    e["visit_id"] = "v_1"
    with pytest.raises(EventError):
        validate_event(e)
    validate_event(e, strict_ids=False)                # 測試注入的 id_factory（AC-SYNC-01）


def test_non_settlement_events_have_no_verdict():
    v = Visit("amy", 1)
    e = v.add("hint_used", 5, encounter_id="e1", covers_item_ids=["i1"], verdict="ok")
    with pytest.raises(EventError):
        validate_event(e)


def test_p1_verbs_rejected_in_p0():
    v = Visit("amy", 1)
    e = v.add("taught", 5, event_id=f"{v.visit_id}:taught:1")
    with pytest.raises(EventError):
        validate_event(e)


@pytest.mark.parametrize("verb,kw", [
    ("visit_started", {}),                                           # 已由建構器寫好
    ("visit_ended", {"end_reason": "grace_expired"}),
    ("first_action", {"action_kind": "lab_submit"}),
    ("first_zone_submit", {"zone": 1}),
    ("gate_reached", {"zone": 1}),
    ("encounter_entered", {"encounter_id": "e1", "path": "solo_lab", "resume": False}),
    ("encounter_left", {"encounter_id": "e1", "left_reason": "disconnect"}),
    ("hint_used", {"encounter_id": "e1", "covers_item_ids": ["i1"]}),
    ("answer_seen", {"encounter_id": "e1", "covers_item_ids": ["i1"], "answer_kind": "correction"}),
    ("peer_result_seen", {"encounter_id": "e1", "covers_item_ids": ["i1"]}),
    ("revealed", {"encounter_id": "e1", "lab_id": lab(1), "covers_item_ids": ["i1"], "revealed_as": "observing",
                  "ready_at": at(30)}),
    ("skipped", {"encounter_id": "e1", "lab_id": lab(1), "skip_reason": "restart_closed"}),
    ("probe_offered", {"encounter_id": "e1", "item_id": "probe1", "probe_outcome": "skipped"}),
    ("manipulated", {"encounter_id": "e1", "lab_id": lab(1), "control_id": "sun", "value_id": "noon"}),
    ("observed", {"encounter_id": "e1", "lab_id": lab(1), "value_id": "m1"}),
])
def test_each_p0_verb_validates(verb, kw):
    v = Visit("amy", 1)
    e = v.events[0] if verb == "visit_started" else v.add(verb, 5, **kw)
    assert validate_event(e)["verb"] == verb


def test_skipped_restart_closed_carries_no_choice_or_confidence():
    v = Visit("amy", 1)
    e = v.add("skipped", 5, encounter_id="e1", lab_id=lab(1), skip_reason="restart_closed", confidence=2)
    with pytest.raises(EventError):
        validate_event(e)


# ---------------------------------------------------------------- 讀取端（SPEC-EVENT §1 版本、§5）AC-EXT-04b

def test_ac_ext_04b_readable_skips_unknown_and_dedupes():
    v = Visit("amy", 1)
    ok = v.predicted(10, 1, "ok", 2)
    v.answered(20, 2, "wrong", 2)
    events = list(v.events) + [dict(ok)]                       # 重送同 event_id
    events.append({**ok, "verb": "pondered", "event_id": "x:pondered"})
    events.append({**ok, "schema_version": 2, "event_id": f"{att(7)}:predicted:1", "attempt_id": att(7)})
    kept, skipped = readable(events)
    assert skipped == 2
    assert len([e for e in kept if e["verb"] in ("predicted", "answered")]) == 2


# ---------------------------------------------------------------- assistance 的計算（AC-EXT-04c 純計算部分）

def test_ac_ext_04c_assistance_from_exposures_before_lock():
    jia = Visit("jia", 1)
    jia.add("hint_used", 3, encounter_id="e1", covers_item_ids=["i1"])
    assert assistance_at(jia.events, "i1", at(4)) == ["hint"]
    yi = Visit("yi", 2)
    yi.add("peer_result_seen", 9, encounter_id="e1", covers_item_ids=["i1"])   # 鎖定（第 5 秒）之後
    assert assistance_at(yi.events, "i1", at(5)) == []
    other = Visit("bo", 3)
    other.add("answer_seen", 1, encounter_id="e1", covers_item_ids=["i2"], answer_kind="answer_card")
    other.add("revealed", 2, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked")
    assert assistance_at(other.events, "i1", at(5)) == ["reveal"]


# ---------------------------------------------------------------- 衍生旗標（SPEC-EVENT §4）

def _flags(events, items=None):
    return {e["event_id"]: e["flags"] for e in derive_flags(events, items or {})}


def test_independent_and_is_first():
    v = Visit("amy", 1)
    a = v.predicted(10, 1, "wrong", 3)
    b = v.predicted(50, 2, "ok", 2, assistance=["hint"], item_id="i2")
    c = v.answered(60, 3, "ok", 2)                      # 同一 item 的第二次：不是首答
    f = _flags(v.events)
    assert f[a["event_id"]]["is_first"] and f[a["event_id"]]["independent"]
    assert f[b["event_id"]]["is_first"] and not f[b["event_id"]]["independent"]
    assert not f[c["event_id"]]["is_first"]


def test_is_first_ties_broken_by_settlement_then_verb_not_event_id():
    """R-1：同一時刻不再依 event_id（隨機 uuid）；先比 settled_at、t_ms、動詞順序。"""
    v = Visit("amy", 1)
    a = v.predicted(10, 5, "ok", 2)          # att_…05 的 event_id 排在 att_…04 之後
    b = v.answered(10, 4, "wrong", 2)
    f = _flags(v.events)
    assert f[a["event_id"]]["is_first"] and not f[b["event_id"]]["is_first"]
    a["settled_at"] = "2026-01-01T00:00:12.000Z"            # a 比 b 晚結算 → b 是首答
    f = _flags(v.events)
    assert f[b["event_id"]]["is_first"] and not f[a["event_id"]]["is_first"]


def test_seen_before_from_earlier_visit_settlement_or_exposure():
    v1 = Visit("amy", 1, start=0)
    v1.add("answer_seen", 5, encounter_id="e1", covers_item_ids=["i9"], answer_kind="answer_card")
    v1.answered(10, 1, "wrong", 1, item_id="i8")
    v2 = Visit("amy", 2, start=1000)
    x = v2.predicted(1010, 2, "ok", 2, item_id="i9")
    y = v2.answered(1020, 3, "ok", 2, item_id="i8")
    v3 = Visit("amy", 3, start=2000)
    z = v3.answered(2010, 4, "ok", 2, item_id="i7")
    f = _flags(v1.events + v2.events + v3.events)
    assert f[x["event_id"]]["seen_before"] and not f[x["event_id"]]["independent"]
    assert f[y["event_id"]]["seen_before"] and not f[y["event_id"]]["is_first"]
    assert not f[z["event_id"]]["seen_before"] and f[z["event_id"]]["independent"]


def test_same_visit_exposure_is_not_seen_before():
    v = Visit("amy", 1)
    v.add("answer_seen", 5, encounter_id="e1", covers_item_ids=["i1"], answer_kind="correction")
    a = v.predicted(10, 1, "ok", 2)            # 本趟的協助由 assistance 記，不是 seen_before
    assert not _flags(v.events)[a["event_id"]]["seen_before"]


def test_is_transfer_requires_reverse_or_control_pm_q3():
    items = {"var_r": {"variant_kind": ["reverse", "numeric"]}, "var_n": {"variant_kind": ["numeric"]},
             "var_c": {"variant_kind": ["control"]}}
    v = Visit("amy", 1)
    v.predicted(10, 1, "wrong", 3, context_id="ctxA")
    r = v.revised(40, 2, 1, "ok", item_id="var_r", context_id="ctxB")
    n = v.revised(50, 3, 1, "ok", item_id="var_n", context_id="ctxC")
    c = v.revised(60, 4, 1, "ok", item_id="var_c", context_id="ctxB")          # 同一 (point, context) 第二次
    f = _flags(v.events, items)
    assert f[r["event_id"]]["is_transfer"]
    assert not f[n["event_id"]]["is_transfer"]
    assert not f[c["event_id"]]["is_transfer"]


def test_is_transfer_false_for_activity_prediction_and_same_context():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 3, context_id="ctxA")
    p = v.predicted(40, 2, "ok", 3, item_id="i2", context_id="ctxB")   # 活動本身的預測題沒有 variant_kind
    s = v.revised(50, 3, 1, "ok", item_id="var_r", context_id="ctxA")   # 只換外觀：context 相同
    f = _flags(v.events, {"var_r": {"variant_kind": ["reverse"]}})
    assert not f[p["event_id"]]["is_transfer"] and not f[s["event_id"]]["is_transfer"]


def test_is_transfer_requires_independent_and_reports_assisted():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 3, context_id="ctxA")
    r = v.revised(40, 2, 1, "ok", assistance=["hint"], item_id="var_r", context_id="ctxB")
    f = _flags(v.events, {"var_r": {"variant_kind": ["reverse"]}})
    assert not f[r["event_id"]]["is_transfer"] and f[r["event_id"]]["transfer_assisted"]


def test_ai_item_flag_and_excluded_from_first_and_transfer_history():
    v = Visit("amy", 1)
    a = v.answered(10, 1, "wrong", 3, origin="ai", item_id="fog-ai-1", context_id="ctxZ")
    r = v.revised(40, 2, 1, "ok", item_id="var_r", context_id="ctxB")
    f = _flags(v.events, {"var_r": {"variant_kind": ["reverse"]}})
    assert f[a["event_id"]]["ai_item"]
    assert not f[r["event_id"]]["is_transfer"]        # AI 段落不構成「更早的其他情境」


# ---------------------------------------------------------------- 技術主管裁定（eai-delivery-plan §5）

def test_probe_offered_event_id_uses_visit_seq():
    """SPEC-EXP-SYNC §1：probe_offered 為 {visit_id}:probe_offered:{seq}。"""
    v = vid(1)
    assert make_event_id("probe_offered", visit_id=v, seq=3) == f"{v}:probe_offered:3"
    e = Visit("amy", 1).add("probe_offered", 5, encounter_id="e1", item_id="probe1",
                             event_id=f"{v}:probe_offered:probe1")
    with pytest.raises(EventError):
        validate_event(e)


@pytest.mark.parametrize("kind", ["villager", "monster", "cliff", "flower", "chest", "boss", "lab_control",
                                  "lab_submit"])
def test_first_action_kind_enum(kind):
    """SPEC-EVENT §3：first_action 的 detail 只存 action_kind（列舉）。"""
    assert validate_event(Visit("amy", 1).add("first_action", 5, action_kind=kind))["action_kind"] == kind


def test_first_action_kind_rejects_unknown():
    with pytest.raises(EventError):
        validate_event(Visit("amy", 1).add("first_action", 5, action_kind="teleport"))
