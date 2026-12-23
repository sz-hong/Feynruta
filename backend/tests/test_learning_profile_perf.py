"""GET /me/profile 與探險重播不在事件迴圈上讀整段歷史（QA W5 延遲漂移的最後一段）。

- profile：報告與證據分頁、在執行緒讀出並解壓，頁與頁之間事件迴圈照跑；獎章讀報告彙總，過期時重建並安全寫回；
  同一人同時多個請求合併成一次計算。輸出與原本的全量實作（_profile_full）相同。
- replay：只讀那一場的列。
以「讀了幾列、解壓幾份」計數，不做時間斷言。"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta, timezone

import pytest

import backend.store.db as dbmod
from backend.learning import service
from backend.learning.events import event_to_row
from backend.learning.stats import SUMMARY_VERSION
from backend.store.db import Database
from backend.tests.learning_builders import Visit, at

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=30)


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "prof.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi"):
        await d.create_user(u, "h")
    return d


@pytest.fixture
def unpacks(monkeypatch):
    box = {"n": 0}
    real = dbmod._unpack_json

    def counting(value):
        box["n"] += 1
        return real(value)
    monkeypatch.setattr(dbmod, "_unpack_json", counting)
    return box


async def _session(db, user, pack="pk"):
    return await db.create_session(f"P{random.random()}", pack, {"mode": "expedition"}, [(user, "A")])


async def _seed(db, rng: random.Random, user="jia", visits=8):
    """隨機歷史：探險趟（新版報告 + 證據，部分舊版只有 log）、其他模式報告、錯題、掌握度。"""
    att = 0
    for n in range(visits):
        sid = await _session(db, user, rng.choice(("pk", "pk2")))
        v = Visit(user, n + (1 if user == "jia" else 500), start=n * 3600.0, pack_id="pk")
        t = n * 3600.0
        log = []
        for _ in range(rng.randint(1, 6)):
            t += 5
            att += 1
            item = dict(item_id=rng.choice(("i1", "i2", "i3")), concept_id=rng.choice(("c1", "c2")),
                        point_id=rng.choice(("p1", "p2")), context_id=rng.choice(("x1", "x2")))
            verdict = rng.choice(("ok", "partial", "wrong"))
            if rng.random() < 0.5:
                v.predicted(t, att + (0 if user == "jia" else 9000), verdict if verdict != "partial" else "ok",
                            rng.choice((1, 2, 3)), **item)
            else:
                v.answered(t, att + (0 if user == "jia" else 9000), verdict, rng.choice((1, 2, 3)), **item)
            log.append({"qtype": rng.choice(("talk", "quiz", "chain")), "concept_id": item["concept_id"],
                        "verdict": verdict})
        async with db.transaction() as tx:
            for e in v.events:
                tx.add_evidence(event_to_row(e))
        stats = {"by_concept": {"c1": {"answered": 2, "ok": 1, "partial": 1, "wrong": 0}},
                 "by_qtype": {"talk": {"answered": 2, "ok": 1, "partial": 1, "wrong": 0}}, "ai_practice": 0}
        rep = {"mode": "expedition", "stars": rng.choice((0, 3)), "xp": 0, "concepts": [], "visit_id": v.visit_id,
               "calibration": [rng.choice((0, 1, 2, 3)) for _ in range(rng.randint(0, 4))],
               "counts": {"points_first_ok": rng.randint(0, 3)}, "expedition": {"pack_id": "pk"}, "log": log}
        if rng.random() < 0.7:
            rep.update(summary_version=SUMMARY_VERSION, stats=stats)
        await db.save_session_result(sid, user, "expedition", rep, rep["stars"], 0, T0 + timedelta(hours=n))
    for i in range(rng.randint(0, 4)):
        lid = await db.add_lesson(user, "pk", "c1", f"p{i % 2 + 1}", "q", "c", 1, T0, T0 + timedelta(days=1),
                                  T0 + timedelta(days=7))
        if rng.random() < 0.5:
            await db.update_lesson(lid, {"resolved_at": T0 + timedelta(days=2)})


@pytest.mark.parametrize("seed", range(12))
async def test_profile_identical_to_full_implementation_on_random_histories(db, seed, monkeypatch):
    """參考值：原本的全量實作（_profile_full），獎章也走原本的全量加總（不讀彙總）。"""
    rng = random.Random(seed)
    await _seed(db, rng, visits=rng.randint(0, 10))
    await _seed(db, rng, user="yi", visits=2)
    got = await service.profile(db, "jia", NOW)
    again = await service.profile(db, "jia", NOW)          # 第二次：彙總已寫回
    with monkeypatch.context() as m:
        m.setattr(service, "_agg_capable", lambda d: False)
        want = await service._profile_full(db, "jia", NOW)
    assert got == want == again


async def test_profile_unpacks_each_report_once_and_keeps_the_loop_ticking(db, unpacks, monkeypatch):
    await _seed(db, random.Random(1), visits=30)
    await service.user_stats(db, "jia")                  # 彙總先就緒（第一次重建另測）
    monkeypatch.setattr(service, "PROFILE_PAGE", 5)
    ticks = {"n": 0, "stop": False}

    async def ticker():
        while not ticks["stop"]:
            ticks["n"] += 1
            await asyncio.sleep(0)
    t = asyncio.create_task(ticker())
    unpacks["n"] = 0
    await service.profile(db, "jia", NOW)
    ticks["stop"] = True
    await t
    assert unpacks["n"] == 30                            # 原本 3 × 30（獎章、校準曲線、學習者模型各讀一次）
    assert ticks["n"] >= 30 // 5                         # 每頁之間讓出事件迴圈


async def test_stale_aggregate_rebuilt_by_profile_is_persisted(db, unpacks):
    await _seed(db, random.Random(2), visits=12)
    assert (await db.report_agg_state("jia"))["row"] is None
    await service.profile(db, "jia", NOW)
    st = await db.report_agg_state("jia")
    assert st["row"] is not None and st["row"]["n_reports"] == st["count"] == 12
    unpacks["n"] = 0
    await service.user_stats(db, "jia")
    assert unpacks["n"] == 0                             # 不必每次瀏覽都重建


async def test_persisting_a_rebuilt_aggregate_never_overwrites_a_newer_state(db, monkeypatch):
    """重建期間另一場結束（多一份報告）：指紋不符 → 不寫；之後照常重建，結果等於全量。"""
    await _seed(db, random.Random(3), visits=5)
    real = db.report_page_sync

    def racing(user, after, limit):
        page = real(user, after, limit)
        if after is None:                                # 讀完第一頁後，別的連線寫入一份新報告
            import sqlite3
            con = sqlite3.connect(db.path)
            con.execute("INSERT INTO session_results (session_id, username, mode, report_json, stars, xp, ended_at)"
                        " VALUES (999, 'jia', 'solo', '{\"mode\": \"solo\", \"stars\": 3, \"concepts\": []}', 3, 0,"
                        " '2027-01-01T00:00:00+00:00')")
            con.commit()
            con.close()
        return page
    monkeypatch.setattr(db, "report_page_sync", racing)
    await service.load_report_agg(db, "jia", persist=True)
    assert (await db.report_agg_state("jia"))["row"] is None     # 沒寫入過期結果
    monkeypatch.setattr(db, "report_page_sync", real)
    stats = await service.user_stats(db, "jia")
    full = service._stats_from(await db.reports("jia"), await db.mastery_list("jia"), await db.lessons("jia"))
    assert stats["three_star_sessions"] == full["three_star_sessions"]


async def test_concurrent_profile_requests_of_one_user_are_coalesced(db, unpacks):
    await _seed(db, random.Random(4), visits=10)
    await service.user_stats(db, "jia")
    unpacks["n"] = 0
    outs = await asyncio.gather(*(service.profile(db, "jia", NOW) for _ in range(6)))
    assert all(o == outs[0] for o in outs)
    assert unpacks["n"] == 10                            # 六個請求只算一次
    unpacks["n"] = 0
    await service.profile(db, "jia", NOW)                # 之後的請求照常重算（不是快取舊結果）
    assert unpacks["n"] == 10


async def test_replay_reads_only_that_sessions_rows(db, unpacks):
    await _seed(db, random.Random(5), visits=20)
    sid = await _session(db, "jia")
    for k in range(2):
        rep = {"mode": "expedition", "stars": 1, "xp": 2, "concepts": [], "expedition": {"pack_id": "pk"},
               "log": [{"qtype": "talk"}]}
        await db.save_session_result(sid, "jia", "expedition", rep, 1, 2, T0 + timedelta(days=5, minutes=k))
    want = await service._replay_full(db, sid, "jia")
    unpacks["n"] = 0
    got = await service.replay(db, sid, "jia")
    assert got == want and len(got["visits"]) == 2
    assert unpacks["n"] == 2


async def test_replay_errors_unchanged(db):
    await _seed(db, random.Random(6), visits=2)
    with pytest.raises(KeyError):
        await service.replay(db, 424242, "jia")
    sid = await _session(db, "yi")
    await db.save_session_result(sid, "yi", "expedition", {"mode": "expedition", "concepts": []}, 0, 0, T0)
    with pytest.raises(KeyError):                        # 自己沒有那一場的紀錄：與原本相同，是 KeyError
        await service.replay(db, sid, "jia")


_ = at


async def test_fixed_sample_profile_numbers(db):
    """固定樣本（#74 型）：新版兩趟 210＋40 題、一份 log 截成 200 筆的舊報告、一筆已結案錯題。"""
    sids = [await _session(db, "jia") for _ in range(3)]
    st1 = {"by_concept": {"c1": {"answered": 210, "ok": 209, "partial": 0, "wrong": 1}},
           "by_qtype": {"talk": {"answered": 210, "ok": 209, "partial": 0, "wrong": 1}}, "ai_practice": 0}
    st2 = {"by_concept": {"c1": {"answered": 40, "ok": 40, "partial": 0, "wrong": 0}},
           "by_qtype": {"quiz": {"answered": 40, "ok": 40, "partial": 0, "wrong": 0}}, "ai_practice": 0}
    for sid, st, h in ((sids[0], st1, 0), (sids[1], st2, 1)):
        rep = {"mode": "expedition", "stars": 3, "xp": 0, "concepts": [], "summary_version": SUMMARY_VERSION,
               "stats": st, "calibration": [2, 3], "expedition": {"pack_id": "pk"}}
        await db.save_session_result(sid, "jia", "expedition", rep, 3, 0, T0 + timedelta(hours=h))
    legacy = {"mode": "expedition", "stars": 0, "xp": 0, "concepts": [], "expedition": {"pack_id": "pk"},
              "log": [{"qtype": "talk", "concept_id": "c1", "verdict": "ok"}] * 200}
    await db.save_session_result(sids[2], "jia", "expedition", legacy, 0, 0, T0 + timedelta(hours=2))
    lid = await db.add_lesson("jia", "pk", "c1", "p1", "q", "c", 1, T0, T0 + timedelta(days=1), T0 + timedelta(days=7))
    await db.update_lesson(lid, {"resolved_at": T0 + timedelta(days=2)})
    p = await service.profile(db, "jia", NOW)
    c1 = next(c for c in p["learner_model"]["concepts"] if c["concept_id"] == "c1")
    assert (c1["answered"], c1["legacy"]) == (450, True)
    assert p["learner_model"]["legacy_log_capped"] is True
    assert [x["average"] for x in p["calibration_curve"]] == [2.5, 2.5]
    flipper = next(b for b in p["badges"] if b["code"] == "flipper")
    allit = next(b for b in p["badges"] if b["code"] == "all_lit")
    assert (flipper["tier"], allit["value"]) == ("bronze", 2)
    assert p["mode_counts"] == {"expedition": 3}


@pytest.mark.parametrize("seed", range(3))
async def test_profile_identical_with_pack_order_and_due_lessons(db, seed, monkeypatch):
    from backend.tests.test_learning_analysis import pack_order_stub
    rng = random.Random(100 + seed)
    await _seed(db, rng, visits=6)
    packs = {"pk": pack_order_stub()}
    now = T0 + timedelta(days=1, hours=1)
    got = await service.profile(db, "jia", now, packs=packs)
    with monkeypatch.context() as m:
        m.setattr(service, "_agg_capable", lambda d: False)
        want = await service._profile_full(db, "jia", now, packs=packs)
    assert got == want


@pytest.mark.parametrize("entry", ["profile", "user_stats"])
async def test_rebuilt_aggregate_persists_when_ended_at_order_differs_from_insertion(db, unpacks, monkeypatch, entry):
    """指紋的 max_rowid 是所有列的最大 rowid，不是排序最後一列的 rowid（時鐘調整、匯入資料）。"""
    monkeypatch.setattr(service, "PROFILE_PAGE", 2)
    monkeypatch.setattr(service, "REPORT_AGG_PAGE", 2)
    for k in range(5):                                   # 越晚寫入的 ended_at 越早
        sid = await _session(db, "jia")
        rep = {"mode": "solo", "stars": 3, "xp": 0, "concepts": [], "calibration": [k % 4]}
        await db.save_session_result(sid, "jia", "solo", rep, 3, 0, T0 - timedelta(hours=k))
    rebuilds = {"n": 0}
    real = service.report_agg.rebuild_chunk

    def counting(agg, rows):
        rebuilds["n"] += 1
        return real(agg, rows)
    monkeypatch.setattr(service.report_agg, "rebuild_chunk", counting)
    call = (lambda: service.profile(db, "jia", NOW)) if entry == "profile" else (lambda: service.user_stats(db, "jia"))
    await call()
    st = await db.report_agg_state("jia")
    assert st["row"] is not None and st["row"]["max_rowid"] == st["max_rowid"]
    rebuilds["n"] = 0
    await call()
    assert rebuilds["n"] == 0
