"""W4 新動詞的讀取支援（SPEC-EVENT §2、§3；W4 裁定 X-5、X-6、X-7；AC-EXT-04e）。

suggested、followup_offered、taught：可寫入（validate_event）、讀取端認得（不列「未納入」），
但不進任何指標、下一步、錯題或 D1／D7。answer_seen {apprentice_demo} 與 hint_used {hint_source: apprentice}
是一般曝光，依 SPEC-EVENT §2 對應 answer、apprentice。"""
from __future__ import annotations

import pytest

from backend.learning.analysis import build_analysis
from backend.learning.events import (EventError, assistance_at, event_to_row, make_event_id, normalize_assistance,
                                     readable, row_to_event, validate_event)
from backend.learning.metrics import lesson_candidates_from_events, next_step, personal_metrics
from backend.tests.learning_builders import Visit, at, lab, vid

VAR = {"var1": {"variant_kind": ["reverse", "numeric"]}}


def _suggested(v: Visit, t, **kw):
    base = dict(concept_id="c1", point_id="p1", encounter_id="e7", strategy_id="probe", source="director",
                trigger="encounter_done", intent="counterexample", template_id="next.sure_wrong",
                reason_key="director.sure_wrong", basis=[])
    base.update(kw)
    return v.add("suggested", t, **base)


def _followup(v: Visit, t, outcome="skipped", **kw):
    base = dict(encounter_id="e2", concept_id="c1", point_id="p1", asker="apprentice",
                followup_kind="counterexample", followup_outcome=outcome)
    base.update(kw)
    return v.add("followup_offered", t, **base)


def _taught(v: Visit, t, **kw):
    base = dict(concept_id="c1", point_id="p1", state_from="unlearned", state_to="practicing", basis=[])
    base.update(kw)
    return v.add("taught", t, **base)


# ---------------------------------------------------------------- 寫入端驗證

def test_new_verbs_validate_and_use_visit_seq_event_ids():
    v = Visit("amy", 1)
    s = _suggested(v, 10, basis=["x:predicted:1"])
    f = _followup(v, 11)
    t = _taught(v, 12)
    for e in (s, f, t):
        assert validate_event(e)["verb"] == e["verb"]
    assert make_event_id("suggested", visit_id=vid(1), seq=3) == f"{vid(1)}:suggested:3"
    assert make_event_id("taught", visit_id=vid(1), seq=4) == f"{vid(1)}:taught:4"
    row = event_to_row(s)
    assert row["strategy_id"] == "probe"
    assert row["detail"] == {"basis": ["x:predicted:1"], "intent": "counterexample", "reason_key": "director.sure_wrong",
                             "source": "director", "template_id": "next.sure_wrong", "trigger": "encounter_done"}
    assert row_to_event(row) == validate_event(s)


@pytest.mark.parametrize("make,field", [
    (_suggested, "reason_key"), (_suggested, "source"), (_suggested, "concept_id"),
    (_followup, "followup_outcome"), (_followup, "asker"), (_followup, "followup_kind"), (_followup, "point_id"),
    (_followup, "encounter_id"),
    (_taught, "state_from"), (_taught, "state_to"), (_taught, "point_id"),
])
def test_new_verbs_required_fields(make, field):
    e = make(Visit("amy", 1), 10)
    e.pop(field)
    with pytest.raises(EventError):
        validate_event(e)


@pytest.mark.parametrize("make,field,value", [
    (_suggested, "source", "teacher"), (_suggested, "trigger", "idle"), (_suggested, "intent", "nudge"),
    (_suggested, "basis", [f"e{i}" for i in range(11)]),
    (_followup, "followup_outcome", "left_early"), (_followup, "asker", "boss"),
    (_followup, "followup_kind", "quiz"),
    (_taught, "state_to", "mastered"),
    (_suggested, "verdict", "ok"),                        # 結算欄位只在結算事件
    (_taught, "confidence", 3),
    (_followup, "reason_key", "director.x"),              # 動詞專屬欄位不得混用
])
def test_new_verbs_reject_bad_values(make, field, value):
    e = make(Visit("amy", 1), 10)
    e[field] = value
    with pytest.raises(EventError):
        validate_event(e)


def test_strategy_id_only_on_suggested():
    v = Visit("amy", 1)
    with pytest.raises(EventError):
        validate_event({**v.predicted(10, 1, "ok", 2), "strategy_id": "inquiry"})
    with pytest.raises(EventError):
        validate_event({**_followup(v, 11), "strategy_id": "probe"})


def test_apprentice_assistance_and_demo_answer_kind():
    assert normalize_assistance(["apprentice", "hint", "apprentice"]) == ["apprentice", "hint"]
    v = Visit("amy", 1)
    h = v.add("hint_used", 5, encounter_id="e1", covers_item_ids=["i1"], hint_source="apprentice")
    d = v.add("answer_seen", 6, encounter_id="e1", covers_item_ids=["i2"], answer_kind="apprentice_demo")
    c = v.add("hint_used", 7, encounter_id="e1", covers_item_ids=["i3"])
    for e in (h, d, c):
        validate_event(e)
    with pytest.raises(EventError):
        validate_event({**c, "hint_source": "friend"})
    assert assistance_at(v.events, "i1", at(10)) == ["apprentice"]
    assert assistance_at(v.events, "i2", at(10)) == ["answer"]
    assert assistance_at(v.events, "i3", at(10)) == ["hint"]
    assert validate_event(v.predicted(10, 1, "ok", 2, assistance=["apprentice"]))["assistance"] == ["apprentice"]


def test_identified_error_and_assisted_peer_still_p1():
    v = Visit("amy", 1)
    for verb in ("identified_error", "assisted_peer"):
        e = {**v.events[0], "verb": verb, "event_id": f"{vid(1)}:{verb}:1"}
        with pytest.raises(EventError):
            validate_event(e)


# ---------------------------------------------------------------- 讀取端（AC-EXT-04e）

def _jia(noise: bool):
    """AC-EAI-13a 的甲，加上同一重點的不評量事件（另有一筆指向沒作答過的概念 c9）。"""
    jia = Visit("jia", 1)
    jia.predicted(5, 1, "wrong", 3, settled=40, group_size=2, lab_n=1, stage_after="evidence")
    jia.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked",
            ready_at=at(30))
    if noise:
        _followup(jia, 45)
        _suggested(jia, 46)
        _suggested(jia, 47, concept_id="c9", point_id="p9", source="boss", trigger="boss_round", intent=None,
                   template_id=None, reason_key="boss.sure_wrong_new_context", item_id="q9", strategy_id=None)
        _taught(jia, 48)
    jia.evidence(50, 1, 1, "ok", "variant")
    jia.revised(70, 5, 1, "ok", item_id="var1", context_id="ctx2")
    return [{k: x for k, x in e.items() if x is not None} for e in jia.events]


def test_ac_ext_04e_readers_know_new_verbs_and_ignore_them_for_assessment():
    clean, noisy = _jia(False), _jia(True)
    for e in noisy:
        validate_event(e)
    kept, skipped = readable(noisy)
    assert skipped == 0 and len(kept) == len(noisy)
    assert personal_metrics(noisy, VAR) == personal_metrics(clean, VAR)
    assert lesson_candidates_from_events(noisy) == lesson_candidates_from_events(clean)
    po = {"c1": ["p1"], "c9": ["p9"]}
    assert build_analysis(noisy, items=VAR, point_order=po) == build_analysis(clean, items=VAR, point_order=po)


def test_new_verbs_are_not_participation_for_next_step():
    """§3.5 第 4 列只看參與或觀摩：建議、反問與學徒狀態都不是本人的參與。"""
    v = Visit("amy", 1)
    _suggested(v, 10)
    _followup(v, 11)
    _taught(v, 12)
    assert next_step(["p1"], v.events, set()) is None


def test_ac_ext_04e_apprentice_and_demo_assistance_in_metrics():
    yi, bing = Visit("yi", 2), Visit("bing", 3)
    yi.add("answer_seen", 4, encounter_id="e1", covers_item_ids=["i1"], answer_kind="apprentice_demo")
    yi.predicted(6, 2, "ok", 2, assistance=assistance_at(yi.events, "i1", at(6)))
    bing.add("hint_used", 100, encounter_id="e1", covers_item_ids=["i1"], hint_source="apprentice")
    bing.predicted(105, 3, "ok", 2, assistance=assistance_at(bing.events, "i1", at(105)))
    assert yi.events[-1]["assistance"] == ["answer"]
    m = personal_metrics(bing.events, VAR)
    assert (m["supported"]["num"], m["supported"]["den"]) == (1, 1)
    assert m["supported"]["sources"] == {"apprentice": 1}


def test_w6_3_followed_explanation_is_optional_detail_and_never_assessed():
    """W6-3（W6-R9）：followup_offered.followed_explanation（選填 bool）只是紀錄：不進任何指標、掌握、下一步。"""
    v = Visit("jia", 2)
    e = _followup(v, 80, outcome="answered", asker="villager", followup_kind="original", followed_explanation=True)
    row = event_to_row(e)
    assert row["detail"]["followed_explanation"] is True and row_to_event(row) == validate_event(e)
    with pytest.raises(EventError):
        validate_event({**e, "followed_explanation": "yes"})
    clean = _jia(False)
    marked = clean + [{k: x for k, x in e.items() if x is not None}]
    plain = clean + [{k: x for k, x in e.items() if x is not None and k != "followed_explanation"}]
    po = {"c1": ["p1"], "c9": ["p9"]}
    assert personal_metrics(marked, VAR) == personal_metrics(plain, VAR) == personal_metrics(clean, VAR)
    assert lesson_candidates_from_events(marked) == lesson_candidates_from_events(clean)
    assert build_analysis(marked, items=VAR, point_order=po) == build_analysis(plain, items=VAR, point_order=po)
