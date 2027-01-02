"""AC-SYNC-06d（SPEC-EXP-SYNC §2.6、PM Q12）在真實對局：海上砲戰、吹牛大會的作答走 challenge()。

報告多一個只給 challenge() 用的欄位 `lesson_checks`（SPEC-IFACE §5.3）：本人每一筆已判定作答的
(concept_id, point_id, success, ago_s)。`concepts`（掌握度、錯題本、校準、雷達）不變。
窗口以作答時刻判定：occurred_at = record_report 的 now − ago_s（ago_s＝作答到報告產生的秒數，遊戲時鐘）。"""
from __future__ import annotations

import copy
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.game.fib import FibGame
from backend.game.naval import NavalGame
from backend.learning import service
from backend.learning.review import REVIEW_XP
from backend.store.db import Database
from backend.tests.test_fib import FAKES, TEAMS_2, Fib
from backend.tests.test_naval import Clock, answer, draw, payload

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)
CHECK_KEYS = {"concept_id", "point_id", "success", "ago_s"}


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "hits.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("amy", "ben", "a1", "b1"):
        await d.create_user(u, "h")
    return d


def rows(db, sql, params=()):
    con = sqlite3.connect(db.path)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def review_xp(db, user):
    return rows(db, "SELECT COALESCE(SUM(amount), 0) FROM xp_ledger WHERE username=? AND reason_code='review'",
                (user,))[0][0]


async def session(db, mode, user):
    return await db.create_session(f"R{mode}{random.random()}", "test-pack", {"mode": mode}, [(user, "A")])


# ---------------------------------------------------------------- 對局：naval

def naval(pack, clock, teams=None):
    g = NavalGame(pack, [], teams or {"A": ["amy"], "B": ["ben"]}, "amy", rng=random.Random(5), clock=clock)
    g.start()
    return g


def end_naval(g, clock):
    clock.t += 500
    g.tick()
    assert g.finished


def test_naval_report_lists_every_graded_answer_with_its_time(pack):
    clock = Clock()
    g = naval(pack, clock)
    q1 = draw(g, clock, "amy", "repair")
    answer(g, "amy", q1, 1, right=True)                  # 答對、押 1：現行報告完全沒有它
    t1 = clock.t
    clock.t += 10
    q2 = draw(g, clock, "amy", "repair")
    answer(g, "amy", q2, 1, right=False)                 # 答錯、押 1：也不在 concepts
    t2 = clock.t
    clock.t += 10
    q3 = draw(g, clock, "amy", "repair")
    g.handle("amy", "SEA_CANCEL", payload("SEA_CANCEL", {"qid": q3.qid}))   # 沒作答：不是一筆作答
    end_naval(g, clock)
    end = clock.t
    rep = g.learning_report()["amy"]
    checks = rep["lesson_checks"]
    assert [set(c) for c in checks] == [CHECK_KEYS, CHECK_KEYS]
    assert [(c["concept_id"], c["point_id"], c["success"]) for c in checks] == [
        (q1.key["concept_id"], q1.key["point_id"], True), (q2.key["concept_id"], q2.key["point_id"], False)]
    assert [c["ago_s"] for c in checks] == [end - t1, end - t2]
    assert rep["concepts"] == []                          # 押 1：照舊不進錯題本
    assert rep["lesson_checks"] is not g.learning_report()["amy"]["lesson_checks"]
    assert g.learning_report()["ben"]["lesson_checks"] == []


def test_naval_concepts_and_scores_unchanged(pack):
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, "amy", "repair")
    answer(g, "amy", q, 3, right=False)
    end_naval(g, clock)
    rep = g.learning_report()["amy"]
    assert [p["success"] for c in rep["concepts"] for p in c["points"]] == [False]
    assert rep["lesson_checks"][0]["success"] is False
    other = {k: v for k, v in rep.items() if k != "lesson_checks"}
    assert "lesson_checks" not in str(other)


def test_naval_ai_origin_questions_do_not_count(pack, monkeypatch):
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, "amy", "repair")
    q.key["origin"] = "ai"
    answer(g, "amy", q, 1, right=True)
    end_naval(g, clock)
    assert g.learning_report()["amy"]["lesson_checks"] == []


# ---------------------------------------------------------------- 對局：fib

class FibClocked(Fib):
    def __init__(self, clock, **kw):
        self.clock = clock
        super().__init__(clock=clock, **kw)


def test_fib_vote_on_the_truth_is_a_success_and_a_fake_a_failure():
    clock = Clock()
    g = FibClocked(clock, teams=TEAMS_2, rounds=2)
    g.start()
    g.write_all()
    clock.t += 5
    g.vote("a1", g.truth_id("a1"))
    clock.t += 5
    g.vote("b1", g.fake_id("b1", "a1"))
    p1 = g.m.questions[0]
    clock.t += 20
    g.write_all()
    g.vote("a1", g.fake_id("a1", "b1"))
    g.vote("b1", g.truth_id("b1"))
    p2 = g.m.questions[1]
    clock.t += 30
    rep = g.m.learning_report()
    assert rep["a1"]["lesson_checks"] == [
        {"concept_id": p1[0], "point_id": p1[1].point_id, "success": True, "ago_s": 55.0},
        {"concept_id": p2[0], "point_id": p2[1].point_id, "success": False, "ago_s": 30.0}]
    assert [c["success"] for c in rep["b1"]["lesson_checks"]] == [False, True]
    assert rep["a1"]["concepts"] == [] and rep["b1"]["concepts"] == []          # 計分與現行相同


def test_fib_no_vote_or_no_real_choice_is_not_an_answer():
    clock = Clock()
    g = FibClocked(clock, teams=TEAMS_2, rounds=2)
    g.start()
    g.write_all()
    g.vote("a1", g.truth_id("a1"))
    g.m.active.discard("b1")                             # b1 離開：沒投票，不是作答
    g.deliver(g.m._force_advance())
    rep = g.m.learning_report()
    assert [c["success"] for c in rep["a1"]["lesson_checks"]] == [True]
    assert rep["b1"]["lesson_checks"] == []
    solo = FibClocked(Clock(), teams={"A": ["a1"], "B": []}, rounds=1)
    solo.start()
    solo.write("a1")                                    # 只有自己的假說法和真話：只剩真話可選，不算知道
    solo.vote("a1", solo.truth_id("a1"))
    assert solo.m.learning_report()["a1"]["lesson_checks"] == []


def test_fib_checks_reveal_nothing_to_clients():
    clock = Clock()
    g = FibClocked(clock, teams=TEAMS_2, rounds=1)
    g.start()
    g.play_round()
    for u in g.users:
        assert all("lesson_checks" not in str(m) and "ago_s" not in str(m) for m in g.inbox[u])
    assert "lesson_checks" not in str(g.m.replay_data())


# ---------------------------------------------------------------- record_report 以真實報告

def _lesson(db_, pack, user, cid, pid, created=T0):
    return db_.add_lesson(user, pack.pack_id, cid, pid, "q", "c", 3, created, created + DAY, created + 7 * DAY)


def naval_hit(pack, right=True, level=1, user="amy"):
    """真實砲戰：amy 答第一題；回 (report, (concept_id, point_id))。"""
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, user, "repair")
    answer(g, user, q, level, right=right)
    end_naval(g, clock)
    return g.learning_report()[user], (q.key["concept_id"], q.key["point_id"])


def fib_hit(pack_dict, target, right=True):
    """真實吹牛大會，題目固定在 target 重點；a1 投真話（或 b1 的假說法）。"""
    clock = Clock()
    g = FibClocked(clock, teams=TEAMS_2, rounds=1, d=copy.deepcopy(pack_dict), concept_ids=(target[0],))
    g.m.questions = [q for q in g.m.questions if q[1].point_id == target[1]] or [
        (target[0], g.m.pack.concept(target[0]).point(target[1]))]
    g.start()
    g.write_all()
    g.vote("a1", g.truth_id("a1") if right else g.fake_id("a1", "b1"))
    g.vote("b1", g.truth_id("b1"))
    return g.m.learning_report()["a1"]


def daily_report(lid, cid, pid, verdict="ok"):
    return {"mode": "daily", "stars": 0, "xp": 0, "concepts": [],
            "daily": {"items": [{"item_id": "d2", "kind": "lesson", "concept_id": cid, "point_id": pid,
                                 "lesson_id": lid, "verdict": verdict}]}}


async def test_ac_sync_06d_real_naval_then_bluff_then_daily(db, pack, pack_dict):
    rep, target = naval_hit(pack)
    lid = await _lesson(db, pack, "amy", *target)
    day = T0 + 2 * DAY
    s1 = await session(db, "naval", "amy")
    assert await service.record_report(db, pack, "amy", rep, s1, day) is not None
    frep = fib_hit(pack_dict, target)
    s2 = await session(db, "fib", "amy")
    await service.record_report(db, pack, "amy", frep, s2, day + timedelta(hours=1))
    s3 = await session(db, "daily", "amy")
    await service.record_report(db, pack, "amy", daily_report(lid, *target), s3, day + timedelta(hours=2))
    att = rows(db, "SELECT round_no, window, success, source, source_key, occurred_at FROM lesson_attempts")
    assert [a[:5] for a in att] == [(1, "d1", 1, "naval", f"{s1}:amy:{target[0]}:{target[1]}")]
    assert datetime.fromisoformat(att[0][5]) == day - timedelta(seconds=rep["lesson_checks"][0]["ago_s"])
    assert review_xp(db, "amy") == REVIEW_XP
    assert rows(db, "SELECT d1_done, resolved_at FROM lesson_book WHERE id=?", (lid,)) == [(1, None)]


async def test_ac_sync_06d_real_bluff_only(db, pack, pack_dict):
    cid = pack.concepts[0].concept_id
    target = (cid, pack.concepts[0].points[0].point_id)
    lid = await _lesson(db, pack, "a1", *target)
    rep = fib_hit(pack_dict, target)
    s = await session(db, "fib", "a1")
    await service.record_report(db, pack, "a1", rep, s, T0 + 2 * DAY)
    assert rows(db, "SELECT lesson_id, success, source, source_key FROM lesson_attempts") == [
        (lid, 1, "bluff", f"{s}:a1:{target[0]}:{target[1]}")]
    assert review_xp(db, "a1") == REVIEW_XP


async def test_resend_and_two_matches_same_day_pay_once(db, pack):
    rep, target = naval_hit(pack)
    await _lesson(db, pack, "amy", *target)
    day = T0 + 2 * DAY
    s1 = await session(db, "naval", "amy")
    await service.record_report(db, pack, "amy", rep, s1, day)
    assert await service.record_report(db, pack, "amy", rep, s1, day) is None        # 重送
    rep2, _ = naval_hit(pack)
    s2 = await session(db, "naval", "amy")
    await service.record_report(db, pack, "amy", rep2, s2, day + timedelta(hours=3))
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 1
    assert review_xp(db, "amy") == REVIEW_XP


async def test_answer_time_decides_the_window(db, pack):
    """報告在 D1 開始後才寫，但作答在 D1 之前：不寫嘗試（窗口以作答時刻判定）。"""
    rep, target = naval_hit(pack)
    ago = rep["lesson_checks"][0]["ago_s"]
    await _lesson(db, pack, "amy", *target)
    s = await session(db, "naval", "amy")
    await service.record_report(db, pack, "amy", rep, s, T0 + DAY + timedelta(seconds=ago / 2))
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 0
    assert review_xp(db, "amy") == 0


async def test_wrong_bluff_answer_is_a_failed_d1_attempt(db, pack, pack_dict):
    cid = pack.concepts[0].concept_id
    target = (cid, pack.concepts[0].points[0].point_id)
    lid = await _lesson(db, pack, "a1", *target)
    s = await session(db, "fib", "a1")
    await service.record_report(db, pack, "a1", fib_hit(pack_dict, target, right=False), s, T0 + 2 * DAY)
    assert rows(db, "SELECT round_no, window, success, xp FROM lesson_attempts") == [(1, "d1", 0, 0)]
    assert rows(db, "SELECT d1_done FROM lesson_book WHERE id=?", (lid,)) == [(1,)]


async def test_other_scoring_is_the_same_with_or_without_the_field(tmp_path, pack):
    """沒有到期錯題時，有沒有 lesson_checks 寫出的東西完全相同（XP、錯題本、掌握度、校準、階段、獎章）。"""
    rep, _ = naval_hit(pack, right=False, level=3)
    dumps = []
    for i, r in enumerate((rep, {k: v for k, v in rep.items() if k != "lesson_checks"})):
        d = Database(str(tmp_path / f"same{i}.db"), clock=lambda: 1_700_000_000.0)
        await d.init()
        await d.create_user("amy", "h")
        sid = await session(d, "naval", "amy")
        upd = await service.record_report(d, pack, "amy", r, sid, T0)
        tables = {t: rows(d, f"SELECT * FROM {t} ORDER BY 1, 2")
                  for t in ("xp_ledger", "concept_mastery", "concept_results", "chapter_stage", "user_badges",
                            "lesson_attempts")}
        tables["lesson_book"] = rows(d, "SELECT username, pack_id, concept_id, point_id, quote, correction, "
                                        "bet_level, created_at, due_d1, due_d7 FROM lesson_book")
        dumps.append((upd, tables))
    assert dumps[0] == dumps[1]


async def test_old_reports_without_the_field_still_load(db, pack):
    lid = await _lesson(db, pack, "amy", pack.concepts[0].concept_id, pack.concepts[0].points[0].point_id)
    old = {"mode": "naval", "stars": 0, "xp": 0, "concepts": [{"concept_id": pack.concepts[0].concept_id,
           "chapter_id": pack.concepts[0].chapter_id, "points": [{"point_id": pack.concepts[0].points[0].point_id,
                                                               "bet": 2, "success": False, "wrong_text": "w",
                                                               "correction": "c"}]}]}
    s = await session(db, "naval", "amy")
    await service.record_report(db, pack, "amy", old, s, T0 + 2 * DAY)
    assert rows(db, "SELECT lesson_id, success, source FROM lesson_attempts") == [(lid, 0, "naval")]
    assert (await service.profile(db, "amy", T0 + 3 * DAY))["mode_counts"] == {"naval": 1}


_ = (FibGame, FAKES)
