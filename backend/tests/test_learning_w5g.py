"""W5 G08／G11 的學習端（SPEC-EVENT §3「作答方式」、SPEC-EXP-LEARN §7.8；G08 contract §A.3、§G.1、§G.3、§G.5；
ADR-0002 §7；w4-rulings §8）。

1. 組句 answer_kind = compose、modality = operate：只算操作推理，不算講解、不進講解類掌握。
2. unanswered {skipped, timeout, disconnected} + mode_open_ms：不是答錯，不進任何分母、錯題、校準、掌握；三種分列。
3. boss_material_shortage、typing_free {ok, gaps} 進報告資料。
4. input_mode text|voice：講解依輸入方式分列，兩者都與操作分開；舊事件讀為 text。
5. 迷霧怪追問只記追問，不是遭遇的第二次結算。
舊事件折算結果不變：固定樣本與 c5cfcc3 產生的 golden 相同。"""
from __future__ import annotations

import json
import pathlib

import pytest

from backend.learning.analysis import build_analysis
from backend.learning.events import EventError, event_to_row, readable, row_to_event, validate_event
from backend.learning.metrics import (boss_round_report, lesson_candidates_from_events, metric_membership,
                                      personal_metrics, review_outcome)
from backend.learning.stats import build_stats, report_tallies
from backend.tests.learning_builders import Visit
from backend.tests.learning_w5g_samples import ITEMS, old_samples, outputs

GOLDEN = pathlib.Path(__file__).parent / "data" / "learning_w5g_golden.json"


def _boss(v: Visit, t, n, verdict, kind, confidence=2, **kw):
    """關主「講」回合的結算（path = boss、qtype = talk）。"""
    modality = "operate" if kind == "compose" else "text"
    e = v.answered(t, n, verdict, confidence, encounter_id="boss1", judge="auto", **kw)
    e.update(path="boss", modality=modality, answer_kind=kind)
    if kind == "compose":
        e["choice_ids"] = ["ev2", "ev1", "ev3"]
    return e


def _unanswered(v: Visit, t, reason, ms=None, **kw):
    extra = {"mode_open_ms": ms} if ms is not None else {}
    return v.add("unanswered", t, encounter_id="boss1", round=kw.pop("round", 2), unanswered_reason=reason,
                 **extra, **kw)


# ---------------------------------------------------------------- 舊事件不變

def test_old_events_fold_to_the_same_results_as_before():
    events = old_samples()
    for e in events:
        validate_event(e)
    assert outputs(events) == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_old_rows_roundtrip_unchanged():
    for e in old_samples():
        assert row_to_event(json.loads(json.dumps(event_to_row(e)))) == validate_event(e)


# ---------------------------------------------------------------- 寫入端驗證

def test_new_shapes_validate_and_roundtrip():
    v = Visit("amy", 1)
    evs = [_boss(v, 5, 1, "ok", "compose", item_id="ib1"), _boss(v, 9, 2, "partial", "explain", item_id="ib2"),
           _unanswered(v, 12, "timeout", ms=30000), _unanswered(v, 13, "skipped", ms=1200, round=3),
           _unanswered(v, 14, "disconnected"),
           v.add("boss_material_shortage", 15, encounter_id="boss1", round=5),
           v.add("followup_offered", 16, encounter_id="m1", concept_id="c1", point_id="", asker="monster",
                 followup_kind="counterexample", followup_outcome="skipped")]
    voice = v.answered(20, 3, "ok", 2, item_id="i9")
    voice["input_mode"] = "voice"
    evs.append(voice)
    for e in evs:
        back = row_to_event(json.loads(json.dumps(event_to_row(e))))
        assert back == validate_event(e)
    assert readable(v.events)[1] == 0


@pytest.mark.parametrize("patch", [
    {"answer_kind": "compose", "modality": "text"},           # 組句必須 operate
    {"answer_kind": "explain", "modality": "operate"},        # 講解必須 text
    {"answer_kind": "compose", "qtype": "retell"},            # 組句只在 talk
    {"answer_kind": "compose", "modality": "operate", "input_mode": "voice"},
    {"answer_kind": "dance"},
    {"input_mode": "voice", "modality": "operate"},           # 輸入方式只在 text
    {"input_mode": "sign"},
    {"path": "arena"},
])
def test_answer_mode_rules(patch):
    v = Visit("amy", 1)
    e = v.answered(5, 1, "ok", 2)
    e.update(patch)
    with pytest.raises(EventError):
        validate_event(e)


@pytest.mark.parametrize("patch", [
    {"unanswered_reason": "bored"}, {"unanswered_reason": None}, {"mode_open_ms": -1}, {"round": 100},
    {"verdict": "wrong"}, {"encounter_id": None},
])
def test_unanswered_rules(patch):
    v = Visit("amy", 1)
    e = _unanswered(v, 5, "timeout", ms=10)
    e.update(patch)
    e = {k: x for k, x in e.items() if x is not None}
    with pytest.raises(EventError):
        validate_event(e)


def test_new_fields_not_allowed_on_other_verbs():
    v = Visit("amy", 1)
    for verb_e, f, val in [(v.predicted(5, 1, "ok", 2), "answer_kind", "compose"),
                           (v.predicted(6, 2, "ok", 2), "input_mode", "text"),
                           (v.add("encounter_left", 7, encounter_id="e1", left_reason="close"), "unanswered_reason",
                            "timeout"),
                           (v.add("encounter_left", 8, encounter_id="e1", left_reason="close"), "round", 1)]:
        verb_e[f] = val
        with pytest.raises(EventError):
            validate_event(verb_e)


# ---------------------------------------------------------------- 1. 組句是操作推理

def test_compose_counts_as_operation_not_explanation():
    v = Visit("amy", 1)
    _boss(v, 5, 1, "ok", "compose", item_id="ib1")
    m = personal_metrics(v.events)
    assert m["first"]["by_modality"]["operate"] == {"num": 1, "den": 1, "rate": 1.0}
    assert m["first"]["by_modality"]["text"]["den"] == 0
    r = boss_round_report(v.events)
    assert r["compose"] == {"answered": 1, "ok": 1, "partial": 0, "wrong": 0}
    assert r["explain"]["text"]["answered"] == 0 and r["explain"]["voice"]["answered"] == 0


def test_compose_visit_rows_never_raise_the_talk_axis():
    rows = [{"qtype": "talk", "concept_id": "c1", "verdict": "ok", "answer_kind": "compose"},
            {"qtype": "talk", "concept_id": "c1", "verdict": "ok", "answer_kind": "explain"}]
    st = build_stats(rows)
    assert st["by_qtype"]["talk"] == {"answered": 1, "ok": 1, "partial": 0, "wrong": 0}
    assert st["by_concept"]["c1"]["answered"] == 2          # 概念仍記操作推理
    t = report_tallies({"summary_version": 1, "stats": st})
    assert t["skills"]["talk"] == (1, 1.0)


# ---------------------------------------------------------------- 2. 未作答

def test_unanswered_is_not_wrong_and_enters_no_metric():
    base = Visit("amy", 1)
    base.predicted(5, 1, "ok", 3)
    with_un = Visit("amy", 1)
    with_un.predicted(5, 1, "ok", 3)
    for i, reason in enumerate(("skipped", "timeout", "disconnected")):
        _unanswered(with_un, 10 + i, reason, ms=1000 * (i + 1), concept_id="c1", point_id="p1", item_id="ib9")
    assert personal_metrics(with_un.events) == personal_metrics(base.events)
    assert review_outcome(with_un.events) == review_outcome(base.events)
    assert lesson_candidates_from_events(with_un.events) == []
    assert metric_membership(with_un.events) == metric_membership(base.events)
    a = build_analysis(with_un.events, point_order={"c1": ["p1"]})
    assert a == build_analysis(base.events, point_order={"c1": ["p1"]})


def test_unanswered_visit_rows_are_not_counted_wrong():
    st = build_stats([{"qtype": "talk", "concept_id": "c1", "unanswered_reason": "timeout"},
                      {"qtype": "talk", "concept_id": "c1", "verdict": "wrong"}])
    assert st["by_qtype"]["talk"] == {"answered": 1, "ok": 0, "partial": 0, "wrong": 1}
    assert st["by_concept"]["c1"]["answered"] == 1


def test_unanswered_reasons_reported_separately_with_open_time():
    v = Visit("amy", 1)
    _unanswered(v, 10, "timeout", ms=30000)
    _unanswered(v, 11, "timeout", ms=29000, round=3)
    _unanswered(v, 12, "skipped", ms=800, round=4)
    _unanswered(v, 13, "disconnected", round=5)
    r = boss_round_report(v.events)["unanswered"]
    assert r["skipped"] == {"n": 1, "mode_open_ms": {"n": 1, "median": 800.0, "p90": 800.0}}
    assert r["timeout"]["n"] == 2 and r["timeout"]["mode_open_ms"]["n"] == 2
    assert r["disconnected"] == {"n": 1, "mode_open_ms": {"n": 0, "median": None, "p90": None}}


# ---------------------------------------------------------------- 3. 關主缺題與免打字

def test_material_shortage_and_typing_free_in_report():
    v = Visit("amy", 1)
    v.add("boss_material_shortage", 15, encounter_id="boss1", round=5)
    tf = {"ok": False, "gaps": [{"zone": 2, "reason": "zone_nontext_short", "scope": "seed"},
                                {"zone": -1, "reason": "boss_talk_needs_text", "scope": "pack"}],
          "teacher_notes": ["本局不支援全程免打字", "第 2 區…", "山頂關主…"]}            # backend-core a50b2a6 的形狀
    r = boss_round_report(v.events, typing_free=tf)
    assert r["material_shortage"] == {"n": 1, "encounters": ["boss1"]}
    assert r["typing_free"] == tf
    assert boss_round_report([])["typing_free"] is None      # 未提供 = 未知，不當作支援


@pytest.mark.parametrize("bad", [{"ok": "yes", "gaps": []}, {"ok": True}, {"ok": False, "gaps": [{"zone": 1}]},
                                 {"ok": False, "gaps": [{"zone": 1, "reason": "x", "scope": "island"}]},
                                 {"ok": True, "gaps": [], "extra": 1}, {"ok": True, "gaps": [], "teacher_notes": [1]}])
def test_typing_free_shape_is_checked(bad):
    with pytest.raises(ValueError):
        boss_round_report([], typing_free=bad)


# ---------------------------------------------------------------- 4. 語音與打字分列

def test_voice_and_typed_explanations_reported_separately_old_events_count_as_text():
    v = Visit("amy", 1)
    v.answered(5, 1, "ok", 2, item_id="i1")                          # 舊：沒有 input_mode
    t = v.answered(6, 2, "wrong", 2, item_id="i2")
    t["input_mode"] = "text"
    vo = v.answered(7, 3, "partial", 2, item_id="i3")
    vo["input_mode"] = "voice"
    v.answered(8, 4, "ok", 2, item_id="i4", qtype="followup")         # 反問不算講解
    _boss(v, 9, 5, "ok", "compose", item_id="ib1")
    v.predicted(10, 6, "ok", 2, item_id="i6")
    r = boss_round_report(v.events)
    assert r["explain"]["text"] == {"answered": 2, "ok": 1, "partial": 0, "wrong": 1}
    assert r["explain"]["voice"] == {"answered": 1, "ok": 0, "partial": 1, "wrong": 0}
    assert r["compose"]["answered"] == 1
    m = personal_metrics(v.events)                                   # 判定與指標不因輸入方式改變
    assert m["first"]["by_modality"]["text"]["den"] == 3
    assert m["first"]["by_modality"]["operate"]["den"] == 2


# ---------------------------------------------------------------- 5. 迷霧怪追問

def test_monster_followup_is_not_a_second_settlement():
    v = Visit("amy", 1)
    v.predicted(5, 1, "wrong", 2, item_id="i1")
    before = personal_metrics(v.events)
    v.add("followup_offered", 9, encounter_id="m1", concept_id="c1", point_id="", asker="monster",
          followup_kind="counterexample", followup_outcome="answered")
    v.answered(10, 2, "ok", 2, item_id="i1", qtype="followup", encounter_id="m1")
    for e in v.events:
        validate_event(e)
    assert personal_metrics(v.events) == before
    alone = Visit("ben", 2)
    alone.add("followup_offered", 9, encounter_id="m1", concept_id="c1", point_id="", asker="monster",
              followup_kind="counterexample", followup_outcome="answered")
    alone.answered(10, 2, "ok", 2, item_id="m-item", qtype="followup", encounter_id="m1")
    m = personal_metrics(alone.events)
    assert m["first"]["den"] == 0                                    # 追問不會變成首答
    assert boss_round_report(alone.events)["explain"]["text"]["answered"] == 0


def test_items_fixture_still_shared():
    assert ITEMS["probe1"]["probe"] is True


# ---------------------------------------------------------------- 迷霧怪追問：point_id 為空字串（協調者裁定）

def _monster(v: Visit, t, outcome="answered", **kw):
    base = dict(encounter_id="m1", concept_id="c1", point_id="", asker="monster", followup_kind="counterexample",
                followup_outcome=outcome)
    base.update(kw)
    return v.add("followup_offered", t, **base)


def test_monster_followup_with_empty_point_validates_and_roundtrips():
    v = Visit("amy", 1)
    e = _monster(v, 5)
    assert validate_event(e)["point_id"] == ""
    assert row_to_event(json.loads(json.dumps(event_to_row(e)))) == validate_event(e)


@pytest.mark.parametrize("patch", [
    {"concept_id": None},                         # 怪物追問一定要有概念
    {"point_id": "p1"},                           # 迷霧段落沒有重點：不得對應到編出來的重點
    {"point_id": None},
    {"asker": "villager"},                        # 其他提問者仍要真正的 point_id
    {"asker": "apprentice"},
])
def test_monster_empty_point_rules(patch):
    v = Visit("amy", 1)
    e = _monster(v, 5)
    e.update(patch)
    e = {k: x for k, x in e.items() if x is not None}
    with pytest.raises(EventError):
        validate_event(e)


def test_empty_point_only_for_monster_followups():
    v = Visit("amy", 1)
    for e in (v.answered(5, 1, "ok", 2, point_id=""),
              v.add("taught", 6, concept_id="c1", point_id="", state_from="unlearned", state_to="practicing")):
        with pytest.raises(EventError):
            validate_event(e)


def test_monster_followups_counted_but_fold_into_no_point():
    from backend.learning.director import build_director_view
    from backend.learning.metrics import next_step
    base = Visit("amy", 1)
    base.predicted(5, 1, "wrong", 3)
    base.answered(8, 2, "ok", 2, item_id="i2", point_id="p2")
    mon = Visit("amy", 1)
    mon.predicted(5, 1, "wrong", 3)
    mon.answered(8, 2, "ok", 2, item_id="i2", point_id="p2")
    for i, out in enumerate(("skipped", "skipped", "answered", "left")):
        _monster(mon, 10 + i, out)
    for e in mon.events:
        validate_event(e)
    po = {"c1": ["p1", "p2"]}
    assert personal_metrics(mon.events) == personal_metrics(base.events)
    assert review_outcome(mon.events) == review_outcome(base.events)
    assert lesson_candidates_from_events(mon.events) == lesson_candidates_from_events(base.events)
    a = build_analysis(mon.events, point_order=po, due_points={("c1", "p1")})
    assert a == build_analysis(base.events, point_order=po, due_points={("c1", "p1")})
    assert "" not in set(_all_point_ids(a))
    assert next_step(["p1", "p2"], mon.events, due_points=set()) == next_step(["p1", "p2"], base.events,
                                                                             due_points=set())
    dv = build_director_view(mon.events, pack_id="pk", concept_id="c1", point_order=["p1", "p2"])
    assert dv == build_director_view(base.events, pack_id="pk", concept_id="c1", point_order=["p1", "p2"])
    r = boss_round_report(mon.events)
    assert r["monster_followups"] == {"answered": 1, "skipped": 2, "left": 1}


def _all_point_ids(obj):
    if isinstance(obj, dict):
        for k, x in obj.items():
            if k == "point_id":
                yield x
            yield from _all_point_ids(x)
    elif isinstance(obj, list):
        for x in obj:
            yield from _all_point_ids(x)


def test_no_phantom_point_anywhere_in_analysis():
    v = Visit("amy", 1)
    _monster(v, 3)
    v.predicted(5, 1, "ok", 2)
    a = build_analysis(v.events, point_order={"c1": ["p1"]})
    assert "" not in set(_all_point_ids(a))
