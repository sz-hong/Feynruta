"""W5 G08／G11 的固定舊事件樣本（不是測試檔）：證明新增欄位與動詞後，舊事件的折算結果不變。

``old_samples()`` 只用 G08 之前就有的動詞與欄位；``outputs(events)`` 算出所有對外的學習數字。
``backend/tests/data/learning_w5g_golden.json`` 是在 c5cfcc3（加欄位之前）的程式上以 ``outputs`` 產生的。"""
from __future__ import annotations

import json
from datetime import timedelta

from backend.learning.aggregate import LearningHistory  # noqa: F401  （確保匯入路徑一致）
from backend.learning.analysis import build_analysis
from backend.learning.events import readable
from backend.learning.metrics import (coop_trial_metrics, continuation_stats, contacts, metric_membership,
                                      next_step, personal_metrics, playtest_summary, probe_metrics,
                                      review_outcome)
from backend.learning.stats import build_stats, report_tallies
from backend.tests.learning_builders import T0, Visit, lab

ITEMS = {"var1": {"variant_kind": ["reverse", "numeric"]}, "probe1": {"variant_kind": ["control"], "probe": True}}


def old_samples() -> list[dict]:
    amy = Visit("amy", 1)
    amy.add("encounter_entered", 1, encounter_id="e1", path="solo_lab", resume=False, lab_id=lab(1))
    amy.add("manipulated", 3, encounter_id="e1", lab_id=lab(1), control_id="sun", value_id="s1")
    amy.predicted(5, 1, "wrong", 3, settled=8)
    amy.add("revealed", 8, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked")
    amy.evidence(10, 1, 1, "ok", "variant")
    amy.revised(14, 2, 1, "ok", item_id="var1", context_id="ctx2")
    amy.add("encounter_left", 15, encounter_id="e1", left_reason="close", lab_id=lab(1))
    amy.add("encounter_entered", 20, encounter_id="e2", path="talk", resume=False)
    amy.answered(25, 3, "ok", 2, item_id="i2", point_id="p2", context_id="ctx3")
    amy.add("followup_offered", 26, encounter_id="e2", concept_id="c1", point_id="p2", asker="villager",
            followup_kind="counterexample", followup_outcome="answered")
    amy.answered(27, 4, "partial", 1, qtype="followup", item_id="i2", point_id="p2", context_id="ctx3")
    amy.add("hint_used", 30, encounter_id="e3", covers_item_ids=["i3"])
    amy.answered(32, 5, "wrong", 3, assistance=["hint"], item_id="i3", point_id="p3", concept_id="c2",
                 encounter_id="e3", repair_offered=True)
    amy.revised(36, 6, 5, "ok", qtype="retell", item_id="i3", point_id="p3", concept_id="c2")
    amy.add("encounter_left", 40, encounter_id="e2", left_reason="leave")
    amy.add("visit_ended", 50, end_reason="leave")
    amy2 = Visit("amy", 2, start=2 * 86400.0)
    amy2.predicted(2 * 86400 + 5, 7, "ok", 2, item_id="probe1", context_id="ctx9", lab_n=2)
    amy2.answered(2 * 86400 + 9, 8, "ok", 3, item_id="i3", point_id="p3", concept_id="c2", context_id="ctx4")
    ben = Visit("ben", 3)
    ben.add("encounter_entered", 2, encounter_id="e2", path="talk", resume=False)
    ben.add("skipped", 4, encounter_id="e1", lab_id=lab(5), skip_reason="chose_observe")
    ben.add("encounter_left", 9, encounter_id="e2", left_reason="close")
    return amy.events + amy2.events + ben.events


OLD_VISIT_ROWS = [
    {"qtype": "talk", "concept_id": "c1", "verdict": "ok"},
    {"qtype": "talk", "concept_id": "c1", "verdict": "partial"},
    {"qtype": "chain", "concept_id": "c2", "verdict": "wrong"},
    {"qtype": "fog", "concept_id": "c2"},
    {"qtype": "quiz", "concept_id": "c1", "verdict": "ok", "origin": "ai"},
    {"qtype": "retell", "concept_id": "c1", "verdict": "ok"},
]


def _jsonable(x):
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (set, frozenset)):
        return sorted(_jsonable(v) for v in x)
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if x is None or isinstance(x, (bool, int, float, str)):
        return x
    return str(x)


def outputs(events: list[dict]) -> dict:
    kept, skipped = readable(events)
    out = {"readable": [len(kept), skipped]}
    for user in ("amy", "ben"):
        mine = [e for e in kept if e["username"] == user]
        out[f"metrics_{user}"] = personal_metrics(mine, ITEMS)
        out[f"analysis_{user}"] = build_analysis(mine, items=ITEMS, point_order={"c1": ["p1", "p2"], "c2": ["p3"]},
                                                 due_points={("c2", "p3")})
        out[f"next_{user}"] = next_step(["p1", "p2"], [e for e in mine if e.get("concept_id") == "c1"],
                                        due_points=set(), items=ITEMS)
        out[f"review_{user}"] = review_outcome(mine, ITEMS)
        out[f"membership_{user}"] = metric_membership(mine, ITEMS)
    rows = contacts(kept)
    out["contacts"] = rows
    out["playtest"] = playtest_summary(rows)
    out["continuation"] = continuation_stats(kept, {lab(1)})
    out["probe"] = probe_metrics(kept, {"probe1"})
    out["coop"] = coop_trial_metrics(kept, ITEMS)
    out["build_stats"] = build_stats(OLD_VISIT_ROWS)
    out["tallies"] = report_tallies({"summary_version": 1, "stats": build_stats(OLD_VISIT_ROWS)},
                                    [e for e in kept if e["username"] == "amy"])
    return _jsonable(out)


_ = T0, timedelta
