"""個人分析的對外入口（SPEC-EXP-LEARN §3、§5.1、§6）與讀取端整合。

- build_analysis：EXP_LOG／EXP_CLEAR／重播 visits[].expedition.analysis 的內容；16 KB 預算與截斷順序（§6）。
- learner_model：有版本的報告讀 evidence（教具獨立首答進概念、不進雷達，AC-EAI-13g P0）；
  expedition_analysis 為跨趟、依概念的同一套統計（GET /me/profile），只含本人。
- settlement_lesson_ops：lab-engine 在揭曉結算交易內寫 lesson_attempts 的純函式（SPEC-EXP-SYNC §2.6、§7.3）。
- AC-EAI-13e（學習讀取路徑的部分）：別人的私人字串不經 profile／history／review／replay 外洩。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.learning.analysis import (ANALYSIS_MAX_BYTES, apply_lesson_ops, build_analysis, load_history,
                                       settlement_lesson_ops)
from backend.learning.events import event_to_row
from backend.learning.stats import SUMMARY_VERSION, build_stats
from backend.store.db import Database
from backend.tests.learning_builders import Visit

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)
VAR = {"var1": {"variant_kind": ["reverse"]}}


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "an.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi", "bing"):
        await d.create_user(u, "h")
    return d


async def store(db, events):
    async with db.transaction() as tx:
        for e in events:
            tx.add_evidence(event_to_row(e))


def _jia_visit(n=1, start=0, pack_id="pk"):
    v = Visit("jia", n, start=start, pack_id=pack_id)
    v.predicted(start + 5, n * 10 + 1, "wrong", 3, settled=start + 40, item_id=f"sun{n}", context_id="ctx1")
    v.evidence(start + 50, n * 10 + 1, n * 10 + 1, "ok", "variant", item_id=f"sun{n}", context_id="ctx1")
    v.revised(start + 70, n * 10 + 5, n * 10 + 1, "ok", item_id="var1", context_id="ctx2")
    return v


# ---------------------------------------------------------------- build_analysis

def test_build_analysis_structure_and_values():
    v = _jia_visit()
    a = build_analysis(v.events, items=VAR, point_order={"c1": ["p1", "p2"]}, visit_id=v.visit_id)
    assert a["version"] == 1 and a["truncated"] is False
    o = a["overall"]
    assert (o["first"]["num"], o["first"]["den"]) == (0, 1)
    assert (o["repair"]["num"], o["repair"]["den"]) == (1, 1)
    assert (o["transfer"]["num"], o["transfer"]["den"]) == (1, 1)
    c = a["concepts"][0]
    assert c["concept_id"] == "c1" and c["next"] is None      # 已修正且已遷移：五條規則都不成立
    assert [p["point_id"] for p in c["points"]] == ["p1"]
    assert len(json.dumps(a, ensure_ascii=False).encode()) <= ANALYSIS_MAX_BYTES


def service_next_templates():
    from backend.learning.metrics import NEXT_TEMPLATES
    return set(NEXT_TEMPLATES)


def test_build_analysis_visit_scope_uses_history_for_flags():
    old = Visit("jia", 1, start=0)
    old.add("answer_seen", 5, encounter_id="e1", covers_item_ids=["sunX"], answer_kind="answer_card")
    new = Visit("jia", 2, start=1000)
    new.predicted(1010, 2, "ok", 2, item_id="sunX")
    a = build_analysis(old.events + new.events, visit_id=new.visit_id)
    assert (a["overall"]["first"]["den"], a["overall"]["supported"]["den"]) == (0, 1)   # seen_before → 受助


def test_build_analysis_truncation_order_keeps_core_numbers():
    evs = []
    for n in range(40):
        v = Visit("jia", n + 1, start=n * 1000)
        v.predicted(n * 1000 + 5, n + 1, "ok" if n % 3 else "wrong", 1 + n % 3, item_id=f"i{n}",
                    concept_id=f"c{n % 8}", point_id=f"p{n}", assistance=["hint"] if n % 5 == 0 else [])
        evs += v.events
    full = build_analysis(evs, max_bytes=None)
    size = len(json.dumps(full, ensure_ascii=False, separators=(",", ":")).encode())
    step1 = build_analysis(evs, max_bytes=size - 1)
    assert step1["truncated"] is True
    assert all("points" not in c for c in step1["concepts"])
    assert "by_confidence" in step1["overall"]["sure_wrong"]
    tiny = build_analysis(evs, max_bytes=1)
    assert tiny["truncated"] is True
    for m in [tiny["overall"]] + [c["metrics"] for c in tiny["concepts"]]:
        for k in ("first", "supported", "repair", "transfer", "sure_wrong"):
            assert set(m[k]) >= {"num", "den", "rate"}
        assert "by_confidence" not in m["sure_wrong"] and "sources" not in m["supported"]


def test_build_analysis_excludes_ai_and_other_packs():
    v = Visit("jia", 1)
    v.answered(10, 1, "wrong", 3, origin="ai", item_id="fog-ai")
    w = Visit("jia", 2, start=100, pack_id="other")
    w.predicted(110, 2, "ok", 2, item_id="o1")
    a = build_analysis(v.events + w.events, pack_id="pk")
    assert a["overall"]["first"]["den"] == 0 and a["overall"]["sure_wrong"]["den"] == 0


# ---------------------------------------------------------------- settlement_lesson_ops（lab-engine 用）

async def test_settlement_lesson_ops_write_in_one_tx(db, pack):
    lid = await db.add_lesson("jia", "pk", "c1", "p1", "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    v = Visit("jia", 1, start=2 * 86400)
    ev = v.predicted(2 * 86400 + 5, 1, "ok", 2, item_id="i1")
    lessons = await db.lessons("jia")
    attempts = {e["id"]: await db.lesson_attempts(e["id"]) for e in lessons}
    ops = settlement_lesson_ops(lessons, attempts, [ev])
    assert [(o["lesson_id"], o["attempt"]["window"], o["source_key"]) for o in ops] == [(lid, "d1", ev["event_id"])]
    async with db.transaction() as tx:
        apply_lesson_ops(tx, "jia", 9, ops, recorded_at=T0 + 3 * DAY)
    con = sqlite3.connect(db.path)
    assert con.execute("SELECT source, xp FROM lesson_attempts").fetchall() == [("expedition", 4)]
    assert con.execute("SELECT amount, reason_code FROM xp_ledger").fetchall() == [(4, "review")]
    assert con.execute("SELECT d1_done FROM lesson_book").fetchall() == [(1,)]
    # 同一事件再結算一次：沒有新動作
    lessons = await db.lessons("jia")
    attempts = {e["id"]: await db.lesson_attempts(e["id"]) for e in lessons}
    assert settlement_lesson_ops(lessons, attempts, [ev]) == []


def test_settlement_lesson_ops_ignore_assisted_ai_and_other_points():
    lesson = {"id": 1, "pack_id": "pk", "concept_id": "c1", "point_id": "p1", "created_at": T0, "due_d1": T0 + DAY,
              "due_d7": T0 + 7 * DAY, "d1_end": T0 + 7 * DAY, "d1_done": False, "resolved_at": None}
    v = Visit("jia", 1, start=2 * 86400)
    a = v.predicted(2 * 86400 + 5, 1, "ok", 2, item_id="i1", assistance=["hint"])
    b = v.answered(2 * 86400 + 6, 2, "ok", 2, item_id="fog", origin="ai")
    c = v.predicted(2 * 86400 + 7, 3, "ok", 2, item_id="i3", point_id="p2")
    assert settlement_lesson_ops([lesson], {1: []}, [a, b, c]) == []


# ---------------------------------------------------------------- learner_model 讀 evidence（AC-EAI-13g P0 整合）

async def test_ac_eai_13g_learner_model_reads_evidence(db, pack):
    s_old = await db.create_session("O", "pk", {"mode": "expedition"}, [("jia", "A")])
    await db.save_session_result(s_old, "jia", "expedition", {
        "mode": "expedition", "stars": 0, "xp": 0, "concepts": [], "expedition": {"pack_id": "pk"},
        "log": [{"qtype": "talk", "concept_id": "K", "verdict": "ok"}] * 2}, 0, 0, T0)
    v = Visit("jia", 2, start=1000)
    v.predicted(1010, 1, "ok", 2, item_id="sun-C1", concept_id="K", context_id="C1")
    v.predicted(1020, 2, "ok", 2, item_id="sun-C2", concept_id="K", context_id="C2")
    await store(db, v.events)
    s_new = await db.create_session("N", "pk", {"mode": "expedition"}, [("jia", "A")])
    async with db.transaction() as tx:
        tx.save_session_result(s_new, "jia", "expedition", {
            "mode": "expedition", "stars": 0, "xp": 0, "concepts": [], "expedition": {"pack_id": "pk"},
            "visit_id": v.visit_id, "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "log": []},
            0, 0, T0 + DAY, v.visit_id)
    m = await service.learner_model(db, "jia", T0 + 2 * DAY)
    k = next(c for c in m["concepts"] if c["concept_id"] == "K")
    assert (k["answered"], k["rate"], k["legacy"]) == (4, 1.0, True)
    skills = {s["qtype"]: s for s in m["skills"]}
    assert skills["talk"] == {"qtype": "talk", "answered": 2, "rate": 1.0}
    assert all(s["answered"] == 0 for q, s in skills.items() if q != "talk")
    ea = m["expedition_analysis"]["pk"]
    assert (ea["overall"]["first"]["num"], ea["overall"]["first"]["den"]) == (2, 2)
    assert ea["truncated"] is False


async def test_expedition_analysis_next_step_uses_due_lessons(db, pack):
    await db.add_lesson("jia", "pk", "c1", "p2", "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    v = Visit("jia", 1)
    v.predicted(10, 1, "ok", 2, item_id="i1", point_id="p1")
    await store(db, v.events)
    m = await service.learner_model(db, "jia", T0 + 2 * DAY, packs={"pk": pack_order_stub()})
    c1 = m["expedition_analysis"]["pk"]["concepts"][0]
    assert c1["next"]["template_id"] == "next.lesson_due" and c1["next"]["point_id"] == "p2"


def pack_order_stub():
    class _P:
        pack_id = "pk"

        class _C:
            concept_id = "c1"
            points = [type("P", (), {"point_id": f"p{i}"}) for i in (1, 2, 3)]
        concepts = [_C]
    return _P


async def test_load_history_round_trips_and_dedupes(db):
    v = Visit("jia", 1)
    v.predicted(10, 1, "ok", 2, item_id="i1")
    await store(db, v.events)
    hist = await load_history(db, "jia")
    assert [e["event_id"] for e in hist] == [e["event_id"] for e in v.events]


# ---------------------------------------------------------------- record_report 把 analysis 存進報告（重播保留當時結果）

async def test_record_report_attaches_analysis_for_versioned_visit(db, pack):
    v = _jia_visit(pack_id=pack.pack_id)                 # analysis 只計這個主題包（pack_id 篩選，§6）
    await store(db, v.events)
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    rep = {"mode": "expedition", "stars": 0, "xp": 0, "concepts": [], "visit_id": v.visit_id,
           "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "log": [],
           "expedition": {"pack_id": pack.pack_id}}
    await service.record_report(db, pack, "jia", rep, sid, T0 + DAY, evidence=v.events, expansion=True)
    r = await service.replay(db, sid, "jia")
    an = r["visits"][0]["expedition"]["analysis"]
    assert (an["overall"]["first"]["den"], an["overall"]["repair"]["num"]) == (1, 1)


# ---------------------------------------------------------------- AC-EAI-13e：學習讀取路徑不外洩

CANARY = "CANARY-B-7f3a"
CANARY_HINT = "CANARY-HINT-2c9e"


async def test_ac_eai_13e_learning_read_paths_only_own_data(db, pack):
    sid = await db.create_session("S13e", pack.pack_id, {"mode": "expedition"}, [("jia", "A"), ("yi", "A")])
    yi = Visit("yi", 2, pack_id=pack.pack_id)
    yi.add("hint_used", 3, encounter_id="e2", covers_item_ids=["i1"])
    yi.answered(10, 1, "wrong", 3, assistance=["hint"])
    await store(db, yi.events)
    yi_rep = {"mode": "expedition", "stars": 0, "xp": 0, "visit_id": yi.visit_id,
              "summary_version": SUMMARY_VERSION, "stats": build_stats([]),
              "concepts": [{"concept_id": "c1", "chapter_id": "ch1", "points": [
                  {"point_id": "p1", "bet": 3, "success": False, "wrong_text": CANARY, "correction": "c"}]}],
              "log": [{"qtype": "talk", "concept_id": "c1", "answer": CANARY, "prompt": CANARY_HINT,
                       "verdict": "wrong", "level": 3}],
              "expedition": {"pack_id": pack.pack_id}}
    await service.record_report(db, pack, "yi", yi_rep, sid, T0, evidence=yi.events, expansion=True)
    jia = _jia_visit()
    jia_rep = {"mode": "expedition", "stars": 0, "xp": 0, "visit_id": jia.visit_id, "concepts": [], "log": [],
               "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "expedition": {"pack_id": pack.pack_id}}
    await store(db, jia.events)
    await service.record_report(db, pack, "jia", jia_rep, sid, T0, evidence=jia.events, expansion=True)

    outputs = [await service.profile(db, "jia", T0 + DAY), await service.history(db, "jia"),
               await service.review(db, "jia", T0 + DAY), await service.replay(db, sid, "jia")]
    blob = json.dumps(outputs, ensure_ascii=False, default=str)
    assert CANARY not in blob and CANARY_HINT not in blob and yi.visit_id not in blob
    rp = outputs[3]
    assert len(rp["visits"]) == 1
    assert rp["visits"][0]["expedition"]["analysis"]["overall"]["supported"]["den"] == 0   # 不含乙的受助首答
    # 丙在 S 沒有任何趟次：KeyError（main 轉成 404 ROOM_NOT_FOUND）
    with pytest.raises(KeyError):
        await service.replay(db, sid, "bing")
    # 乙自己看得到
    own = json.dumps(await service.replay(db, sid, "yi"), ensure_ascii=False)
    assert CANARY in own
