"""W4b：PM-2 合作功能試玩指標（SPEC-EXP-LEARN §7.7、AC-EXT-05d）、PM-6 觀摩曝光（SPEC-EVENT §4 seen_before）、
G02 待決 3：同一村民的各情境共用首答鍵（SPEC-EVENT §4 is_first；SPEC-EXP-AI §3.2「不得因換皮增加事件分母」）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import build_analysis, load_history, pack_items, point_order
from backend.learning.events import assistance_at, event_to_row, validate_event
from backend.learning.metrics import (concept_score, coop_trial_metrics, lesson_candidates_from_events,
                                      personal_metrics)
from backend.store.db import Database
from backend.tests.learning_builders import Visit, at, lab


def _check(*visits):
    evs = [e for v in visits for e in v.events]
    for e in evs:
        validate_event(e)
    return evs


# ---------------------------------------------------------------- PM-2（AC-EXT-05d）

def _manip(v, t, n, value):
    v.add("manipulated", t, encounter_id="e1", lab_id=lab(n), control_id="sun", value_id=value)


def _revealed(v, t, n, as_="locked"):
    v.add("revealed", t, encounter_id="e1", lab_id=lab(n), covers_item_ids=["i1"], revealed_as=as_)


def _scenario_05d():
    on = ["lab_roles"]
    jia, yi, bing = (Visit(u, i, features=on) for i, u in enumerate(("jia", "yi", "bing"), start=1))
    ding, wu = Visit("ding", 4, features=[]), Visit("wu", 5, features=[])
    old = Visit("ji", 6)                                                   # 沒有 features：未知
    for i, v in enumerate((jia, yi, bing)):
        v.predicted(5, 10 + i, "ok", 2, settled=40, group_size=3, lab_n=1)
    _manip(jia, 10, 1, "s1")
    _manip(jia, 12, 1, "s2")
    bing.add("observed", 15, encounter_id="e1", lab_id=lab(1), value_id="m1")
    _manip(yi, 20, 1, "s3")
    bing.evidence(30, 12, 12, "ok", "done")
    for v in (jia, yi, bing):
        _revealed(v, 40, 1)
    ding.predicted(5, 20, "ok", 2, settled=40, group_size=2, lab_n=2)
    wu.predicted(6, 21, "ok", 2, settled=40, group_size=2, lab_n=2)
    _manip(ding, 10, 2, "s1")
    for v in (ding, wu):
        _revealed(v, 40, 2)
    old.predicted(5, 30, "wrong", 1, lab_n=3)
    return _check(jia, yi, bing, ding, wu, old)


def test_ac_ext_05d_flag_split():
    m = coop_trial_metrics(_scenario_05d())["lab_roles"]
    on, off, unknown = m["on"], m["off"], m["unknown"]
    assert (on["non_operator"]["num"], on["non_operator"]["den"]) == (1, 1)
    assert on["non_operator"]["by_group_size"] == {3: {"num": 1, "den": 1, "rate": 1.0}}
    assert (on["resume_wait"]["n"], on["resume_wait"]["p90"], on["resume_wait"]["unresumed"]) == (1, 8.0, 0)
    assert (on["no_typing"]["num"], on["no_typing"]["den"]) == (4, 4)
    assert (off["non_operator"]["num"], off["non_operator"]["den"]) == (0, 1)
    assert off["resume_wait"]["n"] == 0
    assert (off["no_typing"]["num"], off["no_typing"]["den"]) == (2, 2)
    assert (unknown["no_typing"]["num"], unknown["no_typing"]["den"]) == (1, 1)
    assert unknown["non_operator"]["den"] == 0                             # 單人實驗不進 (a)
    other = coop_trial_metrics(_scenario_05d())["lab_continue_solo"]     # 這個旗標兩趟都關
    assert other["on"]["no_typing"]["den"] == 0 and other["off"]["no_typing"]["den"] == 6


def test_coop_trial_text_answers_ai_and_transfer():
    v = Visit("amy", 1, features=["lab_roles"])
    v.answered(5, 1, "ok", 2, item_id="t1")                               # 打字
    v.answered(6, 2, "wrong", 3, item_id="fog", origin="ai")             # AI 段落不計
    v.predicted(10, 3, "ok", 2, item_id="i1", context_id="ctx1")
    v.revised(20, 4, 3, "ok", item_id="var1", context_id="ctx2")         # 無提示遷移
    v.revised(30, 5, 3, "ok", item_id="var2", context_id="ctx3", assistance=["hint"])
    items = {"var1": {"variant_kind": ["reverse"]}, "var2": {"variant_kind": ["control"]}}
    on = coop_trial_metrics(_check(v), items=items)["lab_roles"]["on"]
    assert (on["no_typing"]["num"], on["no_typing"]["den"]) == (3, 4)
    assert (on["transfer"]["num"], on["transfer"]["den"], on["transfer"]["assisted"]) == (1, 1, 1)


def test_resume_wait_unresumed_and_mixed_flags():
    a, b = Visit("a", 1, features=["lab_roles"]), Visit("b", 2, features=[])
    for i, v in enumerate((a, b)):
        v.predicted(5, 1 + i, "ok", 2, group_size=2, lab_n=1)
    _manip(a, 10, 1, "s1")                                                # 之後沒人接手、沒有揭曉
    m = coop_trial_metrics(_check(a, b))["lab_roles"]
    assert m["mixed"]["resume_wait"]["unresumed"] == 1
    assert m["on"]["non_operator"]["den"] == 0 and m["off"]["non_operator"]["den"] == 0


# ---------------------------------------------------------------- PM-6：觀摩曝光

def test_pm6_observer_redo_in_later_visit_is_not_an_unseen_first_answer():
    v1 = Visit("bing", 1)
    v1.add("skipped", 10, encounter_id="e1", lab_id=lab(1), group_size=2, skip_reason="chose_observe")
    _revealed(v1, 40, 1, "observing")
    v2 = Visit("bing", 2, start=1000)
    v2.predicted(1010, 5, "ok", 2, item_id="i1")
    m = personal_metrics(_check(v1, v2))
    assert (m["first"]["den"], m["supported"]["num"], m["supported"]["den"]) == (0, 1, 1)


def test_pm6_same_visit_redo_is_assisted_by_reveal():
    v = Visit("bing", 1)
    v.add("skipped", 10, encounter_id="e1", lab_id=lab(1), group_size=2, skip_reason="chose_observe")
    _revealed(v, 40, 1, "observing")
    assert assistance_at(v.events, "i1", at(60)) == ["reveal"]


def test_pm6_observer_who_left_before_reveal_saw_nothing():
    v1 = Visit("bing", 1)
    v1.add("skipped", 10, encounter_id="e1", lab_id=lab(1), group_size=2, skip_reason="chose_observe")
    v1.add("encounter_left", 12, encounter_id="e1", left_reason="close")
    v2 = Visit("bing", 2, start=1000)
    v2.predicted(1010, 5, "ok", 2, item_id="i1")
    assert personal_metrics(_check(v1, v2))["first"]["den"] == 1


# ---------------------------------------------------------------- G02 待決 3：村民的各情境共用首答鍵

def _act(item, ctx):
    return SimpleNamespace(item_id=item, npc_id="farmer", context_id=ctx, point_id="p1")


CONCEPT = SimpleNamespace(concept_id="c1", points=[SimpleNamespace(point_id="p1")],
                          activities=[_act("iA", "ctxA"), _act("iB", "ctxB")])
VPACK = SimpleNamespace(pack_id="pk", variants=[], concepts=[CONCEPT],
                        villagers=[SimpleNamespace(npc_id="farmer", concept_id="c1", point_id="p1",
                                                   context_ids=["ctxA", "ctxB"])],
                        activities=lambda: [(CONCEPT, a) for a in CONCEPT.activities])


def _two_contexts():
    v1, v2 = Visit("jia", 1), Visit("jia", 2, start=1000)
    v1.predicted(10, 1, "wrong", 3, item_id="iA", context_id="ctxA")
    v2.predicted(1010, 2, "ok", 3, item_id="iB", context_id="ctxB")
    return v1, v2


def test_villager_contexts_share_a_first_answer_key():
    items = pack_items(VPACK)
    assert items["iA"]["first_key"] == items["iB"]["first_key"] == "npc:farmer"
    evs = _check(*_two_contexts())
    for scope in ({}, {"concept_id": "c1"}, {"concept_id": "c1", "point_id": "p1"}):
        m = personal_metrics(evs, items, **scope)
        assert (m["first"]["num"], m["first"]["den"]) == (0, 1), scope
        assert (m["sure_wrong"]["num"], m["sure_wrong"]["den"]) == (1, 1)
        assert m["supported"]["den"] == 0
    assert concept_score(evs, "c1", items)["answered"] == 1
    assert len(lesson_candidates_from_events(evs, items)) == 1
    a = build_analysis(evs, items=items, point_order=point_order(VPACK), max_bytes=None)
    assert a["concepts"][0]["points"][0]["metrics"]["first"]["den"] == 1


def test_items_without_villagers_keep_item_identity():
    plain = SimpleNamespace(pack_id="pk", variants=[], concepts=[CONCEPT], villagers=[],
                            activities=VPACK.activities)
    items = pack_items(plain)
    assert "first_key" not in items.get("iA", {})
    m = personal_metrics(_check(*_two_contexts()), items)
    assert m["first"]["den"] == 2


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "w4b.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    await d.create_user("jia", "h")
    return d


async def test_aggregate_uses_the_first_answer_key(db):
    cache = LearningHistory({"pk": VPACK})
    v1, v2 = _two_contexts()
    async with db.transaction() as tx:
        rec = cache.recorder(tx)
        for e in v1.events:
            rec.add_evidence(event_to_row(e))
    cache.committed(rec)
    h = await cache.handle(db, "jia")
    got = h.analysis(VPACK, v2.events, visit_id=v2.visit_id)
    want = build_analysis(await load_history(db, "jia") + v2.events, items=pack_items(VPACK),
                          point_order=point_order(VPACK), pack_id="pk", visit_id=v2.visit_id)
    assert got == want
    assert got["overall"]["first"]["den"] == 0                           # 第二情境不是新的首答
