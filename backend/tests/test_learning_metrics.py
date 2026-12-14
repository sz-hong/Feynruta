"""個人指標純函式（SPEC-EXP-LEARN §2、§3、§4.1、§4.5、§8）。

AC-EAI-13a、13b、13d-1、13f 的計算部分；AC-EXT-04a、04b、04d 的計算部分；§3.3 重疊矩陣。
事件以建構器產生，每筆都通過 validate_event（確保測試資料本身合乎 SPEC-EVENT）。"""
from __future__ import annotations

import pytest

from backend.learning.events import readable, validate_event
from backend.learning.metrics import (NEXT_TEMPLATES, OVERLAP, concept_score, lesson_candidates_from_events,
                                      metric_membership, next_step, personal_metrics, review_outcome)
from backend.tests.learning_builders import Visit, at, lab

VAR = {"var1": {"variant_kind": ["reverse", "numeric"]}, "var2": {"variant_kind": ["control"]}}


def _check(events):
    for e in events:
        validate_event(e)
    return events


def _null(m):
    return m["den"] == 0 and m["num"] == 0 and m["rate"] is None


# ---------------------------------------------------------------- AC-EAI-13a（純計算部分）

def _scenario_13a():
    jia, yi, bing, ding = Visit("jia", 1), Visit("yi", 2), Visit("bing", 3), Visit("ding", 4)
    # L1：甲獨立押 3 答錯；乙獨立押 2 答對；甲操作到正午揭曉
    jia.predicted(5, 1, "wrong", 3, settled=40, group_size=2, lab_n=1, stage_after="evidence")
    yi.predicted(6, 2, "ok", 2, settled=40, group_size=2, lab_n=1, stage_after="evidence")
    jia.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked",
            ready_at=at(30))
    yi.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked",
           ready_at=at(30))
    jia.evidence(50, 1, 1, "ok", "variant")
    jia.revised(70, 5, 1, "ok", item_id="var1", context_id="ctx2")
    yi.evidence(55, 2, 2, "ok", "done")
    # L2：丙先用提示卷再押 2 答對；丁選這輪先看
    bing.add("hint_used", 100, encounter_id="e1", covers_item_ids=["i1"])
    bing.predicted(105, 3, "ok", 2, assistance=["hint"], settled=130, group_size=2, lab_n=2)
    ding.add("skipped", 102, encounter_id="e1", lab_id=lab(2), group_size=2, skip_reason="chose_observe")
    ding.add("revealed", 130, encounter_id="e1", lab_id=lab(2), covers_item_ids=["i1"], revealed_as="observing")
    return {u.user: _check(u.events) for u in (jia, yi, bing, ding)}


def test_ac_eai_13a_jia():
    m = personal_metrics(_scenario_13a()["jia"], VAR)
    assert (m["first"]["num"], m["first"]["den"], m["first"]["rate"], m["first"]["partial"]) == (0, 1, 0.0, 0)
    assert _null(m["supported"])
    assert (m["repair"]["num"], m["repair"]["den"], m["repair"]["rate"], m["repair"]["unattempted"]) == (1, 1, 1.0, 0)
    assert (m["transfer"]["num"], m["transfer"]["den"], m["transfer"]["rate"]) == (1, 1, 1.0)
    sw = m["sure_wrong"]
    assert (sw["num"], sw["den"], sw["rate"]) == (1, 1, 1.0)
    assert sw["by_confidence"][3] == {"count": 1, "ok": 0, "partial": 0, "wrong": 1, "rate": 0.0,
                                      "calibration": -3.0}
    assert sw["by_confidence"][1]["rate"] is None and sw["by_confidence"][2]["rate"] is None
    assert len(lesson_candidates_from_events(_scenario_13a()["jia"])) == 1


def test_ac_eai_13a_yi_bing_ding():
    s = _scenario_13a()
    yi = personal_metrics(s["yi"], VAR)
    assert (yi["first"]["num"], yi["first"]["den"], yi["first"]["rate"]) == (1, 1, 1.0)
    assert all(_null(yi[k]) for k in ("supported", "repair", "transfer", "sure_wrong"))
    assert lesson_candidates_from_events(s["yi"]) == []
    bing = personal_metrics(s["bing"], VAR)
    assert _null(bing["first"])
    assert (bing["supported"]["num"], bing["supported"]["den"], bing["supported"]["rate"]) == (1, 1, 1.0)
    assert bing["supported"]["sources"] == {"hint": 1}
    assert all(_null(bing[k]) for k in ("repair", "transfer", "sure_wrong"))
    ding = personal_metrics(s["ding"], VAR)
    assert all(_null(ding[k]) for k in ("first", "supported", "repair", "transfer", "sure_wrong"))
    assert lesson_candidates_from_events(s["ding"]) == []


def test_ac_eai_13a_variant_adds_no_first_answer():
    m = metric_membership(_scenario_13a()["jia"], VAR)
    firsts = [eid for eid, ms in m.items() if "first" in ms or "supported" in ms]
    assert len(firsts) == 1


# ---------------------------------------------------------------- AC-EAI-13b

def _scenario_13b():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 3, item_id="A")
    v.answered(20, 2, "partial", 3, item_id="B", stage_after="variant", encounter_id="e1")
    v.answered(30, 3, "wrong", 2, item_id="C", repair_offered=True, encounter_id="e3")
    v.answered(40, 4, "ok", 1, item_id="F1", qtype="followup", encounter_id="e3")
    v.answered(41, 5, "wrong", 1, item_id="F2", qtype="followup", encounter_id="e3")
    return _check(v.events)


def test_ac_eai_13b():
    ev = _scenario_13b()
    m = personal_metrics(ev, VAR)
    assert (m["first"]["num"], m["first"]["den"], m["first"]["rate"], m["first"]["partial"]) == (1, 3, 0.33, 1)
    assert _null(m["supported"])
    assert (m["repair"]["num"], m["repair"]["den"], m["repair"]["rate"], m["repair"]["unattempted"]) == (0, 2, 0.0, 2)
    assert _null(m["transfer"])
    sw = m["sure_wrong"]
    assert (sw["num"], sw["den"], sw["rate"]) == (0, 2, 0.0)
    assert sw["by_confidence"][3] == {"count": 2, "ok": 1, "partial": 1, "wrong": 0, "rate": 0.5,
                                      "calibration": 0.0}
    assert sw["by_confidence"][2] == {"count": 1, "ok": 0, "partial": 0, "wrong": 1, "rate": 0.0,
                                      "calibration": -1.0}
    assert sw["by_confidence"][1]["rate"] is None and sw["by_confidence"][1]["count"] == 0
    assert concept_score(ev, "c1") == {"answered": 3, "score": 1.5, "rate": 0.5}
    lessons = lesson_candidates_from_events(ev)
    assert [(x["point_id"], x["source_event_id"].split(":")[1]) for x in lessons] == [("p1", "answered")]
    assert lessons[0]["created_at"] == at(30)


# ---------------------------------------------------------------- AC-EAI-13d-1

def test_ac_eai_13d_1_first_249_of_250_with_resend_and_legacy():
    """§8 寫「5 個日影委託（不同 item_id）」，但 SPEC-EVENT §4 的 is_first 以 item_id 跨場次判定，
    5 題只會有 5 筆首答；為驗證計數與四捨五入，這裡每筆首答用不同 item_id（見交付報告的規格衝突）。"""
    events = []
    n = 0
    for k in range(50):
        v = Visit("amy", k + 1, start=k * 10_000)
        for j in range(5):
            n += 1
            first_wrong = k == 0 and j == 0
            v.predicted(k * 10_000 + j * 60 + 10, n, "wrong" if first_wrong else "ok", 1 if first_wrong else 2,
                        item_id=f"it{n}")
        events += v.events
    events.append(dict(events[-1]))                       # 離線後以同一 event_id 重傳
    kept, skipped = readable(events)
    assert skipped == 0
    m = personal_metrics(kept, VAR)
    assert (m["first"]["num"], m["first"]["den"], m["first"]["rate"]) == (249, 250, 1.0)
    assert m["first"]["num"] / m["first"]["den"] == pytest.approx(0.996)
    assert sum(1 for e in kept if e["verb"] == "predicted") == 250


# ---------------------------------------------------------------- AC-EXT-04a／04b／04d

def _scenario_04a():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 2, item_id="op1")
    v.answered(20, 2, "wrong", 2, item_id="tx1")
    for i in range(3):
        v.add("manipulated", 30 + i, encounter_id="e1", lab_id=lab(1), control_id="sun", value_id=f"s{i}")
    v.add("observed", 40, encounter_id="e1", lab_id=lab(1), value_id="m1")
    other = Visit("amy", 2, start=500, pack_id="other-pack")
    other.predicted(510, 3, "ok", 2, item_id="op9")           # 另一主題包的同名重點
    return _check(v.events + other.events)


def test_ac_ext_04a_by_modality_and_pack_scope():
    m = personal_metrics(_scenario_04a(), VAR, pack_id="pk")
    f = m["first"]
    assert (f["num"], f["den"], f["rate"]) == (1, 2, 0.5)
    assert f["by_modality"]["operate"] == {"num": 1, "den": 1, "rate": 1.0}
    assert f["by_modality"]["text"] == {"num": 0, "den": 1, "rate": 0.0}


def test_ac_ext_04b_unsupported_events_do_not_change_metrics():
    ev = [e for e in _scenario_04a() if e["pack_id"] == "pk"]
    ok = next(e for e in ev if e["verb"] == "predicted")
    noisy = ev + [dict(ok), {**ok, "verb": "pondered", "event_id": "x:pondered"},
                  {**ok, "schema_version": 2, "event_id": "y:predicted:1"}]
    kept, skipped = readable(noisy)
    m = personal_metrics(kept, VAR)
    assert (m["first"]["num"], m["first"]["den"]) == (1, 2) and skipped == 2


def test_ac_ext_04d_ai_items_excluded():
    v = Visit("amy", 1)
    v.answered(10, 1, "wrong", 3, origin="ai", item_id="fog-ai-1", encounter_id="fog1")
    v.predicted(20, 2, "ok", 2, item_id="lab1")
    ev = _check(v.events)
    m = personal_metrics(ev, VAR)
    assert (m["first"]["num"], m["first"]["den"]) == (1, 1)
    assert (m["sure_wrong"]["num"], m["sure_wrong"]["den"], m["sure_wrong"]["rate"]) == (0, 0, None)
    assert lesson_candidates_from_events(ev) == []


# ---------------------------------------------------------------- §3.3 重疊矩陣

def test_overlap_matrix_constants():
    assert OVERLAP[("first", "supported")] == "exclusive"
    assert OVERLAP[("supported", "transfer")] == "exclusive"
    assert OVERLAP[("supported", "sure_wrong")] == "exclusive"
    assert OVERLAP[("first", "sure_wrong")] == "subset"
    assert OVERLAP[("repair", "transfer")] == "overlap"


def test_overlap_matrix_holds_on_fixtures():
    for ev in [*_scenario_13a().values(), _scenario_13b(), _scenario_04a()]:
        for eid, ms in metric_membership(ev, VAR).items():
            for (a, b), rel in OVERLAP.items():
                if rel == "exclusive":
                    assert not (a in ms and b in ms), (eid, a, b)
                if rel == "subset":
                    assert b not in ms or a in ms, (eid, a, b)


def test_repair_and_transfer_can_share_one_revised():
    ms = metric_membership(_scenario_13a()["jia"], VAR)
    revised = next(eid for eid in ms if ":revised:" in eid)
    original = next(eid for eid in ms if ":predicted:" in eid)
    assert "transfer" in ms[revised] and "repair" in ms[original]


# ---------------------------------------------------------------- 篩選（本人、主題包、概念、重點、期間）

def test_filters_by_concept_point_and_period():
    v = Visit("amy", 1)
    v.predicted(10, 1, "ok", 2, item_id="a", concept_id="c1", point_id="p1")
    v.predicted(20, 2, "wrong", 2, item_id="b", concept_id="c1", point_id="p2")
    v.predicted(30, 3, "ok", 2, item_id="c", concept_id="c2", point_id="p9")
    ev = _check(v.events)
    assert personal_metrics(ev, VAR, concept_id="c1")["first"]["den"] == 2
    assert personal_metrics(ev, VAR, concept_id="c1", point_id="p2")["first"]["num"] == 0
    assert personal_metrics(ev, VAR, since=at(15), until=at(25))["first"]["den"] == 1


# ---------------------------------------------------------------- §4.5 間隔複習：每個重點的第一筆獨立結果

def test_review_outcome_uses_first_independent_result_per_point():
    v = Visit("amy", 1)
    v.predicted(10, 1, "wrong", 2, item_id="a", point_id="p1")
    v.answered(20, 2, "ok", 2, item_id="b", point_id="p1")          # 錯後改對：不覆蓋
    v.predicted(30, 3, "ok", 2, item_id="c", point_id="p2")
    v.predicted(40, 4, "ok", 2, item_id="d", concept_id="c2", point_id="p5", assistance=["hint"])
    out = review_outcome(_check(v.events))
    assert out == {"c1": False}                                       # c2 沒有獨立首答：不更新


# ---------------------------------------------------------------- AC-EAI-13f 下一步

ORDER = ["p1", "p2", "p3", "p4", "p5"]


def _13f_base():
    v = Visit("amy", 1)
    v.predicted(10, 1, "wrong", 2, item_id="i1", point_id="p1")                 # p1 有到期錯題
    v.predicted(20, 2, "wrong", 3, item_id="i2", point_id="p2", context_id="cA")  # p2 sure_wrong
    v.predicted(30, 3, "ok", 2, item_id="i3", point_id="p3", assistance=["hint"])
    v.add("skipped", 40, encounter_id="e1", lab_id=lab(4), skip_reason="chose_observe", concept_id="c1",
          point_id="p4")
    v.add("revealed", 45, encounter_id="e1", lab_id=lab(4), covers_item_ids=["i4"], revealed_as="observing",
          concept_id="c1", point_id="p4", item_id="i4")
    v.predicted(50, 5, "ok", 2, item_id="i5", point_id="p5")
    return v


def test_ac_eai_13f_next_step_sequence():
    v = _13f_base()
    steps = [next_step(ORDER, _check(list(v.events)), due_points={"p1"})]
    # p1 完成 D1：錯題不再到期
    steps.append(next_step(ORDER, list(v.events), due_points=set()))
    # p2 變式答對（換情境、反推）
    v.revised(200, 6, 2, "ok", item_id="var1", point_id="p2", context_id="cB")
    steps.append(next_step(ORDER, list(v.events), due_points=set()))
    # p3 獨立答對（另一題）
    v.predicted(300, 7, "ok", 2, item_id="i3b", point_id="p3")
    steps.append(next_step(ORDER, list(v.events), due_points=set()))
    # p4 獨立答對
    v.predicted(400, 8, "ok", 2, item_id="i4b", point_id="p4")
    steps.append(next_step(ORDER, _check(list(v.events)), due_points=set(), items=VAR))
    got = [(s["template_id"], s["point_id"]) for s in steps[:4]] + [(steps[4]["template_id"], steps[4]["point_id"])]
    assert got == [("next.lesson_due", "p1"), ("next.sure_wrong", "p2"), ("next.supported", "p3"),
                   ("next.try_yourself", "p4"), ("next.transfer", "p3")]


def test_next_step_none_when_nothing_applies_and_templates_are_neutral():
    assert next_step(ORDER, [], due_points=set()) is None
    for text in NEXT_TEMPLATES.values():
        assert "不會" not in text and "太慢" not in text
    assert set(NEXT_TEMPLATES) == {"next.lesson_due", "next.sure_wrong", "next.supported", "next.try_yourself",
                                   "next.transfer"}
