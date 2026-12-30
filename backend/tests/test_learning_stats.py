"""統計來源（修正 sz-hong/Feynruta#74）：SPEC-EXP-LEARN §5.1、SPEC-EVENT §5。

- build_stats：不截斷的 stats 摘要，只彙總原六種題型，排除 retell、followup、教具題型與 origin = ai。
- learner_model：有 summary_version 讀 stats（與 evidence），無版本才讀 log，並標示舊報告限制。
AC-EAI-13d-2、AC-EAI-13g（P0 部分）、AC-EXT-04d 的計算部分。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend.learning.service import SKILLS, learner_model
from backend.learning.stats import SUMMARY_VERSION, build_stats, report_tallies
from backend.tests.learning_builders import Visit

NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)


class FakeDB:
    def __init__(self, reports, mastery=(), lessons=(), history=()):
        self._r, self._m, self._l, self._h = list(reports), list(mastery), list(lessons), list(history)

    async def reports(self, user): return self._r
    async def mastery_list(self, user): return self._m
    async def lessons(self, user): return self._l
    async def history(self, user): return self._h


def _entries(n, wrong_first=True, qtype="talk", concept="c1"):
    return [{"qtype": qtype, "concept_id": concept, "verdict": "wrong" if (i == 0 and wrong_first) else "ok"}
            for i in range(n)]


def _new_report(session_id, visit_entries):
    """新版報告：log 截成 200 筆（顯示用），另帶不截斷的 stats。"""
    return {"session_id": session_id, "mode": "expedition", "expedition": {"pack_id": "P"},
            "summary_version": SUMMARY_VERSION, "stats": build_stats(visit_entries), "log": visit_entries[-200:]}


# ---------------------------------------------------------------- build_stats

def test_build_stats_counts_six_qtypes_only():
    entries = [
        {"qtype": "talk", "concept_id": "c1", "verdict": "ok"},
        {"qtype": "fog", "concept_id": "c1", "verdict": "partial"},
        {"qtype": "quiz", "concept_id": "c2", "verdict": "wrong"},
        {"qtype": "retell", "concept_id": "c1", "verdict": "ok"},
        {"qtype": "followup", "concept_id": "c1", "verdict": "ok"},
        {"qtype": "predict", "concept_id": "c1", "verdict": "ok"},
        {"qtype": "fog", "concept_id": "c1", "verdict": "wrong", "origin": "ai"},
        {"qtype": "chain", "concept_id": None, "verdict": "ok"},
    ]
    s = build_stats(entries)
    assert s["by_concept"] == {"c1": {"answered": 2, "ok": 1, "partial": 1, "wrong": 0},
                               "c2": {"answered": 1, "ok": 0, "partial": 0, "wrong": 1}}
    assert s["by_qtype"]["talk"] == {"answered": 1, "ok": 1, "partial": 0, "wrong": 0}
    assert s["by_qtype"]["chain"] == {"answered": 1, "ok": 1, "partial": 0, "wrong": 0}
    assert set(s["by_qtype"]) == set(SKILLS)
    assert s["ai_practice"] == 1


def test_ac_ext_04d_stats_exclude_ai_segment():
    s = build_stats([{"qtype": "fog", "concept_id": "c1", "verdict": "wrong", "origin": "ai"},
                     {"qtype": "talk", "concept_id": "c1", "verdict": "ok"}])
    assert s["by_concept"]["c1"]["answered"] == 1 and s["by_qtype"]["fog"]["answered"] == 0
    assert s["ai_practice"] == 1


# ---------------------------------------------------------------- AC-EAI-13d-2（#74 回歸）

async def test_ac_eai_13d_2_learner_model_reads_stats_not_truncated_log():
    r1 = _new_report(1, _entries(210))
    r2 = _new_report(2, _entries(40, wrong_first=False))
    assert len(r1["log"]) == 200 and r1["log"][0] == {"qtype": "talk", "concept_id": "c1", "verdict": "ok"}
    m = await learner_model(FakeDB([r1, r2]), "u", NOW)
    c1 = next(c for c in m["concepts"] if c["concept_id"] == "c1")
    assert c1["answered"] == 250 and c1["rate"] == round(249 / 250, 2)
    talk = next(s for s in m["skills"] if s["qtype"] == "talk")
    assert talk["answered"] == 250
    assert c1["legacy"] is False and m["legacy_log_capped"] is False


async def test_ac_eai_13d_2_with_legacy_report_capped_at_200():
    r1 = _new_report(1, _entries(210))
    r2 = _new_report(2, _entries(40, wrong_first=False))
    legacy = {"session_id": 3, "mode": "expedition", "expedition": {"pack_id": "P"},
              "log": _entries(200, wrong_first=False)}
    m = await learner_model(FakeDB([r1, r2, legacy]), "u", NOW)
    c1 = next(c for c in m["concepts"] if c["concept_id"] == "c1")
    assert c1["answered"] == 450
    assert c1["legacy"] is True                    # 含舊版紀錄，協助狀態不詳
    assert m["legacy_log_capped"] is True          # 舊報告超過 200 題的部分無法回補


async def test_legacy_report_with_short_log_not_flagged_capped():
    legacy = {"session_id": 3, "mode": "expedition", "expedition": {"pack_id": "P"}, "log": _entries(5)}
    m = await learner_model(FakeDB([legacy]), "u", NOW)
    assert m["legacy_log_capped"] is False and m["concepts"][0]["legacy"] is True


async def test_one_path_per_report_never_sums_stats_and_log():
    r = _new_report(1, _entries(3, wrong_first=False))
    m = await learner_model(FakeDB([r]), "u", NOW)
    assert m["concepts"][0]["answered"] == 3


async def test_non_expedition_reports_unchanged():
    hunt = {"session_id": 2, "mode": "hunt", "concepts": [
        {"concept_id": "c1", "points": [{"success": True}, {"success": False}]}]}
    m = await learner_model(FakeDB([hunt], history=[{"session_id": 2, "pack_id": "P"}]), "u", NOW)
    assert m["concepts"][0]["answered"] == 2 and m["concepts"][0]["legacy"] is False


# ---------------------------------------------------------------- AC-EAI-13g（P0 計算部分）

def test_ac_eai_13g_aid_results_join_concept_not_radar():
    legacy = {"session_id": 1, "mode": "expedition", "expedition": {"pack_id": "P"},
              "log": [{"qtype": "talk", "concept_id": "K", "verdict": "ok"}] * 2}
    v = Visit("jia", 2)
    v.predicted(10, 1, "ok", 2, item_id="sun-C1", concept_id="K", context_id="C1")
    v.predicted(20, 2, "ok", 2, item_id="sun-C2", concept_id="K", context_id="C2")
    new = {"session_id": 2, "mode": "expedition", "expedition": {"pack_id": "pk"},
           "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "log": [], "visit_id": v.visit_id}
    t_old = report_tallies(legacy)
    t_new = report_tallies(new, evidence=v.events)
    concept = {}
    skills = {q: [0, 0.0] for q in SKILLS}
    for t in (t_old, t_new):
        for cid, (n, sc) in t["concepts"].items():
            c = concept.setdefault(cid, [0, 0.0])
            c[0] += n
            c[1] += sc
        for q, (n, sc) in t["skills"].items():
            skills[q][0] += n
            skills[q][1] += sc
    assert concept["K"] == [4, 4.0]                # 答題數 4、加權答對率 1.00
    assert skills["talk"] == [2, 2.0]
    assert all(skills[q] == [0, 0.0] for q in SKILLS if q != "talk")
    assert t_old["legacy"] is True and t_new["legacy"] is False
