"""interfaces §2.7：GameMachine（M1：全員新手、對照模式）。

只透過公開介面（start/handle/on_*/recipients/snapshot_for/final_xp 與 step/concept_id/paused/finished）測試。
"""
from __future__ import annotations

import json
import random

import pytest

from backend.game.machine import Audience, GameMachine, Outbound
from backend.game.scoring import brightness_max
from shared.protocol import ErrorCode, ProtocolError, Step, parse_client_message

TEAMS_2V2 = {"A": ["a1", "a2"], "B": ["b1", "b2"]}
TEAMS_1V1 = {"A": ["a1"], "B": ["b1"]}
PRIVATE_SCORE_KEYS = {"xp", "xp_items", "calibration", "needs_help_count"}
Q_TEXT = "請問這一句的意思是什麼呢？"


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


class Game:
    """以公開介面驅動一場遊戲，並依 recipients() 分送到每人收件匣。"""

    def __init__(self, pack, teams, concept_ids=None, creator="a1", seed=0):
        self.pack = pack
        self.teams = teams
        self.concept_ids = concept_ids or ["c1"]
        self.m = GameMachine(pack, list(self.concept_ids), teams, creator, rng=random.Random(seed))
        self.users = [u for t in ("A", "B") for u in teams[t]]
        self.team_of = {u: t for t, us in teams.items() for u in us}
        self.inbox = {u: [] for u in self.users}
        self.log: list[tuple[Outbound, set[str]]] = []
        self.active = set(self.users)
        self.stone_point: dict[str, dict[str, str | None]] = {}  # user -> text -> point_id

    # ---- plumbing ----
    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            assert isinstance(ob.audience, Audience)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            for u in rec:
                self.inbox[u].append(ob.message)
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

    def err_any(self, codes, user, mtype, payload=None):
        with pytest.raises(ProtocolError) as ei:
            self.act(user, mtype, payload)
        assert ei.value.code in codes

    @property
    def step(self) -> Step:
        return Step(self.m.step)

    @property
    def cid(self):
        return self.m.concept_id

    def msgs(self, user, mtype):
        return [m for m in self.inbox[user] if m["type"] == mtype]

    def sent(self, mtype):
        return [(ob, rec) for ob, rec in self.log if ob.message["type"] == mtype]

    def step_history(self):
        seq = []
        for ob, _ in self.sent("STEP"):
            s = ob.message["payload"]["step"]
            s = s.value if hasattr(s, "value") else s
            if s == "REVEAL":
                continue
            key = (s, ob.message["payload"].get("concept_id"))
            if not seq or seq[-1] != key:
                seq.append(key)
        return seq

    def concept(self, cid=None):
        cid = cid or self.cid
        return next(c for c in self.pack.concepts if c.concept_id == cid)

    def assigned(self, user, cid=None):
        cid = cid or self.cid
        for msg in reversed(self.msgs(user, "ASSIGNMENT")):
            if msg["payload"].get("concept_id") == cid:
                return [p["point_id"] for p in msg["payload"]["points"]]
        raise AssertionError(f"no ASSIGNMENT for {user} / {cid}")

    def view(self, user):
        msgs = self.msgs(user, "STONES_REVEALED")
        assert msgs, f"{user} has no STONES_REVEALED"
        return msgs[-1]["payload"]["bridges"]

    def own_stones(self, user):
        return [s for s in self.view(user)[self.team_of[user]] if s.get("author") == user]

    def fog_for(self, user):
        for msg in reversed(self.msgs(user, "FOG")):
            if msg["payload"].get("concept_id") in (None, self.cid):
                return msg["payload"]
        raise AssertionError(f"no FOG for {user}")

    # ---- per-step drivers ----
    def _each(self, step, fn):
        for u in self.users:
            if u not in self.active:
                continue
            if self.step != step:
                break
            fn(u)

    def bet_payload(self, user, stage, level=3):
        return {"concept_id": self.cid, "stage": stage,
                "bets": [{"point_id": p, "level": level} for p in self.assigned(user)]}

    def do_bet(self, stage="pre", level=3):
        step = Step.BET if stage == "pre" else Step.REBET
        assert self.step == step
        self._each(step, lambda u: self.act(u, "BET", self.bet_payload(u, stage, level)))

    def stones_payload(self, user):
        pts = self.assigned(user)
        texts = [(f"{user}{self.cid}{p}的講解句", p) for p in pts]
        while len(texts) < 2:
            texts.append((f"{user}{self.cid}補充句{len(texts)}", pts[0] if pts else None))
        chain = f"因為{user}{self.cid}甲所以乙"
        mapping = {t: p for t, p in texts}
        mapping[chain] = None
        self.stone_point[user] = mapping
        return {"concept_id": self.cid, "stones": [{"kind": "text", "text": t} for t, _ in texts],
                "chain": chain}

    def do_explain(self):
        assert self.step == Step.EXPLAIN
        self._each(Step.EXPLAIN, lambda u: self.act(u, "SUBMIT_STONES", self.stones_payload(u)))

    def do_qa(self):
        assert self.step == Step.QA
        qs = []
        for T in ("A", "B"):
            askers = [u for u in self.teams[other(T)] if u in self.active]
            stones = self.view(askers[0])[T]
            target = next((s for s in stones if not s.get("chain")), stones[0])["stone_id"]
            r, _ = self.act(askers[0], "ASK", {"concept_id": self.cid, "target_stone_id": target,
                                               "card": "must", "text": Q_TEXT})
            qs.append((r["question_id"], T))
            for o in askers:
                r, _ = self.act(o, "ASK", {"concept_id": self.cid, "target_stone_id": target,
                                           "card": "example", "text": Q_TEXT})
                qs.append((r["question_id"], T))
        for qid, T in qs:
            answerer = next(u for u in self.teams[T] if u in self.active)
            self.act(answerer, "ANSWER", {"question_id": qid, "text": "答案是這樣的"})
        return qs

    def flag_payload(self, user, final, opp=None):
        fog = self.fog_for(user)
        return {"concept_id": self.cid, "final": final, "opponent_stone_id": opp,
                "fog_sentence_id": fog.get("marked_sentence_id"), "fog_reason": {"choice": 0}}

    def do_flag(self, opp_fn=None):
        assert self.step == Step.FLAG
        self._each(Step.FLAG, lambda u: self.act(u, "PLACE_FLAGS",
                                                 self.flag_payload(u, False, opp_fn(u) if opp_fn else None)))

    def do_discuss(self, opp_fn=None):
        assert self.step == Step.DISCUSS
        self._each(Step.DISCUSS, lambda u: self.act(u, "PLACE_FLAGS",
                                                    self.flag_payload(u, True, opp_fn(u) if opp_fn else None)))

    def mark_payload(self, user, verdict_fn):
        marks = []
        for s in self.own_stones(user):
            pid = self.stone_point[user].get(s["text"])
            marks.append({"stone_id": s["stone_id"], "point_id": pid, "verdict": verdict_fn(user, s)})
        return {"concept_id": self.cid, "marks": marks}

    def do_mark(self, verdict_fn=lambda u, s: "ok"):
        assert self.step == Step.MARK
        self._each(Step.MARK, lambda u: self.act(u, "SELF_MARK", self.mark_payload(u, verdict_fn)))

    def play_concept(self, verdict_fn=lambda u, s: "ok", opp_fn=None, level=3):
        self.do_bet("pre", level)
        self.do_explain()
        self.do_qa()
        self.do_bet("post", level)
        self.do_flag(opp_fn)
        self.do_discuss(opp_fn)
        self.do_mark(verdict_fn)

    def do_interleave(self):
        assert self.step == Step.INTERLEAVE
        def go(u):
            item = self.msgs(u, "INTERLEAVE_ITEM")[-1]["payload"]
            self.act(u, "INTERLEAVE_ANSWER", {"item_id": item["item_id"], "text": "我的作答"})
        self._each(Step.INTERLEAVE, go)

    def repair_payload(self, user):
        todo = self.msgs(user, "REPAIR_TODO")[-1]["payload"]
        items = []
        for it in todo.get("items", []):
            item = {"point_id": it.get("point_id"), "chain": bool(it.get("chain", False)),
                    "text": "修好的說法"}
            if it.get("needs_why"):
                item["why_wrong"] = "原本錯是因為弄反了"
            items.append(item)
        flags = [{"flag_id": f["flag_id"], "agree": True} for f in todo.get("flags_on_me", [])]
        return {"items": items, "flag_responses": flags}

    def do_repair(self):
        assert self.step == Step.REPAIR
        self._each(Step.REPAIR, lambda u: self.act(u, "REPAIR", self.repair_payload(u)))

    def play_all(self, **kw):
        self.start()
        while self.step == Step.BET:
            self.play_concept(**kw)
        self.do_interleave()
        self.do_repair()
        assert self.step == Step.SUMMARY

    def score_for(self, user):
        merged = {}
        for m in self.msgs(user, "SCORE_REPORT"):
            merged.update(m["payload"])
        return merged


def expected_steps(concepts):
    seq = []
    for c in concepts:
        seq += [(s, c) for s in ("BET", "EXPLAIN", "QA", "REBET", "FLAG", "DISCUSS", "MARK")]
    return seq + [("INTERLEAVE", None), ("REPAIR", None), ("SUMMARY", None)]


# ======================================================================
# start / assignment
# ======================================================================

def test_start_messages(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    assert g.step == Step.BET and g.cid == "c1"
    assert not g.m.paused and not g.m.finished
    gs = g.sent("GAME_START")
    assert gs and all(ob.audience.kind == "all" for ob, _ in gs)
    for u in g.users:
        assert g.msgs(u, "GAME_START")
        assert g.msgs(u, "STEP")[-1]["payload"]["step"] == "BET"
    steps = g.sent("STEP")
    assert all(ob.audience.kind == "all" for ob, _ in steps)
    p = steps[-1][0].message["payload"]
    assert {"step", "concept_id", "actors"} <= set(p)
    assert set(p["actors"]) == set(g.users)


@pytest.mark.parametrize("teams", [TEAMS_2V2, TEAMS_1V1])
def test_assignment_private_and_round_robin(pack, teams):
    g = Game(pack, teams)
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
    for ob, _ in g.sent("ASSIGNMENT"):
        for pt in ob.message["payload"]["points"]:
            assert {"point_id", "name"} <= set(pt)


# ======================================================================
# full games
# ======================================================================

@pytest.mark.parametrize("teams", [TEAMS_2V2, TEAMS_1V1], ids=["2v2", "1v1"])
def test_full_game_three_concepts(pack, teams):
    g = Game(pack, teams, concept_ids=["c1", "c2", "c3"])
    g.play_all()
    assert g.m.finished
    hist = g.step_history()
    visited = [c for s, c in hist if s == "BET"]
    assert sorted(visited) == ["c1", "c2", "c3"]
    assert [s for s, _ in hist] == [s for s, _ in expected_steps(visited)]
    for s, c in hist:
        if s in ("INTERLEAVE", "REPAIR", "SUMMARY"):
            assert c is None
    assert g.m.concept_id is None
    # 每個概念都有 ASSIGNMENT（以 concept_id 區分）
    for u in g.users:
        for c in ("c1", "c2", "c3"):
            assert g.assigned(u, c)
    # 結算
    for u in g.users:
        sc = g.score_for(u)
        assert {"brightness", "max", "stars"} <= set(sc)
        assert sc["brightness"] <= sc["max"]
        assert 0 <= sc["stars"] <= 3
        assert "xp" in sc or "xp_items" in sc
        assert "calibration" in sc
    xp = g.m.final_xp()
    assert set(xp) == set(g.users)
    assert all(isinstance(v, int) and v >= 0 for v in xp.values())


def test_step_payload_fields_and_concept_switch(pack):
    g = Game(pack, TEAMS_2V2, concept_ids=["c1", "c2"])
    g.start()
    first = g.cid
    g.play_concept()
    assert g.step == Step.BET
    assert g.cid != first and g.cid in ("c1", "c2")
    # REVEAL 已送出
    assert g.sent("REVEAL")
    last = g.sent("STEP")[-1][0].message["payload"]
    assert last["concept_id"] == g.cid and last["step"] == "BET"


def test_after_last_concept_interleave_items_private(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.play_concept()
    assert g.step == Step.INTERLEAVE and g.cid is None
    items = g.sent("INTERLEAVE_ITEM")
    assert items
    for ob, rec in items:
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    for u in g.users:
        assert g.msgs(u, "INTERLEAVE_ITEM")
    g.do_interleave()
    assert g.step == Step.REPAIR
    for ob, rec in g.sent("REPAIR_TODO"):
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    for u in g.users:
        assert g.msgs(u, "REPAIR_TODO")
    g.do_repair()
    assert g.step == Step.SUMMARY and g.m.finished


# ======================================================================
# privacy
# ======================================================================

def test_stones_hidden_until_all_submit(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    assert g.step == Step.EXPLAIN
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
    assert g.step == Step.QA
    assert g.sent("STONES_REVEALED")
    for u in g.users:
        assert g.msgs(u, "STONES_REVEALED")


def test_opponent_copy_of_stones_has_no_author(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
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
    # 每個人都能在本隊的橋上看到自己的石頭（含作者）以及因果鏈句
    for u in g.users:
        mine = g.own_stones(u)
        assert len(mine) >= 3  # 2 句 + 因果鏈句
        assert sum(1 for s in mine if s["chain"]) == 1
        opp = g.view(u)[other(g.team_of[u])]
        assert len(opp) == sum(len(g.own_stones(x)) for x in g.teams[other(g.team_of[u])])


def test_answer_posted_hides_answerer_from_opponents(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    qs = g.do_qa()
    assert g.step == Step.REBET
    for ob, rec in g.sent("QUESTION_POSTED"):
        assert rec == set(g.users)
        assert {"question_id", "target_stone_id", "card", "text"} <= set(ob.message["payload"])
    answered = g.sent("ANSWER_POSTED")
    assert len({ob.message["payload"]["question_id"] for ob, _ in answered}) == len(qs)
    for ob, rec in answered:
        p = ob.message["payload"]
        qteam = dict(qs)[p["question_id"]]
        answerer = next(u for u in g.teams[qteam])
        if any(g.team_of[u] != qteam for u in rec):
            assert not contains_value(p, answerer)
    for u in g.users:
        assert {m["payload"]["question_id"] for m in g.msgs(u, "ANSWER_POSTED")} == {q for q, _ in qs}


def _to_flag(g):
    g.start()
    g.do_bet("pre")
    g.do_explain()
    g.do_qa()
    g.do_bet("post")
    assert g.step == Step.FLAG


def test_fog_private_and_flags_locked(pack):
    g = Game(pack, TEAMS_2V2)
    _to_flag(g)
    fogs = g.sent("FOG")
    assert fogs
    for ob, rec in fogs:
        assert ob.audience.kind == "user" and rec == {ob.audience.key}
    for u in g.users:
        f = g.fog_for(u)
        assert f["sentences"] and f.get("marked_sentence_id")
        assert f.get("reason_choices")
        # FOG 不得洩漏哪句是錯的答案以外的資訊：不含 is_error
        assert not contains_key(f, {"is_error", "correct_choice"})
    g.do_flag(lambda u: g.view(u)[other(g.team_of[u])][0]["stone_id"])
    assert g.step == Step.DISCUSS
    locked = g.sent("FLAGS_LOCKED")
    assert locked
    for ob, rec in locked:
        assert rec == set(g.users)
        assert not contains_key(ob.message["payload"], {"opponent_stone_id", "fog_sentence_id"})
        # 不公布分布：不出現任何石頭 ID
        for u in g.users:
            for s in g.view(u)[other(g.team_of[u])]:
                assert not contains_value(ob.message["payload"], s["stone_id"])


def test_hint_private_and_limits(pack):
    g = Game(pack, TEAMS_1V1)
    g.start()
    pts = g.assigned("a1")
    assert len(pts) == 3
    # BET 步驟不能用燈塔
    g.err(ErrorCode.WRONG_STEP, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0], "predicted_keyword": "軸"})
    g.do_bet("pre")
    res, outs = g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0], "predicted_keyword": "軸"})
    assert isinstance(res.get("hint"), str) and res["hint"]
    for ob in outs:
        assert ob.audience.kind == "user" and g.m.recipients(ob) == {"a1"}
    assert not any(res["hint"] in json.dumps(m, ensure_ascii=False) for m in g.inbox["b1"])
    g.err(ErrorCode.HINT_LIMIT, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[0], "predicted_keyword": "軸"})
    g.act("a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[1], "predicted_keyword": "軸"})
    g.err(ErrorCode.HINT_LIMIT, "a1", "USE_HINT", {"concept_id": g.cid, "point_id": pts[2], "predicted_keyword": "軸"})


def test_hint_only_on_own_points(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    theirs = g.assigned("a2")[0]
    g.err_any({ErrorCode.INVALID_MESSAGE}, "a1", "USE_HINT",
              {"concept_id": g.cid, "point_id": theirs, "predicted_keyword": "軸"})


def test_hint_allowed_in_qa(pack):
    g = Game(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    assert g.step == Step.QA
    res, _ = g.act("b1", "USE_HINT", {"concept_id": g.cid, "point_id": g.assigned("b1")[0], "predicted_keyword": "軸"})
    assert res.get("hint")


def test_score_report_private_fields(pack):
    g = Game(pack, TEAMS_2V2)
    g.play_all()
    reports = g.sent("SCORE_REPORT")
    assert reports
    for ob, rec in reports:
        if contains_key(ob.message["payload"], PRIVATE_SCORE_KEYS):
            assert ob.audience.kind == "user" and rec == {ob.audience.key}
    # 每人只收到自己的個人欄位（只有一份）
    for u in g.users:
        personal = [m for m in g.msgs(u, "SCORE_REPORT") if contains_key(m["payload"], PRIVATE_SCORE_KEYS)]
        assert len(personal) == 1


# ======================================================================
# error codes
# ======================================================================

def test_wrong_step_and_concept(pack):
    g = Game(pack, TEAMS_2V2, concept_ids=["c1", "c2"])
    g.start()
    g.err(ErrorCode.WRONG_STEP, "a1", "SUBMIT_STONES", g.stones_payload("a1"))
    g.err(ErrorCode.WRONG_STEP, "a1", "CHAT", {"text": "嗨"})
    g.err(ErrorCode.WRONG_STEP, "a1", "INTERLEAVE_ANSWER", {"item_id": "x", "text": "y"})
    other_c = "c2" if g.cid == "c1" else "c1"
    bad = g.bet_payload("a1", "pre")
    bad["concept_id"] = other_c
    g.err(ErrorCode.WRONG_STEP, "a1", "BET", bad)


def test_bet_rules(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    pts = g.assigned("a1")
    partial = {"concept_id": g.cid, "stage": "pre", "bets": [{"point_id": pts[0], "level": 2}]}
    if len(pts) > 1:
        g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", partial)
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "BET", {"concept_id": g.cid, "stage": "pre", "bets": []})
    g.err_any({ErrorCode.WRONG_STEP}, "a1", "BET", g.bet_payload("a1", "post"))
    g.act("a1", "BET", g.bet_payload("a1", "pre"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "BET", g.bet_payload("a1", "pre"))
    assert g.step == Step.BET


def test_stone_limits(pack):
    g = Game(pack, TEAMS_1V1)  # c1 有 3 個重點 → 上限 max(5, 4) = 5
    g.start()
    g.do_bet("pre")
    def p(stones, chain="因為甲所以乙"):
        return {"concept_id": g.cid, "stones": stones, "chain": chain}
    t = lambda s: {"kind": "text", "text": s}
    g.err(ErrorCode.TOO_MANY_STONES, "a1", "SUBMIT_STONES", p([t("一")]))
    g.err(ErrorCode.TOO_MANY_STONES, "a1", "SUBMIT_STONES", p([t(str(i)) for i in range(6)]))
    g.err(ErrorCode.STONE_TOO_LONG, "a1", "SUBMIT_STONES", p([t("一"), t("x" * 81)]))
    g.err(ErrorCode.STONE_TOO_LONG, "a1", "SUBMIT_STONES",
          p([t("一"), {"kind": "code", "text": "x" * 2001}]))
    res, _ = g.act("a1", "SUBMIT_STONES",
                   p([t(str(i)) for i in range(4)] + [t("y" * 80)]))
    assert len(res["stone_ids"]) >= 5
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "SUBMIT_STONES", p([t("一"), t("二")]))
    # 程式碼區塊 2000 字元以內合法
    g.act("b1", "SUBMIT_STONES", p([t("一"), {"kind": "code", "text": "x" * 2000}]))
    assert g.step == Step.QA


def test_ask_answer_rules(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    own = g.view("a1")["A"][0]["stone_id"]
    opp = next(s for s in g.view("a1")["B"] if not s["chain"])["stone_id"]
    ask = lambda u, sid, card: {"concept_id": g.cid, "target_stone_id": sid, "card": card, "text": Q_TEXT}
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "ASK", ask("a1", own, "example"))
    g.err(ErrorCode.NOT_YOUR_TURN, "a1", "ASK", ask("a1", "no-such-stone", "example"))
    r, outs = g.act("a1", "ASK", ask("a1", opp, "must"))
    qid_must = r["question_id"]
    assert any(ob.message["type"] == "QUESTION_POSTED" and ob.audience.kind == "all" for ob in outs)
    g.err(ErrorCode.ALREADY_SUBMITTED, "a2", "ASK", ask("a2", opp, "must"))
    r, _ = g.act("a1", "ASK", ask("a1", opp, "cause"))
    qid_own = r["question_id"]
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "ASK", ask("a1", opp, "example"))
    # 只能回答針對自己隊石頭的問題
    g.err(ErrorCode.NOT_YOUR_TURN, "a2", "ANSWER", {"question_id": qid_must, "text": "答"})
    g.act("b1", "ANSWER", {"question_id": qid_must, "text": "答"})
    g.err(ErrorCode.ALREADY_SUBMITTED, "b2", "ANSWER", {"question_id": qid_must, "text": "再答"})
    g.act("b2", "ANSWER", {"question_id": qid_own, "text": "答"})
    assert g.step == Step.QA  # 還有問題沒提出


def test_flag_rules_and_discuss(pack):
    g = Game(pack, TEAMS_2V2)
    _to_flag(g)
    own = g.view("a1")["A"][0]["stone_id"]
    g.err(ErrorCode.WRONG_STEP, "a1", "CHAT", {"text": "嗨"})
    bad = g.flag_payload("a1", False, own)
    g.err_any({ErrorCode.INVALID_MESSAGE}, "a1", "PLACE_FLAGS", bad)
    g.act("a1", "PLACE_FLAGS", g.flag_payload("a1", False))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "PLACE_FLAGS", g.flag_payload("a1", False))
    for u in ("a2", "b1", "b2"):
        g.act(u, "PLACE_FLAGS", g.flag_payload(u, False))
    assert g.step == Step.DISCUSS
    _, outs = g.act("b1", "CHAT", {"text": "我覺得第二句怪怪的"})
    chats = [ob for ob in outs if ob.message["type"] == "CHAT"]
    assert chats and all(g.m.recipients(ob) == set(g.users) for ob in chats)
    assert chats[0].message["payload"]["text"] == "我覺得第二句怪怪的"
    g.act("a1", "PLACE_FLAGS", g.flag_payload("a1", True))
    g.err(ErrorCode.ALREADY_MOVED, "a1", "PLACE_FLAGS", g.flag_payload("a1", True))
    assert g.step == Step.DISCUSS
    for u in ("a2", "b1", "b2"):
        g.act(u, "PLACE_FLAGS", g.flag_payload(u, True))
    assert g.step == Step.MARK
    mr = g.sent("MARK_REQUEST")
    assert mr and all(rec == set(g.users) for _, rec in mr)
    card = mr[-1][0].message["payload"]["answer_card"]
    assert {p["point_id"] for p in card["points"]} == {p.point_id for p in g.concept().points}
    for p in card["points"]:
        assert {"point_id", "name", "content", "source"} <= set(p)


def test_discuss_timeout(pack):
    g = Game(pack, TEAMS_1V1)
    _to_flag(g)
    g.do_flag()
    assert g.step == Step.DISCUSS
    g.deliver(g.m.on_discuss_timeout())
    assert g.step == Step.MARK
    assert g.sent("MARK_REQUEST")


def test_mark_dispute_reveal(pack):
    g = Game(pack, TEAMS_2V2, concept_ids=["c1", "c2"])
    _to_flag(g)
    first = g.cid
    g.do_flag()
    g.do_discuss()
    assert g.step == Step.MARK
    opp_stone = g.view("a1")["B"][0]["stone_id"]
    own_stone = g.own_stones("a1")[0]["stone_id"]
    g.err_any({ErrorCode.NOT_YOUR_TURN}, "a1", "DISPUTE", {"stone_id": own_stone})
    bad = {"concept_id": g.cid, "marks": [{"stone_id": opp_stone, "point_id": None, "verdict": "ok"}]}
    g.err_any({ErrorCode.NOT_YOUR_TURN}, "a1", "SELF_MARK", bad)
    g.act("a1", "DISPUTE", {"stone_id": opp_stone})
    g.act("a1", "SELF_MARK", g.mark_payload("a1", lambda u, s: "ok"))
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "SELF_MARK", g.mark_payload("a1", lambda u, s: "ok"))
    assert not g.sent("REVEAL")
    for u in ("a2", "b1", "b2"):
        g.act(u, "SELF_MARK", g.mark_payload(u, lambda u, s: "partial" if u == "b2" else "ok"))
    reveals = g.sent("REVEAL")
    assert reveals
    assert set().union(*(rec for _, rec in reveals)) == set(g.users)
    for ob, rec in reveals:
        if "unwritten_answers" in ob.message["payload"]:
            assert ob.audience.kind == "user" and rec == {ob.audience.key}
    verdicts = {}
    for ob, _ in reveals:
        for v in ob.message["payload"].get("verdicts", []):
            verdicts[v["stone_id"]] = v["verdict"]
    assert verdicts[opp_stone] == "pending"
    for s in g.own_stones("a2"):
        assert verdicts[s["stone_id"]] == "ok"
    for s in g.own_stones("b2"):
        if s["stone_id"] != opp_stone:
            assert verdicts[s["stone_id"]] == "partial"
    assert g.step == Step.BET and g.cid != first


def test_advance_only_creator(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.err(ErrorCode.NOT_CREATOR, "b1", "ADVANCE")
    g.act("a1", "BET", g.bet_payload("a1", "pre"))
    g.act("a1", "ADVANCE")
    assert g.step == Step.EXPLAIN
    assert g.sent("STEP")[-1][0].message["payload"]["step"] == "EXPLAIN"
    # 推進後未押注者仍可照常進行下一步
    g.do_explain()
    assert g.step == Step.QA


def test_advance_through_whole_game(pack):
    g = Game(pack, TEAMS_1V1, concept_ids=["c1", "c2"])
    g.start()
    for _ in range(40):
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
    g = Game(pack, TEAMS_2V2)
    g.start()
    outs = g.deliver(g.m.on_disconnect("b1"))
    assert g.m.paused
    assert {"PEER_DISCONNECTED", "SESSION_PAUSED"} <= set(_types(outs))
    for ob in outs:
        if ob.message["type"] in ("PEER_DISCONNECTED", "SESSION_PAUSED"):
            assert ob.audience.kind == "all"
    g.err(ErrorCode.SESSION_PAUSED, "a1", "BET", g.bet_payload("a1", "pre"))
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert not g.m.paused
    t = _types(outs)
    assert {"PEER_RECONNECTED", "SESSION_RESUMED", "SESSION_SYNC"} <= set(t)
    for ob in outs:
        if ob.message["type"] == "SESSION_SYNC":
            assert ob.audience.kind == "user" and g.m.recipients(ob) == {"b1"}
            assert ob.message["payload"].get("step") == "BET"
        elif ob.message["type"] in ("PEER_RECONNECTED", "SESSION_RESUMED"):
            assert ob.audience.kind == "all"
    assert g.step == Step.BET
    g.do_bet("pre")
    assert g.step == Step.EXPLAIN


def test_resume_only_when_all_back(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_disconnect("a2"))
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert g.m.paused
    assert "SESSION_RESUMED" not in _types(outs)
    outs = g.deliver(g.m.on_reconnect("a2"))
    assert not g.m.paused
    assert "SESSION_RESUMED" in _types(outs)


def test_snapshot_reflects_state(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    snap = g.m.snapshot_for("a1")
    assert isinstance(snap, dict)
    assert snap.get("step") == "QA" and snap.get("concept_id") == g.cid
    json.dumps(snap, ensure_ascii=False)  # 必須可序列化
    # 不洩漏隊友的指派（私有）以外的人的 FOG/ASSIGNMENT：b1 的快照不含 a1 的作者資訊
    snap_b = g.m.snapshot_for("b1")
    a_stones = snap_b.get("bridges", {}).get("A", [])
    for s in a_stones:
        assert not s.get("author")


def test_grace_expired_player_is_skipped(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_grace_expired("b1"))
    assert not g.m.paused and not g.m.finished
    g.active.discard("b1")
    while g.step == Step.BET:
        g.play_concept()
    g.do_interleave()
    g.do_repair()
    assert g.step == Step.SUMMARY and g.m.finished


def test_all_abandon_ends_session(pack):
    g = Game(pack, TEAMS_2V2)
    g.start()
    for u in g.users:
        g.deliver(g.m.on_disconnect(u))
    for u in g.users:
        g.deliver(g.m.on_grace_expired(u))
    assert g.m.finished
    ends = g.sent("SESSION_END")
    assert ends and ends[-1][0].message["payload"]["reason"] == "ABANDONED"


def test_actions_rejected_while_paused_any_step(pack):
    g = Game(pack, TEAMS_1V1)
    g.start()
    g.do_bet("pre")
    g.deliver(g.m.on_disconnect("b1"))
    g.err(ErrorCode.SESSION_PAUSED, "a1", "SUBMIT_STONES", g.stones_payload("a1"))


# ======================================================================
# scoring sanity
# ======================================================================

def test_all_ok_scores_full_brightness(pack):
    g = Game(pack, TEAMS_2V2)
    g.play_all(verdict_fn=lambda u, s: "ok")
    sc = g.score_for("a1")
    n = len(g.concept("c1").points)
    assert sc["max"] == brightness_max([n, n], 4)
    assert sc["brightness"] == sc["max"]
    assert sc["stars"] == 3
    for u in g.users:
        s = g.score_for(u)
        assert (s["brightness"], s["max"], s["stars"]) == (sc["brightness"], sc["max"], sc["stars"])


def test_ok_beats_wrong(pack):
    ok = Game(pack, TEAMS_2V2)
    ok.play_all(verdict_fn=lambda u, s: "ok")
    wrong = Game(pack, TEAMS_2V2)
    wrong.play_all(verdict_fn=lambda u, s: "wrong")
    so, sw = ok.score_for("a1"), wrong.score_for("a1")
    assert so["max"] == sw["max"]
    assert so["brightness"] > sw["brightness"]
    assert so["stars"] >= sw["stars"]
    assert 0 <= sw["stars"] <= 3 and sw["brightness"] <= sw["max"]
    xo, xw = ok.m.final_xp(), wrong.m.final_xp()
    for u in ok.users:
        assert xo[u] > xw[u]
    # 錯的項目在 REPAIR_TODO 中出現，且 ✖ 需寫為什麼錯
    for u in wrong.users:
        todo = wrong.msgs(u, "REPAIR_TODO")[-1]["payload"]
        assert todo["items"]
        assert any(it.get("needs_why") for it in todo["items"])
    for u in ok.users:
        todo = ok.msgs(u, "REPAIR_TODO")[-1]["payload"]
        assert not todo.get("items")


def test_one_team_wrong_lowers_brightness(pack):
    ok = Game(pack, TEAMS_1V1)
    ok.play_all()
    mixed = Game(pack, TEAMS_1V1)
    mixed.play_all(verdict_fn=lambda u, s: "wrong" if u == "b1" else "ok")
    assert ok.score_for("a1")["brightness"] > mixed.score_for("a1")["brightness"]
    xm = mixed.m.final_xp()
    assert xm["a1"] > xm["b1"]


def test_bad_flags_never_make_xp_negative(pack):
    """FR-SCORE-3：插錯多次後整場光點不為負。"""
    g = Game(pack, TEAMS_1V1, concept_ids=["c1", "c2", "c3"])
    g.play_all(verdict_fn=lambda u, s: "wrong",
               opp_fn=lambda u: next(s for s in g.view(u)[other(g.team_of[u])] if not s["chain"])["stone_id"])
    assert all(v >= 0 for v in g.m.final_xp().values())
    sc = g.score_for("a1")
    assert sc["brightness"] <= sc["max"] and 0 <= sc["stars"] <= 3


def test_recipients(pack):
    g = Game(pack, TEAMS_2V2)
    m = g.m
    from shared.protocol import server_message
    msg = server_message("CHAT", {"from": "a1", "text": "x"})
    assert m.recipients(Outbound(Audience("all"), msg)) == {"a1", "a2", "b1", "b2"}
    assert m.recipients(Outbound(Audience("team", "A"), msg)) == {"a1", "a2"}
    assert m.recipients(Outbound(Audience("team", "B"), msg)) == {"b1", "b2"}
    assert m.recipients(Outbound(Audience("user", "b2"), msg)) == {"b2"}
