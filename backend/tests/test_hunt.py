"""interfaces §6.5：抓冒牌句 HuntGame；game-rules v8 §5、§7.3。

句子的對錯以主題包的文字比對（不假設 sentence_id 的格式）。
"""
from __future__ import annotations

import copy
import json
import random

import pytest

from backend.game.hunt import HuntGame
from backend.game.machine import Audience, Outbound
from backend.packs.schema import Pack
from backend.tests.conftest import make_pack_dict
from shared.protocol import ErrorCode, ProtocolError, Step, parse_client_message, server_message

P = "p1"


def expert_pack_dict(n_errors=(0, 2), concepts=None) -> dict:
    """測試主題包加上熟練段落（4 句；前 n 句為錯句，第 1 句用 m1、第 2 句用 m2）。"""
    d = make_pack_dict()
    for c in d["concepts"]:
        if concepts is not None and c["concept_id"] not in concepts:
            continue
        for k, n in enumerate(n_errors):
            sents = []
            for i in range(1, 5):
                s = {"id": f"e{i}", "text": f"{c['title']}熟練句{i}（段{k}，{n}錯）", "is_error": i <= n}
                if i <= n:
                    s["misconception"] = "m1" if i == 1 else "m2"
                sents.append(s)
            c["fog"].append({"fog_id": f"{c['concept_id']}-x{k}", "stage": "expert", "sentences": sents,
                             "reason_choices": ["原因甲", "原因乙", "原因丙"], "correct_choice": 0})
    return d


def build(d: dict) -> Pack:
    return Pack.model_validate(copy.deepcopy(d))


def truth_of(d: dict) -> dict[str, dict]:
    """句子文字 → {is_error, correct（錯句的正確說法）, stage, concept_id, correct_choice}。"""
    out = {}
    for c in d["concepts"]:
        mis = {m["id"]: m for m in c["misconceptions"]}
        for seg in c["fog"]:
            for s in seg["sentences"]:
                out[s["text"]] = {
                    "is_error": s["is_error"],
                    "correct": mis[s["misconception"]]["correct"] if s.get("misconception") else None,
                    "stage": seg["stage"], "concept_id": c["concept_id"],
                    "correct_choice": seg["correct_choice"], "choices": seg["reason_choices"],
                }
    return out


class Hunt:
    def __init__(self, d=None, concept_ids=("c1",), difficulty="easy", seed=0, player=P):
        self.d = d if d is not None else make_pack_dict()
        self.pack = build(self.d)
        self.truth = truth_of(self.d)
        self.player = player
        self.m = HuntGame(self.pack, list(concept_ids), player, difficulty=difficulty, rng=random.Random(seed))
        self.inbox: list[dict] = []
        self.log: list[tuple[Outbound, set[str]]] = []

    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            if self.player in rec:
                self.inbox.append(ob.message)
        return outs

    def start(self):
        return self.deliver(self.m.start())

    def act(self, mtype, payload=None, user=None):
        msg = parse_client_message({"type": mtype, "payload": payload or {}})
        res, outs = self.m.handle(user or self.player, mtype, msg.payload)
        self.deliver(outs)
        return res, outs

    def err(self, code, mtype, payload=None, user=None):
        n = len(self.log)
        with pytest.raises(ProtocolError) as ei:
            self.act(mtype, payload, user)
        assert ei.value.code == code, f"expected {code}, got {ei.value.code}"
        assert len(self.log) == n

    @property
    def step(self):
        s = self.m.step
        return Step(s.value if hasattr(s, "value") else s)

    def msgs(self, mtype):
        return [m["payload"] for m in self.inbox if m["type"] == mtype]

    def round(self):
        return self.msgs("HUNT_ROUND")[-1]

    def errors(self, rnd=None):
        rnd = rnd or self.round()
        return [s["sentence_id"] for s in rnd["sentences"] if self.truth[s["text"]]["is_error"]]

    def oks(self, rnd=None):
        rnd = rnd or self.round()
        return [s["sentence_id"] for s in rnd["sentences"] if not self.truth[s["text"]]["is_error"]]

    def info(self, rnd=None):
        rnd = rnd or self.round()
        return self.truth[rnd["sentences"][0]["text"]]

    def hunt(self, sentence_ids=(), choice=None, text=None, rnd=None, no_reason=False):
        r = rnd if rnd is not None else self.round()["round"]
        reason = None if no_reason else {"choice": choice, "text": text}
        res, _ = self.act("HUNT", {"round": r, "sentence_ids": list(sentence_ids), "reason": reason})
        return res

    def play_all(self, fn):
        """fn(self) → HUNT 的 kwargs；回傳每輪的回傳值。"""
        out = []
        while self.step == Step.HUNT:
            out.append(self.hunt(**fn(self)))
        return out

    def score(self):
        merged = {}
        for p in self.msgs("SCORE_REPORT"):
            merged.update(p)
        return merged


def correct_reason(h):
    return h.info()["correct_choice"]


def wrong_reason(h):
    return (h.info()["correct_choice"] + 1) % 3


# ======================================================================
# start & rounds
# ======================================================================

def test_start_messages():
    h = Hunt(difficulty="easy")
    h.start()
    assert h.m.mode == "hunt"
    assert h.step == Step.HUNT
    assert not h.m.finished
    types = [ob.message["type"] for ob, _ in h.log]
    assert {"GAME_START", "STEP", "HUNT_ROUND"} <= set(types)
    gs = h.msgs("GAME_START")[-1]
    assert gs["mode"] == "hunt"
    assert h.msgs("STEP")[-1]["step"] == "HUNT"
    rnd = h.round()
    assert {"round", "total", "concept_id", "difficulty", "sentences", "marked_sentence_id",
            "reason_choices"} <= set(rnd)
    assert rnd["round"] == 1
    assert rnd["total"] == 2              # c1 有 2 段新手段落
    assert rnd["concept_id"] == "c1"
    assert rnd["difficulty"] == "easy"
    for s in rnd["sentences"]:
        assert set(s) >= {"sentence_id", "text"}
        assert "is_error" not in s
    for ob, rec in h.log:
        if ob.message["type"] == "HUNT_ROUND":
            assert ob.audience.kind == "user" and rec == {P}
    json.dumps(rnd, ensure_ascii=False)


def test_members_and_recipients():
    h = Hunt()
    assert list(h.m.humans) == [P] and list(h.m.members) == [P]
    assert h.m.creator == P
    msg = server_message("STEP", {"step": "HUNT"})
    assert h.m.recipients(Outbound(Audience("all"), msg)) == {P}
    assert h.m.recipients(Outbound(Audience("user", P), msg)) == {P}


def test_round_leaks_no_answers():
    for diff in ("easy", "normal", "hard"):
        h = Hunt(difficulty=diff)
        h.start()
        blob = json.dumps(h.inbox, ensure_ascii=False)
        assert "is_error" not in blob and "correct_choice" not in blob
        assert "正確一" not in blob     # 更正只在揭曉時給


def test_rounds_capped_at_five():
    h = Hunt(concept_ids=("c1", "c2", "c3"), difficulty="easy")   # 6 段新手段落
    h.start()
    assert h.round()["total"] == 5
    results = h.play_all(lambda h: {"choice": correct_reason(h)})
    assert len(results) == 5
    assert [r["round"] for r in h.msgs("HUNT_ROUND")] == [1, 2, 3, 4, 5]
    concepts = {r["concept_id"] for r in h.msgs("HUNT_ROUND")}
    assert concepts <= {"c1", "c2", "c3"}
    assert h.step == Step.SUMMARY and h.m.finished


def test_each_round_is_a_distinct_novice_segment():
    h = Hunt(concept_ids=("c1", "c2"), difficulty="normal")
    h.start()
    seen = []
    while h.step == Step.HUNT:
        rnd = h.round()
        texts = frozenset(s["text"] for s in rnd["sentences"])
        assert all(h.truth[t]["stage"] == "novice" for t in texts)
        assert all(h.truth[t]["concept_id"] == rnd["concept_id"] for t in texts)
        seen.append(texts)
        h.hunt()
    assert len(seen) == 4 and len(set(seen)) == 4


def test_shuffle_depends_on_rng():
    orders = set()
    for seed in range(8):
        h = Hunt(concept_ids=("c1", "c2", "c3"), seed=seed)
        h.start()
        orders.add(tuple(s["text"] for s in h.round()["sentences"]))
    assert len(orders) > 1


# ======================================================================
# easy
# ======================================================================

def test_easy_round_fields():
    h = Hunt(difficulty="easy")
    h.start()
    rnd = h.round()
    assert rnd["marked_sentence_id"] == h.errors()[0]
    assert list(rnd["reason_choices"]) == ["原因甲", "原因乙", "原因丙"]


@pytest.mark.parametrize("how,points,hits", [
    ("right", 2, 1), ("wrong", 0, 0), ("none", 0, 0), ("text_only", 0, 0),
])
def test_easy_scoring(how, points, hits):
    h = Hunt(difficulty="easy")
    h.start()
    if how == "right":
        res = h.hunt(h.errors(), choice=correct_reason(h))
    elif how == "wrong":
        res = h.hunt(h.errors(), choice=wrong_reason(h))
    elif how == "none":
        res = h.hunt(no_reason=True)
    else:
        res = h.hunt(text="因為季節不同")
    assert res["points"] == points
    assert h.m.learning_report()[P]["counts"]["fog_hits"] == hits


# ======================================================================
# normal
# ======================================================================

def test_normal_round_fields():
    h = Hunt(difficulty="normal")
    h.start()
    rnd = h.round()
    assert rnd["marked_sentence_id"] is None
    assert list(rnd["reason_choices"]) == ["原因甲", "原因乙", "原因丙"]
    assert len(h.errors()) == 1


@pytest.mark.parametrize("pick,choice,text,points,hits", [
    ("err", "right", None, 2, 1),
    ("err", "wrong", None, 1, 0),
    ("err", None, "因為作者把原因弄反了", 2, 1),
    ("err", None, "   ", 1, 0),
    ("err", "wrong", "我自己寫的原因", 2, 1),
    ("ok", "right", None, -1, 0),
    ("ok", None, "因為作者把原因弄反了", -1, 0),
    ("none", "right", None, 0, 0),
    ("none", None, None, 0, 0),
])
def test_normal_scoring(pick, choice, text, points, hits):
    h = Hunt(difficulty="normal")
    h.start()
    ids = {"err": h.errors()[:1], "ok": h.oks()[:1], "none": []}[pick]
    c = {"right": correct_reason(h), "wrong": wrong_reason(h), None: None}[choice]
    res = h.hunt(ids, choice=c, text=text)
    assert res["points"] == points
    assert h.m.learning_report()[P]["counts"]["fog_hits"] == hits


def test_normal_more_than_one_pick_invalid():
    h = Hunt(difficulty="normal")
    h.start()
    h.err(ErrorCode.INVALID_MESSAGE, "HUNT", {"round": 1, "sentence_ids": h.errors()[:1] + h.oks()[:1],
                                              "reason": {"choice": 0, "text": None}})
    assert h.round()["round"] == 1 and h.step == Step.HUNT


# ======================================================================
# hard
# ======================================================================

def _hard(n_errors, seed=0):
    """c1 只有一段熟練段落（n_errors 句錯）→ 1 輪。"""
    return Hunt(expert_pack_dict((n_errors,), concepts={"c1"}), difficulty="hard", seed=seed)


def test_hard_uses_expert_segments_without_hints():
    h = Hunt(expert_pack_dict((0, 2)), difficulty="hard")
    h.start()
    assert h.round()["total"] == 2
    while h.step == Step.HUNT:
        rnd = h.round()
        assert rnd["marked_sentence_id"] is None
        assert list(rnd["reason_choices"]) == []
        assert rnd["difficulty"] == "hard"
        assert all(h.truth[s["text"]]["stage"] == "expert" for s in rnd["sentences"])
        h.hunt()


def test_hard_two_errors_both_picked():
    h = _hard(2)
    h.start()
    res = h.hunt(h.errors())
    assert res["points"] == 4
    assert h.m.learning_report()[P]["counts"]["fog_hits"] == 2


def test_hard_one_error_one_ok():
    h = _hard(2)
    h.start()
    res = h.hunt([h.errors()[0], h.oks()[0]])
    assert res["points"] == 2 - 1
    assert h.m.learning_report()[P]["hunt"]["hits"] == 1


def test_hard_two_ok_picked():
    h = _hard(2)
    h.start()
    assert h.hunt(h.oks()[:2])["points"] == -2


def test_hard_errors_present_no_pick():
    h = _hard(2)
    h.start()
    assert h.hunt()["points"] == 0


def test_hard_zero_error_segment_no_pick_plus_one():
    h = _hard(0)
    h.start()
    assert h.errors() == []
    res = h.hunt()
    assert res["points"] == 1
    assert res["error_sentence_ids"] == []
    assert res["corrections"] == []
    rep = h.m.learning_report()[P]
    assert rep["counts"]["fog_hits"] == 0        # 「沒錯沒點」不算命中（§7.3）
    assert rep["xp"] == 1


def test_hard_zero_error_segment_pick_minus_one():
    h = _hard(0)
    h.start()
    assert h.hunt(h.oks()[:1])["points"] == -1


def test_hard_reason_not_needed():
    h = _hard(2)
    h.start()
    assert h.hunt(h.errors(), no_reason=True)["points"] == 4


def test_hard_falls_back_to_novice_segments():
    h = Hunt(difficulty="hard")           # 主題包只有新手段落
    h.start()
    rnd = h.round()
    assert all(h.truth[s["text"]]["stage"] == "novice" for s in rnd["sentences"])
    assert rnd["marked_sentence_id"] is None and list(rnd["reason_choices"]) == []
    assert h.hunt(h.errors())["points"] == 2


# ======================================================================
# HUNT_RESULT
# ======================================================================

def test_hunt_result_fields_and_return_value():
    h = Hunt(expert_pack_dict((2,), concepts={"c1"}), difficulty="hard")
    h.start()
    rnd = h.round()
    errs = h.errors()
    res, outs = h.act("HUNT", {"round": 1, "sentence_ids": errs[:1], "reason": None})
    hr = [ob for ob in outs if ob.message["type"] == "HUNT_RESULT"]
    assert hr and hr[-1].audience.kind == "user" and h.m.recipients(hr[-1]) == {P}
    payload = hr[-1].message["payload"]
    assert {"round", "error_sentence_ids", "corrections", "correct_choice", "points"} <= set(payload)
    for k in ("round", "error_sentence_ids", "corrections", "correct_choice", "points"):
        assert res[k] == payload[k]
    assert payload["round"] == 1
    assert sorted(payload["error_sentence_ids"]) == sorted(errs)
    text_of = {s["sentence_id"]: s["text"] for s in rnd["sentences"]}
    corr = {c["sentence_id"]: c["correct"] for c in payload["corrections"]}
    assert set(corr) == set(errs)
    for sid, correct in corr.items():
        assert correct == h.truth[text_of[sid]]["correct"]
    assert sorted(corr.values()) == ["正確一", "正確二"]
    assert payload["correct_choice"] == 0
    assert payload["points"] == 2


def test_hunt_result_easy():
    h = Hunt(difficulty="easy")
    h.start()
    err = h.errors()[0]
    res = h.hunt(choice=0)
    assert res["error_sentence_ids"] == [err]
    assert res["corrections"] == [{"sentence_id": err, "correct": "正確一"}]
    assert res["correct_choice"] == 0


def test_next_round_sent_after_result():
    h = Hunt(difficulty="normal")
    h.start()
    _, outs = h.act("HUNT", {"round": 1, "sentence_ids": [], "reason": None})
    types = [ob.message["type"] for ob in outs]
    assert "HUNT_RESULT" in types and "HUNT_ROUND" in types
    assert types.index("HUNT_RESULT") < types.index("HUNT_ROUND")
    assert h.round()["round"] == 2


# ======================================================================
# errors
# ======================================================================

def test_wrong_round_is_wrong_step():
    h = Hunt(difficulty="normal")
    h.start()
    h.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 2, "sentence_ids": [], "reason": None})
    h.hunt()
    h.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 1, "sentence_ids": [], "reason": None})
    h.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 3, "sentence_ids": [], "reason": None})


def test_unknown_sentence_invalid():
    h = Hunt(difficulty="hard")
    h.start()
    h.err(ErrorCode.INVALID_MESSAGE, "HUNT", {"round": 1, "sentence_ids": ["no-such-sentence"], "reason": None})
    h.err(ErrorCode.INVALID_MESSAGE, "HUNT",
          {"round": 1, "sentence_ids": [h.oks()[0], "no-such-sentence"], "reason": None})
    assert h.round()["round"] == 1


def test_sentence_from_other_round_invalid():
    h = Hunt(concept_ids=("c1", "c2"), difficulty="hard")
    h.start()
    first_ids = {s["sentence_id"] for s in h.round()["sentences"]}
    h.hunt()
    second_ids = {s["sentence_id"] for s in h.round()["sentences"]}
    stale = first_ids - second_ids
    if stale:   # spec 未規定 sentence_id 是否跨段落唯一；只在 ID 不重疊時檢查
        h.err(ErrorCode.INVALID_MESSAGE, "HUNT", {"round": 2, "sentence_ids": [sorted(stale)[0]], "reason": None})


def test_other_messages_wrong_step():
    h = Hunt()
    h.start()
    h.err(ErrorCode.WRONG_STEP, "BET", {"concept_id": "c1", "bets": [{"point_id": "p1", "level": 1}]})
    h.err(ErrorCode.WRONG_STEP, "RECALL", {"item_id": "d1", "text": "x"})
    h.err(ErrorCode.WRONG_STEP, "CHAT", {"text": "嗨"})


def test_non_member_rejected():
    h = Hunt()
    h.start()
    h.err(ErrorCode.NOT_YOUR_TURN, "HUNT", {"round": 1, "sentence_ids": [], "reason": None}, user="intruder")


def test_hunt_after_summary_wrong_step():
    h = Hunt()
    h.start()
    h.play_all(lambda h: {"choice": 0})
    assert h.step == Step.SUMMARY
    h.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 3, "sentence_ids": [], "reason": None})
    h.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 2, "sentence_ids": [], "reason": None})


def test_three_picks_rejected_by_protocol():
    with pytest.raises(ProtocolError) as ei:
        parse_client_message({"type": "HUNT", "payload": {"round": 1, "sentence_ids": ["a", "b", "c"],
                                                          "reason": None}})
    assert ei.value.code == ErrorCode.INVALID_MESSAGE


# ======================================================================
# summary, xp floor
# ======================================================================

def test_summary_and_score_report():
    h = Hunt(concept_ids=("c1", "c2"), difficulty="easy")
    h.start()
    n = len(h.play_all(lambda h: {"choice": correct_reason(h)}))
    assert n == 4
    assert h.step == Step.SUMMARY and h.m.finished
    assert h.msgs("STEP")[-1]["step"] == "SUMMARY"
    reports = [(ob, rec) for ob, rec in h.log if ob.message["type"] == "SCORE_REPORT"]
    assert reports
    personal = [ob for ob, _ in reports if "xp" in ob.message["payload"]]
    assert personal and personal[-1].audience.kind == "user"
    sc = h.score()
    assert sc["xp"] == 8
    assert sc["hits"] == 4
    rounds = sc["rounds"]
    # spec：SCORE_REPORT 的 rounds 未定義型別（輪數或每輪結果串列）
    assert rounds == 4 if isinstance(rounds, int) else len(rounds) == 4
    assert h.m.final_xp() == {P: 8}


def test_xp_floor_zero():
    h = Hunt(concept_ids=("c1", "c2"), difficulty="normal")
    h.start()
    results = h.play_all(lambda h: {"sentence_ids": h.oks()[:1], "choice": 0})
    assert [r["points"] for r in results] == [-1, -1, -1, -1]
    assert h.score()["xp"] == 0
    assert h.m.final_xp() == {P: 0}
    assert h.m.learning_report()[P]["xp"] == 0


def test_mixed_rounds_sum():
    h = Hunt(concept_ids=("c1", "c2"), difficulty="normal")
    h.start()
    plan = iter([{"sentence_ids": "err", "choice": "right"}, {"sentence_ids": "ok"},
                 {"sentence_ids": "err"}, {}])

    def fn(h):
        p = next(plan)
        ids = {"err": h.errors()[:1], "ok": h.oks()[:1]}.get(p.get("sentence_ids"), [])
        c = correct_reason(h) if p.get("choice") == "right" else wrong_reason(h)
        return {"sentence_ids": ids, "choice": c}
    results = h.play_all(fn)
    assert [r["points"] for r in results] == [2, -1, 1, 0]
    assert h.score()["xp"] == 2
    assert h.score()["hits"] == 1


# ======================================================================
# learning_report / replay_data
# ======================================================================

def test_learning_report_shape():
    h = Hunt(expert_pack_dict((0, 2)), difficulty="hard")
    h.start()
    h.play_all(lambda h: {"sentence_ids": h.errors()})
    rep = h.m.learning_report()
    assert set(rep) == {P}
    r = rep[P]
    assert r["mode"] == "hunt"
    assert r["stars"] == 0
    assert r["xp"] == 4 + 1
    assert r["concepts"] == [] and r["calibration"] == [] and r["flags"] == []
    assert r["counts"] == {"fog_hits": 2}
    assert r["hunt"]["difficulty"] == "hard"
    assert r["hunt"]["hits"] == 2
    rounds = r["hunt"]["rounds"]
    assert rounds == 2 if isinstance(rounds, int) else len(rounds) == 2
    json.dumps(rep, ensure_ascii=False)


def test_replay_data_shape():
    h = Hunt(concept_ids=("c1",), difficulty="normal")
    h.start()
    picks = []

    def fn(h):
        ids = h.errors()[:1] if not picks else []
        picks.append(ids)
        return {"sentence_ids": ids, "choice": correct_reason(h)}
    h.play_all(fn)
    rd = h.m.replay_data()
    json.dumps(rd, ensure_ascii=False)
    assert [r["round"] for r in rd["rounds"]] == [1, 2]
    rounds_sent = h.msgs("HUNT_ROUND")
    for r, sent, picked in zip(rd["rounds"], rounds_sent, picks):
        assert {"round", "concept_id", "sentences", "picked", "points"} <= set(r)
        assert r["concept_id"] == sent["concept_id"]
        assert [s["sentence_id"] for s in r["sentences"]] == [s["sentence_id"] for s in sent["sentences"]]
        for s in r["sentences"]:
            assert s["is_error"] == h.truth[s["text"]]["is_error"]
        assert list(r["picked"]) == picked
    assert [r["points"] for r in rd["rounds"]] == [2, 0]


# ======================================================================
# disconnect / pause
# ======================================================================

def test_disconnect_pause_and_sync():
    h = Hunt()
    h.start()
    outs = h.deliver(h.m.on_disconnect(P))
    assert h.m.paused
    assert P in h.m.disconnected
    assert "SESSION_PAUSED" in [ob.message["type"] for ob in outs]
    h.err(ErrorCode.SESSION_PAUSED, "HUNT", {"round": 1, "sentence_ids": [], "reason": None})
    outs = h.deliver(h.m.on_reconnect(P))
    assert not h.m.paused
    sync = [ob for ob in outs if ob.message["type"] == "SESSION_SYNC"]
    assert sync and sync[-1].audience.kind == "user" and h.m.recipients(sync[-1]) == {P}
    json.dumps(h.m.snapshot_for(P), ensure_ascii=False)
    h.hunt(choice=0)
    assert h.round()["round"] == 2


def test_grace_expired_abandons():
    h = Hunt()
    h.start()
    h.deliver(h.m.on_disconnect(P))
    h.deliver(h.m.on_grace_expired(P))
    assert h.m.finished
    ends = [ob for ob, _ in h.log if ob.message["type"] == "SESSION_END"]
    assert ends and ends[-1].message["payload"]["reason"] == "ABANDONED"


def test_no_ai_requests():
    h = Hunt()
    h.start()
    assert h.m.take_ai_requests() == []
    assert h.m.on_ai_result("x", {}) == [] and h.m.on_ai_failed("x") == [] and h.m.on_ai_retry("x", 2) == []
