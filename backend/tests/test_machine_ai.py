"""interfaces §6.3（7、9）＋§4.3 的 AI 規則：築橋類 GameMachine 的 AI 判定模式（judge="ai"）。

AI 結果由測試直接以 on_ai_result／on_ai_failed／on_ai_retry 送入，不呼叫任何 AI。
v8：沒有 generate_fog；verify_bridge 在進入 CHALLENGE 時送出（只含真人的石頭）。
"""
from __future__ import annotations

import json
import random


from backend.game.machine import AIRequest, GameMachine
from backend.tests.test_machine import ANSWER_TEXT, Q_TEXT, TEAMS_1V1, TEAMS_2V2, Bridge, contains_value, sval
from shared.protocol import ErrorCode, Step


class AIGame(Bridge):
    """Bridge 驅動器＋AIRequest 收集；預設 judge="ai"。"""

    def __init__(self, pack, teams, judge="ai", **kw):
        super().__init__(pack, teams, judge=judge, **kw)
        self.requests: list[AIRequest] = []

    def pull(self) -> list[AIRequest]:
        reqs = self.m.take_ai_requests()
        assert isinstance(reqs, list)
        for r in reqs:
            assert isinstance(r, AIRequest)
        self.requests.extend(reqs)
        return reqs

    def reqs(self, kind):
        self.pull()
        return [r for r in self.requests if r.kind == kind]

    def req(self, kind):
        rs = self.reqs(kind)
        assert rs, f"no {kind} request; have {[r.kind for r in self.requests]}"
        return rs[-1]

    def result(self, rid, res):
        return self.deliver(self.m.on_ai_result(rid, res))

    def failed(self, rid):
        return self.deliver(self.m.on_ai_failed(rid))

    def retry(self, rid, attempt):
        return self.deliver(self.m.on_ai_retry(rid, attempt))

    def text_to_point(self):
        m = {}
        for mp in self.stone_point.values():
            m.update(mp)
        return m

    def bridge_result(self, req, verdict_fn=lambda s, pid: "ok", conf=0.9, note="AI 註記", correction=None):
        t2p = self.text_to_point()
        stones = []
        for s in req.data["stones"]:
            pid = None if s["chain"] else t2p.get(s["text"])
            stones.append({"stone_id": s["stone_id"], "verdict": verdict_fn(s, pid), "point_id": pid,
                           "note": note, "correction": correction, "confidence": conf})
        return {"stones": stones}

    def resolve_bridge(self, verdict_fn=lambda s, pid: "ok", **kw):
        r = self.req("verify_bridge")
        return self.result(r.request_id, self.bridge_result(r, verdict_fn, **kw))

    def to_challenge_end(self):
        """走到挑戰最後一個回答之前：除了最後一題回答，其餘全部完成。回傳 (answerer, qid)。"""
        self.start()
        self.do_bet()
        self.do_explain()
        qids = {}
        for u in self.users:
            r, _ = self.act(u, "CHALLENGE", self.challenge_payload(u))
            qids[u] = r["question_id"]
        pending = [(qid, q) for qid, q in self.questions().items()]
        for qid, q in pending[:-1]:
            T = self.stone_team(q["target_stone_id"])
            self.act(self.teams[T][0], "ANSWER", {"question_id": qid, "text": ANSWER_TEXT})
        qid, q = pending[-1]
        assert self.step == Step.CHALLENGE
        return self.teams[self.stone_team(q["target_stone_id"])][0], qid

    def finish_challenge(self, last):
        answerer, qid = last
        self.act(answerer, "ANSWER", {"question_id": qid, "text": ANSWER_TEXT})

    def play_ai(self, verdict_fn=lambda s, pid: "ok", repair=None, card="explain"):
        """repair: None → verify_repair 以全部 ok 回覆；callable(g, req) → 自行處理。"""
        self.start()
        self.do_bet()
        self.do_explain()
        self.resolve_bridge(verdict_fn)
        self.do_challenge(card)
        if self.step == Step.REPAIR:
            self.do_repair()
        if self.step == Step.AI_PENDING:
            r = self.req("verify_repair")
            if repair is None:
                self.result(r.request_id, ok_items(r))
            else:
                repair(self, r)
        assert self.step == Step.SUMMARY
        return self


def ok_items(r, **kw):
    return {"items": [dict({"key": it["key"], "verdict": "ok", "why_ok": True, "too_similar": False}, **kw)
                      for it in r.data["items"]]}


def ai_status(outs_or_log, state=None):
    res = []
    for ob in outs_or_log:
        if isinstance(ob, tuple):
            ob = ob[0]
        if ob.message["type"] == "AI_STATUS" and (state is None or ob.message["payload"]["state"] == state):
            res.append(ob)
    return res


def types(outs):
    return [ob.message["type"] for ob in outs]


# ======================================================================
# manual mode: no requests
# ======================================================================

def test_manual_mode_produces_no_requests(pack):
    g = AIGame(pack, TEAMS_2V2, judge="manual")
    g.start()
    assert g.m.take_ai_requests() == []
    g.do_bet()
    g.do_explain()
    g.do_challenge()
    assert g.m.take_ai_requests() == []
    g.do_mark(lambda u, pid: "wrong")
    g.finish()
    assert g.m.take_ai_requests() == []
    assert not g.sent("AI_STATUS")


def test_default_judge_is_manual(pack):
    m = GameMachine(pack, ["c1"], TEAMS_1V1, "a1", rng=random.Random(0))
    m.start()
    assert m.take_ai_requests() == []


# ======================================================================
# request production
# ======================================================================

def test_no_generate_fog_in_v8(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.play_ai(verdict_fn=lambda s, pid: "wrong")
    assert "generate_fog" not in {r.kind for r in g.requests}


def test_verify_bridge_requested_when_entering_challenge(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    assert not g.reqs("verify_bridge")
    for u in g.users[:-1]:
        g.act(u, "SUBMIT_STONES", g.stones_payload(u))
        assert not g.reqs("verify_bridge")
    g.act(g.users[-1], "SUBMIT_STONES", g.stones_payload(g.users[-1]))
    assert g.step == Step.CHALLENGE
    vbs = g.reqs("verify_bridge")
    assert len(vbs) == 1
    d = vbs[0].data
    assert d["concept_id"] == "c1"
    card = d["answer_card"]
    assert card["concept_id"] == "c1"
    assert [p["point_id"] for p in card["points"]] == [p.point_id for p in g.concept().points]
    for p, cp in zip(card["points"], g.concept().points):
        assert p["name"] == cp.name and p["content"] == cp.content and p["source"] == cp.source
    all_ids = {s["stone_id"] for u in g.users for s in g.own_stones(u)}
    assert {s["stone_id"] for s in d["stones"]} == all_ids
    texts = {s["stone_id"]: s for u in g.users for s in g.own_stones(u)}
    for s in d["stones"]:
        assert {"stone_id", "kind", "text", "chain"} <= set(s)
        assert s["text"] == texts[s["stone_id"]]["text"]
        assert s["chain"] == texts[s["stone_id"]]["chain"]
        assert "author" not in s
    for u in g.users:
        assert not contains_value(d["stones"], u)
    json.dumps(d, ensure_ascii=False)


def test_judge_question_requested_per_challenge(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    g.do_explain()
    g.pull()
    target = g.opp_stones("a1")[0]
    r, _ = g.act("a1", "CHALLENGE", g.challenge_payload("a1", target["stone_id"], "why"))
    jq = g.reqs("judge_question")
    assert len(jq) == 1
    d = jq[0].data
    assert d["question_id"] == r["question_id"]
    assert d["card"] == "why"
    assert d["text"] == Q_TEXT
    assert d["target_text"] == target["text"]
    g.act("b1", "CHALLENGE", g.challenge_payload("b1", card="example"))
    jq = g.reqs("judge_question")
    assert len(jq) == 2 and jq[1].data["card"] == "example"


def test_request_ids_unique_across_game(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.play_ai(verdict_fn=lambda s, pid: "wrong")
    ids = [r.request_id for r in g.requests]
    assert len(ids) == len(set(ids))
    assert {"verify_bridge", "judge_question", "verify_repair"} <= {r.kind for r in g.requests}


# ======================================================================
# CHALLENGE end branching
# ======================================================================

def test_result_ready_reveals_and_skips_mark(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.play_ai()
    assert g.sent("REVEAL")
    assert not g.sent("MARK_REQUEST")
    assert g.step_values() == ["BET", "EXPLAIN", "CHALLENGE", "SUMMARY"]
    assert {ob.audience.key for ob, _ in g.sent("REVEAL")} == set(g.users)
    assert g.m.finished


def test_failed_before_challenge_end_goes_to_mark(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    g.do_explain()
    rid = g.req("verify_bridge").request_id
    outs = g.failed(rid)
    fb = ai_status(outs, "fallback")
    assert fb and all(ob.audience.kind == "all" for ob in fb)
    p = fb[0].message["payload"]
    assert p["request_id"] == rid and p["kind"] == "verify_bridge"
    assert g.step == Step.CHALLENGE
    g.do_challenge()
    assert g.step == Step.MARK
    assert g.sent("MARK_REQUEST") and not g.sent("REVEAL")
    g.do_mark()
    assert g.sent("REVEAL")
    assert g.step == Step.SUMMARY


def test_waiting_enters_ai_pending_then_result(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    n = len(g.log)
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    new = [ob for ob, _ in g.log[n:]]
    steps = [ob for ob in new if ob.message["type"] == "STEP"]
    assert steps and steps[-1].message["payload"]["step"] == "AI_PENDING"
    working = ai_status(new, "working")
    assert working
    wp = working[-1].message["payload"]
    assert wp["request_id"] == r.request_id and wp["kind"] == "verify_bridge" and wp["attempt"] == 1
    assert working[-1].audience.kind == "all"
    assert not g.sent("REVEAL") and not g.sent("MARK_REQUEST")
    outs = g.result(r.request_id, g.bridge_result(r))
    assert "REVEAL" in types(outs)
    assert not g.sent("MARK_REQUEST")
    assert g.step == Step.SUMMARY


def test_waiting_then_failed_goes_to_mark(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    rid = g.req("verify_bridge").request_id
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    outs = g.failed(rid)
    assert ai_status(outs, "fallback")
    assert "MARK_REQUEST" in types(outs)
    assert g.step == Step.MARK
    g.do_mark()
    assert g.sent("REVEAL") and g.step == Step.SUMMARY


def test_ai_pending_rejects_player_actions(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    g.pull()
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    g.err(ErrorCode.WRONG_STEP, "b1", "CHAT", {"text": "還在等嗎"})
    g.err(ErrorCode.WRONG_STEP, "a1", "SELF_MARK", {"concept_id": g.cid, "marks": []})
    g.err(ErrorCode.WRONG_STEP, "a1", "REPAIR", {"items": []})
    g.err(ErrorCode.WRONG_STEP, "a2", "BET", {"concept_id": g.cid, "bets": [{"point_id": "p1", "level": 1}]})


def test_advance_during_ai_pending_falls_back(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    g.err(ErrorCode.NOT_CREATOR, "b1", "ADVANCE")
    g.act("a1", "ADVANCE")
    assert g.step == Step.MARK
    assert g.sent("MARK_REQUEST")
    n = len(g.log)
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.m.on_ai_retry(r.request_id, 2) == []
    assert g.step == Step.MARK and len(g.log) == n
    g.do_mark()
    assert g.step == Step.SUMMARY


# ======================================================================
# retry / stale / AI_STATUS
# ======================================================================

def test_retry_sends_ai_status_retrying(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    g.do_explain()
    rid = g.req("verify_bridge").request_id
    outs = g.retry(rid, 2)
    st = ai_status(outs, "retrying")
    assert st
    assert st[-1].message["payload"] == {"request_id": rid, "kind": "verify_bridge", "attempt": 2,
                                         "state": "retrying"}
    assert st[-1].audience.kind == "all"
    assert g.m.recipients(st[-1]) == set(g.users)
    outs = g.retry(rid, 3)
    assert ai_status(outs, "retrying")[-1].message["payload"]["attempt"] == 3
    assert g.step == Step.CHALLENGE


def test_retry_during_ai_pending(pack):
    g = AIGame(pack, TEAMS_1V1)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    outs = g.retry(r.request_id, 2)
    assert ai_status(outs, "retrying")[-1].message["payload"]["attempt"] == 2
    assert g.step == Step.AI_PENDING
    g.result(r.request_id, g.bridge_result(r))
    assert g.step == Step.SUMMARY


def test_unknown_request_ids_ignored(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    snap = (g.step, len(g.log))
    assert g.m.on_ai_result("no-such-id", {"stones": []}) == []
    assert g.m.on_ai_failed("no-such-id") == []
    assert g.m.on_ai_retry("no-such-id", 2) == []
    assert (g.step, len(g.log)) == snap


def test_duplicate_result_ignored(pack):
    g = AIGame(pack, TEAMS_1V1)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    g.finish_challenge(last)
    g.result(r.request_id, g.bridge_result(r, lambda s, pid: "wrong"))
    assert g.step == Step.REPAIR
    n = len(g.log)
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.step == Step.REPAIR and len(g.log) == n


# ======================================================================
# paused handling
# ======================================================================

def test_result_while_paused_applied_on_resume(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    g.finish_challenge(last)
    assert g.step == Step.AI_PENDING
    g.deliver(g.m.on_disconnect("b1"))
    assert g.m.paused
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.step == Step.AI_PENDING and not g.sent("REVEAL")
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert not g.m.paused
    assert "REVEAL" in types(outs)
    assert g.step == Step.SUMMARY


def test_failure_while_paused_applied_on_grace_expiry(pack):
    g = AIGame(pack, TEAMS_2V2)
    last = g.to_challenge_end()
    r = g.req("verify_bridge")
    g.finish_challenge(last)
    g.deliver(g.m.on_disconnect("b2"))
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.step == Step.AI_PENDING
    outs = g.deliver(g.m.on_grace_expired("b2"))
    assert not g.m.paused
    assert "MARK_REQUEST" in types(outs)
    assert g.step == Step.MARK


def test_result_while_paused_in_challenge_used_later(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    g.do_explain()
    r = g.req("verify_bridge")
    g.deliver(g.m.on_disconnect("a2"))
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    g.deliver(g.m.on_reconnect("a2"))
    assert not g.m.paused and g.step == Step.CHALLENGE
    g.do_challenge()
    assert g.sent("REVEAL") and not g.sent("MARK_REQUEST")
    assert "AI_PENDING" not in g.step_values()


# ======================================================================
# verify_bridge application rules
# ======================================================================

def _reveal_with(pack, mutate, teams=TEAMS_1V1):
    g = AIGame(pack, teams)
    g.start()
    g.do_bet()
    g.do_explain()
    r = g.req("verify_bridge")
    res = g.bridge_result(r)
    mutate(g, r, res)
    g.result(r.request_id, res)
    g.do_challenge()
    assert g.sent("REVEAL")
    return g, r, g.verdicts()


def _non_chain(r):
    return [s for s in r.data["stones"] if not s["chain"]]


def test_all_ok_verdicts_in_reveal(pack):
    g, r, v = _reveal_with(pack, lambda g, r, res: None)
    for s in r.data["stones"]:
        assert v[s["stone_id"]]["verdict"] == "ok"
        assert v[s["stone_id"]]["note"] == "AI 註記"


def test_point_not_on_card_becomes_none(pack):
    def mut(g, r, res):
        res["stones"][0]["point_id"] = "zz-not-a-point"
    g, r, v = _reveal_with(pack, mut)
    assert v[r.data["stones"][0]["stone_id"]]["point_id"] is None


def test_low_confidence_is_pending(pack):
    def mut(g, r, res):
        target = _non_chain(r)[0]["stone_id"]
        for s in res["stones"]:
            s["confidence"] = 0.59 if s["stone_id"] == target else 0.6   # spec: < 0.6 → pending；0.6 不是
    g, r, v = _reveal_with(pack, mut)
    target = _non_chain(r)[0]["stone_id"]
    assert v[target]["verdict"] == "pending"
    for s in r.data["stones"]:
        if s["stone_id"] != target:
            assert v[s["stone_id"]]["verdict"] == "ok"


def test_invalid_verdict_is_pending(pack):
    def mut(g, r, res):
        res["stones"][0]["verdict"] = "excellent"
    g, r, v = _reveal_with(pack, mut)
    assert v[r.data["stones"][0]["stone_id"]]["verdict"] == "pending"


def test_missing_stones_are_pending(pack):
    def mut(g, r, res):
        res["stones"] = res["stones"][1:]
    g, r, v = _reveal_with(pack, mut)
    assert v[r.data["stones"][0]["stone_id"]]["verdict"] == "pending"
    for s in r.data["stones"][1:]:
        assert v[s["stone_id"]]["verdict"] == "ok"


def test_note_and_correction_carried(pack):
    def mut(g, r, res):
        a, b = _non_chain(r)[0], _non_chain(r)[1]
        for s in res["stones"]:
            if s["stone_id"] == a["stone_id"]:
                s.update(verdict="wrong", note="這裡講反了", correction="正確說法是這樣")
            if s["stone_id"] == b["stone_id"]:
                s.update(verdict="partial", note="不夠精確", correction=None)
    g, r, v = _reveal_with(pack, mut)
    a, b = _non_chain(r)[0], _non_chain(r)[1]
    assert v[a["stone_id"]]["verdict"] == "wrong"
    assert v[a["stone_id"]]["note"] == "這裡講反了"
    assert v[a["stone_id"]]["correction"] == "正確說法是這樣"
    assert v[b["stone_id"]]["verdict"] == "partial"
    assert v[b["stone_id"]]["note"] == "不夠精確"
    # spec §4.3：AI 沒給 correction 時，✖／◐ 用答案卡該重點的 content
    pid = g.text_to_point()[b["text"]]
    assert v[b["stone_id"]]["correction"] == g.point(pid).content


def test_all_ok_ai_scores_full(pack):
    g = AIGame(pack, TEAMS_2V2).play_ai()
    sc = g.score_for("a1")
    assert sc["max"] == 3 * 6 + 4
    assert sc["brightness"] == sc["max"] and sc["stars"] == 3


def test_pending_not_scored(pack):
    low = AIGame(pack, TEAMS_1V1)
    low.start()
    low.do_bet()
    low.do_explain()
    r = low.req("verify_bridge")
    low.result(r.request_id, low.bridge_result(r, conf=0.1))
    low.do_challenge()
    ids = {s["stone_id"] for s in r.data["stones"]}
    assert all(v["verdict"] == "pending" for v in low.verdicts().values() if v["stone_id"] in ids)
    if low.step == Step.REPAIR:
        low.do_repair()
    if low.step == Step.AI_PENDING:
        rr = low.req("verify_repair")
        low.result(rr.request_id, ok_items(rr))
    assert low.step == Step.SUMMARY
    assert low.reason_items("a1", "point_ok") == []
    assert sum(low.reason_items("a1", "chain")) == 0


# ======================================================================
# judge_question → question XP (§6.4)
# ======================================================================

def _question_xp(pack, card, judge_fn, fail=False):
    """1v1：兩人都用 card 挑戰；judge_fn(req) → 結果或 None。回傳 {user: question 光點總和}。"""
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    g.do_explain()
    g.resolve_bridge()
    for u in g.users:
        g.act(u, "CHALLENGE", g.challenge_payload(u, card=card))
    for r in g.reqs("judge_question"):
        if fail:
            g.failed(r.request_id)
        else:
            res = judge_fn(r)
            if res is not None:
                g.result(r.request_id, res)
    g.answer_all()
    assert g.step == Step.SUMMARY
    return {u: sum(g.reason_items(u, "question")) for u in g.users}


def test_question_untargeted_gives_zero(pack):
    assert _question_xp(pack, "explain", lambda r: {"targeted": False, "deep": False}) == {"a1": 0, "b1": 0}


def test_question_basic_targeted_one(pack):
    assert _question_xp(pack, "explain", lambda r: {"targeted": True, "deep": True}) == {"a1": 1, "b1": 1}
    assert _question_xp(pack, "example", lambda r: None) == {"a1": 1, "b1": 1}


def test_question_why_deep_two(pack):
    assert _question_xp(pack, "why", lambda r: {"targeted": True, "deep": True}) == {"a1": 2, "b1": 2}


def test_question_why_not_deep_one(pack):
    # spec §6.4：「被回答：+1；why 卡且 AI 判定 deep=true +2」→ why 卡非深層仍 +1
    assert _question_xp(pack, "why", lambda r: {"targeted": True, "deep": False}) == {"a1": 1, "b1": 1}


def test_question_judge_failure_uses_m1(pack):
    assert _question_xp(pack, "why", None, fail=True) == {"a1": 1, "b1": 1}


def test_deep_questions_count_needs_ai_deep(pack):
    def run(deep):
        g = AIGame(pack, TEAMS_1V1)
        g.start()
        g.do_bet()
        g.do_explain()
        g.resolve_bridge()
        for u in g.users:
            g.act(u, "CHALLENGE", g.challenge_payload(u, card="why"))
        for r in g.reqs("judge_question"):
            g.result(r.request_id, {"targeted": True, "deep": deep})
        g.answer_all()
        return g.m.learning_report()["a1"]["counts"]["deep_questions"]
    assert run(True) == 1
    assert run(False) == 0


# ======================================================================
# verify_repair
# ======================================================================

def _to_repair_pending(pack, teams=TEAMS_1V1):
    g = AIGame(pack, teams)
    g.start()
    g.do_bet()
    g.do_explain()
    g.resolve_bridge(lambda s, pid: "wrong")
    g.do_challenge()
    assert g.step == Step.REPAIR
    g.do_repair()
    return g


def test_repair_enters_ai_pending_with_request(pack):
    g = _to_repair_pending(pack)
    assert g.step == Step.AI_PENDING
    assert g.step_values()[-1] == "AI_PENDING"
    r = g.req("verify_repair")
    items = r.data["items"]
    assert items
    keys = [it["key"] for it in items]
    assert len(keys) == len(set(keys))
    contents = {p.point_id: p.content for p in g.concept().points}
    for it in items:
        assert {"key", "concept_id", "point_id", "chain", "text", "why_wrong", "original",
                "point_content"} <= set(it)
        assert it["concept_id"] == "c1"
        assert it["text"] == "修好的說法"
        if not it["chain"]:
            assert it["point_id"] in contents
            assert it["point_content"] == contents[it["point_id"]]
    for u in g.users:
        assert not contains_value(items, u)


def _repair_score(pack, respond):
    g = _to_repair_pending(pack)
    r = g.req("verify_repair")
    respond(g, r)
    assert g.step == Step.SUMMARY and g.m.finished
    return g.score_for("a1")["brightness"], sum(g.reason_items("a1", "repair")), g


def test_verify_repair_outcomes(pack):
    ok = _repair_score(pack, lambda g, r: g.result(r.request_id, ok_items(r)))
    no_why = _repair_score(pack, lambda g, r: g.result(r.request_id, ok_items(r, why_ok=False)))
    wrong = _repair_score(pack, lambda g, r: g.result(r.request_id, ok_items(r, verdict="wrong")))
    similar = _repair_score(pack, lambda g, r: g.result(r.request_id, ok_items(r, too_similar=True)))
    missing = _repair_score(pack, lambda g, r: g.result(r.request_id, {"items": []}))
    failed = _repair_score(pack, lambda g, r: g.failed(r.request_id))
    assert ok[0] > no_why[0] > wrong[0]
    assert ok[1] > no_why[1] > wrong[1] == 0
    assert similar[:2] == wrong[:2]
    assert missing[:2] == ok[:2]     # 缺少的項目依 M1（視為修好）
    assert failed[:2] == ok[:2]
    assert ai_status(failed[2].log, "fallback")


def test_advance_during_repair_pending(pack):
    g = _to_repair_pending(pack)
    r = g.req("verify_repair")
    g.act("a1", "ADVANCE")
    assert g.step == Step.SUMMARY and g.m.finished
    assert g.m.on_ai_result(r.request_id, ok_items(r)) == []


def test_zero_repair_items_goes_straight_to_summary(pack):
    g = AIGame(pack, TEAMS_1V1).play_ai()
    assert not g.sent("REPAIR_TODO") or all(not g.todo(u) for u in g.users)
    assert not g.reqs("verify_repair")
    assert "AI_PENDING" not in g.step_values()
    assert sval(g.m.step) == "SUMMARY"
