"""每位玩家的報告彙總（QA W5 延遲漂移，docs/security/eai-p0-load.md §W5）。

record_report 不再於每次場次結束時讀出並解壓本人全部 session_results：改讀 user_report_agg 一列，並在
session_results 插入的同一筆交易更新。獎章與每個回報的數字必須與全量重算相同。不做時間斷言：以「解壓幾份
報告」計數。"""
from __future__ import annotations

import asyncio
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import backend.store.db as dbmod
from backend.learning import badges as badge_rules
from backend.learning import report_agg, service
from backend.store.db import Database, StorageError

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
COUNT_KEYS = ("points_first_ok", "chain_ok", "deep_questions", "flag_hits", "fog_hits", "repairs_ok")


class _Pack:
    pack_id = "test-pack"
    concepts = ()

    def activities(self):
        return iter(())


PACK = _Pack()


def _rand_report(r: random.Random) -> dict:
    mode = r.choice(("bridge", "solo", "expedition", "daily", "naval", "fib"))
    rep = {"mode": mode, "stars": r.choice((0, 1, 2, 3)), "xp": 0, "concepts": []}
    if mode == "daily":
        rep["daily"] = {"items": []}
    if r.random() < 0.7:
        rep["calibration"] = [r.choice((0, 1, 2, 3)) for _ in range(r.randint(0, 6))]
    if r.random() < 0.6:
        rep["flags"] = [r.random() < 0.7 for _ in range(r.randint(0, 5))]
    if r.random() < 0.8:
        rep["counts"] = {k: r.randint(0, 4) for k in r.sample(COUNT_KEYS, r.randint(1, len(COUNT_KEYS)))}
    return rep


def _full(reports, mastery=(), lessons=()):
    """全量重算（原本 record_report 的做法）。"""
    return service._stats_from(list(reports), list(mastery), list(lessons))


def _same_badges(a: dict, b: dict):
    assert badge_rules.evaluate(a) == badge_rules.evaluate(b)
    assert badge_rules.progress(a) == badge_rules.progress(b)
    for k in ("three_star_sessions", "daily_days", "long_intervals", "flips", *COUNT_KEYS):
        assert a.get(k) == b.get(k), k


# ---------------------------------------------------------------- 純函式：任意順序加入 = 依序全量

@pytest.mark.parametrize("seed", range(60))
def test_property_incremental_equals_full_fold(seed):
    r = random.Random(seed)
    n = r.randint(0, 140)
    reports = []
    for i in range(n):
        rep = _rand_report(r)
        day = r.randint(0, 40)
        rep["ended_at"] = (T0 + timedelta(days=day, seconds=r.choice((0, 0, 5)))).isoformat()   # 含同時刻
        rep["session_id"] = r.randint(1, 30)
        reports.append(rep)
    agg = report_agg.ReportAgg()
    for i, rep in enumerate(reports):                      # 送達順序 = 插入序（rowid）
        agg.add(rep)
        if r.random() < 0.2:
            agg = report_agg.ReportAgg.loads(agg.dumps())  # 存讀不改變結果
    order = sorted(range(n), key=lambda i: (reports[i]["ended_at"], reports[i]["session_id"], i))
    full = _full([reports[i] for i in order])
    inc = {**agg.report_stats(), "long_intervals": full["long_intervals"], "flips": full["flips"]}
    _same_badges(inc, full)


def test_fixed_samples_hit_every_tier_boundary():
    """固定樣本：準星 10／20／40 窗口、插旗 20 面、全島通明、每日同日去重。"""
    reps = [{"mode": "solo", "stars": 3, "calibration": [2] * 10, "ended_at": "2026-01-01T00:00:00+00:00",
             "session_id": 1},
            {"mode": "daily", "stars": 0, "flags": [True] * 19, "ended_at": "2026-01-02T00:00:00+00:00",
             "session_id": 2},
            {"mode": "daily", "stars": 0, "flags": [False], "calibration": [2] * 30,
             "ended_at": "2026-01-02T05:00:00+00:00", "session_id": 3, "counts": {"points_first_ok": 40}}]
    agg = report_agg.ReportAgg.fold(reps)
    full = _full(reps)
    _same_badges({**agg.report_stats(), "long_intervals": 0, "flips": 0}, full)
    assert badge_rules.evaluate(full)["sharpshooter"] == "gold"
    assert full["daily_days"] == 1


# ---------------------------------------------------------------- 資料庫

@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "agg.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi"):
        await d.create_user(u, "h")
    return d


@pytest.fixture
def unpacks(monkeypatch):
    """計數：session_results.report_json 被解壓（或解析）的次數。"""
    box = {"n": 0}
    real = dbmod._unpack_json

    def counting(value):
        box["n"] += 1
        return real(value)
    monkeypatch.setattr(dbmod, "_unpack_json", counting)
    return box


async def _session(db, user="jia"):
    return await db.create_session(f"S{id(object())}{random.random()}", "test-pack", {"mode": "solo"}, [(user, "A")])


async def _record(db, rep, user="jia", at=T0, **kw):
    sid = await _session(db, user)
    return await service.record_report(db, PACK, user, dict(rep), sid, at, **kw)


def _rows(db, sql, params=()):
    con = sqlite3.connect(db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


async def _full_db(db, user="jia"):
    return _full(await db.reports(user), await db.mastery_list(user), await db.lessons(user))


async def test_session_end_unpacks_no_stored_report(db, unpacks):
    r = random.Random(7)
    for i in range(30):
        await _record(db, _rand_report(r), at=T0 + timedelta(hours=i))
    before = unpacks["n"]
    await _record(db, _rand_report(r), at=T0 + timedelta(hours=40))
    assert unpacks["n"] - before == 0                     # 30 份舊報告一份都沒解壓
    agg = (await db.report_agg_state("jia"))["row"]
    assert agg["n_reports"] == 31


async def test_badges_identical_to_full_fold_over_random_sequence(db):
    """user_badges 只升不降：期望值 = 每次寫入後全量重算的獎章取歷來最高；LEARNING_UPDATE 的 new_badges 亦同。"""
    r = random.Random(11)
    best: dict[str, str] = {}
    for i in range(80):
        upd = await _record(db, _rand_report(r), at=T0 + timedelta(hours=i))
        assert upd is not None
        new = []
        for code, tier in badge_rules.evaluate(await _full_db(db)).items():
            if service._rank(tier) > service._rank(best.get(code)):
                best[code] = tier
                new.append(code)
        assert sorted(b["code"] for b in upd["new_badges"]) == sorted(new)
        assert dict(_rows(db, "SELECT badge_code, tier FROM user_badges WHERE username='jia'")) == best
    _same_badges(await service.user_stats(db, "jia"), await _full_db(db))


async def _seed_legacy(db, n, user="jia"):
    """舊資料庫：報告只在 session_results，沒有彙總列。"""
    r = random.Random(3)
    for i in range(n):
        sid = await _session(db, user)
        rep = _rand_report(r)
        await db.save_session_result(sid, user, rep["mode"], rep, rep["stars"], 0, T0 + timedelta(minutes=i))
    assert (await db.report_agg_state(user))["row"] is None


async def test_existing_db_builds_once_off_the_loop_then_reads_one_row(db, unpacks, monkeypatch):
    await _seed_legacy(db, 300)
    ticks = {"n": 0, "stop": False}

    async def ticker():
        while not ticks["stop"]:
            ticks["n"] += 1
            await asyncio.sleep(0)
    t = asyncio.create_task(ticker())
    unpacks["n"] = 0
    monkeypatch.setattr(service, "REPORT_AGG_PAGE", 50)
    await _record(db, _rand_report(random.Random(1)), at=T0 + timedelta(days=2))
    ticks["stop"] = True
    await t
    assert unpacks["n"] == 300                            # 一次重建：每份舊報告解壓一次
    assert ticks["n"] >= 300 // 50                        # 分批讓出事件迴圈（每批之間其他工作照跑）
    unpacks["n"] = 0
    await _record(db, _rand_report(random.Random(2)), at=T0 + timedelta(days=3))
    assert unpacks["n"] == 0
    _same_badges(await service.user_stats(db, "jia"), await _full_db(db))


async def test_version_or_rule_change_rebuilds(db, unpacks, monkeypatch):
    for i in range(5):
        await _record(db, _rand_report(random.Random(i)), at=T0 + timedelta(hours=i))
    monkeypatch.setattr(report_agg, "VERSION", "999:changed")
    unpacks["n"] = 0
    await _record(db, _rand_report(random.Random(9)), at=T0 + timedelta(hours=9))
    assert unpacks["n"] == 5
    assert (await db.report_agg_state("jia"))["row"]["version"] == "999:changed"


async def test_duplicate_report_counts_once(db):
    sid = await _session(db)
    rep = {"mode": "expedition", "stars": 3, "xp": 0, "concepts": [], "counts": {"chain_ok": 2}}
    assert await service.record_report(db, PACK, "jia", dict(rep), sid, T0, visit_id="v1") is not None
    assert await service.record_report(db, PACK, "jia", dict(rep), sid, T0, visit_id="v1") is None
    row = (await db.report_agg_state("jia"))["row"]
    assert row["n_reports"] == 1
    assert report_agg.ReportAgg.loads(row["agg_json"]).counts == {"chain_ok": 2}


async def test_concurrent_session_ends_lose_no_update(db):
    r = random.Random(5)
    await _record(db, _rand_report(r))
    reps = [_rand_report(r) for _ in range(2)]
    sids = [await _session(db) for _ in reps]
    out = await asyncio.gather(*(service.record_report(db, PACK, "jia", dict(rep), sid, T0 + timedelta(hours=1))
                                 for rep, sid in zip(reps, sids)), return_exceptions=True)
    ok = [o for o in out if isinstance(o, dict)]
    assert ok, out
    st = await db.report_agg_state("jia")
    if st["row"] is not None and st["row"]["n_reports"] == st["count"]:
        agg = report_agg.ReportAgg.loads(st["row"]["agg_json"])
        full = await _full_db(db)
        _same_badges({**agg.report_stats(), "long_intervals": full["long_intervals"], "flips": full["flips"]}, full)
    # 不論哪一筆先：之後的統計等於全量
    _same_badges(await service.user_stats(db, "jia"), await _full_db(db))
    assert st["count"] == 1 + len(ok)


async def test_rollback_leaves_both_tables_unchanged(db):
    await _record(db, _rand_report(random.Random(1)))
    before = (_rows(db, "SELECT COUNT(*) FROM session_results"), _rows(db, "SELECT * FROM user_report_agg"))
    db.inject_fault()
    with pytest.raises(StorageError):
        await _record(db, _rand_report(random.Random(2)), at=T0 + timedelta(hours=1))
    assert (_rows(db, "SELECT COUNT(*) FROM session_results"), _rows(db, "SELECT * FROM user_report_agg")) == before


async def test_report_deletion_invalidates_and_rebuilds(db, unpacks):
    for i in range(6):
        await _record(db, _rand_report(random.Random(i)), at=T0 + timedelta(hours=i))
    con = sqlite3.connect(db.path)
    con.execute("DELETE FROM session_results WHERE rowid = (SELECT MIN(rowid) FROM session_results)")
    con.commit()
    con.close()
    assert (await db.report_agg_state("jia"))["row"] is None
    unpacks["n"] = 0
    await _record(db, _rand_report(random.Random(8)), at=T0 + timedelta(hours=8))
    assert unpacks["n"] == 5
    _same_badges(await service.user_stats(db, "jia"), await _full_db(db))


async def test_write_outside_record_report_is_detected(db):
    """彙總之外寫入的 session_results（舊公開方法）：指紋不符 → 重建，不會少算。"""
    await _record(db, {"mode": "solo", "stars": 3, "xp": 0, "concepts": []})
    sid = await _session(db)
    await db.save_session_result(sid, "jia", "solo", {"mode": "solo", "stars": 3, "concepts": []}, 3, 0, T0)
    await _record(db, {"mode": "solo", "stars": 0, "xp": 0, "concepts": []}, at=T0 + timedelta(hours=2))
    st = await db.report_agg_state("jia")
    assert st["row"]["n_reports"] == st["count"] == 3
    assert report_agg.ReportAgg.loads(st["row"]["agg_json"]).three_star == 2


async def test_users_are_independent(db, unpacks):
    for i in range(10):
        await _record(db, _rand_report(random.Random(i)), user="yi", at=T0 + timedelta(hours=i))
    unpacks["n"] = 0
    await _record(db, _rand_report(random.Random(1)), user="jia")
    assert unpacks["n"] == 0


# ---------------------------------------------------------------- 同類路徑：錯題本

async def test_session_end_reads_only_open_lessons_and_flips_stay_exact(db, monkeypatch):
    """已結案的錯題只計數：record_report 不讀整本錯題本；錯題翻轉（flips）仍與全量相同。"""
    ids = [await db.add_lesson("jia", "test-pack", "c1", f"p{i}", "q", "c", 1, T0, T0 + timedelta(days=1),
                               T0 + timedelta(days=7)) for i in range(4)]
    con = sqlite3.connect(db.path)
    con.execute("UPDATE lesson_book SET resolved_at=? WHERE id IN (?, ?, ?)", (T0.isoformat(), *ids[:3]))
    con.commit()
    con.close()
    seen = []
    real = db.lessons

    async def spy(user):
        seen.append(user)
        return await real(user)
    monkeypatch.setattr(db, "lessons", spy)
    await _record(db, {"mode": "solo", "stars": 0, "xp": 0, "concepts": []})
    assert seen == []
    monkeypatch.setattr(db, "lessons", real)
    st = await service.user_stats(db, "jia")
    assert st["flips"] == 3 == (await _full_db(db))["flips"]


async def test_stale_aggregate_write_is_a_conflict_and_writes_nothing(db, monkeypatch):
    """並行：A 讀完彙總後，B 先寫入一份；A 的交易 require 不成立 → Conflict，重讀重做，兩份都算到。"""
    await _record(db, {"mode": "solo", "stars": 3, "xp": 0, "concepts": []})
    real = service.load_report_agg
    calls = {"n": 0}

    async def racing(d, user):
        agg = await real(d, user)
        calls["n"] += 1
        if calls["n"] == 1:                                # A 讀完之後、寫入之前，B 寫完
            sid = await _session(db)
            await d.save_session_result(sid, user, "solo", {"mode": "solo", "stars": 3, "concepts": []}, 3, 0, T0)
        return agg
    monkeypatch.setattr(service, "load_report_agg", racing)
    assert await _record(db, {"mode": "solo", "stars": 3, "xp": 0, "concepts": []}, at=T0 + timedelta(hours=1))
    assert calls["n"] == 2                                 # 第一次 Conflict，第二次重讀成功
    st = await db.report_agg_state("jia")
    assert st["row"]["n_reports"] == st["count"] == 3
    assert report_agg.ReportAgg.loads(st["row"]["agg_json"]).three_star == 3
