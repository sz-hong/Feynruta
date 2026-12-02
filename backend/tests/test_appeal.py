"""interfaces §4.6、§6.3-10：申訴 APPEAL（FR-JUDGE-4），揭曉後任何步驟（含 SUMMARY），兩種判定模式皆可用。"""
from __future__ import annotations

from backend.tests.test_machine import TEAMS_1V1, TEAMS_2V2
from backend.tests.test_machine_ai import AIGame
from shared.protocol import ErrorCode, Step

REASON = "我覺得判錯了"


def appeal(g, user, sid):
    res, _ = g.act(user, "APPEAL", {"stone_id": sid, "reason": REASON})
    return res


def revealed(pack, teams=TEAMS_2V2, wrong=(), **kw):
    """手動模式揭曉完畢。wrong：要自評為 ✖ 的使用者（其所有重點石頭）→ 停在 REPAIR；否則停在 SUMMARY。"""
    g = AIGame(pack, teams, judge="manual", **kw)
    g.start()
    g.do_bet()
    g.do_explain()
    g.do_challenge()
    g.do_mark(lambda u, pid: "wrong" if (u in wrong and pid is not None) else "ok")
    assert g.step == (Step.REPAIR if wrong else Step.SUMMARY)
    return g


def own_point_stone(g, user):
    s = next(s for s in g.own_stones(user) if not s["chain"])
    return s, g.stone_point[user][s["text"]]


# ======================================================================
# return value
# ======================================================================

def test_appeal_returns_correction_and_source(pack):
    g = revealed(pack)
    s, pid = own_point_stone(g, "a1")
    res = appeal(g, "a1", s["stone_id"])
    assert res.get("appeal_id")
    p = g.point(pid)
    assert res["correction"] == p.content
    assert res["source"] == p.source


def test_appeal_chain_stone_has_no_point(pack):
    g = revealed(pack)
    chain = next(s for s in g.own_stones("a1") if s["chain"])
    res = appeal(g, "a1", chain["stone_id"])
    assert res.get("appeal_id")
    assert res["correction"] is None and res["source"] is None


def test_appeal_teammate_stone_allowed(pack):
    g = revealed(pack)
    s, pid = own_point_stone(g, "a2")
    res = appeal(g, "a1", s["stone_id"])
    assert res["correction"] == g.point(pid).content
    res2 = appeal(g, "a2", s["stone_id"])
    assert res2["appeal_id"] != res["appeal_id"]


def test_appeal_ids_unique(pack):
    g = revealed(pack)
    ids = [appeal(g, "a1", s["stone_id"])["appeal_id"] for s in g.own_stones("a1")[:2]]
    ids.append(appeal(g, "b1", g.own_stones("b1")[0]["stone_id"])["appeal_id"])
    assert len(set(map(str, ids))) == 3


# ======================================================================
# error codes
# ======================================================================

def test_unknown_stone(pack):
    g = revealed(pack)
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "APPEAL", {"stone_id": "no-such-stone", "reason": REASON})


def test_not_yet_revealed(pack):
    g = AIGame(pack, TEAMS_2V2, judge="manual")
    g.start()
    g.do_bet()
    g.do_explain()
    assert g.step == Step.CHALLENGE
    sid = g.own_stones("a1")[0]["stone_id"]
    g.err(ErrorCode.WRONG_STEP, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})
    g.do_challenge()
    assert g.step == Step.MARK
    g.err(ErrorCode.WRONG_STEP, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_opponent_stone(pack):
    g = revealed(pack)
    sid = g.own_stones("b1")[0]["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_same_stone_twice(pack):
    g = revealed(pack)
    sid = g.own_stones("a1")[0]["stone_id"]
    appeal(g, "a1", sid)
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "APPEAL", {"stone_id": sid, "reason": REASON})


def test_third_appeal_limit(pack):
    g = revealed(pack)
    stones = g.own_stones("a1")
    assert len(stones) >= 3
    appeal(g, "a1", stones[0]["stone_id"])
    appeal(g, "a1", stones[1]["stone_id"])
    g.err(ErrorCode.APPEAL_LIMIT, "a1", "APPEAL", {"stone_id": stones[2]["stone_id"], "reason": REASON})
    appeal(g, "a2", stones[2]["stone_id"])     # 每人各自計算


def test_custom_appeals_per_game(pack):
    g = revealed(pack, appeals_per_game=1)
    stones = g.own_stones("a1")
    appeal(g, "a1", stones[0]["stone_id"])
    g.err(ErrorCode.APPEAL_LIMIT, "a1", "APPEAL", {"stone_id": stones[1]["stone_id"], "reason": REASON})


def test_paused(pack):
    g = revealed(pack, wrong=("a1",))
    g.deliver(g.m.on_disconnect("b2"))
    assert g.m.paused
    g.err(ErrorCode.SESSION_PAUSED, "a1", "APPEAL", {"stone_id": g.own_stones("a1")[0]["stone_id"],
                                                     "reason": REASON})


# ======================================================================
# any step after reveal, score unchanged
# ======================================================================

def test_appeal_in_repair_and_summary(pack):
    g = revealed(pack, TEAMS_1V1, wrong=("a1",))
    stones = g.own_stones("a1")
    appeal(g, "a1", stones[0]["stone_id"])
    g.do_repair()
    assert g.step == Step.SUMMARY
    appeal(g, "a1", stones[1]["stone_id"])


def test_appeal_does_not_change_score(pack):
    def run(with_appeals):
        g = revealed(pack, TEAMS_1V1, wrong=("a1", "b1"))
        if with_appeals:
            for u in g.users:
                for s in g.own_stones(u)[:2]:
                    appeal(g, u, s["stone_id"])
        g.do_repair()
        sc = {u: {k: g.score_for(u).get(k) for k in ("brightness", "max", "stars", "xp", "xp_items")}
              for u in g.users}
        return sc, g.m.final_xp()
    assert run(True) == run(False)


# ======================================================================
# AI mode
# ======================================================================

def test_appeal_in_ai_mode_uses_ai_point(pack):
    g = AIGame(pack, TEAMS_1V1, judge="ai")
    g.start()
    g.do_bet()
    g.do_explain()
    r = g.req("verify_bridge")
    stone = next(s for s in g.own_stones("a1") if not s["chain"])
    res = g.bridge_result(r)
    for s in res["stones"]:
        if s["stone_id"] == stone["stone_id"]:
            s.update(point_id="p2", verdict="wrong")
    g.result(r.request_id, res)
    g.do_challenge()
    assert g.sent("REVEAL")
    out = appeal(g, "a1", stone["stone_id"])
    p2 = g.point("p2")
    assert out["correction"] == p2.content and out["source"] == p2.source
