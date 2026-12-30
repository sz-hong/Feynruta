"""W6-5 b（W6-2 lab-engine 欄位）：隊友實際等離線者的額外時間。不評量動詞 ``boss_waited``：
每位在線、正在等的隊友每回合一筆 ``offline_wait_ms``（1–600000）；``boss_round_report`` 給中位數與 p90。"""
from __future__ import annotations

import pytest

from backend.learning.analysis import build_analysis
from backend.learning.events import EventError, event_to_row, row_to_event, validate_event
from backend.learning.metrics import boss_round_report, metric_membership, personal_metrics
from backend.tests.learning_builders import Visit


def waited(v, t, ms, **kw):
    return v.add("boss_waited", t, encounter_id="boss1", round=kw.pop("round", 2), offline_wait_ms=ms, **kw)


def test_shape_validates_and_roundtrips():
    v = Visit("amy", 1)
    e = waited(v, 10, 4200, concept_id="c1")
    assert row_to_event(event_to_row(e)) == validate_event(e)


@pytest.mark.parametrize("bad", [{"offline_wait_ms": 0}, {"offline_wait_ms": 600_001}, {"offline_wait_ms": None},
                                 {"round": None}, {"encounter_id": None}])
def test_bounds_and_required_fields(bad):
    v = Visit("amy", 1)
    e = waited(v, 10, 4200)
    e.update(bad)
    if bad.get("offline_wait_ms", 1) is None or bad.get("round", 1) is None or bad.get("encounter_id", 1) is None:
        for k in [k for k, x in bad.items() if x is None]:
            e.pop(k)
    with pytest.raises((EventError, ValueError)):
        validate_event(e)


def test_offline_wait_ms_not_allowed_on_other_verbs():
    v = Visit("amy", 1)
    e = v.add("unanswered", 10, encounter_id="boss1", round=2, unanswered_reason="disconnected")
    e["offline_wait_ms"] = 100
    with pytest.raises((EventError, ValueError)):
        validate_event(e)


def test_waiting_is_not_assessed():
    base = Visit("amy", 1)
    base.predicted(5, 1, "ok", 3)
    w = Visit("amy", 1)
    w.predicted(5, 1, "ok", 3)
    waited(w, 10, 5000, concept_id="c1")
    assert personal_metrics(w.events) == personal_metrics(base.events)
    assert metric_membership(w.events) == metric_membership(base.events)
    assert build_analysis(w.events, point_order={"c1": ["p1"]}) == build_analysis(base.events, point_order={"c1": ["p1"]})


def test_report_gives_median_and_p90_of_extra_wait():
    v = Visit("amy", 1)
    for i, ms in enumerate((1000, 2000, 3000, 4000, 10000)):
        waited(v, 10 + i, ms, round=i + 1)
    r = boss_round_report(v.events)["offline_wait"]
    assert r["n"] == 5 and r["ms"]["median"] == 3000.0 and r["ms"]["p90"] >= 4000.0
    assert boss_round_report([])["offline_wait"] == {"n": 0, "ms": {"n": 0, "median": None, "p90": None}}
