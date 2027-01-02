"""擴充房的結算事件只在結算交易寫 lesson_attempts（SPEC-EXP-SYNC §2.6，技術主管 W2 補充的兩點）。

- 擴充房：教具與文字入口結算事件的嘗試由 lab-engine 在結算交易以 settlement_lesson_ops／apply_lesson_ops 寫；
  record_report 收到同一趟的 evidence 時不再為這些事件寫嘗試，報告照常記錄、XP 不重發。
- 離組者在報告交出後才結算（SPEC-EXP-LAB 情境 (a)(iii)）：結算交易不撞 Duplicate，嘗試不漏。
- 一般房仍由 record_report 依報告／事件寫。
- settlement_lesson_ops 對空快取、同一趟稍早才建立的錯題不出錯也不誤寫。時間一律注入。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.learning.analysis import apply_lesson_ops, settlement_lesson_ops
from backend.learning.review import REVIEW_XP
from backend.learning.stats import SUMMARY_VERSION, build_stats
from backend.store.db import Database
from backend.tests.learning_builders import Visit

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)
D2 = 2 * DAY.total_seconds()


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "set.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    await d.create_user("jia", "h")
    return d


def rows(db, sql, params=()):
    con = sqlite3.connect(db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def review_xp(db):
    return sum(r[0] for r in rows(db, "SELECT amount FROM xp_ledger WHERE username='jia' AND reason_code='review'"))


def versioned(visit_id, points=()):
    return {"mode": "expedition", "stars": 0, "xp": 0, "visit_id": visit_id, "summary_version": SUMMARY_VERSION,
            "stats": build_stats([]), "concepts": [{"concept_id": "c1", "chapter_id": "ch1", "points": list(points)}]}


async def cache(db):
    lessons = await db.lessons("jia")
    return lessons, {e["id"]: await db.lesson_attempts(e["id"]) for e in lessons if e["resolved_at"] is None}


async def settle(db, sid, lessons, attempts, events, at):
    ops = settlement_lesson_ops(lessons, attempts, events)
    async with db.transaction() as tx:
        apply_lesson_ops(tx, "jia", sid, ops, recorded_at=at)
    return ops


async def setup(db, pack):
    lid = await db.add_lesson("jia", pack.pack_id, "c1", "p1", "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    sid = await db.create_session("S", pack.pack_id, {"mode": "expedition"}, [("jia", "A")])
    v = Visit("jia", 1, start=D2, pack_id=pack.pack_id)
    ev = v.predicted(D2 + 5, 1, "ok", 2, item_id="i1", point_id="p1")
    return lid, sid, v, ev


# ---------------------------------------------------------------- 結算交易先寫，報告後到

async def test_expansion_report_after_settlement_still_records(db, pack):
    lid, sid, v, ev = await setup(db, pack)
    assert ev["event_id"].endswith(":predicted:1")
    lessons, attempts = await cache(db)                       # 登島時載入的快取
    await settle(db, sid, lessons, attempts, v.events, T0 + 2 * DAY)
    assert rows(db, "SELECT source_key FROM lesson_attempts") == [(ev["event_id"],)]
    upd = await service.record_report(db, pack, "jia", versioned(v.visit_id, [{
        "point_id": "p1", "bet": 2, "success": True, "wrong_text": "w", "correction": "c"}]), sid,
        T0 + 2 * DAY + timedelta(hours=1), expansion=True, evidence=v.events)
    assert upd is not None                                    # 不是被當成重送
    assert rows(db, "SELECT COUNT(*) FROM session_results WHERE session_id=?", (sid,))[0][0] == 1
    assert rows(db, "SELECT lesson_id, source_key FROM lesson_attempts") == [(lid, ev["event_id"])]
    assert review_xp(db) == REVIEW_XP                         # 只有結算交易發的那一次
    assert all(x["reason"] != "review" for x in upd["xp_awarded"])


# ---------------------------------------------------------------- 報告先到，離組者後結算（情境 (a)(iii)）

async def test_expansion_report_first_then_settlement_does_not_collide(db, pack):
    lid, sid, v, ev = await setup(db, pack)
    lessons, attempts = await cache(db)                       # 快取在報告之前載入
    upd = await service.record_report(db, pack, "jia", versioned(v.visit_id), sid, T0 + 2 * DAY,
                                      expansion=True, evidence=v.events)
    assert upd is not None
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 0      # 報告不替結算事件寫嘗試
    assert review_xp(db) == 0
    await settle(db, sid, lessons, attempts, v.events, T0 + 2 * DAY)       # 不撞 Duplicate
    assert rows(db, "SELECT lesson_id, window, source_key FROM lesson_attempts") == [(lid, "d1", ev["event_id"])]
    assert review_xp(db) == REVIEW_XP


async def test_expansion_covered_point_report_does_not_challenge(db, pack):
    """擴充房：報告的重點若已有結算事件，報告也不以 now 再挑戰（同一重點的嘗試只來自結算交易）。"""
    _, sid, v, _ = await setup(db, pack)
    await service.record_report(db, pack, "jia", versioned(v.visit_id, [{
        "point_id": "p1", "bet": 2, "success": True, "wrong_text": "w", "correction": "c"}]), sid,
        T0 + 2 * DAY, expansion=True, evidence=v.events)
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 0


# ---------------------------------------------------------------- 一般房不變

async def test_general_room_report_still_writes_event_attempts(db, pack):
    lid, sid, v, ev = await setup(db, pack)
    await service.record_report(db, pack, "jia", versioned(v.visit_id), sid, T0 + 2 * DAY,
                                expansion=False, evidence=v.events)
    assert rows(db, "SELECT lesson_id, source, source_key FROM lesson_attempts") == [
        (lid, "expedition", ev["event_id"])]
    assert review_xp(db) == REVIEW_XP


# ---------------------------------------------------------------- settlement_lesson_ops 邊界

def test_settlement_ops_empty_cache():
    v = Visit("jia", 1, start=D2)
    ev = v.predicted(D2 + 5, 1, "ok", 2, item_id="i1")
    assert settlement_lesson_ops([], {}, [ev]) == []
    assert settlement_lesson_ops(None, None, [ev]) == []
    assert settlement_lesson_ops([], {}, []) == []


def test_settlement_ops_lesson_created_earlier_in_same_visit():
    """同一趟稍早建立的錯題（快取裡還沒有嘗試清單、時間欄可能是字串）：未到 D1，不寫。"""
    created = T0 + timedelta(seconds=D2 + 10)
    lesson = {"id": 7, "pack_id": "pk", "concept_id": "c1", "point_id": "p1", "created_at": created.isoformat(),
              "due_d1": (created + DAY).isoformat(), "due_d7": (created + 7 * DAY).isoformat(),
              "d1_end": None, "d1_done": False, "resolved_at": None}
    v = Visit("jia", 1, start=D2)
    ev = v.predicted(D2 + 60, 1, "ok", 2, item_id="i1")
    assert settlement_lesson_ops([lesson], {}, [ev]) == []
    # 同一筆錯題在下一趟到期後：快取沒有它的嘗試清單也照常寫
    v2 = Visit("jia", 2, start=D2 + DAY.total_seconds() + 100)
    ev2 = v2.predicted(D2 + DAY.total_seconds() + 200, 1, "ok", 2, item_id="i1")
    ops = settlement_lesson_ops([lesson], {}, [ev2])
    assert [(o["lesson_id"], o["attempt"]["window"], o["source_key"]) for o in ops] == [(7, "d1", ev2["event_id"])]
