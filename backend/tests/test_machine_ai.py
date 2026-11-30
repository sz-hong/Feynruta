"""interfaces §4.3：GameMachine 的 AI 判定模式（judge="ai"）。

依規格撰寫（TDD）；AI 結果由測試直接以 on_ai_result／on_ai_failed／on_ai_retry 送入，不呼叫任何 AI。
"""
from __future__ import annotations

import json
import random

import pytest

from backend.game.machine import AIRequest, GameMachine, Outbound
from backend.tests.test_machine import Q_TEXT, Game, contains_key, contains_value, other
from shared.protocol import ErrorCode, Step

TEAMS_2V2 = {"A": ["a1", "a2"], "B": ["b1", "b2"]}
TEAMS_1V1 = {"A": ["a1"], "B": ["b1"]}


# ======================================================================
# helpers
# ======================================================================

class AIGame(Game):
    """Game（test_machine）的擴充：可傳 judge／apprentices／appeals_per_game，並收集 AIRequest。"""

    def __init__(self, pack, teams, concept_ids=None, creator="a1", seed=0, judge="ai",
                 apprentices=(), appeals_per_game=None):
        self.pack = pack
        self.teams = teams
        self.concept_ids = concept_ids or ["c1"]
        self.apprentices = set(apprentices)
        kw = {"judge": judge}
        if apprentices:
            kw["apprentices"] = list(apprentices)
        if appeals_per_game is not None:
            kw["appeals_per_game"] = appeals_per_game
        self.m = GameMachine(pack, list(self.concept_ids), teams, creator, rng=random.Random(seed), **kw)
        self.members = [u for t in ("A", "B") for u in teams[t]]
        self.users = [u for u in self.members if u not in self.apprentices]  # 真人
        self.team_of = {u: t for t, us in teams.items() for u in us}
        self.inbox = {u: [] for u in self.users}
        self.log: list[tuple[Outbound, set[str]]] = []
        self.active = set(self.users)
        self.stone_point: dict[str, dict[str, str | None]] = {}
        self.requests: list[AIRequest] = []

    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            for u in rec:
                self.inbox.setdefault(u, []).append(ob.message)
        return outs

    # ---- AI plumbing ----
    def pull(self) -> list[AIRequest]:
        reqs = self.m.take_ai_requests()
        assert isinstance(reqs, list)
        for r in reqs:
            assert isinstance(r, AIRequest)
        self.requests.extend(reqs)
        return reqs

    def reqs(self, kind, concept_id=None):
        self.pull()
        return [r for r in self.requests if r.kind == kind
                and (concept_id is None or r.data.get("concept_id") == concept_id)]

    def req(self, kind, concept_id=None):
        rs = self.reqs(kind, concept_id)
        assert rs, f"no {kind} request (concept={concept_id}); have {[r.kind for r in self.requests]}"
        return rs[-1]

    def result(self, rid, res):
        return self.deliver(self.m.on_ai_result(rid, res))

    def failed(self, rid):
        return self.deliver(self.m.on_ai_failed(rid))

    def retry(self, rid, attempt):
        return self.deliver(self.m.on_ai_retry(rid, attempt))

    # ---- point lookup for building verify_bridge results ----
    def text_to_point(self):
        m = {}
        for c in self.pack.concepts:
            for p in c.points:
                m[p.content[:80]] = p.point_id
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
        r = self.req("verify_bridge", self.cid)
        return self.result(r.request_id, self.bridge_result(r, verdict_fn, **kw))

    # ---- flows ----
    def to_discuss(self):
        self.do_bet("pre")
        self.do_explain()
        self.do_qa()
        self.do_bet("post")
        self.do_flag()
        assert self.step == Step.DISCUSS

    def verdicts(self):
        out = {}
        for ob, _ in self.sent("REVEAL"):
            for v in ob.message["payload"].get("verdicts", []):
                out[v["stone_id"]] = v
        return out

    def play_concept_ai(self, verdict_fn=lambda s, pid: "ok"):
        self.do_bet("pre")
        self.do_explain()
        self.resolve_bridge(verdict_fn)
        self.do_qa()
        self.do_bet("post")
        self.do_flag()
        self.do_discuss()

    def play_all_ai(self, verdict_fn=lambda s, pid: "ok", repair=None):
        """repair: None → verify_repair 以全部 ok 回覆；callable(req) → 自行處理。"""
        self.start()
        while self.step == Step.BET:
            self.play_concept_ai(verdict_fn)
        self.do_interleave()
        self.do_repair()
        if self.step == Step.AI_PENDING:
            r = self.req("verify_repair")
            if repair is None:
                self.result(r.request_id, {"items": [{"key": it["key"], "verdict": "ok", "why_ok": True,
                                                      "too_similar": False} for it in r.data["items"]]})
            else:
                repair(self, r)
        assert self.step == Step.SUMMARY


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


def step_values(g):
    return [ob.message["payload"]["step"] for ob, _ in g.sent("STEP")]


# ======================================================================
# manual mode: no requests
# ======================================================================

def test_manual_mode_produces_no_requests(pack):
    g = AIGame(pack, TEAMS_2V2, concept_ids=["c1", "c2"], judge="manual")
    g.start()
    assert g.m.take_ai_requests() == []
    while g.step == Step.BET:
        g.play_concept()
        assert g.m.take_ai_requests() == []
    g.do_interleave()
    g.do_repair()
    assert g.step == Step.SUMMARY
    assert g.m.take_ai_requests() == []
    assert not g.sent("AI_STATUS")


def test_default_judge_is_manual(pack):
    m = GameMachine(pack, ["c1"], TEAMS_1V1, "a1", rng=random.Random(0))
    m.start()
    assert m.take_ai_requests() == []


# ======================================================================
# request production
# ======================================================================

def test_start_requests_generate_fog_per_concept(pack):
    g = AIGame(pack, TEAMS_2V2, concept_ids=["c1", "c2", "c3"])
    g.start()
    reqs = g.pull()
    fogs = [r for r in reqs if r.kind == "generate_fog"]
    assert sorted(r.data["concept_id"] for r in fogs) == ["c1", "c2", "c3"]
    assert len({r.request_id for r in reqs}) == len(reqs)
    for r in fogs:
        c = g.concept(r.data["concept_id"])
        card = r.data["answer_card"]
        assert card["concept_id"] == c.concept_id
        assert [p["point_id"] for p in card["points"]] == [p.point_id for p in c.points]
        for p, cp in zip(card["points"], c.points):
            assert p["name"] == cp.name and p["content"] == cp.content and p["source"] == cp.source
        assert list(card["acceptable"]) == list(c.acceptable)
        assert r.data["misconceptions"] == [{"id": m.id, "wrong": m.wrong, "correct": m.correct}
                                            for m in c.misconceptions]
        assert r.data["stage"] == "novice"
        json.dumps(r.data, ensure_ascii=False)
    # 取出後清空
    assert g.m.take_ai_requests() == []


def test_verify_bridge_requested_when_stones_revealed(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.pull()
    g.do_bet("pre")
    assert not g.reqs("verify_bridge")
    for u in g.users[:-1]:
        g.act(u, "SUBMIT_STONES", g.stones_payload(u))
        assert not g.reqs("verify_bridge")
    g.act(g.users[-1], "SUBMIT_STONES", g.stones_payload(g.users[-1]))
    assert g.step == Step.QA
    vbs = g.reqs("verify_bridge")
    assert len(vbs) == 1
    d = vbs[0].data
    assert d["concept_id"] == "c1"
    assert {p["point_id"] for p in d["answer_card"]["points"]} == {p.point_id for p in g.concept().points}
    all_ids = {s["stone_id"] for u in g.users for s in g.own_stones(u)}
    assert {s["stone_id"] for s in d["stones"]} == all_ids
    texts = {s["stone_id"]: s for u in g.users for s in g.own_stones(u)}
    for s in d["stones"]:
        assert {"stone_id", "kind", "text", "chain"} <= set(s)
        assert s["text"] == texts[s["stone_id"]]["text"]
        assert s["chain"] == texts[s["stone_id"]]["chain"]
        assert "author" not in s
    # 不傳帳號名稱
    for u in g.users:
        assert not contains_value(d["stones"], u)


def test_judge_question_requested_per_ask(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.pull()
    target = next(s for s in g.view("a1")["B"] if not s["chain"])
    r, _ = g.act("a1", "ASK", {"concept_id": g.cid, "target_stone_id": target["stone_id"], "card": "must",
                               "text": Q_TEXT})
    jq = g.reqs("judge_question")
    assert len(jq) == 1
    d = jq[0].data
    assert d["question_id"] == r["question_id"]
    assert d["card"] == "must"
    assert d["text"] == Q_TEXT
    assert d["target_text"] == target["text"]
    g.act("a1", "ASK", {"concept_id": g.cid, "target_stone_id": target["stone_id"], "card": "cause",
                        "text": "為什麼會這樣呢請說明"})
    jq = g.reqs("judge_question")
    assert len(jq) == 2 and jq[1].data["card"] == "cause"


def test_request_ids_unique_across_game(pack):
    g = AIGame(pack, TEAMS_1V1, concept_ids=["c1", "c2"])
    g.play_all_ai(verdict_fn=lambda s, pid: "wrong")
    ids = [r.request_id for r in g.requests]
    assert len(ids) == len(set(ids))
    kinds = {r.kind for r in g.requests}
    assert {"generate_fog", "verify_bridge", "judge_question", "verify_repair"} <= kinds


# ======================================================================
# DISCUSS end branching
# ======================================================================

def test_result_ready_reveals_and_skips_mark(pack):
    g = AIGame(pack, TEAMS_2V2, concept_ids=["c1", "c2"])
    g.start()
    first = g.cid
    g.do_bet("pre")
    g.do_explain()
    g.resolve_bridge()
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    assert g.sent("REVEAL")
    assert not g.sent("MARK_REQUEST")
    assert "MARK" not in step_values(g)
    assert "AI_PENDING" not in step_values(g)
    assert g.step == Step.BET and g.cid != first
    rec = set().union(*(r for _, r in g.sent("REVEAL")))
    assert rec == set(g.users)


def test_result_ready_last_concept_goes_to_interleave(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.play_concept_ai()
    assert g.step == Step.INTERLEAVE
    assert not g.sent("MARK_REQUEST")


def test_discuss_timeout_with_result_ready(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.resolve_bridge()
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.deliver(g.m.on_discuss_timeout())
    assert g.sent("REVEAL") and not g.sent("MARK_REQUEST")
    assert g.step == Step.INTERLEAVE


def test_failed_before_discuss_end_goes_to_mark(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    rid = g.req("verify_bridge").request_id
    outs = g.failed(rid)
    fb = ai_status(outs, "fallback")
    assert fb and all(ob.audience.kind == "all" for ob in fb)
    p = fb[0].message["payload"]
    assert p["request_id"] == rid and p["kind"] == "verify_bridge"
    assert g.step == Step.QA  # 失敗不改變目前步驟
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    assert g.step == Step.MARK
    assert g.sent("MARK_REQUEST")
    assert not g.sent("REVEAL")
    g.do_mark()
    assert g.sent("REVEAL")
    assert g.step == Step.INTERLEAVE


def test_waiting_enters_ai_pending_then_result(pack):
    g = AIGame(pack, TEAMS_2V2, concept_ids=["c1", "c2"])
    g.start()
    first = g.cid
    g.to_discuss()
    rid = g.req("verify_bridge").request_id
    n = len(g.log)
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    new = [ob for ob, _ in g.log[n:]]
    steps = [ob for ob in new if ob.message["type"] == "STEP"]
    assert steps and steps[-1].message["payload"]["step"] == "AI_PENDING"
    assert all(ob.audience.kind == "all" for ob in steps)
    working = ai_status(new, "working")
    assert working
    wp = working[-1].message["payload"]
    assert wp["request_id"] == rid and wp["kind"] == "verify_bridge" and wp["attempt"] == 1
    assert working[-1].audience.kind == "all"
    assert not g.sent("REVEAL") and not g.sent("MARK_REQUEST")
    # 結果到達 → 揭曉並推進
    r = g.req("verify_bridge")
    outs = g.result(rid, g.bridge_result(r))
    assert "REVEAL" in types(outs)
    assert not g.sent("MARK_REQUEST")
    assert g.step == Step.BET and g.cid != first


def test_waiting_then_failed_goes_to_mark(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.to_discuss()
    rid = g.req("verify_bridge").request_id
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    outs = g.failed(rid)
    assert ai_status(outs, "fallback")
    assert "MARK_REQUEST" in types(outs)
    assert g.step == Step.MARK
    card = [ob for ob in outs if ob.message["type"] == "MARK_REQUEST"][-1].message["payload"]["answer_card"]
    assert {p["point_id"] for p in card["points"]} == {p.point_id for p in g.concept().points}
    g.do_mark()
    assert g.sent("REVEAL") and g.step == Step.INTERLEAVE


def test_ai_pending_rejects_player_actions(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.to_discuss()
    g.pull()
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    g.err(ErrorCode.WRONG_STEP, "b1", "CHAT", {"text": "還在等嗎"})
    g.err(ErrorCode.WRONG_STEP, "a1", "PLACE_FLAGS", g.flag_payload("a1", True))
    g.err(ErrorCode.WRONG_STEP, "a1", "SELF_MARK", {"concept_id": g.cid, "marks": []})
    g.err(ErrorCode.WRONG_STEP, "a1", "INTERLEAVE_ANSWER", {"item_id": "x", "text": "y"})
    g.err(ErrorCode.WRONG_STEP, "a2", "BET", {"concept_id": g.cid, "stage": "pre", "bets": []})


def test_advance_during_ai_pending_falls_back(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.to_discuss()
    r = g.req("verify_bridge")
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    g.err(ErrorCode.NOT_CREATOR, "b1", "ADVANCE")
    g.act("a1", "ADVANCE")
    # spec: 建立者 ADVANCE 在 AI_PENDING 中 → 視同 AI 失敗（套用備案並推進）
    assert g.step == Step.MARK
    assert g.sent("MARK_REQUEST")
    # 已被跳過的請求 → []，不改狀態
    n = len(g.log)
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.m.on_ai_retry(r.request_id, 2) == []
    assert g.step == Step.MARK and len(g.log) == n
    g.do_mark()
    assert g.step == Step.INTERLEAVE


# ======================================================================
# retry / stale / AI_STATUS
# ======================================================================

def test_retry_sends_ai_status_retrying(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    rid = g.req("verify_bridge").request_id
    outs = g.retry(rid, 2)
    st = ai_status(outs, "retrying")
    assert st
    p = st[-1].message["payload"]
    assert p == {"request_id": rid, "kind": "verify_bridge", "attempt": 2, "state": "retrying"}
    assert st[-1].audience.kind == "all"
    assert g.m.recipients(st[-1]) == set(g.users)
    outs = g.retry(rid, 3)
    assert ai_status(outs, "retrying")[-1].message["payload"]["attempt"] == 3
    assert g.step == Step.QA


def test_retry_during_ai_pending(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.to_discuss()
    r = g.req("verify_bridge")
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    outs = g.retry(r.request_id, 2)
    assert ai_status(outs, "retrying")[-1].message["payload"]["attempt"] == 2
    assert g.step == Step.AI_PENDING
    g.result(r.request_id, g.bridge_result(r))
    assert g.step == Step.INTERLEAVE


def test_unknown_request_ids_ignored(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    snap = (g.step, g.cid, len(g.log))
    assert g.m.on_ai_result("no-such-id", {"stones": []}) == []
    assert g.m.on_ai_failed("no-such-id") == []
    assert g.m.on_ai_retry("no-such-id", 2) == []
    assert (g.step, g.cid, len(g.log)) == snap


def test_duplicate_result_ignored(pack):
    g = AIGame(pack, TEAMS_1V1, concept_ids=["c1", "c2"])
    g.start()
    g.to_discuss()
    r = g.req("verify_bridge")
    g.do_discuss()
    g.result(r.request_id, g.bridge_result(r))
    assert g.step == Step.BET
    cid = g.cid
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.step == Step.BET and g.cid == cid


def test_any_failure_sends_fallback(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    fog = g.req("generate_fog", "c1")
    outs = g.failed(fog.request_id)
    fb = ai_status(outs, "fallback")
    assert fb and fb[-1].message["payload"]["kind"] == "generate_fog"
    assert fb[-1].message["payload"]["request_id"] == fog.request_id
    assert g.step == Step.BET


# ======================================================================
# paused handling
# ======================================================================

def test_result_while_paused_applied_on_resume(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.to_discuss()
    r = g.req("verify_bridge")
    g.do_discuss()
    assert g.step == Step.AI_PENDING
    g.deliver(g.m.on_disconnect("b1"))
    assert g.m.paused
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    assert g.step == Step.AI_PENDING
    assert not g.sent("REVEAL")
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert not g.m.paused
    assert "REVEAL" in types(outs)
    assert g.step == Step.INTERLEAVE


def test_failure_while_paused_applied_on_grace_expiry(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.to_discuss()
    r = g.req("verify_bridge")
    g.do_discuss()
    g.deliver(g.m.on_disconnect("b2"))
    assert g.m.on_ai_failed(r.request_id) == []
    assert g.step == Step.AI_PENDING
    outs = g.deliver(g.m.on_grace_expired("b2"))
    assert not g.m.paused
    assert "MARK_REQUEST" in types(outs)
    assert g.step == Step.MARK


def test_result_while_paused_in_qa_used_later(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    r = g.req("verify_bridge")
    g.deliver(g.m.on_disconnect("a2"))
    assert g.m.on_ai_result(r.request_id, g.bridge_result(r)) == []
    g.deliver(g.m.on_reconnect("a2"))
    assert not g.m.paused and g.step == Step.QA
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    assert g.sent("REVEAL") and not g.sent("MARK_REQUEST")
    assert "AI_PENDING" not in step_values(g)


# ======================================================================
# verify_bridge application rules
# ======================================================================

def _reveal_with(pack, mutate, teams=TEAMS_1V1):
    """以自訂的 verify_bridge 結果揭曉；mutate(g, req, result) 修改結果。"""
    g = AIGame(pack, teams)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    r = g.req("verify_bridge")
    res = g.bridge_result(r)
    mutate(g, r, res)
    g.result(r.request_id, res)
    g.do_qa()
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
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
    sid = r.data["stones"][0]["stone_id"]
    assert v[sid]["point_id"] is None


def test_low_confidence_is_pending(pack):
    def mut(g, r, res):
        target = _non_chain(r)[0]["stone_id"]
        for s in res["stones"]:
            if s["stone_id"] == target:
                s["confidence"] = 0.59
            else:
                s["confidence"] = 0.6  # spec: confidence < 0.6 → pending；0.6 本身不是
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
    t2p_holder = {}

    def mut(g, r, res):
        stones = _non_chain(r)
        t2p = g.text_to_point()
        t2p_holder.update(t2p)
        a, b = stones[0], stones[1]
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
    # spec: AI 沒給 correction 時，✖／◐ 用答案卡該重點的 content
    pid = t2p_holder[b["text"]]
    content = next(p.content for p in g.concept("c1").points if p.point_id == pid)
    assert v[b["stone_id"]]["correction"] == content


def test_all_ok_ai_scores_full(pack):
    from backend.game.scoring import brightness_max
    g = AIGame(pack, TEAMS_2V2)
    g.play_all_ai()
    sc = g.score_for("a1")
    n = len(g.concept("c1").points)
    assert sc["max"] == brightness_max([n, n], 4)
    assert sc["brightness"] == sc["max"] and sc["stars"] == 3
    assert g.m.finished


def test_pending_not_scored(pack):
    ok = AIGame(pack, TEAMS_1V1)
    ok.play_all_ai()
    pend = AIGame(pack, TEAMS_1V1)
    pend.play_all_ai(verdict_fn=lambda s, pid: "ok")  # baseline same
    assert ok.score_for("a1")["brightness"] == pend.score_for("a1")["brightness"]
    low = AIGame(pack, TEAMS_1V1)
    low.start()
    low.do_bet("pre")
    low.do_explain()
    r = low.req("verify_bridge")
    low.result(r.request_id, low.bridge_result(r, conf=0.1))
    low.do_qa()
    low.do_bet("post")
    low.do_flag()
    low.do_discuss()
    assert all(v["verdict"] == "pending" for v in low.verdicts().values()
               if v["stone_id"] in {s["stone_id"] for s in r.data["stones"]})
    assert low.step == Step.INTERLEAVE


def test_reveal_privacy_preserved_in_ai_mode(pack):
    g = AIGame(pack, TEAMS_2V2)
    g.start()
    g.play_concept_ai()
    for ob, rec in g.sent("REVEAL"):
        if "unwritten_answers" in ob.message["payload"]:
            assert ob.audience.kind == "user" and rec == {ob.audience.key}


# ======================================================================
# judge_question → question XP
# ======================================================================

def _qa_custom(g, own_card):
    """1v1：每人問一題必問＋一題自選（own_card），回傳 {asker: [question_id...]}。"""
    asked = {}
    for T in ("A", "B"):
        asker = g.teams[other(T)][0]
        target = next(s for s in g.view(asker)[T] if not s["chain"])["stone_id"]
        q1, _ = g.act(asker, "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "must",
                                     "text": Q_TEXT})
        q2, _ = g.act(asker, "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": own_card,
                                     "text": Q_TEXT})
        asked[asker] = [(q1["question_id"], T), (q2["question_id"], T)]
    for asker, qs in asked.items():
        for qid, T in qs:
            g.act(g.teams[T][0], "ANSWER", {"question_id": qid, "text": "答案是這樣的"})
    return asked


def _xp_with_judgement(pack, own_card, judge_fn):
    """judge_fn(req) → result dict 或 None（不送結果）。回傳 final_xp。"""
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.resolve_bridge()
    _qa_custom(g, own_card)
    for r in g.reqs("judge_question"):
        res = judge_fn(r)
        if res is not None:
            g.result(r.request_id, res)
    g.do_bet("post")
    g.do_flag()
    g.do_discuss()
    g.do_interleave()
    g.do_repair()
    assert g.step == Step.SUMMARY
    return g.m.final_xp()


def test_judge_question_untargeted_gives_zero(pack):
    base = _xp_with_judgement(pack, "example", lambda r: {"targeted": True, "deep": False})
    none = _xp_with_judgement(pack, "example", lambda r: None)
    untargeted_a = _xp_with_judgement(
        pack, "example", lambda r: {"targeted": False, "deep": False} if r.data["text"] == Q_TEXT else None)
    assert base == none  # 基礎卡：targeted → +1，與 M1 相同
    # 所有題都判為未針對 → 兩人各少 2（必問＋自選各 1）
    assert untargeted_a["a1"] == base["a1"] - 2
    assert untargeted_a["b1"] == base["b1"] - 2


def test_judge_question_deep_card(pack):
    deep_ok = _xp_with_judgement(pack, "cause", lambda r: {"targeted": True, "deep": r.data["card"] == "cause"})
    not_deep = _xp_with_judgement(pack, "cause", lambda r: {"targeted": True, "deep": False})
    no_result = _xp_with_judgement(pack, "cause", lambda r: None)
    # question_xp: 深層 deep_ok=True +2；deep_ok=False 0；M1（None）+1
    for u in ("a1", "b1"):
        assert deep_ok[u] == not_deep[u] + 2
        assert no_result[u] == not_deep[u] + 1


def test_judge_question_failure_uses_m1(pack):
    def run(fail):
        g = AIGame(pack, TEAMS_1V1)
        g.start()
        g.do_bet("pre")
        g.do_explain()
        g.resolve_bridge()
        _qa_custom(g, "cause")
        if fail:
            for r in g.reqs("judge_question"):
                g.failed(r.request_id)
        g.do_bet("post")
        g.do_flag()
        g.do_discuss()
        g.do_interleave()
        g.do_repair()
        return g.m.final_xp()
    assert run(True) == run(False)


# ======================================================================
# generate_fog
# ======================================================================

AI_FOG = {
    "sentences": [
        {"text": "AI 對句一", "is_error": False, "misconception": None},
        {"text": "AI 錯句", "is_error": True, "misconception": "m1"},
        {"text": "AI 對句二", "is_error": False, "misconception": None},
    ],
    "reason_choices": ["選項甲", "選項乙", "選項丙"],
    "correct_choice": 1,
}


def _fog_game(pack, fog_result, teams=TEAMS_2V2):
    g = AIGame(pack, teams)
    g.start()
    r = g.req("generate_fog", "c1")
    if fog_result is not None:
        g.result(r.request_id, fog_result)
    g.do_bet("pre")
    g.do_explain()
    g.resolve_bridge()
    g.do_qa()
    g.do_bet("post")
    assert g.step == Step.FLAG
    return g


def test_generate_fog_accepted(pack):
    g = _fog_game(pack, AI_FOG)
    fogs = {u: g.fog_for(u) for u in g.users}
    for u, f in fogs.items():
        assert [s["sentence_id"] for s in f["sentences"]] == ["ai1", "ai2", "ai3"]
        assert [s["text"] for s in f["sentences"]] == ["AI 對句一", "AI 錯句", "AI 對句二"]
        assert list(f["reason_choices"]) == ["選項甲", "選項乙", "選項丙"]
        assert f["marked_sentence_id"] == "ai2"  # 新手：錯句已標出
        assert not contains_key(f, {"is_error", "correct_choice", "misconception"})
    # 所有真人拿到同一段
    first = fogs[g.users[0]]["sentences"]
    assert all(f["sentences"] == first for f in fogs.values())
    for ob, rec in g.sent("FOG"):
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    # 可以用 ai 句插旗並完成
    g.do_flag()
    g.do_discuss()
    assert g.sent("REVEAL")


def test_generate_fog_four_sentences_accepted(pack):
    res = json.loads(json.dumps(AI_FOG, ensure_ascii=False))
    res["sentences"].append({"text": "AI 對句三", "is_error": False, "misconception": None})
    g = _fog_game(pack, res, TEAMS_1V1)
    f = g.fog_for("a1")
    assert [s["sentence_id"] for s in f["sentences"]] == ["ai1", "ai2", "ai3", "ai4"]


def _bad(**changes):
    res = json.loads(json.dumps(AI_FOG, ensure_ascii=False))
    for k, v in changes.items():
        res[k] = v
    return res


BAD_FOGS = {
    "two_sentences": _bad(sentences=AI_FOG["sentences"][:2]),
    "five_sentences": _bad(sentences=AI_FOG["sentences"] + [
        {"text": f"多{i}", "is_error": False, "misconception": None} for i in range(2)]),
    "no_error": _bad(sentences=[dict(s, is_error=False) for s in AI_FOG["sentences"]]),
    "two_errors": _bad(sentences=[dict(s, is_error=True) if i < 2 else s
                                  for i, s in enumerate(AI_FOG["sentences"])]),
    "two_choices": _bad(reason_choices=["甲", "乙"]),
    "choice_out_of_range": _bad(correct_choice=3),
    "negative_choice": _bad(correct_choice=-1),
}


@pytest.mark.parametrize("name", list(BAD_FOGS))
def test_generate_fog_rejected_uses_pack(pack, name):
    g = _fog_game(pack, BAD_FOGS[name], TEAMS_1V1)
    pack_texts = {s.text for fs in g.concept("c1").fog for s in fs.sentences}
    for u in g.users:
        f = g.fog_for(u)
        assert not any(str(s["sentence_id"]).startswith("ai") for s in f["sentences"])
        assert {s["text"] for s in f["sentences"]} <= pack_texts


def test_generate_fog_failed_uses_pack(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.failed(g.req("generate_fog", "c1").request_id)
    g.do_bet("pre")
    g.do_explain()
    g.resolve_bridge()
    g.do_qa()
    g.do_bet("post")
    pack_texts = {s.text for fs in g.concept("c1").fog for s in fs.sentences}
    assert {s["text"] for s in g.fog_for("a1")["sentences"]} <= pack_texts


# ======================================================================
# verify_repair
# ======================================================================

def _to_repair_pending(pack, teams=TEAMS_1V1):
    g = AIGame(pack, teams)
    g.start()
    g.play_concept_ai(verdict_fn=lambda s, pid: "wrong")
    g.do_interleave()
    assert g.step == Step.REPAIR
    g.do_repair()
    return g


def test_repair_enters_ai_pending_with_request(pack):
    g = _to_repair_pending(pack)
    assert g.step == Step.AI_PENDING
    assert step_values(g)[-1] == "AI_PENDING"
    r = g.req("verify_repair")
    items = r.data["items"]
    assert items
    keys = [it["key"] for it in items]
    assert len(keys) == len(set(keys))
    contents = {p.point_id: p.content for p in g.concept("c1").points}
    for it in items:
        assert {"key", "concept_id", "point_id", "chain", "text", "why_wrong", "original", "point_content"} <= set(it)
        assert it["concept_id"] == "c1"
        assert it["text"] == "修好的說法"
        if not it["chain"]:
            assert it["point_id"] in contents
            assert it["point_content"] == contents[it["point_id"]]
            assert it["why_wrong"] == "原本錯是因為弄反了"
    assert any(it["chain"] for it in items)
    for u in g.users:
        assert not contains_value(items, u)
    g.err(ErrorCode.WRONG_STEP, "a1", "COMPARE", {"text": "比較"})


def _repair_brightness(pack, respond):
    g = _to_repair_pending(pack)
    assert g.step == Step.AI_PENDING
    r = g.req("verify_repair")
    respond(g, r)
    assert g.step == Step.SUMMARY and g.m.finished
    return g.score_for("a1")["brightness"], g


def _items(r, **kw):
    return {"items": [dict({"key": it["key"], "verdict": "ok", "why_ok": True, "too_similar": False}, **kw)
                      for it in r.data["items"]]}


def test_verify_repair_outcomes(pack):
    ok, _ = _repair_brightness(pack, lambda g, r: g.result(r.request_id, _items(r)))
    no_why, _ = _repair_brightness(pack, lambda g, r: g.result(r.request_id, _items(r, why_ok=False)))
    wrong, _ = _repair_brightness(pack, lambda g, r: g.result(r.request_id, _items(r, verdict="wrong")))
    similar, _ = _repair_brightness(pack, lambda g, r: g.result(r.request_id, _items(r, too_similar=True)))
    missing, _ = _repair_brightness(pack, lambda g, r: g.result(r.request_id, {"items": []}))
    failed, gf = _repair_brightness(pack, lambda g, r: g.failed(r.request_id))
    assert ok > no_why > wrong
    assert similar == wrong
    assert missing == ok  # 缺少的項目依 M1（視為修好，有 why_wrong → REPAIRED_WITH_WHY）
    assert failed == ok
    assert ai_status(gf.log, "fallback")


def test_advance_during_repair_pending(pack):
    g = _to_repair_pending(pack)
    r = g.req("verify_repair")
    g.act("a1", "ADVANCE")
    assert g.step == Step.SUMMARY and g.m.finished
    assert g.m.on_ai_result(r.request_id, _items(r)) == []


def test_zero_repair_items_goes_straight_to_summary(pack):
    g = AIGame(pack, TEAMS_1V1)
    g.start()
    g.play_concept_ai()  # 全部 ok → 沒有待修項目
    g.do_interleave()
    for u in g.users:
        assert not g.msgs(u, "REPAIR_TODO")[-1]["payload"].get("items")
    g.do_repair()
    assert g.step == Step.SUMMARY and g.m.finished
    assert not g.reqs("verify_repair")
    assert "AI_PENDING" not in step_values(g)
