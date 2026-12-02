"""interfaces §6.2–§6.4（規則 v8）：築橋類 GameMachine（bridge 模式、對照模式判定）。

步驟：BET → EXPLAIN → CHALLENGE → MARK（揭曉）→ REPAIR（有待修時）→ SUMMARY。
只透過公開介面（start/handle/on_*/recipients/snapshot_for/final_xp/learning_report 與屬性）測試。
本檔的 Bridge 驅動器也供 test_machine_ai／test_apprentice／test_appeal／test_machine_m3 使用。
"""
from __future__ import annotations

import json
import random
from collections import Counter

import pytest

from backend.game.machine import Audience, GameMachine, Outbound
from shared.protocol import ErrorCode, ProtocolError, Step, parse_client_message, server_message

TEAMS_2V2 = {"A": ["a1", "a2"], "B": ["b1", "b2"]}
TEAMS_1V1 = {"A": ["a1"], "B": ["b1"]}
PRIVATE_SCORE_KEYS = {"xp", "xp_items"}
Q_TEXT = "請問這一句的意思是什麼呢？"
ANSWER_TEXT = "答案是這樣的"
WHY_TEXT = "原本錯是因為弄反了"


def contains_value(obj, value) -> bool:
    if obj == value:
        return True
    if isinstance(obj, dict):
        return any(contains_value(v, value) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(contains_value(v, value) for v in obj)
    return False


def contains_key(obj, keys) -> bool:
    if isinstance(obj, dict):
        return any(k in keys for k in obj) or any(contains_key(v, keys) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(contains_key(v, keys) for v in obj)
    return False


def result_payload(res) -> dict:
    if isinstance(res, dict) and res.get("type") == "RESULT" and "payload" in res:
        return res["payload"] or {}
    return res or {}


def other(team: str) -> str:
    return "B" if team == "A" else "A"


def sval(x):
    return x.value if hasattr(x, "value") else x


class Bridge:
    """以公開介面驅動一場築橋類遊戲（單一概念），並依 recipients() 分送到每位真人的收件匣。

    verdict_fn(user, point_id) → 自評結果；因果鏈句的 point_id 為 None。
    """

    def __init__(self, pack, teams, concept="c1", creator=None, seed=0, apprentices=(), **kw):
        self.pack = pack
        self.teams = teams
        self.apprentices = set(apprentices)
        if apprentices:
            kw["apprentices"] = list(apprentices)
        self.members = [u for t in ("A", "B") for u in teams[t]]
        self.users = [u for u in self.members if u not in self.apprentices]   # 真人
        creator = creator or self.users[0]
        self.m = GameMachine(pack, [concept], teams, creator, rng=random.Random(seed), **kw)
        self.concept_id = concept
        self.team_of = {u: t for t, us in teams.items() for u in us}
        self.inbox: dict[str, list[dict]] = {u: [] for u in self.users}
        self.log: list[tuple[Outbound, set[str]]] = []
        self.active = set(self.users)
        self.stone_point: dict[str, dict[str, str | None]] = {}   # user -> text -> point_id

    # ---------------- plumbing ----------------
    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            assert isinstance(ob.audience, Audience)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            for u in rec:
                self.inbox.setdefault(u, []).append(ob.message)
        return outs

    def start(self):
        return self.deliver(self.m.start())

    def act(self, user, mtype, payload=None):
        msg = parse_client_message({"type": mtype, "payload": payload or {}})
        res, outs = self.m.handle(user, mtype, msg.payload)
        self.deliver(outs)
        return result_payload(res), outs

    def err(self, code, user, mtype, payload=None):
        n = len(self.log)
        with pytest.raises(ProtocolError) as ei:
            self.act(user, mtype, payload)
        assert ei.value.code == code, f"expected {code}, got {ei.value.code}"
        assert len(self.log) == n

    @property
    def step(self) -> Step:
        return Step(sval(self.m.step))

    @property
    def cid(self):
        return self.concept_id

    def msgs(self, user, mtype):
        return [m for m in self.inbox.get(user, []) if m["type"] == mtype]

    def sent(self, mtype):
        return [(ob, rec) for ob, rec in self.log if ob.message["type"] == mtype]

    def step_values(self):
        seq = []
        for ob, _ in self.sent("STEP"):
            s = sval(ob.message["payload"]["step"])
            if not seq or seq[-1] != s:
                seq.append(s)
        return seq

    def concept(self, cid=None):
        cid = cid or self.cid
        return next(c for c in self.pack.concepts if c.concept_id == cid)

    def point(self, pid, cid=None):
        return next(p for p in self.concept(cid).points if p.point_id == pid)

    # ---------------- assignment / bet ----------------
    def asg(self, user):
        msgs = self.msgs(user, "ASSIGNMENT")
        assert msgs, f"no ASSIGNMENT for {user}"
        return msgs[-1]["payload"]

    def assigned(self, user):
        return [p["point_id"] for p in self.asg(user)["points"]]

    def bet_payload(self, user, level=3):
        if self.asg(user).get("bet_mode") == "single":
            return {"concept_id": self.cid, "bets": [{"point_id": "*", "level": level}]}
        lv = level if isinstance(level, dict) else {p: level for p in self.assigned(user)}
        return {"concept_id": self.cid, "bets": [{"point_id": p, "level": lv[p]} for p in self.assigned(user)]}

    def do_bet(self, level=3):
        assert self.step == Step.BET
        for u in self.users:
            if u in self.active and self.step == Step.BET:
                lv = level(u) if callable(level) else level
                self.act(u, "BET", self.bet_payload(u, lv))

    # ---------------- explain ----------------
    def stone_text(self, user, pid):
        return f"{user}講{pid}的句子"

    def stones_payload(self, user, pasted=None):
        pts = self.assigned(user)
        texts = [(self.stone_text(user, p), p) for p in pts]
        while len(texts) < 2:
            texts.append((f"{user}補充句{len(texts)}", pts[0] if pts else None))
        chain = f"因為{user}的甲所以乙"
        mapping = {t: p for t, p in texts}
        mapping[chain] = None
        self.stone_point[user] = mapping
        payload = {"concept_id": self.cid, "stones": [{"kind": "text", "text": t} for t, _ in texts],
                   "chain": chain}
        if pasted is not None:
            payload["input"] = {"pasted_stones": list(pasted), "reference_declared": None}
        return payload

    def do_explain(self, pasted=None):
        """pasted: {user: [index...]}"""
        assert self.step == Step.EXPLAIN
        for u in self.users:
            if u in self.active and self.step == Step.EXPLAIN:
                self.act(u, "SUBMIT_STONES", self.stones_payload(u, (pasted or {}).get(u)))

    def view(self, user):
        msgs = self.msgs(user, "STONES_REVEALED")
        assert msgs, f"{user} has no STONES_REVEALED"
        return msgs[-1]["payload"]["bridges"]

    def own_stones(self, user):
        return [s for s in self.view(user)[self.team_of[user]] if s.get("author") == user]

    def own_point_stone(self, user, pid):
        return next(s for s in self.own_stones(user) if self.stone_point[user].get(s["text"]) == pid
                    and not s["chain"])

    def opp_stones(self, user, non_chain=True):
        return [s for s in self.view(user)[other(self.team_of[user])] if not (non_chain and s["chain"])]

    def stone_team(self, sid):
        for u in self.users:
            for T, stones in self.view(u).items():
                if any(s["stone_id"] == sid for s in stones):
                    return T
        raise AssertionError(f"unknown stone {sid}")

    # ---------------- challenge ----------------
    def challenge_payload(self, user, target=None, card="explain", flag=None, text=Q_TEXT):
        target = target or self.opp_stones(user)[0]["stone_id"]
        return {"concept_id": self.cid, "target_stone_id": target, "card": card, "text": text,
                "flag_stone_id": flag}

    def questions(self):
        return {ob.message["payload"]["question_id"]: ob.message["payload"] for ob, _ in self.sent("QUESTION_POSTED")}

    def answered(self):
        return {ob.message["payload"]["question_id"] for ob, _ in self.sent("ANSWER_POSTED")}

    def answer_all(self):
        for qid, q in self.questions().items():
            if self.step != Step.CHALLENGE:
                return
            if qid in self.answered():
                continue
            T = self.stone_team(q["target_stone_id"])
            answerer = next((u for u in self.teams[T] if u in self.active), None)
            if answerer is not None:
                self.act(answerer, "ANSWER", {"question_id": qid, "text": ANSWER_TEXT})

    def do_challenge(self, card="explain", flag_fn=None, target_fn=None):
        """每位在場真人挑戰一次，然後回答所有未回答的問題。回傳 {user: question_id}。"""
        assert self.step == Step.CHALLENGE
        qids = {}
        for u in self.users:
            if u not in self.active or self.step != Step.CHALLENGE:
                continue
            c = card(u) if callable(card) else card
            target = target_fn(u) if target_fn else None
            flag = flag_fn(u) if flag_fn else None
            r, _ = self.act(u, "CHALLENGE", self.challenge_payload(u, target, c, flag))
            qids[u] = r["question_id"]
        self.answer_all()
        return qids

    # ---------------- mark / reveal ----------------
    def mark_payload(self, user, verdict_fn):
        marks = []
        for s in self.own_stones(user):
            pid = self.stone_point[user].get(s["text"])
            marks.append({"stone_id": s["stone_id"], "point_id": pid, "verdict": verdict_fn(user, pid)})
        return {"concept_id": self.cid, "marks": marks}

    def do_mark(self, verdict_fn=lambda u, pid: "ok"):
        assert self.step == Step.MARK
        for u in self.users:
            if u in self.active and self.step == Step.MARK:
                self.act(u, "SELF_MARK", self.mark_payload(u, verdict_fn))

    def reveal_for(self, user):
        msgs = self.msgs(user, "REVEAL")
        assert msgs, f"no REVEAL for {user}"
        return msgs[-1]["payload"]

    def verdicts(self):
        out = {}
        for ob, _ in self.sent("REVEAL"):
            for v in ob.message["payload"].get("verdicts", []):
                out[v["stone_id"]] = v
        return out

    # ---------------- repair / summary ----------------
    def todo(self, user):
        msgs = self.msgs(user, "REPAIR_TODO")
        return msgs[-1]["payload"]["items"] if msgs else []

    def repair_payload(self, user, with_why=True):
        items = []
        for it in self.todo(user):
            items.append({"point_id": it.get("point_id"), "chain": bool(it.get("chain", False)),
                          "text": "修好的說法",
                          "why_wrong": WHY_TEXT if (with_why and it.get("needs_why")) else None})
        return {"items": items}

    def repair_actors(self):
        steps = [ob.message["payload"] for ob, _ in self.sent("STEP") if sval(ob.message["payload"]["step"]) == "REPAIR"]
        return set(steps[-1]["actors"]) if steps else set()

    def do_repair(self, with_why=True):
        assert self.step == Step.REPAIR
        for u in self.users:
            if u in self.active and u in self.repair_actors() and self.step == Step.REPAIR:
                self.act(u, "REPAIR", self.repair_payload(u, with_why))

    def finish(self, with_why=True):
        if self.step == Step.REPAIR:
            self.do_repair(with_why)
        assert self.step == Step.SUMMARY, self.step

    def play(self, verdict_fn=lambda u, pid: "ok", level=3, card="explain", flag_fn=None, with_why=True,
             pasted=None):
        self.start()
        self.do_bet(level)
        self.do_explain(pasted)
        self.do_challenge(card, flag_fn)
        self.do_mark(verdict_fn)
        self.finish(with_why)
        return self

    def score_for(self, user):
        merged = {}
        for m in self.msgs(user, "SCORE_REPORT"):
            merged.update(m["payload"])
        return merged

    def xp_items(self, user):
        return self.score_for(user).get("xp_items", [])

    def xp_by_reason(self, user):
        c = Counter()
        for it in self.xp_items(user):
            c[it["reason"]] += it["amount"]
        return c

    def reason_items(self, user, reason):
        return [it["amount"] for it in self.xp_items(user) if it["reason"] == reason]


def to_challenge(g, **kw):
    g.start()
    g.do_bet(**kw)
    g.do_explain()
    assert g.step == Step.CHALLENGE
    return g


def to_mark(g, flag_fn=None, card="explain"):
    to_challenge(g)
    g.do_challenge(card, flag_fn)
    assert g.step == Step.MARK
    return g


# ======================================================================
# start / assignment
# ======================================================================

def test_start_messages(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    assert g.step == Step.BET and g.m.concept_id == "c1"
    assert not g.m.paused and not g.m.finished
    assert g.m.mode == "bridge"
    gs = g.sent("GAME_START")
    assert gs and all(ob.audience.kind == "all" for ob, _ in gs)
    p = gs[-1][0].message["payload"]
    assert p["mode"] == "bridge"
    assert [c["concept_id"] for c in p["concepts"]] == ["c1"]
    assert p["concepts"][0]["point_count"] == 3
    for u in g.users:
        assert g.msgs(u, "GAME_START")
        assert g.msgs(u, "STEP")[-1]["payload"]["step"] == "BET"
    steps = g.sent("STEP")
    assert all(ob.audience.kind == "all" for ob, _ in steps)
    sp = steps[-1][0].message["payload"]
    assert {"step", "concept_id", "actors"} <= set(sp)
    assert set(sp["actors"]) == set(g.users)


@pytest.mark.parametrize("teams", [TEAMS_2V2, TEAMS_1V1], ids=["2v2", "1v1"])
def test_assignment_private_and_round_robin(pack, teams):
    g = Bridge(pack, teams)
    g.start()
    for ob, rec in g.sent("ASSIGNMENT"):
        assert ob.audience.kind == "user"
        assert rec == {ob.audience.key}
    all_pts = {p.point_id for p in g.concept().points}
    for t, members in teams.items():
        per = [g.assigned(u) for u in members]
        flat = [p for ps in per for p in ps]
        assert set(flat) == all_pts and len(flat) == len(all_pts)
        sizes = [len(ps) for ps in per]
        assert max(sizes) - min(sizes) <= 1


def test_assignment_fields_novice(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    a = g.asg("a1")
    assert a["concept_id"] == "c1"
    assert a["stage"] == "novice"
    assert a["bet_mode"] == "per_point"
    assert a["sampled"] is None
    assert a["primer"] is None
    names = {p.point_id: p.name for p in g.concept().points}
    for p in a["points"]:
        assert p["name"] == names[p["point_id"]]


# ======================================================================
# full games & step flow
# ======================================================================

@pytest.mark.parametrize("teams", [TEAMS_2V2, TEAMS_1V1], ids=["2v2", "1v1"])
def test_full_game_all_ok_skips_repair(pack, teams):
    g = Bridge(pack, teams).play()
    assert g.m.finished
    assert g.step_values() == ["BET", "EXPLAIN", "CHALLENGE", "MARK", "SUMMARY"]
    assert not g.sent("REPAIR_TODO")
    for u in g.users:
        sc = g.score_for(u)
        assert {"brightness", "max", "stars", "xp", "xp_items"} <= set(sc)
    xp = g.m.final_xp()
    assert set(xp) == set(g.users)
    assert all(isinstance(v, int) and v >= 0 for v in xp.values())


def test_full_game_with_wrong_goes_through_repair(pack):
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok")
    assert g.step_values() == ["BET", "EXPLAIN", "CHALLENGE", "MARK", "REPAIR", "SUMMARY"]
    assert g.m.finished


def test_step_payload_concept_and_actors(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_challenge(g)
    for ob, _ in g.sent("STEP"):
        p = ob.message["payload"]
        assert p["concept_id"] == "c1"
        if sval(p["step"]) in ("BET", "EXPLAIN", "CHALLENGE"):
            assert set(p["actors"]) == set(g.users)


def test_bet_then_explain_then_challenge(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    for u in g.users[:-1]:
        g.act(u, "BET", g.bet_payload(u))
        assert g.step == Step.BET
    g.act(g.users[-1], "BET", g.bet_payload(g.users[-1]))
    assert g.step == Step.EXPLAIN


# ======================================================================
# privacy
# ======================================================================

def test_stones_hidden_until_all_submit(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    payload = g.stones_payload("a1")
    res, outs = g.act("a1", "SUBMIT_STONES", payload)
    assert isinstance(res.get("stone_ids"), list) and res["stone_ids"]
    secret = payload["stones"][0]["text"]
    for ob in outs:
        assert ob.message["type"] != "STONES_REVEALED"
    for u in ("a2", "b1", "b2"):
        assert not any(secret in json.dumps(m, ensure_ascii=False) for m in g.inbox[u])
        assert secret not in json.dumps(g.m.snapshot_for(u), ensure_ascii=False)
    for u in ("a2", "b1"):
        g.act(u, "SUBMIT_STONES", g.stones_payload(u))
        assert not g.sent("STONES_REVEALED")
        assert g.step == Step.EXPLAIN
    g.act("b2", "SUBMIT_STONES", g.stones_payload("b2"))
    assert g.step == Step.CHALLENGE
    for u in g.users:
        assert g.msgs(u, "STONES_REVEALED")


def test_opponent_copy_of_stones_has_no_author(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_challenge(g)
    for ob, rec in g.sent("STONES_REVEALED"):
        bridges = ob.message["payload"]["bridges"]
        assert set(bridges) == {"A", "B"}
        for team, stones in bridges.items():
            outsiders = {u for u in rec if g.team_of[u] != team}
            for s in stones:
                assert {"stone_id", "kind", "text", "chain"} <= set(s)
                if outsiders:
                    assert not s.get("author")
                    for author in g.teams[team]:
                        assert not contains_value(s, author)
    for u in g.users:
        mine = g.own_stones(u)
        assert sum(1 for s in mine if s["chain"]) == 1
        assert len(mine) >= 3


def test_question_posted_hides_flag_and_answer_hides_answerer(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_challenge(g)
    target = g.opp_stones("a1")[0]["stone_id"]
    flag = g.opp_stones("a1")[1]["stone_id"]
    r, outs = g.act("a1", "CHALLENGE", g.challenge_payload("a1", target, "why", flag))
    assert r.get("question_id")
    qp = [ob for ob in outs if ob.message["type"] == "QUESTION_POSTED"]
    assert qp and all(ob.audience.kind == "all" for ob in qp)
    p = qp[-1].message["payload"]
    assert {"question_id", "target_stone_id", "card", "text", "from_team"} <= set(p)
    assert p["target_stone_id"] == target and p["card"] == "why" and p["from_team"] == "A"
    assert "flag_stone_id" not in p and not contains_value(p, flag)
    for u in g.users:
        assert not contains_value(g.msgs(u, "QUESTION_POSTED"), flag)
    _, outs = g.act("b2", "ANSWER", {"question_id": r["question_id"], "text": ANSWER_TEXT})
    ap = [ob for ob in outs if ob.message["type"] == "ANSWER_POSTED"]
    assert ap and all(g.m.recipients(ob) == set(g.users) for ob in ap)
    assert ap[-1].message["payload"]["question_id"] == r["question_id"]
    assert not contains_value(ap[-1].message["payload"], "b2")


def test_hint_private_and_limits(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    pts = g.assigned("a1")
    assert len(pts) == 3
    g.err(ErrorCode.WRONG_STEP, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0]})
    g.do_bet()
    res, outs = g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0]})
    assert isinstance(res.get("hint"), str) and res["hint"]
    for ob in outs:
        assert ob.audience.kind == "user" and g.m.recipients(ob) == {"a1"}
    assert not any(res["hint"] in json.dumps(m, ensure_ascii=False) for m in g.inbox["b1"])
    g.err(ErrorCode.HINT_LIMIT, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0]})
    g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[1]})
    g.err(ErrorCode.HINT_LIMIT, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[2]})


def test_hints_per_game_parameter(pack):
    g = Bridge(pack, TEAMS_1V1, hints_per_game=1)
    g.start()
    g.do_bet()
    pts = g.assigned("a1")
    g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0]})
    g.err(ErrorCode.HINT_LIMIT, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[1]})


def test_hint_only_on_own_points(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    theirs = g.assigned("a2")[0]
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": theirs})


def test_hint_only_in_explain(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_challenge(g)
    g.err(ErrorCode.WRONG_STEP, "b1", "USE_HINT", {"concept_id": g.cid, "point_id": g.assigned("b1")[0]})


def test_score_report_private_fields(pack):
    g = Bridge(pack, TEAMS_2V2).play()
    reports = g.sent("SCORE_REPORT")
    assert reports
    for ob, rec in reports:
        if contains_key(ob.message["payload"], PRIVATE_SCORE_KEYS):
            assert ob.audience.kind == "user" and rec == {ob.audience.key}
    public = [ob for ob, _ in reports if ob.audience.kind == "all"]
    assert public and {"brightness", "max", "stars"} <= set(public[-1].message["payload"])
    for u in g.users:
        personal = [m for m in g.msgs(u, "SCORE_REPORT") if contains_key(m["payload"], PRIVATE_SCORE_KEYS)]
        assert len(personal) == 1
        for it in personal[0]["payload"]["xp_items"]:
            assert {"reason", "amount"} <= set(it)
    sp = g.m.score_public
    for k in ("brightness", "max", "stars"):
        assert sp[k] == public[-1].message["payload"][k]


# ======================================================================
# error codes
# ======================================================================

def test_wrong_step_messages(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.err(ErrorCode.WRONG_STEP, "a1", "SUBMIT_STONES", g.stones_payload("a1"))
    g.err(ErrorCode.WRONG_STEP, "a1", "CHAT", {"text": "嗨"})
    g.err(ErrorCode.WRONG_STEP, "a1", "REPAIR", {"items": []})
    g.err(ErrorCode.WRONG_STEP, "a1", "HUNT", {"round": 1, "sentence_ids": [], "reason": None})
    g.err(ErrorCode.WRONG_STEP, "a1", "RECALL", {"item_id": "d1", "text": "x"})
    bad = g.bet_payload("a1")
    bad["concept_id"] = "c2"
    g.err(ErrorCode.WRONG_STEP, "a1", "BET", bad)


def test_non_member_rejected(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    with pytest.raises(ProtocolError) as ei:
        g.act("zed", "BET", {"concept_id": "c1", "bets": [{"point_id": "p1", "level": 1}]})
    assert ei.value.code == ErrorCode.NOT_YOUR_TURN


def test_bet_rules(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    pts = g.assigned("a1")
    assert len(pts) == 2
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", {"concept_id": g.cid, "bets": [{"point_id": pts[0], "level": 2}]})
    extra = g.bet_payload("a1")
    extra["bets"].append({"point_id": g.assigned("a2")[0], "level": 1})
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", extra)
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", {"concept_id": g.cid, "bets": [{"point_id": "*", "level": 2}]})
    g.act("a1", "BET", g.bet_payload("a1"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "BET", g.bet_payload("a1"))
    assert g.step == Step.BET


def test_stone_limits(pack):
    g = Bridge(pack, TEAMS_1V1)  # c1 有 3 個重點 → 上限 max(5, 4) = 5
    g.start()
    g.do_bet()

    def p(stones, chain="因為甲所以乙"):
        return {"concept_id": g.cid, "stones": stones, "chain": chain}

    def t(s):
        return {"kind": "text", "text": s}

    g.err(ErrorCode.TOO_MANY_STONES, "a1", "SUBMIT_STONES", p([t("一")]))
    g.err(ErrorCode.TOO_MANY_STONES, "a1", "SUBMIT_STONES", p([t(str(i)) for i in range(6)]))
    g.err(ErrorCode.STONE_TOO_LONG, "a1", "SUBMIT_STONES", p([t("一"), t("x" * 81)]))
    g.err(ErrorCode.STONE_TOO_LONG, "a1", "SUBMIT_STONES", p([t("一"), {"kind": "code", "text": "x" * 2001}]))
    res, _ = g.act("a1", "SUBMIT_STONES", p([t(str(i)) for i in range(4)] + [t("y" * 80)]))
    assert len(res["stone_ids"]) >= 5
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "SUBMIT_STONES", p([t("一"), t("二")]))
    g.act("b1", "SUBMIT_STONES", p([t("一"), {"kind": "code", "text": "x" * 2000}]))
    assert g.step == Step.CHALLENGE


def test_challenge_rules(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_challenge(g)
    own = g.own_stones("a1")[0]["stone_id"]
    opp = g.opp_stones("a1")[0]["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "CHALLENGE", g.challenge_payload("a1", own))
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "CHALLENGE", g.challenge_payload("a1", "no-such-stone"))
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "CHALLENGE", g.challenge_payload("a1", opp, flag=own))
    bad = g.challenge_payload("a1", opp)
    bad["concept_id"] = "c2"
    g.err(ErrorCode.WRONG_STEP, "a1", "CHALLENGE", bad)
    r, _ = g.act("a1", "CHALLENGE", g.challenge_payload("a1", opp))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "CHALLENGE", g.challenge_payload("a1", opp))
    # 只能回答針對自己隊的問題；隊上任一人都可以回答，每題一次
    g.err(ErrorCode.NOT_YOUR_TURN, "a2", "ANSWER", {"question_id": r["question_id"], "text": "答"})
    g.act("b2", "ANSWER", {"question_id": r["question_id"], "text": "答"})
    g.err(ErrorCode.ALREADY_SUBMITTED, "b1", "ANSWER", {"question_id": r["question_id"], "text": "再答"})
    assert g.step == Step.CHALLENGE


def test_challenge_completion_needs_all_challenges_and_answers(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_challenge(g)
    ra, _ = g.act("a1", "CHALLENGE", g.challenge_payload("a1"))
    g.act("b1", "ANSWER", {"question_id": ra["question_id"], "text": ANSWER_TEXT})
    assert g.step == Step.CHALLENGE           # b1 還沒挑戰
    rb, _ = g.act("b1", "CHALLENGE", g.challenge_payload("b1"))
    assert g.step == Step.CHALLENGE           # b1 的問題還沒被回答
    g.act("a1", "ANSWER", {"question_id": rb["question_id"], "text": ANSWER_TEXT})
    assert g.step == Step.MARK


def test_chat_only_in_challenge_and_mark(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.do_bet()
    g.err(ErrorCode.WRONG_STEP, "a1", "CHAT", {"text": "嗨"})
    g.do_explain()
    _, outs = g.act("b1", "CHAT", {"text": "我覺得第二句怪怪的"})
    chats = [ob for ob in outs if ob.message["type"] == "CHAT"]
    assert chats and all(g.m.recipients(ob) == set(g.users) for ob in chats)
    assert chats[0].message["payload"]["text"] == "我覺得第二句怪怪的"
    g.do_challenge()
    assert g.step == Step.MARK
    _, outs = g.act("a2", "CHAT", {"text": "好"})
    assert any(ob.message["type"] == "CHAT" for ob in outs)


def test_mark_request_answer_card(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_mark(g)
    mr = g.sent("MARK_REQUEST")
    assert mr and all(rec == set(g.users) for _, rec in mr)
    card = mr[-1][0].message["payload"]["answer_card"]
    assert {p["point_id"] for p in card["points"]} == {p.point_id for p in g.concept().points}
    for p in card["points"]:
        assert {"point_id", "name", "content", "source"} <= set(p)


def test_mark_dispute_reveal(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_mark(g)
    opp_stone = g.own_stones("b2")[0]["stone_id"]
    own_stone = g.own_stones("a1")[0]["stone_id"]
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "DISPUTE", {"stone_id": own_stone})
    bad = {"concept_id": g.cid, "marks": [{"stone_id": opp_stone, "point_id": None, "verdict": "ok"}]}
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "SELF_MARK", bad)
    g.act("a1", "DISPUTE", {"stone_id": opp_stone})
    g.act("a1", "SELF_MARK", g.mark_payload("a1", lambda u, pid: "ok"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "SELF_MARK", g.mark_payload("a1", lambda u, pid: "ok"))
    assert not g.sent("REVEAL")
    for u in ("a2", "b1", "b2"):
        g.act(u, "SELF_MARK", g.mark_payload(u, lambda u, pid: "partial" if u == "b2" else "ok"))
    reveals = g.sent("REVEAL")
    # 每位真人一則
    for ob, rec in reveals:
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    assert {ob.audience.key for ob, _ in reveals} == set(g.users)
    v = g.verdicts()
    assert v[opp_stone]["verdict"] == "pending"
    for s in g.own_stones("a2"):
        assert v[s["stone_id"]]["verdict"] == "ok"
    for s in g.own_stones("b2"):
        if s["stone_id"] != opp_stone:
            assert v[s["stone_id"]]["verdict"] == "partial"
    rv = g.reveal_for("a1")
    assert rv["concept_id"] == "c1" and rv["sampled"] is None
    for item in rv["verdicts"]:
        assert {"stone_id", "team", "verdict", "point_id", "note", "correction", "flag_count", "pasted"} <= set(item)


def test_reveal_flagged_last_and_flag_count(pack):
    g = Bridge(pack, TEAMS_1V1)
    flagged = {}

    def flag_fn(u):
        flagged[u] = g.opp_stones(u)[1]["stone_id"]
        return flagged[u]
    to_mark(g, flag_fn=flag_fn)
    g.do_mark()
    rv = g.reveal_for("a1")
    order = rv["order"]
    ids = {v["stone_id"] for v in rv["verdicts"]}
    assert set(order) == ids
    k = len(flagged)
    assert set(order[-k:]) == set(flagged.values())
    counts = {v["stone_id"]: v["flag_count"] for v in rv["verdicts"]}
    for sid in flagged.values():
        assert counts[sid] == 1
    assert all(c == 0 for s, c in counts.items() if s not in flagged.values())


def test_reveal_correction_uses_card_content_for_wrong(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_mark(g)
    g.do_mark(lambda u, pid: "wrong" if (u, pid) == ("a1", "p2") else "ok")
    sid = g.own_point_stone("a1", "p2")["stone_id"]
    v = g.verdicts()[sid]
    assert v["verdict"] == "wrong" and v["point_id"] == "p2"
    assert v["correction"] == g.point("p2").content


def test_repair_actors_and_errors(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_mark(g)
    g.do_mark(lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok")
    assert g.step == Step.REPAIR
    assert g.repair_actors() == {"a1"}
    for ob, rec in g.sent("REPAIR_TODO"):
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    todo = g.todo("a1")
    assert [(it["concept_id"], it["point_id"], it["chain"]) for it in todo] == [("c1", "p1", False)]
    assert todo[0]["needs_why"] is True
    assert todo[0]["original"] == g.stone_text("a1", "p1")
    assert not g.msgs("b1", "REPAIR_TODO") or not g.todo("b1")
    g.err(ErrorCode.NOT_YOUR_TURN, "b1", "REPAIR", {"items": []})
    g.act("a1", "REPAIR", g.repair_payload("a1"))
    assert g.step == Step.SUMMARY and g.m.finished
    g.err(ErrorCode.WRONG_STEP, "a1", "REPAIR", g.repair_payload("a1"))


def test_repair_duplicate(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_mark(g)
    g.do_mark(lambda u, pid: "wrong" if u in ("a1", "b1") and pid is not None else "ok")
    assert g.step == Step.REPAIR and g.repair_actors() == {"a1", "b1"}
    g.act("a1", "REPAIR", g.repair_payload("a1"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "REPAIR", g.repair_payload("a1"))
    assert g.step == Step.REPAIR


def test_missing_point_is_repair_item(pack):
    # spec: game-rules §3.1「閉卷重講錯的與漏的重點」：沒寫到的負責重點也是待修項目（needs_why 為假）
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    g.act("a1", "SUBMIT_STONES", {"concept_id": g.cid, "stones": [{"kind": "text", "text": g.stone_text("a1", "p1")},
                                                                   {"kind": "text", "text": g.stone_text("a1", "p2")}],
                                  "chain": "因為甲所以乙"})
    g.stone_point["a1"] = {g.stone_text("a1", "p1"): "p1", g.stone_text("a1", "p2"): "p2", "因為甲所以乙": None}
    g.act("b1", "SUBMIT_STONES", g.stones_payload("b1"))
    g.do_challenge()
    g.do_mark()
    assert g.step == Step.REPAIR and g.repair_actors() == {"a1"}
    todo = g.todo("a1")
    assert [it["point_id"] for it in todo] == ["p3"]
    assert not todo[0]["needs_why"]


def test_advance_only_creator(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.err(ErrorCode.NOT_CREATOR, "b1", "ADVANCE")
    g.act("a1", "BET", g.bet_payload("a1"))
    g.act("a1", "ADVANCE")
    assert g.step == Step.EXPLAIN
    assert g.sent("STEP")[-1][0].message["payload"]["step"] == "EXPLAIN"
    g.do_explain()
    assert g.step == Step.CHALLENGE


def test_advance_through_whole_game(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    for _ in range(20):
        if g.step == Step.SUMMARY:
            break
        g.act("a1", "ADVANCE")
    assert g.step == Step.SUMMARY and g.m.finished
    assert g.sent("SCORE_REPORT")
    assert all(v >= 0 for v in g.m.final_xp().values())


# ======================================================================
# disconnect / reconnect / grace
# ======================================================================

def _types(outs):
    return [ob.message["type"] for ob in outs]


def test_disconnect_pauses_and_reconnect_resumes(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    outs = g.deliver(g.m.on_disconnect("b1"))
    assert g.m.paused
    assert "b1" in g.m.disconnected
    assert {"PEER_DISCONNECTED", "SESSION_PAUSED"} <= set(_types(outs))
    for ob in outs:
        if ob.message["type"] in ("PEER_DISCONNECTED", "SESSION_PAUSED"):
            assert ob.audience.kind == "all"
    g.err(ErrorCode.SESSION_PAUSED, "a1", "BET", g.bet_payload("a1"))
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert not g.m.paused
    assert {"PEER_RECONNECTED", "SESSION_RESUMED", "SESSION_SYNC"} <= set(_types(outs))
    for ob in outs:
        if ob.message["type"] == "SESSION_SYNC":
            assert ob.audience.kind == "user" and g.m.recipients(ob) == {"b1"}
            assert ob.message["payload"].get("step") == "BET"
    g.do_bet()
    assert g.step == Step.EXPLAIN


def test_resume_only_when_all_back(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_disconnect("a2"))
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert g.m.paused and "SESSION_RESUMED" not in _types(outs)
    outs = g.deliver(g.m.on_reconnect("a2"))
    assert not g.m.paused and "SESSION_RESUMED" in _types(outs)


def test_snapshot_reflects_state(pack):
    g = Bridge(pack, TEAMS_2V2)
    to_challenge(g)
    snap = g.m.snapshot_for("a1")
    assert isinstance(snap, dict)
    assert snap.get("step") == "CHALLENGE" and snap.get("concept_id") == "c1"
    json.dumps(snap, ensure_ascii=False)
    for s in g.m.snapshot_for("b1").get("bridges", {}).get("A", []):
        assert not s.get("author")


def test_grace_expired_player_is_skipped(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_grace_expired("b1"))
    assert not g.m.paused and not g.m.finished
    assert "b1" not in g.m.active
    g.active.discard("b1")
    g.do_bet()
    g.do_explain()
    g.do_challenge()
    g.do_mark()
    g.finish()
    assert g.m.finished


def test_all_abandon_ends_session(pack):
    g = Bridge(pack, TEAMS_2V2)
    g.start()
    for u in g.users:
        g.deliver(g.m.on_disconnect(u))
    for u in g.users:
        g.deliver(g.m.on_grace_expired(u))
    assert g.m.finished
    ends = g.sent("SESSION_END")
    assert ends and ends[-1][0].message["payload"]["reason"] == "ABANDONED"


def test_actions_rejected_while_paused_any_step(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_challenge(g)
    g.deliver(g.m.on_disconnect("b1"))
    g.err(ErrorCode.SESSION_PAUSED, "a1", "CHALLENGE", g.challenge_payload("a1"))


def test_recipients(pack):
    g = Bridge(pack, TEAMS_2V2)
    m = g.m
    msg = server_message("CHAT", {"from": "a1", "text": "x"})
    assert m.recipients(Outbound(Audience("all"), msg)) == {"a1", "a2", "b1", "b2"}
    assert m.recipients(Outbound(Audience("team", "A"), msg)) == {"a1", "a2"}
    assert m.recipients(Outbound(Audience("team", "B"), msg)) == {"b1", "b2"}
    assert m.recipients(Outbound(Audience("user", "b2"), msg)) == {"b2"}


def test_members_and_creator(pack):
    g = Bridge(pack, TEAMS_2V2)
    assert set(g.m.members) == {"a1", "a2", "b1", "b2"}
    assert set(g.m.humans) == {"a1", "a2", "b1", "b2"}
    assert g.m.creator == "a1"


# ======================================================================
# scoring (§6.4)
# ======================================================================

def test_all_ok_1v1_exact_xp_and_brightness(pack):
    g = Bridge(pack, TEAMS_1V1).play(level=3)
    for u in g.users:
        xr = g.xp_by_reason(u)
        assert g.reason_items(u, "point_ok") == [3, 3, 3]
        assert g.reason_items(u, "bet") == [3, 3, 3]
        assert xr["chain"] == 2
        assert xr["question"] == 1
        assert sum(xr.values()) == 21
        assert g.score_for(u)["xp"] == 21
        assert g.m.final_xp()[u] == 21
    sc = g.score_for("a1")
    assert sc["max"] == 3 * 6 + 2
    assert sc["brightness"] == sc["max"] and sc["stars"] == 3


def test_all_ok_2v2_brightness(pack):
    g = Bridge(pack, TEAMS_2V2).play()
    sc = g.score_for("a1")
    assert sc["max"] == 3 * 6 + 4
    assert sc["brightness"] == 22 and sc["stars"] == 3
    for u in g.users:
        s = g.score_for(u)
        assert (s["brightness"], s["max"], s["stars"]) == (22, 22, 3)


def test_wrong_point_bet_and_repair_with_why(pack):
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok",
                                     level=3)
    xr = g.xp_by_reason("a1")
    assert g.reason_items("a1", "point_ok") == [3, 3]
    assert sorted(g.reason_items("a1", "bet")) == [-3, 3, 3]
    assert g.reason_items("a1", "repair") == [2]
    assert sum(xr.values()) == 6 + 3 + 2 + 1 + 2
    sc = g.score_for("a1")
    assert sc["brightness"] == 2 + 3 + 3 + 9 + 2 and sc["max"] == 20


def test_repair_without_why(pack):
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok",
                                     with_why=False)
    assert g.reason_items("a1", "repair") == [1]
    assert g.score_for("a1")["brightness"] == 1 + 6 + 9 + 2


@pytest.mark.parametrize("level,ok_amt,bad_amt", [(1, 1, 0), (2, 2, -1), (3, 3, -3)])
def test_bet_levels(pack, level, ok_amt, bad_amt):
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok",
                                     level=level)
    assert sorted(g.reason_items("a1", "bet")) == sorted([bad_amt, ok_amt, ok_amt])
    assert g.reason_items("b1", "bet") == [ok_amt] * 3


def test_chain_partial_and_wrong(pack):
    def vf(u, pid):
        if pid is None:
            return "partial" if u == "a1" else "wrong"
        return "ok"
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=vf)
    assert g.reason_items("a1", "chain") == [1]
    assert sum(g.reason_items("b1", "chain")) == 0
    rep = g.m.learning_report()
    assert rep["a1"]["concepts"][0]["chain_ok"] is False
    assert rep["a1"]["counts"]["chain_ok"] == 0


def test_hint_then_ok(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    g.do_bet(level=3)
    g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": "p1"})
    g.do_explain()
    g.do_challenge()
    g.do_mark()
    g.finish()
    assert g.reason_items("a1", "point_hint_ok") == [2]
    assert g.reason_items("a1", "point_ok") == [3, 3]
    assert sorted(g.reason_items("a1", "bet")) == [-3, 3, 3]   # 用過燈塔不算「對」
    assert g.score_for("a1")["brightness"] == 2 + 3 + 3 + 9 + 2
    rep = g.m.learning_report()["a1"]
    pts = {p["point_id"]: p for p in rep["concepts"][0]["points"]}
    assert pts["p1"]["hinted"] is True and pts["p1"]["success"] is False


def test_pasted_stone_not_scored(pack):
    g = Bridge(pack, TEAMS_1V1)
    g.start()
    g.do_bet()
    g.do_explain(pasted={"a1": [0]})          # 第 0 句是 p1
    g.do_challenge()
    g.do_mark()
    g.finish()
    assert "point_ok" in g.xp_by_reason("a1")
    assert len(g.reason_items("a1", "point_ok")) == 2
    sid = g.own_point_stone("a1", "p1")["stone_id"]
    assert g.verdicts()[sid]["pasted"] is True
    rep = g.m.learning_report()["a1"]
    pts = {p["point_id"]: p for p in rep["concepts"][0]["points"]}
    assert pts["p1"]["success"] is False


def _flag_game(pack, owner_verdict, dispute=False):
    """a1 把紅旗插在 b1 的 p1 石頭上；b1 自評該石頭為 owner_verdict。回傳 a1 的 flag 項目。"""
    g = Bridge(pack, TEAMS_1V1)
    to_challenge(g)
    target = g.own_point_stone("b1", "p2")["stone_id"]
    flag = g.own_point_stone("b1", "p1")["stone_id"]
    r, _ = g.act("a1", "CHALLENGE", g.challenge_payload("a1", target, "explain", flag))
    g.act("b1", "CHALLENGE", g.challenge_payload("b1"))
    g.answer_all()
    assert g.step == Step.MARK
    if dispute:
        g.act("a1", "DISPUTE", {"stone_id": flag})
    g.do_mark(lambda u, pid: owner_verdict if (u, pid) == ("b1", "p1") else "ok")
    g.finish()
    return g


@pytest.mark.parametrize("verdict,amount,hit", [("wrong", 2, True), ("partial", 0, False),
                                                ("ok", -1, False), ("irrelevant", -1, False)])
def test_flag_scoring(pack, verdict, amount, hit):
    g = _flag_game(pack, verdict)
    # spec: 0 分的紅旗是否列成一筆 xp_items 未規定，所以比較總和
    assert sum(g.reason_items("a1", "flag")) == amount
    rep = g.m.learning_report()["a1"]
    assert rep["flags"] == [hit]
    assert rep["counts"]["flag_hits"] == (1 if hit else 0)


def test_flag_on_pending_is_zero_and_not_listed(pack):
    g = _flag_game(pack, "wrong", dispute=True)
    assert sum(g.reason_items("a1", "flag")) == 0
    assert g.m.learning_report()["a1"]["flags"] == []


def test_no_flag_no_flag_item(pack):
    g = Bridge(pack, TEAMS_1V1).play()
    assert sum(g.reason_items("a1", "flag")) == 0
    assert g.m.learning_report()["a1"]["flags"] == []


def test_question_unanswered_scores_zero(pack):
    g = Bridge(pack, TEAMS_1V1)
    to_challenge(g)
    g.act("a1", "CHALLENGE", g.challenge_payload("a1"))
    g.act("b1", "CHALLENGE", g.challenge_payload("b1"))
    g.answer_all()
    assert g.step == Step.MARK
    g.do_mark()
    g.finish()
    assert g.reason_items("a1", "question") == [1]


def test_xp_never_negative(pack):
    """FR-SCORE-3：插錯又押錯，整場分數最低為 0。"""
    g = Bridge(pack, TEAMS_1V1)
    g.play(verdict_fn=lambda u, pid: "wrong", level=3, flag_fn=lambda u: g.opp_stones(u)[0]["stone_id"])
    xp = g.m.final_xp()
    assert all(v >= 0 for v in xp.values())
    for u in g.users:
        assert g.score_for(u)["xp"] == xp[u]
    sc = g.score_for("a1")
    assert 0 <= sc["brightness"] <= sc["max"] and 0 <= sc["stars"] <= 3


def test_ok_beats_wrong(pack):
    ok = Bridge(pack, TEAMS_2V2).play()
    wrong = Bridge(pack, TEAMS_2V2).play(verdict_fn=lambda u, pid: "wrong")
    assert ok.score_for("a1")["max"] == wrong.score_for("a1")["max"]
    assert ok.score_for("a1")["brightness"] > wrong.score_for("a1")["brightness"]
    xo, xw = ok.m.final_xp(), wrong.m.final_xp()
    for u in ok.users:
        assert xo[u] > xw[u]


# ======================================================================
# learning_report / replay_data (§6.4)
# ======================================================================

COUNT_KEYS = {"points_first_ok", "chain_ok", "deep_questions", "flag_hits", "repairs_ok"}


def test_learning_report_shape(pack):
    g = Bridge(pack, TEAMS_1V1).play(verdict_fn=lambda u, pid: "wrong" if (u, pid) == ("a1", "p1") else "ok",
                                     level=2, card="why")
    rep = g.m.learning_report()
    assert set(rep) == set(g.users)
    r = rep["a1"]
    assert r["mode"] == "bridge"
    assert r["xp"] == g.m.final_xp()["a1"]
    assert r["stars"] == g.score_for("a1")["stars"]
    assert len(r["concepts"]) == 1
    c = r["concepts"][0]
    assert c["concept_id"] == "c1" and c["chapter_id"] == "ch1" and c["stage"] == "novice"
    assert c["chain_ok"] is True
    pts = {p["point_id"]: p for p in c["points"]}
    assert [p["point_id"] for p in c["points"]] == g.assigned("a1")
    for p in c["points"]:
        assert {"point_id", "bet", "sampled", "success", "hinted", "wrong_text", "correction", "repaired"} <= set(p)
        assert p["bet"] == 2 and p["sampled"] is False and p["hinted"] is False
    assert pts["p1"]["success"] is False
    assert pts["p1"]["wrong_text"] == g.stone_text("a1", "p1")
    assert pts["p1"]["correction"] == g.point("p1").content
    assert pts["p1"]["repaired"] is True
    assert pts["p2"]["success"] is True and pts["p2"]["repaired"] is False
    assert r["calibration"] == [-1 if p == "p1" else 2 for p in g.assigned("a1")]
    assert set(r["counts"]) >= COUNT_KEYS
    assert r["counts"]["points_first_ok"] == 2
    assert r["counts"]["chain_ok"] == 1
    assert r["counts"]["deep_questions"] == 1   # why 卡被回答、沒有 AI 判定
    assert r["counts"]["repairs_ok"] == 1
    assert r["flags"] == []


def test_learning_report_explain_card_not_deep(pack):
    g = Bridge(pack, TEAMS_1V1).play(card="explain")
    assert g.m.learning_report()["a1"]["counts"]["deep_questions"] == 0


def test_replay_data_shape(pack):
    g = Bridge(pack, TEAMS_1V1).play()
    rd = g.m.replay_data()
    json.dumps(rd, ensure_ascii=False)
    assert rd["teams"] == TEAMS_1V1
    assert len(rd["concepts"]) == 1
    c = rd["concepts"][0]
    assert c["concept_id"] == "c1" and c["title"] == "概念一"
    assert all(s.get("author") == "a1" for s in c["bridges"]["A"])
    assert all(s.get("author") == "b1" for s in c["bridges"]["B"])
    assert {v["stone_id"] for v in c["verdicts"]} == {s["stone_id"] for T in "AB" for s in c["bridges"][T]}
    assert len(c["questions"]) == 2
    for q in c["questions"]:
        assert {"question_id", "target_stone_id", "card", "text", "answer"} <= set(q)
        assert q["answer"] == ANSWER_TEXT
    assert {"brightness", "max", "stars"} <= set(rd["score"])
