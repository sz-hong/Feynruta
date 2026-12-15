"""AC-AI-02 的學習端（SPEC-AI §1.1 第 2 條）：origin = "ai" 的作答（押信心 3 答錯）

- 不寫錯題本；
- 不改 D1／D7 排程（同一重點已有錯題時，不寫嘗試、不動快取欄位、不發複習 XP）；
- 學習紀錄（證據列、報告重點）標 origin "ai"；
- 不在 first／supported／repair／transfer／sure_wrong、校準與掌握度的分子或分母。

一般房與擴充房都測，經 record_report 與 settlement_lesson_ops 兩條路。時間一律注入。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.learning.analysis import build_analysis, load_history, settlement_lesson_ops
from backend.learning.events import event_to_row
from backend.learning.metrics import METRICS, personal_metrics, review_outcome
from backend.learning.stats import SUMMARY_VERSION, build_stats, report_tallies
from backend.store.db import Database
from backend.tests.learning_builders import Visit

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)
D2 = 2 * DAY.total_seconds()
ROOMS = [pytest.param(False, id="general"), pytest.param(True, id="expansion")]


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "ai.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    await d.create_user("jia", "h")
    return d


def rows(db, sql, params=()):
    con = sqlite3.connect(db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def ai_visit(pack_id, n=1, start=D2, point_id="p1"):
    v = Visit("jia", n, start=start, pack_id=pack_id)
    ev = v.answered(start + 5, n, "wrong", 3, item_id="fog-1", point_id=point_id, origin="ai")
    return v, ev


def ai_point(pid="p1"):
    return {"point_id": pid, "bet": 3, "success": False, "verdict": "wrong", "origin": "ai",
            "wrong_text": "fog says", "correction": "c"}


def visit_entry():
    return {"qtype": "talk", "concept_id": "c1", "verdict": "wrong", "origin": "ai"}


def versioned(visit_id, points):
    return {"mode": "expedition", "stars": 0, "xp": 0, "visit_id": visit_id, "summary_version": SUMMARY_VERSION,
            "stats": build_stats([visit_entry()]),
            "concepts": [{"concept_id": "c1", "chapter_id": "ch1", "points": list(points)}]}


async def store(db, events):
    async with db.transaction() as tx:
        for e in events:
            tx.add_evidence(event_to_row(e))


# ---------------------------------------------------------------- record_report：不建錯題、不動排程、不動掌握度

@pytest.mark.parametrize("expansion", ROOMS)
async def test_ac_ai_02_record_report_creates_no_lesson(db, pack, expansion):
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    v, _ = ai_visit(pack.pack_id)
    upd = await service.record_report(db, pack, "jia", versioned(v.visit_id, [ai_point()]), sid, T0 + 2 * DAY,
                                      expansion=expansion, evidence=v.events)
    assert upd is not None and upd["lesson_added"] == 0
    assert rows(db, "SELECT COUNT(*) FROM lesson_book")[0][0] == 0
    assert rows(db, "SELECT COUNT(*) FROM concept_mastery")[0][0] == 0          # 掌握度不排間隔


@pytest.mark.parametrize("expansion", ROOMS)
async def test_ac_ai_02_record_report_leaves_due_lesson_schedule(db, pack, expansion):
    lid = await db.add_lesson("jia", pack.pack_id, "c1", "p1", "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    before = await db.lessons("jia")
    await db.set_mastery("jia", pack.pack_id, "c1", 2, T0 + DAY)
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    v, _ = ai_visit(pack.pack_id)
    await service.record_report(db, pack, "jia", versioned(v.visit_id, [ai_point()]), sid, T0 + 2 * DAY,
                                expansion=expansion, evidence=v.events)
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts WHERE lesson_id=?", (lid,))[0][0] == 0
    assert await db.lessons("jia") == before                                     # D1／D7 快取欄位不變
    assert rows(db, "SELECT interval_level, next_due FROM concept_mastery") == [(2, (T0 + DAY).isoformat())]
    assert rows(db, "SELECT COUNT(*) FROM xp_ledger WHERE reason_code='review'")[0][0] == 0


@pytest.mark.parametrize("expansion", ROOMS)
async def test_ac_ai_02_unversioned_report_ai_point(db, pack, expansion):
    """沒有 evidence 的舊路徑（報告重點標 origin ai）：同樣不建錯題、不挑戰、不改掌握度。"""
    lid = await db.add_lesson("jia", pack.pack_id, "c1", "p1", "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    before = await db.lessons("jia")
    await db.set_mastery("jia", pack.pack_id, "c1", 2, T0 + DAY)
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    rep = {"mode": "expedition", "stars": 0, "xp": 0,
           "concepts": [{"concept_id": "c1", "chapter_id": "ch1", "points": [ai_point(), ai_point("p2")]}]}
    await service.record_report(db, pack, "jia", rep, sid, T0 + 2 * DAY, expansion=expansion)
    assert [e["point_id"] for e in await db.lessons("jia")] == ["p1"] and await db.lessons("jia") == before
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts WHERE lesson_id=?", (lid,))[0][0] == 0
    assert rows(db, "SELECT interval_level, next_due FROM concept_mastery") == [(2, (T0 + DAY).isoformat())]


# ---------------------------------------------------------------- settlement_lesson_ops

@pytest.mark.parametrize("verdict", ["wrong", "ok"])
def test_ac_ai_02_settlement_ops_ignore_ai(verdict):
    lesson = {"id": 1, "pack_id": "pk", "concept_id": "c1", "point_id": "p1", "created_at": T0, "due_d1": T0 + DAY,
              "due_d7": T0 + 7 * DAY, "d1_end": T0 + 7 * DAY, "d1_done": False, "resolved_at": None}
    v = Visit("jia", 1, start=D2)
    e = v.answered(D2 + 5, 1, verdict, 3, item_id="fog-1", origin="ai")
    p = v.predicted(D2 + 6, 2, verdict, 3, item_id="fog-2", origin="ai")
    assert settlement_lesson_ops([lesson], {1: []}, [e, p]) == []


# ---------------------------------------------------------------- 學習紀錄標 origin ai

async def test_ac_ai_02_learning_record_marks_ai(db, pack):
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    v, ev = ai_visit(pack.pack_id)
    await store(db, v.events)
    await service.record_report(db, pack, "jia", versioned(v.visit_id, [ai_point()]), sid, T0 + 2 * DAY,
                                expansion=True, evidence=v.events)
    hist = await load_history(db, "jia")
    assert [(e["event_id"], e["origin"]) for e in hist if e["verb"] == "answered"] == [(ev["event_id"], "ai")]
    stored = (await db.reports("jia"))[0]
    assert stored["concepts"][0]["points"][0]["origin"] == "ai"
    assert stored["stats"]["ai_practice"] == 1 and stored["stats"]["by_concept"] == {}


# ---------------------------------------------------------------- 不在任何指標的分子或分母

def test_ac_ai_02_not_in_any_metric():
    v = Visit("jia", 1, start=D2)
    v.answered(D2 + 5, 1, "wrong", 3, item_id="fog-1", origin="ai")
    v.predicted(D2 + 6, 2, "wrong", 3, item_id="fog-2", origin="ai")
    m = personal_metrics(v.events)
    for k in METRICS:
        assert (m[k]["num"], m[k]["den"]) == (0, 0), k
    assert m["sure_wrong"].get("calibration") is None
    assert review_outcome(v.events) == {}                                        # 掌握度不看
    a = build_analysis(v.events, visit_id=v.visit_id)
    assert all(a["overall"][k]["den"] == 0 for k in METRICS)
    t = report_tallies(versioned(v.visit_id, [ai_point()]), v.events)
    assert t["concepts"] == {} and all(n == 0 for n, _ in t["skills"].values())


async def test_ac_ai_02_learner_model_excludes_ai(db, pack):
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    v, _ = ai_visit(pack.pack_id)
    await store(db, v.events)
    await service.record_report(db, pack, "jia", versioned(v.visit_id, [ai_point()]), sid, T0 + 2 * DAY,
                                evidence=v.events)
    m = await service.learner_model(db, "jia", T0 + 3 * DAY)
    assert all(c["answered"] == 0 for c in m["concepts"] if c["concept_id"] == "c1")
    assert all(s["answered"] == 0 for s in m["skills"])
    ea = m.get("expedition_analysis", {}).get(pack.pack_id)
    if ea is not None:
        assert all(ea["overall"][k]["den"] == 0 for k in METRICS)


def test_ac_ai_02_unversioned_tallies_skip_ai():
    """無版本報告（log 或 concepts[].points）裡標 origin ai 的列也不進概念地圖與雷達。"""
    with_log = {"mode": "expedition", "log": [{"qtype": "talk", "concept_id": "c1", "verdict": "wrong",
                                               "origin": "ai"}], "concepts": []}
    t = report_tallies(with_log)
    assert t["concepts"] == {} and t["skills"] == {}
    no_log = {"mode": "expedition", "concepts": [{"concept_id": "c1", "chapter_id": "ch1", "points": [ai_point()]}]}
    assert report_tallies(no_log)["concepts"] == {}
