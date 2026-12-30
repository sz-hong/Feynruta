"""導演（SPEC-EXP-AI §3.4；SPEC-STRATEGY §2；W4 裁定 1–4、8、9）：純函式。

AC-EAI-08 的規則部分（優先序、退回下一步、不改世界、同輸入重現）、AC-EXT-03a 的規則部分
（登錄只支援排序的新策略：有相容題才選、否則依序回退；不動亂數）。閒置提醒屬 lab-engine 與 client。"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass

import pytest

from backend.learning.director import (INTENT_ROWS, REASON_TEMPLATES, DirectorView, Option, build_director_view,
                                       direct, suggested_fields)
from backend.learning.events import validate_event
from backend.tests.learning_builders import Visit, lab

PO = ["p1", "p2"]


@dataclass(frozen=True)
class Spec:
    intents: frozenset
    typing: bool = False


REG = {
    "probe": Spec(frozenset({"counterexample", "next.sure_wrong"}), typing=True),
    "inquiry": Spec(frozenset({"scaffold", "no_typing", "next.supported", "next.try_yourself"})),
    "retrieval": Spec(frozenset({"vary_context", "next.transfer"}), typing=True),
    "spaced": Spec(frozenset({"next.lesson_due"})),
}
ORDER = ["inquiry", "probe", "retrieval", "spaced"]
OPTS = [Option("e-probe", "c1", ("p1",), ("probe",)), Option("e-lab", "c1", ("p1", "p2"), ("inquiry",)),
        Option("e-far", "c1", ("p2",), ("retrieval",)), Option("e-other", "c2", ("p1",), ("probe", "inquiry"))]


def view(events, due=()):
    return build_director_view(events, pack_id="pk", concept_id="c1", point_order=PO, due_points=set(due))


def run(events, options=OPTS, trigger="encounter_done", due=(), reg=REG, order=ORDER, seed="v:1"):
    return direct(view(events, due), trigger=trigger, options=options, strategies=reg, strategy_order=order,
                  seed=seed)


def fup(v, t, outcome, point="p1"):
    return v.add("followup_offered", t, encounter_id="e2", concept_id="c1", point_id=point, asker="villager",
                 followup_kind="original", followup_outcome=outcome)


def sure_wrong_and_two_skips():
    v = Visit("jia", 1)
    v.predicted(5, 1, "wrong", 3, item_id="i1")                    # 獨立、信心 3 答錯
    fup(v, 10, "skipped")
    fup(v, 12, "skipped")
    return v


# ---------------------------------------------------------------- AC-EAI-08：優先序

def test_ac_eai_08_sure_wrong_beats_two_skips():
    s = run(sure_wrong_and_two_skips().events)
    assert (s.intent, s.strategy_id, s.option_id, s.point_id, s.reason_key) == (
        "counterexample", "probe", "e-probe", "p1", "director.sure_wrong")
    assert s.basis == (sure_wrong_and_two_skips().events[1]["event_id"],)


def test_row_2_two_not_fully_right():
    v = Visit("jia", 1)
    v.answered(5, 1, "partial", 2, item_id="t1", assistance=["hint"])   # 受助也算正式首答（裁定 4）
    v.predicted(9, 2, "wrong", 2, item_id="i2", point_id="p2")
    s = run(v.events)
    assert (s.intent, s.strategy_id, s.option_id, s.point_id) == ("scaffold", "inquiry", "e-lab", "p2")
    assert s.basis == tuple(e["event_id"] for e in v.events[1:])


def test_row_3_two_explicit_skips_prefers_no_typing():
    v = Visit("jia", 1)
    fup(v, 1, "skipped")
    fup(v, 2, "skipped")
    s = run(v.events)
    assert (s.intent, s.strategy_id, s.option_id, s.reason_key) == ("no_typing", "inquiry", "e-lab",
                                                                    "director.two_skips")


def test_row_3_leaving_is_not_a_skip():
    """裁定 3：只有明確跳過算略過；離開不算，也會打斷「連續」。"""
    v = Visit("jia", 1)
    fup(v, 1, "skipped")
    fup(v, 2, "left")
    assert run(v.events) is None
    fup(v, 3, "skipped")
    assert run(v.events) is None


def test_row_4_two_independent_ok_varies_context():
    v = Visit("jia", 1)
    v.predicted(5, 1, "ok", 2, item_id="i1")
    v.answered(9, 2, "ok", 1, item_id="t2")
    s = run(v.events)
    assert (s.intent, s.strategy_id, s.option_id) == ("vary_context", "retrieval", "e-far")


def test_row_4_needs_independence():
    v = Visit("jia", 1)
    v.predicted(5, 1, "ok", 2, item_id="i1")
    v.answered(9, 2, "ok", 1, item_id="t2", assistance=["hint"])
    s = run(v.events)
    assert s is not None and s.intent is None and s.template_id == "next.supported"


def test_not_consecutive_wrong_ok_wrong():
    v = Visit("jia", 1)
    v.predicted(5, 1, "wrong", 2, item_id="i1")
    v.answered(7, 2, "ok", 2, item_id="t2")
    v.answered(9, 3, "wrong", 2, item_id="t3")
    s = run(v.events)
    assert s.intent is None                                     # 第 5 列：沿用下一步提示
    assert view(v.events).firsts[-2:] == (
        (v.events[2]["event_id"], "ok", True, "p1"), (v.events[3]["event_id"], "wrong", True, "p1"))


def test_row_1_resolved_by_later_independent_ok():
    v = sure_wrong_and_two_skips()
    v.revised(20, 9, 1, "ok", item_id="var1", context_id="ctx2")
    s = run(v.events)
    assert s.intent == "no_typing"


def test_followups_and_ai_items_ignored_where_spec_says():
    v = Visit("jia", 1)
    v.answered(5, 1, "wrong", 3, item_id="fog-ai", origin="ai")
    v.answered(7, 2, "wrong", 3, item_id="fog-ai2", origin="ai")
    v.answered(9, 3, "ok", 2, item_id="f1", qtype="followup")      # 反問不是正式首答
    assert view(v.events).firsts == () and view(v.events).sure_wrong == ()
    assert run(v.events).intent is None                          # 只剩第 5 列（沿用既有下一步）


# ---------------------------------------------------------------- 第 5 列與回退

def test_no_record_falls_back_to_next_step_including_lesson_due():
    s = run(Visit("jia", 1).events, due={"p2"})
    assert (s.intent, s.template_id, s.reason_key, s.point_id, s.strategy_id, s.option_id) == (
        None, "next.lesson_due", "director.fallback", "p2", "spaced", None)
    assert run(Visit("jia", 1).events) is None                   # 連下一步也沒有：不建議


def test_lesson_due_does_not_preempt_table_rows():
    """裁定 2：照表逐列，到期複習只在第 5 列。"""
    s = run(sure_wrong_and_two_skips().events, due={"p1"})
    assert s.intent == "counterexample"


def test_ac_ext_03a_sort_only_strategy_chosen_only_with_compatible_item():
    reg = {**REG, "sort": Spec(frozenset({"no_typing"}))}
    order = ["sort", "probe", "inquiry"]
    v = Visit("jia", 1)
    fup(v, 1, "skipped")
    fup(v, 2, "skipped")
    with_sort = OPTS + [Option("e-sort", "c1", ("p1",), ("sort",))]
    s = run(v.events, options=with_sort, reg=reg, order=order)
    assert (s.strategy_id, s.option_id, s.intent) == ("sort", "e-sort", "no_typing")
    s = run(v.events, options=OPTS, reg=reg, order=order)          # 沒有排序題：同意圖的下一個策略
    assert (s.strategy_id, s.option_id) == ("inquiry", "e-lab")
    typing_only = [Option("e-probe", "c1", ("p1",), ("probe",))]   # 只剩需打字的：回第 5 列
    assert run(v.events, options=typing_only, reg=reg, order=order) is None


def test_ac_ext_03a_falls_through_intents_then_next_step():
    v = sure_wrong_and_two_skips()
    only_lab = [Option("e-lab", "c1", ("p1",), ("inquiry",))]       # 沒有反例選項 → 第 3 列
    s = run(v.events, options=only_lab)
    assert (s.intent, s.option_id) == ("no_typing", "e-lab")
    s = run(v.events, options=[])                                  # 都沒有 → 下一步提示
    assert (s.intent, s.template_id, s.strategy_id) == (None, "next.sure_wrong", "probe")


def test_ac_ext_03a_rerun_identical_and_rng_untouched():
    rng = random.Random(42)
    state = rng.getstate()
    many = [Option(f"e{i}", "c1", ("p1",), ("inquiry",)) for i in range(6)]
    v = Visit("jia", 1)
    fup(v, 1, "skipped")
    fup(v, 2, "skipped")
    a = run(v.events, options=many, seed="v:7")
    assert a == run(v.events, options=list(reversed(many)), seed="v:7")
    assert rng.getstate() == state
    picks = {run(v.events, options=many, seed=f"v:{i}").option_id for i in range(30)}
    assert len(picks) > 1                                          # 等價選項依種子取捨，不固定第一個


# ---------------------------------------------------------------- 不改世界、私人、觸發點

def test_inputs_unchanged_and_two_players_differ_on_same_island():
    jia = sure_wrong_and_two_skips()
    yi = Visit("yi", 2)
    yi.predicted(5, 3, "ok", 2, item_id="i1")
    yi.answered(9, 4, "ok", 1, item_id="t2")
    opts = copy.deepcopy(OPTS)
    evs = copy.deepcopy(jia.events)
    a, b = run(jia.events, options=opts), run(yi.events, options=opts)
    assert opts == OPTS and evs == jia.events
    assert a.intent == "counterexample" and b.intent == "vary_context"


@pytest.mark.parametrize("trigger", ["idle", "boss_round", "answer_submitted", None])
def test_only_the_four_triggers(trigger):
    with pytest.raises(ValueError):
        run(sure_wrong_and_two_skips().events, trigger=trigger)


def test_basis_capped_and_templates_neutral():
    v = Visit("jia", 1)
    for i in range(14):
        v.predicted(5 + i, 1 + i, "wrong", 3, item_id=f"i{i}")
    s = run(v.events)
    assert len(s.basis) == 10 and s.basis[-1] == v.events[-1]["event_id"]
    assert set(REASON_TEMPLATES) >= {"director.sure_wrong", "director.two_not_ok", "director.two_skips",
                                     "director.two_indep_ok", "director.fallback", "boss.sure_wrong_new_context"}
    for text in REASON_TEMPLATES.values():
        assert not any(w in text for w in ("不會", "太慢", "笨", "差"))
    assert [r[0] for r in INTENT_ROWS] == ["counterexample", "scaffold", "no_typing", "vary_context"]


def test_suggested_fields_make_a_valid_event():
    v = sure_wrong_and_two_skips()
    s = run(v.events)
    e = v.add("suggested", 30, **suggested_fields(s, trigger="encounter_done", concept_id="c1"))
    assert validate_event(e)["strategy_id"] == "probe"
    f = run(Visit("jia", 2).events, due={"p2"})
    e = v.add("suggested", 31, **suggested_fields(f, trigger="free_explore", concept_id="c1"))
    assert "intent" not in validate_event(e)


def test_view_is_frozen_and_small():
    v = sure_wrong_and_two_skips()
    for i in range(30):
        v.answered(20 + i, 10 + i, "ok", 2, item_id=f"t{i}")
        fup(v, 20.5 + i, "answered")
    w = view(v.events)
    assert isinstance(w, DirectorView) and len(w.firsts) == 2 and len(w.followups) == 2
    with pytest.raises(Exception):
        w.firsts = ()                                             # type: ignore[misc]
    _ = lab
