"""W6-4：海上砲戰、吹牛大會的到期複習只記本人的有效、獨立作答（PM 2026-12-26；SPEC-EXP-SYNC §2.6、
SPEC-IFACE learning_report() 的 lesson_checks）。

PM 規則：複習失敗只在「本人親自給了有效、獨立的作答且答錯」時記一次。斷線、略過、單純逾時、隊友的結果、
看過答案之後的練習都不算本人答錯。這裡逐條走過兩種模式的每一條路徑：已經正確的路徑寫成回歸測試，
不正確的（看過答案之後的練習、部分正確）在這一批修正。"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from shared.protocol import ErrorCode, ProtocolError

from backend.game.naval import ANSWER_SEC
from backend.learning import service
from backend.tests.test_learning_review_hits import (DAY, T0, Clock, FibClocked, _lesson, db, draw, end_naval,  # noqa: F401
                                                     fib_hit, naval, naval_hit, payload, review_xp, rows, session)
from backend.tests.test_fib import TEAMS_2
from backend.tests.test_naval import right_answer, wrong_answer


def checks(g, user):
    return [(c["concept_id"], c["point_id"], c["success"]) for c in g.learning_report()[user]["lesson_checks"]]


def same_point(q, like):
    q.key["concept_id"], q.key["point_id"] = like.key["concept_id"], like.key["point_id"]
    return q


def sea_answer(g, user, q, ans, level=1):
    return g.handle(user, "SEA_ANSWER", payload("SEA_ANSWER", {"qid": q.qid, "level": level, "answer": ans}))


# ---------------------------------------------------------------- 砲戰：修正的路徑

def test_naval_practice_after_own_result_on_the_same_point_is_not_independent(pack):
    """答完一題（不論對錯）就收到更正與出處；同一場同一重點之後的作答是看過答案的練習，不列。"""
    clock = Clock()
    g = naval(pack, clock)
    q1 = draw(g, clock, "amy", "repair")
    sea_answer(g, "amy", q1, wrong_answer(q1))
    clock.t += 5
    q2 = same_point(draw(g, clock, "amy", "repair"), q1)
    sea_answer(g, "amy", q2, wrong_answer(q2))            # 看過答案之後又錯：不是本人新的答錯
    clock.t += 5
    q3 = same_point(draw(g, clock, "amy", "repair"), q1)
    sea_answer(g, "amy", q3, right_answer(q3))            # 看過答案之後答對：也不是獨立作答
    end_naval(g, clock)
    assert checks(g, "amy") == [(q1.key["concept_id"], q1.key["point_id"], False)]


def test_naval_timeout_shows_the_answer_so_later_answers_on_the_point_do_not_count(pack):
    clock = Clock()
    g = naval(pack, clock)
    q1 = draw(g, clock, "amy", "repair")
    clock.t += ANSWER_SEC + 2
    g.tick()                                              # 單純逾時：不列，但已送出更正
    assert g.gunners["amy"].current is None
    q2 = same_point(draw(g, clock, "amy", "repair"), q1)
    sea_answer(g, "amy", q2, wrong_answer(q2))
    end_naval(g, clock)
    assert checks(g, "amy") == []


def test_naval_partial_is_not_a_personal_wrong(pack):
    """部分正確不是答錯（PM：只有答錯才記失敗）；也不是答對。不列，同一重點之後的作答也看過答案了。"""
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, "amy", "repair")
    q.qtype, q.key["order"] = "chain", ["c1", "c2"]
    sea_answer(g, "amy", q, ["c1", "c9"])                 # 1/2 對 → partial
    assert g.gunners["amy"].answers[-1]["verdict"] == "partial"
    end_naval(g, clock)
    assert checks(g, "amy") == []


# ---------------------------------------------------------------- 砲戰：已經正確的路徑（回歸）

def test_naval_cancel_shows_nothing_and_a_later_answer_counts(pack):
    clock = Clock()
    g = naval(pack, clock)
    q1 = draw(g, clock, "amy", "repair")
    g.handle("amy", "SEA_CANCEL", payload("SEA_CANCEL", {"qid": q1.qid}))    # 略過：不列、不送更正
    q2 = same_point(draw(g, clock, "amy", "repair"), q1)
    sea_answer(g, "amy", q2, wrong_answer(q2))
    end_naval(g, clock)
    assert checks(g, "amy") == [(q1.key["concept_id"], q1.key["point_id"], False)]


def test_naval_disconnect_kick_rejoin_and_stale_resend(pack):
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, "amy", "repair")
    g.on_disconnect("amy")                                # 斷線（踢線同此）：題目作廢，不列
    g.on_reconnect("amy")
    with pytest.raises(ProtocolError) as ei:              # 重連後重送舊題的答案：拒絕
        sea_answer(g, "amy", q, wrong_answer(q))
    assert ei.value.code == ErrorCode.WRONG_STEP
    end_naval(g, clock)
    assert checks(g, "amy") == []


def test_naval_duplicate_answer_is_counted_once(pack):
    clock = Clock()
    g = naval(pack, clock)
    q = draw(g, clock, "amy", "repair")
    sea_answer(g, "amy", q, wrong_answer(q))
    with pytest.raises(ProtocolError):
        sea_answer(g, "amy", q, wrong_answer(q))          # 重複請求
    end_naval(g, clock)
    assert len(checks(g, "amy")) == 1


def test_naval_teammate_result_is_not_mine(pack):
    clock = Clock()
    g = naval(pack, clock, teams={"A": ["amy", "a1"], "B": ["ben"]})
    q1 = draw(g, clock, "a1", "repair")
    sea_answer(g, "a1", q1, wrong_answer(q1))             # 隊友答錯（更正只送給隊友本人）
    q2 = same_point(draw(g, clock, "amy", "repair"), q1)
    sea_answer(g, "amy", q2, right_answer(q2))            # 我沒看過答案：我的獨立作答
    end_naval(g, clock)
    assert checks(g, "amy") == [(q1.key["concept_id"], q1.key["point_id"], True)]
    assert checks(g, "a1") == [(q1.key["concept_id"], q1.key["point_id"], False)]


def test_naval_answers_kept_after_grace_expired(pack):
    clock = Clock()
    g = naval(pack, clock, teams={"A": ["amy", "a1"], "B": ["ben"]})
    q = draw(g, clock, "amy", "repair")
    sea_answer(g, "amy", q, wrong_answer(q))
    g.on_disconnect("amy")
    g.on_grace_expired("amy")                             # 離開前親自答錯的那一筆仍是本人的作答
    end_naval(g, clock)
    assert checks(g, "amy") == [(q.key["concept_id"], q.key["point_id"], False)]


# ---------------------------------------------------------------- 吹牛大會（回歸：各路徑已正確）

def bluff(clock, rounds=1):
    g = FibClocked(clock, teams=TEAMS_2, rounds=rounds)
    g.start()
    g.write_all()
    return g


def test_bluff_creator_advance_without_my_vote_is_not_an_answer():
    g = bluff(Clock())
    g.vote("a1", g.truth_id("a1"))
    g.act("a1", "ADVANCE")                                # 主持人（開房者）跳過：b1 沒投票
    rep = g.m.learning_report()
    assert rep["b1"]["lesson_checks"] == [] and len(rep["a1"]["lesson_checks"]) == 1


def test_bluff_duplicate_vote_and_resend_after_reveal():
    g = bluff(Clock(), rounds=2)
    g.vote("a1", g.fake_id("a1", "b1"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "FIB_VOTE", {"round": 1, "option_id": g.truth_id("a1")})
    g.vote("b1", g.truth_id("b1"))
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_VOTE", {"round": 1, "option_id": "o1"})   # 揭曉後重送
    assert [c["success"] for c in g.m.learning_report()["a1"]["lesson_checks"]] == [False]


def test_bluff_disconnect_pause_rejoin_then_vote_counts_once():
    g = bluff(Clock())
    g.vote("b1", g.truth_id("b1"))
    g.deliver(g.m.on_disconnect("a1"))                    # 暫停：不能投票，也沒有作答
    g.deliver(g.m.on_reconnect("a1"))
    g.vote("a1", g.fake_id("a1", "b1"))
    assert [c["success"] for c in g.m.learning_report()["a1"]["lesson_checks"]] == [False]


def test_bluff_leave_settles_and_only_revealed_rounds_are_answers():
    """主動離場即結算（#79）：已公布的輪次留著；投了票但沒公布的那一輪不是作答（沒有人看到結果）。"""
    g = FibClocked(Clock(), teams={"A": ["a1", "a2"], "B": ["b1"]}, rounds=2)
    g.start()
    g.write_all()
    g.vote("a1", g.fake_id("a1", "b1"))
    g.vote("a2", g.truth_id("a2"))
    g.vote("b1", g.truth_id("b1"))                        # 第 1 輪公布
    g.write_all()
    g.vote("a1", g.fake_id("a1", "b1"))                   # 第 2 輪：投了，還沒公布
    g.deliver(g.m.on_leave("a1"))
    assert g.m.finished
    rep = g.m.learning_report()
    assert {u: [c["success"] for c in rep[u]["lesson_checks"]] for u in rep} == {
        "a1": [False], "a2": [True], "b1": [True]}


def test_bluff_each_round_is_a_different_point():
    """同一場不重複出同一個重點：揭曉後不會有「看過答案之後」的同重點作答。"""
    g = FibClocked(Clock(), teams=TEAMS_2, rounds=3)
    assert len({(c, p.point_id) for c, p in g.m.questions}) == len(g.m.questions)


# ---------------------------------------------------------------- 寫入端

async def test_lesson_due_in_naval_and_bluff_at_once_records_one_attempt(db, pack, pack_dict):
    """同一錯題同時在砲戰與吹牛大會到期：兩份報告（Hub 以 user_lock 串行）只寫一筆嘗試、只發一次 XP。"""
    rep, target = naval_hit(pack, right=False)
    lid = await _lesson(db, pack, "amy", *target)
    frep = fib_hit(pack_dict, target, right=False)
    s1, s2 = await session(db, "naval", "amy"), await session(db, "fib", "amy")
    lock = asyncio.Lock()
    day = T0 + 2 * DAY
    await asyncio.gather(service.record_report(db, pack, "amy", rep, s1, day, lock=lock),
                         service.record_report(db, pack, "amy", frep, s2, day, lock=lock))
    assert rows(db, "SELECT COUNT(*), SUM(success) FROM lesson_attempts WHERE lesson_id=?", (lid,)) == [(1, 0)]
    assert review_xp(db, "amy") == 0
    for r, s in ((rep, s1), (frep, s2)):                  # 兩份報告都重送：不再寫
        assert await service.record_report(db, pack, "amy", r, s, day + timedelta(hours=1), lock=lock) is None
    assert rows(db, "SELECT COUNT(*) FROM lesson_attempts")[0][0] == 1
