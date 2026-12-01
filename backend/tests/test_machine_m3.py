"""interfaces §5.2–§5.3、§5.6（replay_data）：GameMachine 的 M3 參數。

速橋（mode="solo"）、單一押注與抽查、新手／過渡／熟練的效果、預習短文、無提示探測、
learning_report()、replay_data()。依規格撰寫（TDD），只透過公開介面測試；judge 一律 "manual"。
"""
from __future__ import annotations

import copy
import random
from collections import Counter

import pytest

from backend.game.machine import GameMachine, Outbound
from backend.packs.schema import Pack
from backend.tests.conftest import make_pack_dict
from backend.tests.test_machine import Q_TEXT, Game
from shared.protocol import ErrorCode, Step

APP = "AI學徒B"
SOLO = {"A": ["a1"], "B": [APP]}
TEAMS_1V1 = {"A": ["a1"], "B": ["b1"]}
COUNT_KEYS = {"points_first_ok", "chain_ok", "deep_questions", "flag_hits", "fog_hits_with_why", "repairs_ok"}


# ======================================================================
# packs
# ======================================================================

def expert_pack_dict(n_errors_list=(0, 2)) -> dict:
    """在測試主題包每個概念加上熟練段落（4 句，前 n 句為錯句）。"""
    d = make_pack_dict()
    for c in d["concepts"]:
        for k, n in enumerate(n_errors_list):
            sents = []
            for i in range(1, 5):
                s = {"id": f"e{i}", "text": f"{c['title']}熟練句{i}（段{k}，{n}錯）", "is_error": i <= n}
                if i <= n:
                    s["misconception"] = "m1"
                sents.append(s)
            c["fog"].append({"fog_id": f"{c['concept_id']}-x{k}", "stage": "expert", "sentences": sents,
                             "reason_choices": ["原因甲", "原因乙", "原因丙"], "correct_choice": 0})
    return d


def build(d: dict) -> Pack:
    return Pack.model_validate(copy.deepcopy(d))


def fog_truth(d: dict) -> dict[str, bool]:
    """迷霧句子文字 → 是否為錯句。"""
    out = {}
    for c in d["concepts"]:
        for seg in c["fog"]:
            for s in seg["sentences"]:
                out[s["text"]] = s["is_error"]
    return out


def fog_stage_of(d: dict) -> dict[str, str]:
    out = {}
    for c in d["concepts"]:
        for seg in c["fog"]:
            for s in seg["sentences"]:
                out[s["text"]] = seg["stage"]
    return out


# ======================================================================
# driver
# ======================================================================

class M3Game(Game):
    def __init__(self, pack, teams, concept_ids=None, creator="a1", seed=0, apprentices=(), **kw):
        self.pack = pack
        self.teams = teams
        self.concept_ids = concept_ids or ["c1"]
        self.apprentices = set(apprentices)
        if apprentices:
            kw["apprentices"] = list(apprentices)
        kw.setdefault("judge", "manual")
        self.mode = kw.get("mode", "group")
        self.m = GameMachine(pack, list(self.concept_ids), teams, creator, rng=random.Random(seed), **kw)
        self.members = [u for t in ("A", "B") for u in teams[t]]
        self.users = [u for u in self.members if u not in self.apprentices]
        self.team_of = {u: t for t, us in teams.items() for u in us}
        self.inbox = {u: [] for u in self.users}
        self.log: list[tuple[Outbound, set[str]]] = []
        self.active = set(self.users)
        self.stone_point: dict[str, dict[str, str | None]] = {}

    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            for u in rec:
                self.inbox.setdefault(u, []).append(ob.message)
        return outs

    def asg(self, user, cid=None):
        cid = cid or self.cid
        for msg in reversed(self.msgs(user, "ASSIGNMENT")):
            if msg["payload"].get("concept_id") == cid:
                return msg["payload"]
        raise AssertionError(f"no ASSIGNMENT for {user} / {cid}")

    def bet_payload(self, user, stage, level=3):
        if self.asg(user).get("bet_mode") == "single":
            return {"concept_id": self.cid, "stage": stage, "bets": [{"point_id": "*", "level": level}]}
        return super().bet_payload(user, stage, level)

    def do_bet(self, stage="pre", level=3):
        step = Step.BET if stage == "pre" else Step.REBET
        assert self.step == step
        lv = level if isinstance(level, dict) else {u: level for u in self.users}
        for u in self.users:
            if self.step != step:
                break
            self.act(u, "BET", self.bet_payload(u, stage, lv[u]))

    # ---- QA ----
    def questions(self):
        return {ob.message["payload"]["question_id"]: ob.message["payload"] for ob, _ in self.sent("QUESTION_POSTED")}

    def answered(self):
        return {ob.message["payload"]["question_id"] for ob, _ in self.sent("ANSWER_POSTED")}

    def my_stone_ids(self, user):
        return {s["stone_id"] for s in self.view(user)[self.team_of[user]]}

    def answer_mine(self, user):
        mine = self.my_stone_ids(user)
        for qid, q in self.questions().items():
            if self.step != Step.QA:
                break
            if qid not in self.answered() and q["target_stone_id"] in mine:
                self.act(user, "ANSWER", {"question_id": qid, "text": "答案是這樣的"})

    def do_qa(self):
        if self.mode == "solo":
            assert self.step == Step.QA
            for u in self.users:
                self.answer_mine(u)
            return
        return super().do_qa()

    # ---- flags ----
    def flag(self, user, final, opp=None, fog_sid=None, reason=None):
        return self.act(user, "PLACE_FLAGS", {"concept_id": self.cid, "final": final, "opponent_stone_id": opp,
                                              "fog_sentence_id": fog_sid, "fog_reason": reason})

    def flags_none(self):
        for final, step in ((False, Step.FLAG), (True, Step.DISCUSS)):
            assert self.step == step
            for u in self.users:
                if self.step != step:
                    break
                self.flag(u, final)

    def play_concept(self, verdict_fn=lambda u, s: "ok", level=3):
        self.do_bet("pre", level)
        self.do_explain()
        self.do_qa()
        self.do_bet("post", level)
        self.flags_none()
        self.do_mark(verdict_fn)

    def finish(self):
        self.do_interleave()
        self.do_repair()
        assert self.step == Step.SUMMARY

    def play_all(self, verdict_fn=lambda u, s: "ok", level=3):
        self.start()
        while self.step == Step.BET:
            self.play_concept(verdict_fn, level)
        self.finish()

    def reveal_for(self, user):
        msgs = self.msgs(user, "REVEAL")
        assert msgs, f"no REVEAL for {user}"
        merged = {}
        for m in msgs:
            merged.update(m["payload"])
        return merged

    def score(self, user):
        return self.score_for(user)


def solo(pack, concept_ids=None, seed=0, **kw):
    return M3Game(pack, SOLO, concept_ids=concept_ids, seed=seed, apprentices=(APP,), mode="solo", **kw)


def report_concept(rep, cid="c1"):
    return next(c for c in rep["concepts"] if c["concept_id"] == cid)


def report_points(rep, cid="c1"):
    return {p["point_id"]: p for p in report_concept(rep, cid)["points"]}


# ======================================================================
# solo: teams, assignment, primers
# ======================================================================

def test_solo_start_and_assignment(pack):
    g = solo(pack, primers=["c1"])
    g.start()
    assert g.step == Step.BET
    assert sorted(g.m.humans) == ["a1"]
    for ob, rec in g.log:
        assert APP not in rec
    gs = g.msgs("a1", "GAME_START")[-1]["payload"]
    assert gs["teams"]["A"] == ["a1"] and gs["teams"]["B"] == [APP]
    a = g.asg("a1")
    assert a["stage"] == "novice"
    assert a["bet_mode"] == "single"
    all_pts = [p.point_id for p in g.concept().points]
    assert sorted(p["point_id"] for p in a["points"]) == sorted(all_pts)
    assert all(p["name"] for p in a["points"])            # 新手顯示名稱
    assert isinstance(a["sampled"], list) and len(a["sampled"]) == 2
    assert len(set(a["sampled"])) == 2 and set(a["sampled"]) <= set(all_pts)
    assert a["primer"] == g.concept().primer
    step = g.msgs("a1", "STEP")[-1]["payload"]
    assert step["actors"] == ["a1"]


def test_primer_only_for_listed_concepts(pack):
    g = M3Game(pack, TEAMS_1V1, concept_ids=["c1", "c2"], primers=["c2"])
    g.start()
    assert g.asg("a1")["primer"] is None
    assert g.asg("b1")["primer"] is None
    g.play_concept()
    assert g.cid == "c2"
    assert g.asg("a1", "c2")["primer"] == g.concept("c2").primer
    assert g.asg("b1", "c2")["primer"] == g.concept("c2").primer


def test_no_primer_by_default(pack):
    g = solo(pack)
    g.start()
    assert g.asg("a1")["primer"] is None


# ======================================================================
# solo: QA
# ======================================================================

def _solo_to_qa(g):
    g.start()
    g.do_bet("pre")
    g.do_explain()
    assert g.step == Step.QA


def test_solo_apprentice_asks_must_and_rephrase_on_player_stones(pack):
    g = solo(pack)
    _solo_to_qa(g)
    qs = g.questions()
    assert len(qs) == 2
    assert sorted(q["card"] for q in qs.values()) == ["must", "rephrase"]
    a1_nonchain = {s["stone_id"] for s in g.view("a1")["A"] if not s.get("chain")}
    for q in qs.values():
        assert q["target_stone_id"] in a1_nonchain
        assert q.get("from_team", "B") == "B"


def test_solo_qa_advances_after_answering_two(pack):
    g = solo(pack)
    _solo_to_qa(g)
    qids = list(g.questions())
    g.act("a1", "ANSWER", {"question_id": qids[0], "text": "第一個回答"})
    assert g.step == Step.QA
    g.act("a1", "ANSWER", {"question_id": qids[1], "text": "第二個回答"})
    assert g.step == Step.REBET


def test_solo_player_may_ask_apprentice(pack):
    g = solo(pack)
    _solo_to_qa(g)
    target = next(s for s in g.view("a1")["B"] if not s.get("chain"))["stone_id"]
    r, _ = g.act("a1", "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "example", "text": Q_TEXT})
    assert r["question_id"] in g.answered()           # 學徒立即回答
    assert g.step == Step.QA
    g.answer_mine("a1")
    assert g.step == Step.REBET


def test_solo_player_cannot_ask_own_stone(pack):
    g = solo(pack)
    _solo_to_qa(g)
    own = next(s for s in g.view("a1")["A"] if not s.get("chain"))["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "ASK",
          {"concept_id": g.cid, "target_stone_id": own, "card": "example", "text": Q_TEXT})


# ======================================================================
# solo: full game & brightness
# ======================================================================

def test_solo_full_game_to_summary(pack):
    g = solo(pack)
    g.play_all()
    assert g.m.finished
    sc = g.score("a1")
    assert sc["max"] == 3 * 3 + 1
    assert sc["brightness"] == 10
    assert sc["stars"] == 3
    assert set(g.m.final_xp()) == {"a1"}


@pytest.mark.parametrize("cid,n", [("c1", 3), ("c2", 4)])
def test_solo_brightness_max(pack, cid, n):
    g = solo(pack, concept_ids=[cid])
    g.play_all(verdict_fn=lambda u, s: "wrong")
    sc = g.score("a1")
    assert sc["max"] == 3 * n + 1
    assert 0 <= sc["brightness"] <= sc["max"]


def test_solo_flag_on_apprentice_scores_minus_one(pack):
    def run(flag_app):
        g = solo(pack)
        g.start()
        g.do_bet("pre")
        g.do_explain()
        g.do_qa()
        g.do_bet("post")
        opp = next(s for s in g.view("a1")["B"] if not s.get("chain"))["stone_id"] if flag_app else None
        g.flag("a1", False, opp=opp)
        g.flag("a1", True, opp=opp)
        g.do_mark(lambda u, s: "partial")
        g.finish()
        return g
    base, flagged = run(False), run(True)
    assert flagged.score("a1")["brightness"] == base.score("a1")["brightness"] - 1
    assert flagged.m.learning_report()["a1"]["flags"] == [False]
    assert base.m.learning_report()["a1"]["flags"] == []


# ======================================================================
# single bet
# ======================================================================

def _expert_1v1(pack, **kw):
    g = M3Game(pack, TEAMS_1V1, stages={"a1": "expert"}, **kw)
    g.start()
    return g


@pytest.mark.parametrize("bets", [
    [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 2}, {"point_id": "p3", "level": 2}],
    [{"point_id": "*", "level": 2}, {"point_id": "*", "level": 3}],
    [],
    [{"point_id": "p1", "level": 2}],
    [{"point_id": "*", "level": 2}, {"point_id": "p1", "level": 2}],
])
def test_single_bet_requires_one_star(pack, bets):
    g = _expert_1v1(pack)
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", {"concept_id": "c1", "stage": "pre", "bets": bets})


def test_single_bet_accepts_star(pack):
    g = _expert_1v1(pack)
    g.act("a1", "BET", {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": "*", "level": 2}]})
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "BET",
          {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": "*", "level": 2}]})


def test_per_point_player_rejects_star(pack):
    g = _expert_1v1(pack)
    assert g.asg("b1")["bet_mode"] == "per_point"
    g.err(ErrorCode.INVALID_MESSAGE, "b1", "BET",
          {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": "*", "level": 2}]})


def test_solo_single_bet_rejects_per_point(pack):
    g = solo(pack)
    g.start()
    pts = [p["point_id"] for p in g.asg("a1")["points"]]
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET",
          {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": p, "level": 2} for p in pts]})


def test_expert_sampled_hidden_then_revealed(pack):
    g = _expert_1v1(pack)
    a = g.asg("a1")
    assert a["stage"] == "expert"
    assert a["bet_mode"] == "single"
    assert a["sampled"] is None
    assert all(p["name"] is None for p in a["points"])
    assert len(a["points"]) == 3 and all(p["point_id"] for p in a["points"])
    b = g.asg("b1")
    assert b["stage"] == "novice" and b["bet_mode"] == "per_point"
    assert all(p["name"] for p in b["points"])
    g.play_concept()
    rev_a = g.reveal_for("a1")
    assert isinstance(rev_a["sampled"], list) and len(rev_a["sampled"]) == 2
    assert set(rev_a["sampled"]) <= {p["point_id"] for p in a["points"]}
    assert g.reveal_for("b1").get("sampled") is None
    rep = g.m.learning_report()["a1"]
    pts = report_points(rep)
    assert {pid for pid, p in pts.items() if p["sampled"]} == set(rev_a["sampled"])


def test_novice_single_bet_sampled_public_and_same_in_reveal(pack):
    g = solo(pack)
    g.start()
    sampled = g.asg("a1")["sampled"]
    g.play_concept()
    assert g.reveal_for("a1")["sampled"] == sampled


def test_single_bet_calibration_counted_per_sampled_point_pre_and_post(pack):
    g = _expert_1v1(pack)
    g.play_concept(level={"a1": 3, "b1": 2})   # pre 與 post 都押 3，全部 ✔
    rep = g.m.learning_report()["a1"]
    assert Counter(rep["calibration"]) == Counter([3, 3, 3, 3])

    g2 = _expert_1v1(pack)
    g2.do_bet("pre", 3)
    g2.do_explain()
    g2.do_qa()
    g2.do_bet("post", 2)
    g2.flags_none()
    g2.do_mark(lambda u, s: "ok")
    cal = g2.m.learning_report()["a1"]["calibration"]
    # spec 只說「依時間順序」，同一概念內 pre／post 的排列不檢查，只檢查多重集合
    assert Counter(cal) == Counter([3, 3, 2, 2])


def test_single_bet_calibration_with_failed_sampled_point(pack):
    g = solo(pack)
    g.start()
    sampled = g.asg("a1")["sampled"]
    bad = sampled[0]
    g.do_bet("pre", 3)
    g.do_explain()
    g.do_qa()
    g.do_bet("post", 1)
    g.flags_none()
    g.do_mark(lambda u, s: "wrong" if g.stone_point[u].get(s["text"]) == bad else "ok")
    cal = g.m.learning_report()["a1"]["calibration"]
    # pre：押 3，一條失敗（−3）、一條成功（+3）；post：押 1 → 0、+1
    assert Counter(cal) == Counter([-3, 3, 0, 1])
    pts = report_points(g.m.learning_report()["a1"])
    assert pts[bad]["success"] is False
    assert pts[sampled[1]]["success"] is True


def test_hinted_sampled_point_not_success(pack):
    g = solo(pack)
    g.start()
    sampled = g.asg("a1")["sampled"]
    g.do_bet("pre", 3)
    assert g.step == Step.EXPLAIN
    r, _ = g.act("a1", "USE_HINT", {"concept_id": "c1", "point_id": sampled[0], "predicted_keyword": "關鍵"})
    assert "hint" in r
    g.do_explain()
    g.do_qa()
    g.do_bet("post", 3)
    g.flags_none()
    g.do_mark()
    rep = g.m.learning_report()["a1"]
    pts = report_points(rep)
    assert pts[sampled[0]]["hinted"] is True
    assert pts[sampled[0]]["success"] is False
    assert pts[sampled[1]]["success"] is True
    assert len(rep["calibration"]) == 4
    assert Counter(rep["calibration"])[-3] >= 1      # 用過燈塔的抽查重點以失敗計（pre 押 3 → −3）
    assert Counter(rep["calibration"])[3] >= 1


def test_expert_hint_allowed_with_assignment_ids(pack):
    g = _expert_1v1(pack)
    g.do_bet("pre")
    pid = g.asg("a1")["points"][0]["point_id"]
    r, _ = g.act("a1", "USE_HINT", {"concept_id": "c1", "point_id": pid, "predicted_keyword": "關鍵"})
    assert "hint" in r


def test_per_point_calibration_and_report(pack):
    g = M3Game(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre", 2)
    g.do_explain()
    g.do_qa()
    g.do_bet("post", 3)
    g.flags_none()
    g.do_mark()
    rep = g.m.learning_report()["a1"]
    assert Counter(rep["calibration"]) == Counter([2, 2, 2, 3, 3, 3])
    for p in report_points(rep).values():
        assert p["bet_pre"] == 2 and p["bet_post"] == 3
        assert p["sampled"] is False


# ======================================================================
# stage effects: ASSIGNMENT & FOG
# ======================================================================

def test_missing_stage_is_novice(pack):
    g = M3Game(pack, TEAMS_1V1, stages={"b1": "transition"})
    g.start()
    assert g.asg("a1")["stage"] == "novice"
    assert g.asg("b1")["stage"] == "transition"


def test_transition_assignment_names_and_per_point(pack):
    g = M3Game(pack, TEAMS_1V1, stages={"a1": "transition"})
    g.start()
    a = g.asg("a1")
    assert a["bet_mode"] == "per_point"
    assert all(p["name"] for p in a["points"])
    assert a.get("sampled") is None


def _to_flag(g):
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.do_qa()
    g.do_bet("post")
    assert g.step == Step.FLAG


def test_fog_novice(pack_dict):
    pack = build(pack_dict)
    g = M3Game(pack, TEAMS_1V1)
    _to_flag(g)
    fog = g.fog_for("a1")
    truth = fog_truth(pack_dict)
    marked = fog["marked_sentence_id"]
    assert marked is not None
    err_ids = [s["sentence_id"] for s in fog["sentences"] if truth[s["text"]]]
    assert err_ids == [marked]
    assert len(fog["reason_choices"]) == 3


def test_fog_transition_unmarked_with_choices(pack_dict):
    pack = build(pack_dict)
    g = M3Game(pack, TEAMS_1V1, stages={"a1": "transition"})
    _to_flag(g)
    fog = g.fog_for("a1")
    assert fog["marked_sentence_id"] is None
    assert len(fog["reason_choices"]) == 3
    stage_of = fog_stage_of(pack_dict)
    assert all(stage_of[s["text"]] == "novice" for s in fog["sentences"])
    for s in fog["sentences"]:
        assert "is_error" not in s


def test_fog_expert_uses_expert_segment():
    d = expert_pack_dict((2,))
    g = M3Game(build(d), TEAMS_1V1, stages={"a1": "expert"})
    _to_flag(g)
    fog = g.fog_for("a1")
    assert fog["marked_sentence_id"] is None
    assert fog["reason_choices"] == []
    stage_of = fog_stage_of(d)
    assert all(stage_of[s["text"]] == "expert" for s in fog["sentences"])
    # 新手對手仍拿新手段落
    fb = g.fog_for("b1")
    assert all(stage_of[s["text"]] == "novice" for s in fb["sentences"])
    assert fb["marked_sentence_id"] is not None


def test_fog_expert_falls_back_to_novice_segment(pack_dict):
    pack = build(pack_dict)
    g = M3Game(pack, TEAMS_1V1, stages={"a1": "expert"})
    _to_flag(g)
    fog = g.fog_for("a1")
    assert fog["marked_sentence_id"] is None
    assert fog["reason_choices"] == []
    stage_of = fog_stage_of(pack_dict)
    assert all(stage_of[s["text"]] == "novice" for s in fog["sentences"])


def test_different_stages_get_different_segments(pack_dict):
    # 主題包每個概念有 2 段新手段落：新手與過渡應拿到不同段落
    pack = build(pack_dict)
    g = M3Game(pack, TEAMS_1V1, stages={"b1": "transition"})
    _to_flag(g)
    ta = {s["text"] for s in g.fog_for("a1")["sentences"]}
    tb = {s["text"] for s in g.fog_for("b1")["sentences"]}
    assert ta.isdisjoint(tb)


# ======================================================================
# stage effects: fog scoring
# ======================================================================

def fog_run(d, stage, pre_pick, final_pick=None, reason=None):
    """1v1：a1 為指定階段、b1 為新手且不插迷霧；所有石頭自評 ◐（避免亮度觸頂或歸零）。

    pre_pick／final_pick(fog, truth) → sentence_id 或 None。回傳 (亮度, a1 光點, a1 報告)。
    """
    g = M3Game(build(d), TEAMS_1V1, stages={"a1": stage})
    _to_flag(g)
    fog = g.fog_for("a1")
    truth = fog_truth(d)
    sid = pre_pick(fog, truth)
    g.flag("a1", False, fog_sid=sid, reason=reason)
    g.flag("b1", False)
    assert g.step == Step.DISCUSS
    sid2 = (final_pick or pre_pick)(fog, truth)
    g.flag("a1", True, fog_sid=sid2, reason=reason)
    g.flag("b1", True)
    g.do_mark(lambda u, s: "partial")
    g.finish()
    return g.score("a1")["brightness"], g.m.final_xp()["a1"], g.m.learning_report()["a1"]


def none_pick(fog, truth):
    return None


def err_pick(fog, truth):
    return next(s["sentence_id"] for s in fog["sentences"] if truth[s["text"]])


def ok_pick(fog, truth):
    return next(s["sentence_id"] for s in fog["sentences"] if not truth[s["text"]])


def marked_pick(fog, truth):
    return fog["marked_sentence_id"]


def check(d, stage, pick, delta_b, delta_x, final_pick=None, reason=None, hits=None):
    b0, x0, _ = fog_run(d, stage, none_pick)
    b, x, rep = fog_run(d, stage, pick, final_pick, reason)
    assert (b - b0, x - x0) == (delta_b, delta_x)
    if hits is not None:
        assert rep["counts"]["fog_hits_with_why"] == hits


def test_fog_score_novice_right_reason():
    check(make_pack_dict(), "novice", marked_pick, 1, 2, reason={"choice": 0}, hits=1)


def test_fog_score_novice_wrong_reason():
    check(make_pack_dict(), "novice", marked_pick, 0, 0, reason={"choice": 1}, hits=0)


def test_fog_score_transition_error_and_right_reason():
    check(make_pack_dict(), "transition", err_pick, 1, 2, reason={"choice": 0}, hits=1)


def test_fog_score_transition_error_and_own_text():
    check(make_pack_dict(), "transition", err_pick, 1, 2, reason={"text": "距離不是主因"}, hits=1)


def test_fog_score_transition_error_wrong_reason():
    check(make_pack_dict(), "transition", err_pick, 0, 0, reason={"choice": 2}, hits=0)


def test_fog_score_transition_error_blank_text():
    # spec: 「選對原因或 fog_reason.text 非空白」——空白文字不算
    check(make_pack_dict(), "transition", err_pick, 0, 0, reason={"text": "   "}, hits=0)


def test_fog_score_transition_non_error():
    check(make_pack_dict(), "transition", ok_pick, -1, -1, reason={"choice": 0}, hits=0)


def test_fog_score_expert_hit():
    check(expert_pack_dict((2,)), "expert", err_pick, 1, 2, hits=1)


def test_fog_score_expert_miss():
    check(expert_pack_dict((2,)), "expert", ok_pick, -1, -1, hits=0)


def test_fog_score_expert_uses_pre_discussion_flag():
    d = expert_pack_dict((2,))
    # 討論前插中、討論後移到對句 → 仍以討論前計分
    check(d, "expert", err_pick, 1, 2, final_pick=ok_pick, hits=1)
    # 討論前插錯、討論後移到錯句 → 仍以討論前計分
    check(d, "expert", ok_pick, -1, -1, final_pick=err_pick, hits=0)


def test_fog_score_expert_no_flag_depends_on_errors():
    # 沒插：段落有錯句 → 0；段落沒有錯句 → 光點 +1、亮度不變
    b2, x2, _ = fog_run(expert_pack_dict((2,)), "expert", none_pick)
    b0, x0, rep = fog_run(expert_pack_dict((0,)), "expert", none_pick)
    assert (b0 - b2, x0 - x2) == (0, 1)
    assert rep["counts"]["fog_hits_with_why"] == 0


def test_fog_score_expert_no_error_segment_flagged():
    d = expert_pack_dict((0,))
    b_none, x_none, _ = fog_run(d, "expert", none_pick)
    b, x, _ = fog_run(d, "expert", ok_pick)
    # 插在非錯句：亮度 −1、光點 −1；相對於「沒插（+1）」光點差 2
    assert b - b_none == -1
    assert x - x_none == -2


# ======================================================================
# probe
# ======================================================================

def test_probe_plays_expert_conditions():
    d = expert_pack_dict((2,))
    g = solo(build(d), stages={"a1": "transition"}, probe=True)
    g.start()
    a = g.asg("a1")
    assert a["bet_mode"] == "single"
    assert a["sampled"] is None
    assert all(p["name"] is None for p in a["points"])
    g.do_bet("pre")
    g.do_explain()
    g.do_qa()
    g.do_bet("post")
    fog = g.fog_for("a1")
    assert fog["marked_sentence_id"] is None
    assert fog["reason_choices"] == []
    stage_of = fog_stage_of(d)
    assert all(stage_of[s["text"]] == "expert" for s in fog["sentences"])
    g.flags_none()
    g.do_mark()
    assert isinstance(g.reveal_for("a1")["sampled"], list)
    g.finish()
    rep = g.m.learning_report()["a1"]
    assert rep["probe"] is True and rep["mode"] == "solo"


# ======================================================================
# learning_report
# ======================================================================

def test_learning_report_solo_fields(pack):
    g = solo(pack)
    g.start()
    sampled = g.asg("a1")["sampled"]
    g.do_bet("pre", 2)
    g.do_explain()
    g.do_qa()
    g.do_bet("post", 3)
    g.flags_none()
    g.do_mark()
    g.finish()
    reps = g.m.learning_report()
    assert set(reps) == {"a1"}
    rep = reps["a1"]
    assert rep["mode"] == "solo"
    assert rep["probe"] is False
    assert rep["stars"] == g.score("a1")["stars"] == 3
    assert rep["xp"] == g.m.final_xp()["a1"]
    assert len(rep["concepts"]) == 1
    c = rep["concepts"][0]
    assert c["concept_id"] == "c1" and c["chapter_id"] == "ch1" and c["stage"] == "novice"
    assert c["chain_ok"] is True
    pts = {p["point_id"]: p for p in c["points"]}
    assert set(pts) == {"p1", "p2", "p3"}
    for pid, p in pts.items():
        assert {"point_id", "bet_pre", "bet_post", "sampled", "success", "hinted", "wrong_text",
                "correction", "repaired"} <= set(p)
        assert p["success"] is True and p["hinted"] is False
        assert p["wrong_text"] is None
        if pid in sampled:
            assert p["sampled"] is True and p["bet_pre"] == 2 and p["bet_post"] == 3
        else:
            assert p["sampled"] is False and p["bet_pre"] is None and p["bet_post"] is None
    assert Counter(rep["calibration"]) == Counter([2, 2, 3, 3])
    assert rep["flags"] == []
    assert set(rep["counts"]) >= COUNT_KEYS
    assert rep["counts"]["points_first_ok"] == 3
    assert rep["counts"]["chain_ok"] == 1
    assert rep["counts"]["flag_hits"] == 0
    assert rep["counts"]["repairs_ok"] == 0


def test_learning_report_wrong_and_repaired(pack):
    g = solo(pack)
    g.start()
    g.do_bet("pre", 3)
    g.do_explain()
    g.do_qa()
    g.do_bet("post", 3)
    g.flags_none()
    wrong_text = {}

    def verdict(u, s):
        pid = g.stone_point[u].get(s["text"])
        if pid == "p1":
            wrong_text["p1"] = s["text"]
            return "wrong"
        return "ok"
    g.do_mark(verdict)
    g.finish()
    rep = g.m.learning_report()["a1"]
    p1 = report_points(rep)["p1"]
    assert p1["success"] is False
    # spec: wrong_text 為該重點的 ✖ 句文字
    assert p1["wrong_text"] == wrong_text["p1"]
    assert p1["correction"] is None or isinstance(p1["correction"], str)
    assert p1["repaired"] is True                      # 對照模式：修復內容視為修好
    assert rep["counts"]["repairs_ok"] == 1
    assert rep["counts"]["points_first_ok"] == 2


def test_learning_report_group_humans_only_and_counts(pack):
    g = M3Game(pack, {"A": ["a1", "AI學徒A"], "B": ["b1", "b2"]}, apprentices=("AI學徒A",))
    g.start()
    g.do_bet("pre")
    g.do_explain()
    # 問答：真人提問必問與自選（深層卡 cause），再回答所有問題
    for T, askers in (("A", ["b1", "b2"]), ("B", ["a1"])):
        target = next(s for s in g.view(askers[0])[T] if not s.get("chain"))["stone_id"]
        g.act(askers[0], "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "must", "text": Q_TEXT})
        for u in askers:
            g.act(u, "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "cause", "text": Q_TEXT})
    for qid, q in g.questions().items():
        if g.step != Step.QA or qid in g.answered():
            continue
        for u in g.users:
            if q["target_stone_id"] in g.my_stone_ids(u):
                g.act(u, "ANSWER", {"question_id": qid, "text": "答案是這樣的"})
                break
    assert g.step == Step.REBET
    g.do_bet("post")
    g.flags_none()
    g.do_mark()
    g.finish()
    reps = g.m.learning_report()
    assert set(reps) == {"a1", "b1", "b2"}
    assert reps["a1"]["mode"] == "group"
    assert reps["a1"]["counts"]["deep_questions"] == 1
    assert reps["b1"]["counts"]["deep_questions"] == 1


def test_learning_report_flags_list(pack):
    g = M3Game(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.do_qa()
    g.do_bet("post")
    b_stone = next(s for s in g.view("a1")["B"] if not s.get("chain"))
    g.flag("a1", False, opp=b_stone["stone_id"])
    g.flag("b1", False)
    g.flag("a1", True, opp=b_stone["stone_id"])
    g.flag("b1", True)

    def verdict(u, s):
        return "wrong" if u == "b1" and s["stone_id"] == b_stone["stone_id"] else "ok"
    g.do_mark(verdict)
    g.finish()
    reps = g.m.learning_report()
    assert reps["a1"]["flags"] == [True]
    assert reps["a1"]["counts"]["flag_hits"] == 1
    assert reps["b1"]["flags"] == []


# ======================================================================
# replay_data
# ======================================================================

def test_replay_data_shape(pack):
    g = solo(pack)
    g.play_all()
    rd = g.m.replay_data()
    assert {"teams", "concepts", "score"} <= set(rd)
    assert rd["teams"]["A"] == ["a1"] and rd["teams"]["B"] == [APP]
    assert len(rd["concepts"]) == 1
    c = rd["concepts"][0]
    assert c["concept_id"] == "c1"
    assert c["title"] == g.concept("c1").title
    assert set(c["bridges"]) == {"A", "B"}
    assert c["bridges"]["A"] and c["bridges"]["B"]
    assert all(s["author"] == "a1" for s in c["bridges"]["A"])
    assert all(s["author"] == APP for s in c["bridges"]["B"])
    for s in c["bridges"]["A"] + c["bridges"]["B"]:
        assert {"stone_id", "kind", "text", "chain", "author"} <= set(s)
    ids = {s["stone_id"] for s in c["bridges"]["A"] + c["bridges"]["B"]}
    assert c["verdicts"]
    for v in c["verdicts"]:
        assert v["stone_id"] in ids and "verdict" in v
    assert len(c["questions"]) == 2
    for q in c["questions"]:
        assert {"question_id", "target_stone_id", "card", "text", "answer"} <= set(q)
        assert q["answer"]
    sc = g.score("a1")
    for k in ("brightness", "max", "stars"):
        assert rd["score"][k] == sc[k]


def test_replay_data_group_two_concepts(pack):
    g = M3Game(pack, TEAMS_1V1, concept_ids=["c1", "c2"])
    g.play_all()
    rd = g.m.replay_data()
    assert [c["concept_id"] for c in rd["concepts"]] == ["c1", "c2"]
    for c in rd["concepts"]:
        assert {s["author"] for s in c["bridges"]["A"]} == {"a1"}
        assert {s["author"] for s in c["bridges"]["B"]} == {"b1"}
        assert len(c["questions"]) == 4


# ======================================================================
# M2 compatibility
# ======================================================================

def test_defaults_unchanged(pack):
    g = M3Game(pack, TEAMS_1V1)
    g.play_all()
    for u in ("a1", "b1"):
        a = g.asg(u, "c1")
        assert a["stage"] == "novice"
        assert a["bet_mode"] == "per_point"
        assert a["primer"] is None
    assert g.score("a1")["max"] == 3 * 3 * 2 + 2
