"""record_report 單一交易與 lesson_attempts（SPEC-EXP-SYNC §2.3、§2.6；data-model §2.1；SPEC-EXP-LEARN §4、§5.2）。

AC-SYNC-04、AC-SYNC-06b、06c、06d 的整合部分；§5.2 行為差異表（partial 只在擴充房不建錯題、參與摘要、
間隔複習只看獨立首答、同一重點取第一筆、再挑戰用事件 occurred_at）。時間一律注入。"""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.learning import service
from backend.learning.review import REVIEW_XP
from backend.learning.stats import SUMMARY_VERSION, build_stats
from backend.store.db import Database, StorageError
from backend.tests.learning_builders import Visit, at

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "rec.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi"):
        await d.create_user(u, "h")
    return d


def rows(db, sql, params=()):
    con = sqlite3.connect(db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


async def session(db, mode="expedition", user="jia"):
    return await db.create_session(f"R{mode}{id(object())}", "test-pack", {"mode": mode}, [(user, "A")])


def point(pid, bet, success, verdict=None, **kw):
    p = {"point_id": pid, "bet": bet, "success": success, "wrong_text": "w", "correction": "c", **kw}
    if verdict:
        p["verdict"] = verdict
    return p


def report(mode, points, concept="c1", **kw):
    r = {"mode": mode, "stars": 0, "xp": 0, "concepts": [{"concept_id": concept, "chapter_id": "ch1",
                                                         "points": points}]}
    r.update(kw)
    return r


async def lesson_in_d1(db, pack, user="jia", pid="p1"):
    lid = await db.add_lesson(user, pack.pack_id, "c1", pid, "q", "c", 3, T0, T0 + DAY, T0 + 7 * DAY)
    return lid


def review_xp(db, user="jia"):
    return sum(r[0] for r in rows(db, "SELECT amount FROM xp_ledger WHERE username=? AND reason_code='review'",
                                  (user,)))


# ---------------------------------------------------------------- AC-SYNC-04：同一份報告寫兩次只寫一次

async def test_ac_sync_04_same_visit_twice_writes_once(db, pack):
    sid = await session(db)
    rep = report("expedition", [point("p1", 3, False)], visit_id="v_1")
    first = await service.record_report(db, pack, "jia", rep, sid, T0)
    again = await service.record_report(db, pack, "jia", rep, sid, T0)
    assert first is not None and first["lesson_added"] == 1
    assert again is None                                  # 第二次沒有 LEARNING_UPDATE
    assert rows(db, "SELECT COUNT(*) FROM session_results")[0][0] == 1
    assert rows(db, "SELECT COUNT(*) FROM lesson_book")[0][0] == 1
    assert rows(db, "SELECT COUNT(*) FROM concept_results")[0][0] == 1


async def test_non_expedition_reports_use_session_visit_key(db, pack):
    sid = await session(db, "naval")
    rep = report("naval", [point("p1", 1, True)])
    assert await service.record_report(db, pack, "jia", rep, sid, T0) is not None
    assert await service.record_report(db, pack, "jia", rep, sid, T0) is None
    assert rows(db, "SELECT visit_id FROM session_results") == [(f"s{sid}",)]


async def test_storage_failure_writes_nothing(db, pack):
    sid = await session(db)
    db.inject_fault()
    with pytest.raises(StorageError):
        await service.record_report(db, pack, "jia", report("expedition", [point("p1", 3, False)],
                                                            visit_id="v_2"), sid, T0)
    for table in ("session_results", "lesson_book", "concept_results", "concept_mastery", "xp_ledger"):
        assert rows(db, f"SELECT COUNT(*) FROM {table}")[0][0] == 0, table


async def test_extra_statements_join_the_same_transaction(db, pack):
    """main 的存檔與探險 XP 可經 extra 併入同一筆交易（SPEC-EXP-SYNC §2.3）。"""
    sid = await session(db)

    def extra(tx):
        tx.add_xp("jia", sid, 7, "expedition")
        tx.save_expedition("jia", pack.pack_id, {"lights": 7})

    rep = report("expedition", [point("p1", 1, True)], visit_id="v_3")
    await service.record_report(db, pack, "jia", rep, sid, T0, extra=extra)
    await service.record_report(db, pack, "jia", rep, sid, T0, extra=extra)
    assert rows(db, "SELECT amount FROM xp_ledger WHERE reason_code='expedition'") == [(7,)]


# ---------------------------------------------------------------- AC-SYNC-06d：砲戰、吹牛大會、每日一橋同一輪只計一次

def daily_report(lid, verdict="ok", item_id="d2"):
    return {"mode": "daily", "stars": 0, "xp": 0, "concepts": [],
            "daily": {"items": [{"item_id": item_id, "kind": "lesson", "concept_id": "c1", "point_id": "p1",
                                 "lesson_id": lid, "verdict": verdict}]}}


async def test_ac_sync_06d_naval_bluff_daily_same_day(db, pack):
    lid = await lesson_in_d1(db, pack)
    day = T0 + 2 * DAY
    s1 = await session(db, "naval")
    await service.record_report(db, pack, "jia", report("naval", [point("p1", 1, True)]), s1, day)
    s2 = await session(db, "fib")
    await service.record_report(db, pack, "jia", report("fib", [point("p1", 1, True)]), s2,
                                day + timedelta(hours=1))
    s3 = await session(db, "daily")
    await service.record_report(db, pack, "jia", daily_report(lid), s3, day + timedelta(hours=2))
    att = rows(db, "SELECT lesson_id, round_no, window, success, source, source_key, xp FROM lesson_attempts")
    assert att == [(lid, 1, "d1", 1, "naval", f"{s1}:jia:c1:p1", REVIEW_XP)]
    assert review_xp(db) == REVIEW_XP


async def test_ac_sync_06d_bluff_only(db, pack):
    lid = await lesson_in_d1(db, pack)
    s2 = await session(db, "fib")
    await service.record_report(db, pack, "jia", report("fib", [point("p1", 1, True)]), s2, T0 + 2 * DAY)
    assert rows(db, "SELECT lesson_id, source, source_key FROM lesson_attempts") == [(lid, "bluff",
                                                                                      f"{s2}:jia:c1:p1")]
    assert review_xp(db) == REVIEW_XP


async def test_daily_lesson_attempt_key(db, pack):
    lid = await lesson_in_d1(db, pack)
    s = await session(db, "daily")
    await service.record_report(db, pack, "jia", daily_report(lid, item_id="d2"), s, T0 + 2 * DAY)
    assert rows(db, "SELECT source, source_key FROM lesson_attempts") == [("daily", f"{s}:jia:d2")]


# ---------------------------------------------------------------- AC-SYNC-06b：交錯時每日一橋先 commit

async def test_ac_sync_06b_conflict_rereads_and_retries_once(db, pack, monkeypatch):
    lid = await lesson_in_d1(db, pack)
    s_daily = await session(db, "daily")
    s_exp = await session(db)
    real = service._read_state
    calls = {"n": 0}

    async def interleaved(*a, **k):
        state = await real(*a, **k)
        calls["n"] += 1
        if calls["n"] == 1:      # 探險讀完之後、交易之前，每日一橋先 commit
            await service.record_report(db, pack, "jia", daily_report(lid), s_daily, T0 + 2 * DAY)
        return state

    monkeypatch.setattr(service, "_read_state", interleaved)
    up = await service.record_report(db, pack, "jia", report("expedition", [point("p1", 1, True)],
                                                             visit_id="v_9"), s_exp, T0 + 2 * DAY)
    assert up is not None and calls["n"] == 3          # 探險讀、每日一橋讀、探險重讀
    assert rows(db, "SELECT source, source_key FROM lesson_attempts") == [("daily", f"{s_daily}:jia:d2")]
    assert review_xp(db) == REVIEW_XP
    assert rows(db, "SELECT COUNT(*) FROM session_results WHERE visit_id='v_9'")[0][0] == 1


async def test_user_lock_serializes_read_and_write(db, pack):
    lock = asyncio.Lock()
    lid = await lesson_in_d1(db, pack)
    s_daily, s_naval = await session(db, "daily"), await session(db, "naval")
    await asyncio.gather(
        service.record_report(db, pack, "jia", daily_report(lid), s_daily, T0 + 2 * DAY, lock=lock),
        service.record_report(db, pack, "jia", report("naval", [point("p1", 1, True)]), s_naval, T0 + 2 * DAY,
                              lock=lock))
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 1
    assert review_xp(db) == REVIEW_XP


# ---------------------------------------------------------------- AC-SYNC-06c：新版寫的列在舊版 challenge 下安全

def _legacy_challenge(entry, success, now):
    """現行 review.py:31-41（新契約前）的原樣複本。"""
    if entry.get("resolved_at") is not None or now < entry["due_d1"]:
        return {"xp": 0, "flipped": False}
    if now < entry["due_d7"]:
        if entry.get("d1_done"):
            return {"xp": 0, "flipped": False}
        return {"d1_done": True, "xp": REVIEW_XP if success else 0, "flipped": False}
    if success:
        return {"resolved_at": now, "xp": REVIEW_XP, "flipped": True}
    return {"due_d7": now + timedelta(days=7), "xp": 0, "flipped": False}


async def test_ac_sync_06c_db_rows_safe_for_old_version(db, pack):
    created = datetime(2026, 12, 1, tzinfo=timezone.utc)
    lid = await db.add_lesson("jia", pack.pack_id, "c1", "p1", "q", "c", 3, created, created + DAY, created + 7 * DAY)
    s = await session(db, "daily")
    await service.record_report(db, pack, "jia", daily_report(lid, "wrong"), s,
                                datetime(2026, 12, 8, tzinfo=timezone.utc))
    e = next(x for x in await db.lessons("jia") if x["id"] == lid)
    assert e["due_d7"] == datetime(2026, 12, 15, tzinfo=timezone.utc) and e["d1_done"] is True
    t10 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert not ((e["due_d1"] <= t10 and not e["d1_done"]) or e["due_d7"] <= t10)   # 舊版 daily_items 不出題
    assert _legacy_challenge(e, True, t10)["xp"] == 0
    assert _legacy_challenge(e, True, datetime(2026, 12, 15, tzinfo=timezone.utc))["xp"] == REVIEW_XP


# ---------------------------------------------------------------- §5.2：partial 只在擴充房不建錯題

async def test_partial_creates_lesson_only_in_normal_room(db, pack):
    s1 = await session(db)
    rep = report("expedition", [point("p1", 3, False, verdict="partial")], visit_id="v_a")
    assert (await service.record_report(db, pack, "jia", rep, s1, T0))["lesson_added"] == 1
    s2 = await session(db, user="yi")
    rep = report("expedition", [point("p1", 3, False, verdict="partial")], visit_id="v_b")
    assert (await service.record_report(db, pack, "yi", rep, s2, T0, expansion=True))["lesson_added"] == 0


async def test_ai_origin_points_never_create_lessons(db, pack):
    s = await session(db)
    rep = report("expedition", [point("p1", 3, False, verdict="wrong", origin="ai")], visit_id="v_c")
    assert (await service.record_report(db, pack, "jia", rep, s, T0))["lesson_added"] == 0


# ---------------------------------------------------------------- §5.2：參與摘要

async def test_participation_report_writes_only_the_summary(db, pack):
    s = await session(db)
    rep = {"mode": "expedition", "kind": "participation", "stars": 0, "xp": 0, "visit_id": "v_p",
           "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "log": [], "concepts": []}
    up = await service.record_report(db, pack, "jia", rep, s, T0)
    assert up == {"xp_awarded": [], "new_badges": [], "lesson_added": 0, "stage_changes": []}
    assert rows(db, "SELECT COUNT(*) FROM session_results")[0][0] == 1
    for table in ("concept_results", "concept_mastery", "lesson_book", "xp_ledger", "chapter_stage"):
        assert rows(db, f"SELECT COUNT(*) FROM {table}")[0][0] == 0, table


# ---------------------------------------------------------------- §4.5：間隔複習只看獨立首答

def _versioned(points, concept="c1", visit_id="v_e"):
    return report("expedition", points, concept=concept, visit_id=visit_id, summary_version=SUMMARY_VERSION,
                  stats=build_stats([]))


async def test_versioned_report_without_independent_first_keeps_interval(db, pack):
    await db.set_mastery("jia", pack.pack_id, "c1", 2, T0 - DAY)
    s = await session(db)
    v = Visit("jia", 7, pack_id=pack.pack_id)
    v.predicted(10, 1, "ok", 2, item_id="i1", point_id="p1", assistance=["hint"])
    await service.record_report(db, pack, "jia", _versioned([point("p1", 2, True)], visit_id=v.visit_id), s, T0,
                                evidence=v.events)
    assert rows(db, "SELECT interval_level FROM concept_mastery") == [(2,)]
    assert review_xp(db) == 0


async def test_versioned_report_uses_first_independent_result(db, pack):
    await db.set_mastery("jia", pack.pack_id, "c1", 2, T0 - DAY)
    s = await session(db)
    v = Visit("jia", 8, pack_id=pack.pack_id)
    v.predicted(10, 1, "wrong", 1, item_id="i1", point_id="p1")
    v.answered(20, 2, "ok", 2, item_id="i2", point_id="p1")
    await service.record_report(db, pack, "jia", _versioned([point("p1", 1, False), point("p1", 2, True)],
                                                            visit_id=v.visit_id), s, T0, evidence=v.events)
    assert rows(db, "SELECT interval_level FROM concept_mastery") == [(0,)]          # 錯後改對不算全對


# ---------------------------------------------------------------- 再挑戰用事件的 occurred_at（AC-EAI-13c-3 iii 整合）

async def test_expedition_challenge_uses_event_time_not_settlement_time(db, pack):
    lid = await lesson_in_d1(db, pack)
    s = await session(db)
    v = Visit("jia", 9, start=DAY.total_seconds() - 100, pack_id=pack.pack_id)
    ev = v.predicted(DAY.total_seconds() - 10, 1, "ok", 2, item_id="i1", point_id="p1")   # due_d1 − 10 秒
    await service.record_report(db, pack, "jia", _versioned([point("p1", 2, True)], visit_id=v.visit_id), s,
                                T0 + DAY + timedelta(hours=1), evidence=v.events)
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 0
    v2 = Visit("jia", 10, start=DAY.total_seconds() + 50, pack_id=pack.pack_id)
    ev2 = v2.predicted(DAY.total_seconds() + 60, 2, "ok", 2, item_id="i9", point_id="p1")
    s2 = await session(db)
    await service.record_report(db, pack, "jia", _versioned([point("p1", 2, True)], visit_id=v2.visit_id), s2,
                                T0 + 3 * DAY, evidence=v2.events)
    got = rows(db, "SELECT lesson_id, window, source, source_key, occurred_at FROM lesson_attempts")
    assert got == [(lid, "d1", "expedition", ev2["event_id"], (T0 + DAY + timedelta(seconds=60)).isoformat())]
    assert ev["event_id"] != ev2["event_id"] and at(0)


async def test_assisted_or_ai_events_do_not_retrieve(db, pack):
    await lesson_in_d1(db, pack)
    s = await session(db)
    v = Visit("jia", 11, start=2 * DAY.total_seconds(), pack_id=pack.pack_id)
    v.predicted(2 * DAY.total_seconds() + 5, 1, "ok", 2, item_id="i1", point_id="p1", assistance=["hint"])
    v.answered(2 * DAY.total_seconds() + 6, 2, "ok", 2, item_id="fog-ai", point_id="p1", origin="ai")
    await service.record_report(db, pack, "jia", _versioned([], visit_id=v.visit_id), s, T0 + 3 * DAY,
                                evidence=v.events)
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 0
