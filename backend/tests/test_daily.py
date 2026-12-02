"""interfaces §6.6：每日一橋 DailyGame；game-rules v8 §6、§7.4。

對照模式：RECALL → RECALL_CHECK → RECALL_MARK → RECALL_RESULT。
AI 模式：RECALL → verify_repair（以 FakeAI／AIRunner 產生結果）→ RECALL_RESULT；AI 失敗 → RECALL_CHECK。
"""
from __future__ import annotations

import json
import random

import pytest

from backend.ai.client import AIRunner, AIUnavailable
from backend.ai.fake import FakeAI
from backend.game.daily import DailyGame
from backend.game.machine import AIRequest, Audience, Outbound
from shared.protocol import ErrorCode, ProtocolError, Step, parse_client_message, server_message

P = "p1"
ITEMS = [
    {"item_id": "d1", "kind": "lesson", "concept_id": "c1", "point_id": "p1", "lesson_id": 7},
    {"item_id": "d2", "kind": "concept", "concept_id": "c2", "point_id": "p3", "lesson_id": None},
    {"item_id": "d3", "kind": "practice", "concept_id": "c3", "point_id": "p2", "lesson_id": None},
]


def grid_list(grid):
    """spec：grid 為「依題目順序 🟩／🟨／🟥」，未定義是字串或串列；兩者都接受。"""
    if isinstance(grid, str):
        return [c for c in grid if c.strip()]
    return list(grid)


class Daily:
    def __init__(self, pack, items=None, judge="manual", player=P):
        self.pack = pack
        self.player = player
        self.items = [dict(i) for i in (ITEMS if items is None else items)]
        self.m = DailyGame(pack, player, [dict(i) for i in self.items], judge=judge, rng=random.Random(0))
        self.inbox: list[dict] = []
        self.log: list[tuple[Outbound, set[str]]] = []
        self.requests: list[AIRequest] = []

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

    def recall(self, item_id, text="我記得是這樣的"):
        return self.act("RECALL", {"item_id": item_id, "text": text})

    def mark(self, item_id, verdict):
        return self.act("RECALL_MARK", {"item_id": item_id, "verdict": verdict})

    def result_for(self, item_id):
        rs = [r for r in self.msgs("RECALL_RESULT") if r["item_id"] == item_id]
        assert rs, f"no RECALL_RESULT for {item_id}"
        return rs[-1]

    def pull(self):
        reqs = self.m.take_ai_requests()
        for r in reqs:
            assert isinstance(r, AIRequest)
        self.requests.extend(reqs)
        return reqs

    def score(self):
        merged = {}
        for p in self.msgs("SCORE_REPORT"):
            merged.update(p)
        return merged

    def point(self, cid, pid):
        c = next(c for c in self.pack.concepts if c.concept_id == cid)
        return next(p for p in c.points if p.point_id == pid)


def play_manual(d, verdicts):
    for it, v in zip(d.items, verdicts):
        d.recall(it["item_id"])
        d.mark(it["item_id"], v)


# ======================================================================
# start
# ======================================================================

def test_start_messages(pack):
    d = Daily(pack)
    d.start()
    assert d.m.mode == "daily"
    assert d.step == Step.DAILY and not d.m.finished
    assert d.msgs("GAME_START")[-1]["mode"] == "daily"
    assert d.msgs("STEP")[-1]["step"] == "DAILY"
    items = d.msgs("DAILY_ITEMS")[-1]["items"]
    assert [i["item_id"] for i in items] == ["d1", "d2", "d3"]
    for sent, it in zip(items, ITEMS):
        assert {"item_id", "kind", "concept_id", "point_id", "prompt"} <= set(sent)
        assert (sent["kind"], sent["concept_id"], sent["point_id"]) == (it["kind"], it["concept_id"], it["point_id"])
        name = d.point(it["concept_id"], it["point_id"]).name
        assert sent["prompt"] == f"用 1–2 句講清楚「{name}」。"
    for ob, rec in d.log:
        if ob.message["type"] == "DAILY_ITEMS":
            assert ob.audience.kind == "user" and rec == {P}
    # 題目不洩漏答案
    blob = json.dumps(d.inbox, ensure_ascii=False)
    for it in ITEMS:
        assert d.point(it["concept_id"], it["point_id"]).content not in blob


def test_members_and_recipients(pack):
    d = Daily(pack)
    assert list(d.m.humans) == [P] and d.m.creator == P
    msg = server_message("STEP", {"step": "DAILY"})
    assert d.m.recipients(Outbound(Audience("all"), msg)) == {P}


def test_zero_items_immediate_summary(pack):
    d = Daily(pack, items=[])
    d.start()
    assert d.step == Step.SUMMARY and d.m.finished
    assert d.msgs("STEP")[-1]["step"] == "SUMMARY"
    sc = d.score()
    assert sc["xp"] == 0 and grid_list(sc["grid"]) == []
    assert d.m.final_xp() == {P: 0}
    rep = d.m.learning_report()[P]
    assert rep["daily"]["items"] == [] and rep["counts"]["recall_ok"] == 0


# ======================================================================
# manual path
# ======================================================================

def test_recall_sends_check_with_answer_card(pack):
    d = Daily(pack)
    d.start()
    res, outs = d.recall("d2")
    checks = [ob for ob in outs if ob.message["type"] == "RECALL_CHECK"]
    assert checks and checks[-1].audience.kind == "user" and d.m.recipients(checks[-1]) == {P}
    c = checks[-1].message["payload"]
    pt = d.point("c2", "p3")
    assert c["item_id"] == "d2"
    assert c["answer"] == {"name": pt.name, "content": pt.content, "source": pt.source}
    assert not d.msgs("RECALL_RESULT")
    assert d.m.take_ai_requests() == []


@pytest.mark.parametrize("verdict,points,correction", [("ok", 2, False), ("partial", 1, True), ("wrong", 0, True)])
def test_recall_mark_result(pack, verdict, points, correction):
    d = Daily(pack)
    d.start()
    d.recall("d1")
    _, outs = d.mark("d1", verdict)
    rr = [ob for ob in outs if ob.message["type"] == "RECALL_RESULT"]
    assert rr and rr[-1].audience.kind == "user"
    r = rr[-1].message["payload"]
    assert r["item_id"] == "d1" and r["verdict"] == verdict and r["points"] == points
    assert r["correction"] == (d.point("c1", "p1").content if correction else None)


def test_full_manual_game(pack):
    d = Daily(pack)
    d.start()
    play_manual(d, ["ok", "partial", "wrong"])
    assert d.step == Step.SUMMARY and d.m.finished
    assert d.msgs("STEP")[-1]["step"] == "SUMMARY"
    sc = d.score()
    assert sc["xp"] == 3
    assert grid_list(sc["grid"]) == ["🟩", "🟨", "🟥"]
    assert d.m.final_xp() == {P: 3}
    for ob, _ in d.log:
        if ob.message["type"] == "SCORE_REPORT" and "xp" in ob.message["payload"]:
            assert ob.audience.kind == "user"


def test_grid_follows_item_order_not_answer_order(pack):
    d = Daily(pack)
    d.start()
    for iid, v in (("d3", "ok"), ("d1", "wrong"), ("d2", "partial")):
        d.recall(iid)
        d.mark(iid, v)
    assert grid_list(d.score()["grid"]) == ["🟥", "🟨", "🟩"]


def test_not_finished_until_all_items(pack):
    d = Daily(pack)
    d.start()
    d.recall("d1")
    d.mark("d1", "ok")
    d.recall("d2")
    assert d.step == Step.DAILY and not d.m.finished
    d.mark("d2", "ok")
    assert d.step == Step.DAILY
    assert not d.msgs("SCORE_REPORT")


# ======================================================================
# errors
# ======================================================================

def test_unknown_item_invalid(pack):
    d = Daily(pack)
    d.start()
    d.err(ErrorCode.INVALID_MESSAGE, "RECALL", {"item_id": "zz", "text": "x"})


def test_recall_twice_already_submitted(pack):
    d = Daily(pack)
    d.start()
    d.recall("d1")
    d.err(ErrorCode.ALREADY_SUBMITTED, "RECALL", {"item_id": "d1", "text": "再一次"})
    d.mark("d1", "ok")
    d.err(ErrorCode.ALREADY_SUBMITTED, "RECALL", {"item_id": "d1", "text": "再一次"})


def test_recall_mark_without_pending_wrong_step(pack):
    d = Daily(pack)
    d.start()
    d.err(ErrorCode.WRONG_STEP, "RECALL_MARK", {"item_id": "d1", "verdict": "ok"})
    d.recall("d1")
    d.mark("d1", "ok")
    d.err(ErrorCode.WRONG_STEP, "RECALL_MARK", {"item_id": "d1", "verdict": "wrong"})


def test_recall_text_limits_by_protocol():
    for text in ("", "x" * 161):
        with pytest.raises(ProtocolError) as ei:
            parse_client_message({"type": "RECALL", "payload": {"item_id": "d1", "text": text}})
        assert ei.value.code == ErrorCode.INVALID_MESSAGE


def test_other_messages_wrong_step(pack):
    d = Daily(pack)
    d.start()
    d.err(ErrorCode.WRONG_STEP, "HUNT", {"round": 1, "sentence_ids": [], "reason": None})
    d.err(ErrorCode.WRONG_STEP, "BET", {"concept_id": "c1", "bets": [{"point_id": "p1", "level": 1}]})


def test_non_member_rejected(pack):
    d = Daily(pack)
    d.start()
    d.err(ErrorCode.NOT_YOUR_TURN, "RECALL", {"item_id": "d1", "text": "x"}, user="intruder")


def test_after_summary_wrong_step(pack):
    d = Daily(pack, items=ITEMS[:1])
    d.start()
    play_manual(d, ["ok"])
    assert d.step == Step.SUMMARY
    d.err(ErrorCode.WRONG_STEP, "RECALL", {"item_id": "d1", "text": "x"})


def test_paused_rejects(pack):
    d = Daily(pack)
    d.start()
    d.deliver(d.m.on_disconnect(P))
    assert d.m.paused
    d.err(ErrorCode.SESSION_PAUSED, "RECALL", {"item_id": "d1", "text": "x"})
    outs = d.deliver(d.m.on_reconnect(P))
    assert not d.m.paused
    assert "SESSION_SYNC" in [ob.message["type"] for ob in outs]
    d.recall("d1")


# ======================================================================
# AI path
# ======================================================================

def test_ai_recall_sends_verify_repair(pack):
    d = Daily(pack, judge="ai")
    d.start()
    assert d.pull() == []
    text = "地球自轉軸傾斜造成季節"
    _, outs = d.recall("d2", text)
    assert "RECALL_CHECK" not in [ob.message["type"] for ob in outs]
    reqs = d.pull()
    assert len(reqs) == 1
    r = reqs[0]
    assert r.kind == "verify_repair"
    assert r.data["items"] == [{"key": "d2", "concept_id": "c2", "point_id": "p3", "chain": False,
                                "text": text, "why_wrong": None, "original": None,
                                "point_content": d.point("c2", "p3").content}]
    json.dumps(r.data, ensure_ascii=False)


async def test_ai_fakeai_default_ok(pack):
    d = Daily(pack, judge="ai")
    d.start()
    fake = FakeAI()
    for it in ITEMS:
        d.recall(it["item_id"])
        (r,) = d.pull()
        res = await fake.call(r.kind, r.data, 15)
        d.deliver(d.m.on_ai_result(r.request_id, res))
        rr = d.result_for(it["item_id"])
        assert rr["verdict"] == "ok" and rr["points"] == 2 and rr["correction"] is None
    assert [k for k, _ in fake.calls] == ["verify_repair"] * 3
    assert not d.msgs("RECALL_CHECK")
    assert d.step == Step.SUMMARY and d.m.finished
    assert d.score()["xp"] == 6
    assert grid_list(d.score()["grid"]) == ["🟩"] * 3


@pytest.mark.parametrize("ai_verdict,verdict,points", [
    ("ok", "ok", 2), ("partial", "partial", 1), ("wrong", "wrong", 0), ("irrelevant", "wrong", 0),
    ("nonsense", "wrong", 0),
])
async def test_ai_verdict_mapping(pack, ai_verdict, verdict, points):
    fake = FakeAI(responses={"verify_repair": lambda data: {"items": [
        {"key": it["key"], "verdict": ai_verdict, "why_ok": False, "too_similar": False} for it in data["items"]]}})
    d = Daily(pack, judge="ai")
    d.start()
    d.recall("d1")
    (r,) = d.pull()
    d.deliver(d.m.on_ai_result(r.request_id, await fake.call(r.kind, r.data, 15)))
    rr = d.result_for("d1")
    assert rr["verdict"] == verdict and rr["points"] == points
    assert rr["correction"] == (None if verdict == "ok" else d.point("c1", "p1").content)


async def test_ai_failure_falls_back_to_recall_check(pack):
    d = Daily(pack, judge="ai")
    d.start()
    d.recall("d1")
    (r,) = d.pull()
    runner = AIRunner(FakeAI(fatal=True, fail_times=99))
    with pytest.raises(AIUnavailable):
        await runner.run(r.kind, r.data)
    outs = d.deliver(d.m.on_ai_failed(r.request_id))
    checks = [ob.message["payload"] for ob in outs if ob.message["type"] == "RECALL_CHECK"]
    assert checks and checks[-1]["item_id"] == "d1"
    pt = d.point("c1", "p1")
    assert checks[-1]["answer"] == {"name": pt.name, "content": pt.content, "source": pt.source}
    assert not d.msgs("RECALL_RESULT")
    d.mark("d1", "partial")
    assert d.result_for("d1")["points"] == 1


async def test_ai_retry_exhausted_falls_back(pack):
    d = Daily(pack, judge="ai")
    d.start()
    d.recall("d3")
    (r,) = d.pull()
    attempts = []

    async def on_retry(n):
        attempts.append(n)
        d.deliver(d.m.on_ai_retry(r.request_id, n))
    with pytest.raises(AIUnavailable):
        await AIRunner(FakeAI(fail_times=3)).run(r.kind, r.data, on_retry=on_retry)
    assert attempts == [2, 3]
    d.deliver(d.m.on_ai_failed(r.request_id))
    assert [c["item_id"] for c in d.msgs("RECALL_CHECK")] == ["d3"]


def test_recall_mark_while_awaiting_ai_wrong_step(pack):
    d = Daily(pack, judge="ai")
    d.start()
    d.recall("d1")
    d.pull()
    d.err(ErrorCode.WRONG_STEP, "RECALL_MARK", {"item_id": "d1", "verdict": "ok"})
    d.recall("d2")                       # 等 AI 時仍可作答其他題
    assert len(d.pull()) == 1


def test_ai_stale_and_unknown_ids_ignored(pack):
    d = Daily(pack, judge="ai")
    d.start()
    d.recall("d1")
    (r,) = d.pull()
    ok = {"items": [{"key": "d1", "verdict": "ok", "why_ok": True, "too_similar": False}]}
    assert d.m.on_ai_result("no-such-id", ok) == []
    d.deliver(d.m.on_ai_result(r.request_id, ok))
    n = len(d.log)
    assert d.m.on_ai_result(r.request_id, ok) == []
    assert d.m.on_ai_failed(r.request_id) == []
    assert len(d.log) == n
    assert len([x for x in d.msgs("RECALL_RESULT") if x["item_id"] == "d1"]) == 1


def test_manual_judge_never_requests_ai(pack):
    d = Daily(pack, judge="manual")
    d.start()
    play_manual(d, ["ok", "ok", "ok"])
    assert d.pull() == []


# ======================================================================
# learning_report
# ======================================================================

def test_learning_report_shape(pack):
    d = Daily(pack)
    d.start()
    play_manual(d, ["ok", "wrong", "ok"])
    rep = d.m.learning_report()
    assert set(rep) == {P}
    r = rep[P]
    assert r["mode"] == "daily"
    assert r["stars"] == 0
    assert r["xp"] == 4
    assert r["concepts"] == [] and r["calibration"] == [] and r["flags"] == []
    assert r["counts"] == {"recall_ok": 2}
    items = r["daily"]["items"]
    assert [(i["item_id"], i["kind"], i["concept_id"], i["point_id"], i["lesson_id"], i["verdict"]) for i in items] == [
        ("d1", "lesson", "c1", "p1", 7, "ok"),
        ("d2", "concept", "c2", "p3", None, "wrong"),
        ("d3", "practice", "c3", "p2", None, "ok"),
    ]
    assert grid_list(r["daily"]["grid"]) == ["🟩", "🟥", "🟩"]
    json.dumps(rep, ensure_ascii=False)
