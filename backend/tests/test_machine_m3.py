"""interfaces §6.3–§6.4（規則 v8）：速橋（mode="solo"）、新手／熟練的押注與抽查、預習短文、learning_report。

v7 的過渡階段、無提示探測、迷霧講法已移除，相關測試刪除。judge 一律 "manual"。
"""
from __future__ import annotations

import pytest

from backend.tests.test_machine import TEAMS_1V1, TEAMS_2V2, Bridge
from shared.protocol import ErrorCode, Step

APP = "AI學徒B"
SOLO = {"A": ["a1"], "B": [APP]}


def solo(pack, concept="c1", **kw):
    return Bridge(pack, SOLO, concept=concept, apprentices=(APP,), mode="solo", **kw)


def app_stones(g):
    """玩家看到的學徒石頭（對手隊，無作者）。"""
    return g.view("a1")["B"]


def points_of(rep):
    return {p["point_id"]: p for p in rep["concepts"][0]["points"]}


# ======================================================================
# solo: start, assignment, primers
# ======================================================================

def test_solo_start_and_assignment(pack):
    g = solo(pack)
    g.start()
    assert g.m.mode == "solo"
    assert list(g.m.humans) == ["a1"]
    gs = g.msgs("a1", "GAME_START")[-1]["payload"]
    assert gs["mode"] == "solo"
    assert gs["teams"] == SOLO
    a = g.asg("a1")
    assert sorted(g.assigned("a1")) == ["p1", "p2", "p3"]     # 玩家負責全部重點
    # spec §6.3-1：bet_mode 只有熟練為 single；速橋的新手為 per_point
    assert a["stage"] == "novice" and a["bet_mode"] == "per_point" and a["sampled"] is None
    assert not g.inbox.get(APP)


def test_primer_only_for_listed_concepts(pack):
    g = solo(pack, primers=["c1"])
    g.start()
    assert g.asg("a1")["primer"] == g.concept().primer
    g2 = solo(pack, concept="c2", primers=["c1"])
    g2.start()
    assert g2.asg("a1")["primer"] is None


def test_no_primer_by_default(pack):
    g = solo(pack)
    g.start()
    assert g.asg("a1")["primer"] is None


# ======================================================================
# solo: apprentice bridge has exactly one wrong stone
# ======================================================================

def test_solo_apprentice_hides_one_misconception(pack):
    g = solo(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    assert g.step == Step.CHALLENGE
    stones = [s for s in app_stones(g) if not s["chain"]]
    assert sum(1 for s in app_stones(g) if s["chain"]) == 1
    wrong = g.concept().misconceptions[0].wrong
    texts = [s["text"] for s in stones]
    assert texts[0] == wrong
    contents = [p.content[:80] for p in g.concept().points]
    assert texts.count(wrong) == 1
    assert sorted(texts[1:]) == sorted(contents[1:])
    for s in app_stones(g):
        assert not s.get("author")


def test_solo_apprentice_wrong_stone_revealed_wrong(pack):
    g = solo(pack).play()
    wrong = g.concept().misconceptions[0].wrong
    v = g.verdicts()
    bad = next(s for s in app_stones(g) if s["text"] == wrong)
    assert v[bad["stone_id"]]["verdict"] == "wrong"
    assert v[bad["stone_id"]]["point_id"] is not None
    for s in app_stones(g):
        if s["stone_id"] != bad["stone_id"]:
            assert v[s["stone_id"]]["verdict"] == "ok"


# ======================================================================
# solo: challenge
# ======================================================================

def test_solo_apprentice_challenges_player_with_why(pack):
    g = solo(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    qs = [q for q in g.questions().values() if q["from_team"] == "B"]
    assert len(qs) == 1
    assert qs[0]["card"] == "why"
    first = next(s for s in g.view("a1")["A"] if not s["chain"])
    assert qs[0]["target_stone_id"] == first["stone_id"]


def test_solo_player_must_challenge_and_answer(pack):
    g = solo(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    g.answer_all()                      # 先回答學徒的問題
    assert g.step == Step.CHALLENGE     # 玩家還沒挑戰
    r, outs = g.act("a1", "CHALLENGE", g.challenge_payload("a1"))
    assert any(ob.message["type"] == "ANSWER_POSTED" and ob.message["payload"]["question_id"] == r["question_id"]
               for ob in outs)          # 學徒立即回答
    assert g.step == Step.MARK


def test_solo_player_cannot_challenge_own_stone(pack):
    g = solo(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    own = next(s for s in g.own_stones("a1") if not s["chain"])["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "CHALLENGE", g.challenge_payload("a1", own))


# ======================================================================
# solo: full game & scoring
# ======================================================================

def test_solo_full_game_to_summary(pack):
    g = solo(pack).play()
    assert g.m.finished
    assert g.step_values() == ["BET", "EXPLAIN", "CHALLENGE", "MARK", "SUMMARY"]
    assert set(g.m.final_xp()) == {"a1"}
    assert g.m.final_xp()["a1"] == 9 + 9 + 2 + 1


@pytest.mark.parametrize("cid,n", [("c1", 3), ("c2", 4)])
def test_solo_brightness_max(pack, cid, n):
    g = solo(pack, concept=cid).play()
    sc = g.score_for("a1")
    assert sc["max"] == 3 * n + 1
    assert sc["brightness"] == sc["max"] and sc["stars"] == 3


def _solo_flag(pack, pick):
    g = solo(pack)

    def flag(u):
        return pick(g)["stone_id"]
    g.play(flag_fn=flag)
    return g


def test_solo_flag_on_misconception_scores_two(pack):
    g = _solo_flag(pack, lambda g: next(s for s in app_stones(g) if s["text"] == g.concept().misconceptions[0].wrong))
    assert sum(g.reason_items("a1", "flag")) == 2
    rep = g.m.learning_report()["a1"]
    assert rep["flags"] == [True] and rep["counts"]["flag_hits"] == 1


def test_solo_flag_on_correct_apprentice_stone_minus_one(pack):
    wrong = pack.concepts[0].misconceptions[0].wrong
    g = _solo_flag(pack, lambda g: next(s for s in app_stones(g) if not s["chain"] and s["text"] != wrong))
    assert sum(g.reason_items("a1", "flag")) == -1
    assert g.m.learning_report()["a1"]["flags"] == [False]


def test_solo_learning_report_mode(pack):
    g = solo(pack).play()
    rep = g.m.learning_report()
    assert set(rep) == {"a1"}
    assert rep["a1"]["mode"] == "solo"
    assert rep["a1"]["stars"] == 3


def test_solo_replay_teams(pack):
    rd = solo(pack).play().m.replay_data()
    assert rd["teams"] == SOLO
    c = rd["concepts"][0]
    assert all(s.get("author") == "a1" for s in c["bridges"]["A"])
    assert all(s.get("author") == APP for s in c["bridges"]["B"])


# ======================================================================
# stages: novice / expert（single bet & sampled）
# ======================================================================

def test_missing_stage_is_novice(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"b1": "expert"})
    g.start()
    assert g.asg("a1")["stage"] == "novice" and g.asg("a1")["bet_mode"] == "per_point"
    assert g.asg("b1")["stage"] == "expert"


def test_expert_assignment_hides_names_and_sampled(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"})
    g.start()
    a = g.asg("a1")
    assert a["stage"] == "expert" and a["bet_mode"] == "single"
    assert a["sampled"] is None                           # 熟練不公開
    assert all(p["name"] is None for p in a["points"])
    assert sorted(g.assigned("a1")) == ["p1", "p2", "p3"]


@pytest.mark.parametrize("bets", [
    [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 2}, {"point_id": "p3", "level": 2}],
    [{"point_id": "*", "level": 2}, {"point_id": "*", "level": 3}],
    [{"point_id": "p1", "level": 2}],
])
def test_single_bet_requires_one_star(pack, bets):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"})
    g.start()
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", {"concept_id": "c1", "bets": bets})


def test_single_bet_accepts_star_and_duplicate_rejected(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"})
    g.start()
    g.act("a1", "BET", {"concept_id": "c1", "bets": [{"point_id": "*", "level": 2}]})
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "BET", {"concept_id": "c1", "bets": [{"point_id": "*", "level": 2}]})


def test_per_point_player_rejects_star(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"})
    g.start()
    g.err(ErrorCode.INVALID_MESSAGE, "b1", "BET", {"concept_id": "c1", "bets": [{"point_id": "*", "level": 2}]})


def test_expert_sampled_revealed_in_reveal(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}).play()
    sampled = g.reveal_for("a1")["sampled"]
    assert isinstance(sampled, list) and len(sampled) == 2
    assert set(sampled) <= set(g.assigned("a1"))
    assert g.reveal_for("b1")["sampled"] is None


def test_expert_sampled_all_when_fewer_than_two(pack):
    g = Bridge(pack, TEAMS_2V2, stages={"a2": "expert"}).play()
    assert len(g.assigned("a2")) == 1
    assert sorted(g.reveal_for("a2")["sampled"]) == g.assigned("a2")


def test_single_bet_scored_per_sampled_point(pack):
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}).play(level=3)
    assert g.reason_items("a1", "bet") == [3, 3]
    rep = g.m.learning_report()["a1"]
    assert rep["calibration"] == [3, 3]
    sampled = set(g.reveal_for("a1")["sampled"])
    for pid, p in points_of(rep).items():
        assert p["sampled"] is (pid in sampled)
        assert p["bet"] == (3 if pid in sampled else None)
    assert rep["concepts"][0]["stage"] == "expert"


def test_single_bet_with_failed_sampled_point(pack):
    # 先玩一場取得抽查結果（同一個 seed → 同樣的抽查）
    probe = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}, seed=3).play()
    sampled = probe.reveal_for("a1")["sampled"]
    bad = sampled[0]
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}, seed=3)
    g.play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", bad) else "ok", level=2)
    assert g.reveal_for("a1")["sampled"] == sampled
    assert sorted(g.reason_items("a1", "bet")) == [-1, 2]
    rep = g.m.learning_report()["a1"]
    assert points_of(rep)[bad]["success"] is False
    assert sorted(rep["calibration"]) == [-1, 2]


def test_hinted_sampled_point_not_success(pack):
    probe = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}, seed=5).play()
    hinted = probe.reveal_for("a1")["sampled"][0]
    g = Bridge(pack, TEAMS_1V1, stages={"a1": "expert"}, seed=5)
    g.start()
    g.do_bet(level=3)
    g.act("a1", "USE_HINT", {"concept_id": "c1", "point_id": hinted})   # 熟練照常可用燈塔
    g.do_explain()
    g.do_challenge()
    g.do_mark()
    g.finish()
    assert sorted(g.reason_items("a1", "bet")) == [-3, 3]
    p = points_of(g.m.learning_report()["a1"])[hinted]
    assert p["hinted"] is True and p["success"] is False


def test_per_point_report_bet_and_calibration(pack):
    g = Bridge(pack, TEAMS_1V1).play(level=lambda u: 1 if u == "a1" else 2)
    rep = g.m.learning_report()["a1"]
    assert rep["calibration"] == [1, 1, 1]
    for p in points_of(rep).values():
        assert p["bet"] == 1 and p["sampled"] is False
