"""到期判斷改用新規則（data-model §2.1「讀取」；修正 #73 的讀取端）。

daily_items 與 review()：未結案，且（now ∈ [due_d1, d1_end) 且 d1_done = 0），或 now ≥ due_d7。
d1_end 尚未有欄位時讀作 created_at + 7 天。"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.store.db import Database

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "due.db"))
    await d.init()
    await d.create_user("alice", "h")
    return d


async def _lesson_after_d7_failure_with_missed_d1(db, pack):
    """舊版寫的列：錯過 D1（d1_done = 0），D7 失敗後 due_d7 延到 t0 + 15 天。"""
    c = pack.concepts[0]
    lid = await db.add_lesson("alice", pack.pack_id, c.concept_id, c.points[0].point_id, "q", "c", 3,
                              T0, T0 + DAY, T0 + 7 * DAY)
    await db.update_lesson(lid, {"due_d7": T0 + 15 * DAY})
    return lid


async def test_daily_items_skips_lesson_in_gap_between_rounds(db, pack):
    lid = await _lesson_after_d7_failure_with_missed_d1(db, pack)
    items = await service.daily_items(db, pack, "alice", T0 + 10 * DAY, random.Random(1))
    assert all(i["lesson_id"] != lid for i in items)
    items = await service.daily_items(db, pack, "alice", T0 + 15 * DAY, random.Random(1))
    assert any(i["lesson_id"] == lid for i in items)


async def test_review_marks_gap_as_waiting(db, pack):
    await _lesson_after_d7_failure_with_missed_d1(db, pack)
    rv = await service.review(db, "alice", T0 + 10 * DAY)
    assert [e["due"] for e in rv["lessons"]] == ["waiting"]
    rv = await service.review(db, "alice", T0 + 2 * DAY)
    assert [e["due"] for e in rv["lessons"]] == ["d1"]
    rv = await service.review(db, "alice", T0 + 15 * DAY)
    assert [e["due"] for e in rv["lessons"]] == ["d7"]


async def test_daily_record_in_gap_gives_no_xp(db, pack):
    """#73：每日一橋在輪次空檔答對錯題，不補發第 1 天 XP。"""
    lid = await _lesson_after_d7_failure_with_missed_d1(db, pack)
    sid = await db.create_session("S1", pack.pack_id, {"mode": "daily"}, [("alice", "A")])
    c = pack.concepts[0]
    report = {"mode": "daily", "stars": 0, "xp": 0, "concepts": [],
              "daily": {"items": [{"item_id": "d1", "kind": "lesson", "concept_id": c.concept_id,
                                   "point_id": c.points[0].point_id, "lesson_id": lid, "verdict": "ok"}]}}
    up = await service.record_report(db, pack, "alice", report, sid, T0 + 10 * DAY)
    assert not [x for x in up["xp_awarded"] if x["reason"] == "review"]
    row = next(e for e in await db.lessons("alice") if e["id"] == lid)
    assert row["d1_done"] is False and row["resolved_at"] is None
