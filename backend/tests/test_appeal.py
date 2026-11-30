"""interfaces §4.6：申訴 APPEAL（FR-JUDGE-4），兩種判定模式皆可用。"""
from __future__ import annotations

import pytest

from backend.tests.test_machine_ai import AIGame
from shared.protocol import ErrorCode, Step

TEAMS_2V2 = {"A": ["a1", "a2"], "B": ["b1", "b2"]}
TEAMS_1V1 = {"A": ["a1"], "B": ["b1"]}
REASON = "我覺得判錯了"


def appeal(g, user, sid):
    res, _ = g.act(user, "APPEAL", {"stone_id": sid, "reason": REASON})
    return res


def point(g, cid, pid):
    return next(p for p in g.concept(cid).points if p.point_id == pid)


def revealed_c1(pack, teams=TEAMS_2V2, **kw):
    """手動模式：第一個概念揭曉完畢，停在第二個概念的 BET。"""
    g = AIGame(pack, teams, concept_ids=["c1", "c2"], judge="manual", **kw)
    g.start()
    g.first = g.cid
    g.play_concept()
    assert g.step == Step.BET
    return g


def first_cid(g):
    return g.first


def own_point_stone(g, user):
    s = next(s for s in g.own_stones(user) if not s["chain"])
    return s, g.stone_point[user][s["text"]]


# ======================================================================
# return value
# ======================================================================

def test_appeal_returns_correction_and_source(pack):
    g = revealed_c1(pack)
    cid = first_cid(g)
    s, pid = own_point_stone(g, "a1")
    res = appeal(g, "a1", s["stone_id"])
    assert res.get("appeal_id")
    p = point(g, cid, pid)
    assert res["correction"] == p.content
    assert res["source"] == p.source


def test_appeal_chain_stone_has_no_point(pack):
    g = revealed_c1(pack)
    chain = next(s for s in g.own_stones("a1") if s["chain"])
    res = appeal(g, "a1", chain["stone_id"])
    assert res.get("appeal_id")
    assert res["correction"] is None and res["source"] is None


def test_appeal_teammate_stone_allowed(pack):
    g = revealed_c1(pack)
    cid = first_cid(g)
    s, pid = own_point_stone(g, "a2")
    res = appeal(g, "a1", s["stone_id"])
    assert res["correction"] == point(g, cid, pid).content
    # 同一顆石頭，另一位隊友也可以申訴
    res2 = appeal(g, "a2", s["stone_id"])
    assert res2["appeal_id"] != res["appeal_id"]


def test_appeal_ids_unique(pack):
    g = revealed_c1(pack)
    ids = [appeal(g, "a1", s["stone_id"])["appeal_id"] for s in g.own_stones("a1")[:2]]
    ids.append(appeal(g, "b1", g.own_stones("b1")[0]["stone_id"])["appeal_id"])
    assert len(set(map(str, ids))) == 3


# ======================================================================
# error codes
# ======================================================================

def test_unknown_stone(pack):
    g = revealed_c1(pack)
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "APPEAL", {"stone_id": "no-such-stone", "reason": REASON})


def test_not_yet_revealed(pack):
    g = AIGame(pack, TEAMS_2V2, judge="manual")
    g.start()
    g.do_bet("pre")
    g.do_explain()
    assert g.step == Step.QA
    sid = g.own_stones("a1")[0]["stone_id"]
    g.err(ErrorCode.WRONG_STEP, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    assert g.step == Step.MARK
    g.err(ErrorCode.WRONG_STEP, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_second_concept_not_revealed_yet(pack):
    g = revealed_c1(pack)
    g.do_bet("pre")
    g.do_explain()
    sid = g.own_stones("a1")[0]["stone_id"]  # 第二個概念的石頭
    g.err(ErrorCode.WRONG_STEP, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_opponent_stone(pack):
    g = revealed_c1(pack)
    sid = g.own_stones("b1")[0]["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_same_stone_twice(pack):
    g = revealed_c1(pack)
    sid = g.own_stones("a1")[0]["stone_id"]
    appeal(g, "a1", sid)
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_third_appeal_limit(pack):
    g = revealed_c1(pack)
    stones = g.own_stones("a1")
    assert len(stones) >= 3
    appeal(g, "a1", stones[0]["stone_id"])
    appeal(g, "a1", stones[1]["stone_id"])
    g.err(ErrorCode.APPEAL_LIMIT, "a1", "APPEAL", {"stone_id": stones[2]["stone_id"], "reason": REASON})
    # 每人各自計算
    appeal(g, "a2", stones[2]["stone_id"])


def test_custom_appeals_per_game(pack):
    g = revealed_c1(pack, appeals_per_game=1)
    stones = g.own_stones("a1")
    appeal(g, "a1", stones[0]["stone_id"])
    g.err(ErrorCode.APPEAL_LIMIT, "a1", "APPEAL", {"stone_id": stones[1]["stone_id"], "reason": REASON})


def test_paused(pack):
    g = revealed_c1(pack)
    g.deliver(g.m.on_disconnect("b2"))
    g.err(ErrorCode.SESSION_PAUSED, "a1", "APPEAL", {"stone_id": g.own_stones("a1")[0]["stone_id"],
                                                     "reason": REASON})


# ======================================================================
# any step, score unchanged
# ======================================================================

def test_appeal_in_later_steps(pack):
    g = AIGame(pack, TEAMS_1V1, judge="manual")
    g.start()
    g.play_concept()
    assert g.step == Step.INTERLEAVE
    stones = g.own_stones("a1")
    appeal(g, "a1", stones[0]["stone_id"])
    g.do_interleave()
    assert g.step == Step.REPAIR
    appeal(g, "a1", stones[1]["stone_id"])


def test_appeal_does_not_change_score(pack):
    def run(with_appeals):
        g = AIGame(pack, TEAMS_1V1, judge="manual")
        g.start()
        g.play_concept(verdict_fn=lambda u, s: "wrong")
        if with_appeals:
            for u in g.users:
                for s in g.own_stones(u)[:2]:
                    appeal(g, u, s["stone_id"])
        g.do_interleave()
        g.do_repair()
        sc = {u: {k: g.score_for(u).get(k) for k in ("brightness", "max", "stars", "xp", "calibration")}
              for u in g.users}
        return sc, g.m.final_xp()
    assert run(True) == run(False)


# ======================================================================
# AI mode
# ======================================================================

def test_appeal_in_ai_mode_uses_ai_point(pack):
    g = AIGame(pack, TEAMS_1V1, judge="ai")
    g.start()
    g.do_bet("pre")
    g.do_explain()
    r = g.req("verify_bridge")
    stone = next(s for s in g.own_stones("a1") if not s["chain"])
    res = g.bridge_result(r)
    for s in res["stones"]:
        if s["stone_id"] == stone["stone_id"]:
            s.update(point_id="p2", verdict="wrong")
    g.result(r.request_id, res)
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    assert g.sent("REVEAL")
    out = appeal(g, "a1", stone["stone_id"])
    p2 = point(g, "c1", "p2")
    assert out["correction"] == p2.content and out["source"] == p2.source
