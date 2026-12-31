"""interfaces §7.1–§7.2：真假大考驗 FibGame 與 too_close；game-rules v8 §5.5、§7.3.1；protocol §4–§7。

只透過公開介面（start/handle/on_*/recipients/snapshot_for/final_xp/learning_report/replay_data 與屬性）測試。
正確答案以主題包的重點 content 比對（不假設選項順序）。
"""
from __future__ import annotations

import copy
import json
import random

import pytest

from backend.game.fib import FibGame, too_close
from backend.game.base import Audience, Outbound
from backend.packs.schema import Pack
from backend.tests.conftest import make_pack_dict
from shared.protocol import ErrorCode, ProtocolError, parse_client_message, server_message

TEAMS_3 = {"A": ["a1", "a2"], "B": ["b1"]}
TEAMS_2 = {"A": ["a1"], "B": ["b1"]}

# 不含使用者名稱、彼此不同、也不接近任何重點內容的假說法
FAKES = {
    "a1": "月亮其實會自己發光",
    "a2": "地球是平的而且不會轉動",
    "b1": "海水是甜的因為裡面有糖",
}
USERNAMES = {"a1", "a2", "b1"}


def sval(x):
    return x.value if hasattr(x, "value") else x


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


REVEALING_KEYS = {"author", "authors", "writer", "writers", "voter", "voters", "by", "from", "user", "users"}


def point_table(d: dict) -> dict[tuple[str, str], dict]:
    return {(c["concept_id"], p["point_id"]): p for c in d["concepts"] for p in c["points"]}


class Fib:
    """以公開介面驅動一場 FibGame，並依 recipients() 分送到每位真人的收件匣。"""

    def __init__(self, teams=None, concept_ids=("c1",), creator=None, seed=0, rounds=3, d=None, **kw):
        self.d = d if d is not None else make_pack_dict()
        self.pack = Pack.model_validate(copy.deepcopy(self.d))
        self.points = point_table(self.d)
        self.teams = teams or TEAMS_3
        self.users = [u for t in ("A", "B") for u in self.teams[t]]
        self.creator = creator or self.users[0]
        self.m = FibGame(self.pack, list(concept_ids), self.teams, self.creator, rng=random.Random(seed),
                         rounds=rounds, **kw)
        self.inbox: dict[str, list[dict]] = {u: [] for u in self.users}
        self.log: list[tuple[Outbound, set[str]]] = []

    # ---- plumbing ----
    def deliver(self, outs):
        assert isinstance(outs, list)
        for ob in outs:
            assert isinstance(ob, Outbound)
            rec = set(self.m.recipients(ob))
            self.log.append((ob, rec))
            for u in rec:
                if u in self.inbox:
                    self.inbox[u].append(ob.message)
        return outs

    def start(self):
        return self.deliver(self.m.start())

    def act(self, user, mtype, payload=None):
        msg = parse_client_message({"type": mtype, "payload": payload or {}})
        res, outs = self.m.handle(user, mtype, msg.payload)
        self.deliver(outs)
        return res, outs

    def err(self, code, user, mtype, payload=None):
        n = len(self.log)
        with pytest.raises(ProtocolError) as ei:
            self.act(user, mtype, payload)
        assert sval(ei.value.code) == sval(code), f"expected {code}, got {ei.value.code}"
        assert len(self.log) == n

    @property
    def step(self):
        return sval(self.m.step)

    def msgs(self, user, mtype):
        return [m["payload"] for m in self.inbox[user] if m["type"] == mtype]

    def sent(self, mtype):
        return [(ob, rec) for ob, rec in self.log if ob.message["type"] == mtype]

    def steps(self):
        return [sval(ob.message["payload"]["step"]) for ob, _ in self.sent("STEP")]

    # ---- fib helpers ----
    def round(self, user=None):
        return self.msgs(user or self.users[0], "FIB_ROUND")[-1]

    def truth_text(self, rnd=None):
        rnd = rnd or self.round()
        return self.points[(rnd["concept_id"], rnd["point_id"])]["content"]

    def options(self, user):
        return self.msgs(user, "FIB_OPTIONS")[-1]

    def opt_by_text(self, user, text):
        return next(o for o in self.options(user)["options"] if o["text"].strip() == text.strip())

    def truth_id(self, user):
        return self.opt_by_text(user, self.truth_text())["option_id"]

    def fake_id(self, viewer, author):
        return self.opt_by_text(viewer, FAKES[author])["option_id"]

    def result(self, user):
        return self.msgs(user, "FIB_RESULT")[-1]

    def write(self, user, text=None, rnd=None):
        r = rnd if rnd is not None else self.round()["round"]
        return self.act(user, "FIB_WRITE", {"round": r, "text": text if text is not None else FAKES[user]})

    def vote(self, user, option_id, rnd=None):
        r = rnd if rnd is not None else self.round()["round"]
        return self.act(user, "FIB_VOTE", {"round": r, "option_id": option_id})

    def write_all(self, users=None, texts=None):
        texts = texts or {}
        for u in users or self.users:
            self.write(u, texts.get(u))

    def play_round(self, vote_fn=None):
        """全員寫；vote_fn(self, user) → option_id（預設投真的）。"""
        assert self.step == "FIB_WRITE"
        self.write_all()
        assert self.step == "FIB_VOTE"
        for u in self.users:
            self.vote(u, vote_fn(self, u) if vote_fn else self.truth_id(u))

    def score(self, user):
        merged = {}
        for p in self.msgs(user, "SCORE_REPORT"):
            merged.update(p)
        return merged


# ======================================================================
# protocol（§7.1）
# ======================================================================

def test_protocol_steps_and_error_code():
    from shared.protocol import Step

    assert sval(Step.FIB_WRITE) == "FIB_WRITE"
    assert sval(Step.FIB_VOTE) == "FIB_VOTE"
    assert sval(ErrorCode.TOO_CLOSE) == "TOO_CLOSE"


@pytest.mark.parametrize("payload,ok", [
    ({"round": 1, "text": "一二三四"}, True),
    ({"round": 1, "text": "一" * 80}, True),
    ({"round": 1, "text": "一二三"}, False),
    ({"round": 1, "text": "一" * 81}, False),
    ({"round": 0, "text": "一二三四五"}, False),
    ({"text": "一二三四五"}, False),
    ({"round": 1, "text": "一二三四五", "extra": 1}, False),
])
def test_fib_write_payload(payload, ok):
    if ok:
        parse_client_message({"type": "FIB_WRITE", "payload": payload})
    else:
        with pytest.raises(ProtocolError) as ei:
            parse_client_message({"type": "FIB_WRITE", "payload": payload})
        assert sval(ei.value.code) == "INVALID_MESSAGE"


@pytest.mark.parametrize("payload,ok", [
    ({"round": 1, "option_id": "o1"}, True),
    ({"round": 0, "option_id": "o1"}, False),
    ({"round": 1}, False),
    ({"round": 1, "option_id": "o1", "extra": True}, False),
])
def test_fib_vote_payload(payload, ok):
    if ok:
        parse_client_message({"type": "FIB_VOTE", "payload": payload})
    else:
        with pytest.raises(ProtocolError) as ei:
            parse_client_message({"type": "FIB_VOTE", "payload": payload})
        assert sval(ei.value.code) == "INVALID_MESSAGE"


def test_create_room_payload_fib_and_team_size():
    m = parse_client_message({"type": "CREATE_ROOM", "payload": {"mode": "fib", "pack_id": "test-pack",
                                                                  "concept_ids": ["c1"], "team_size": 3}})
    assert m.payload.mode == "fib" and m.payload.team_size == 3
    with pytest.raises(ProtocolError):
        parse_client_message({"type": "CREATE_ROOM", "payload": {"mode": "fib", "pack_id": "test-pack",
                                                                  "concept_ids": ["c1"], "team_size": 5}})


@pytest.mark.parametrize("mtype", ["FIB_ROUND", "FIB_OPTIONS", "FIB_RESULT"])
def test_server_types(mtype):
    m = server_message(mtype, {"round": 1})
    assert m["type"] == mtype


# ======================================================================
# too_close
# ======================================================================

@pytest.mark.parametrize("fake,truth,expected", [
    ("地軸傾斜造成季節", "地軸傾斜造成季節", True),
    ("地軸 傾斜，造成季節。", "地軸傾斜造成季節", True),            # 去掉空白與標點後相同
    ("「地軸傾斜」造成季節！！", "地軸傾斜造成季節", True),
    ("a + b = c", "abc", True),                                    # 符號（S*）也去掉
    ("其實地軸並沒有傾斜而是垂直的喔", "地軸", True),               # fake 包含整個 truth
    ("abcde", "abcdf", True),                                     # ratio = 0.8（>= 0.8）
    ("abcd", "abce", False),                                      # ratio = 0.75
    ("地球繞太陽公轉一圈要一年", "地球繞太陽公轉一圈是一年", True),
    ("月亮其實會自己發光", "地軸傾斜造成季節變化", False),
    ("海水是甜的因為裡面有糖", "概念一的第 1 條重點內容", False),
])
def test_too_close(fake, truth, expected):
    assert too_close(fake, truth) is expected


def test_too_close_with_pack_contents():
    content = "概念一的第 1 條重點內容"
    assert too_close(content, content)
    assert too_close("  概念一的第1條重點內容。 ", content)
    assert too_close("我覺得" + content + "吧", content)
    for f in FAKES.values():
        assert not too_close(f, content)


# ======================================================================
# start & rounds
# ======================================================================

def test_start_messages():
    g = Fib()
    outs = g.start()
    types = [ob.message["type"] for ob in outs]
    assert "GAME_START" in types and "STEP" in types and "FIB_ROUND" in types
    assert types.index("GAME_START") < types.index("STEP")
    for u in g.users:
        gs = g.msgs(u, "GAME_START")[0]
        assert gs["mode"] == "fib"
        assert [c["concept_id"] for c in gs["concepts"]] == ["c1"]
        assert g.msgs(u, "STEP")[-1]["step"] == "FIB_WRITE"
        rnd = g.msgs(u, "FIB_ROUND")
        assert len(rnd) == 1
    ob, rec = g.sent("FIB_ROUND")[0]
    assert ob.audience.kind == "all" and rec == set(g.users)
    rnd = g.round()
    assert rnd["round"] == 1 and rnd["total"] == 3
    assert rnd["concept_id"] == "c1"
    name = g.points[("c1", rnd["point_id"])]["name"]
    # spec: interfaces §7.2 為「關於「{重點名稱}」，哪一個說法是對的？」（game-rules §5.5 用『』，以 interfaces 為準）
    assert rnd["prompt"] == f"關於「{name}」，哪一個說法是對的？"
    assert g.step == "FIB_WRITE"
    assert not g.m.finished
    assert sval(g.m.mode) == "fib"


def test_members_humans_creator():
    g = Fib()
    assert set(g.m.members) == {"a1", "a2", "b1"}
    assert set(g.m.humans) == {"a1", "a2", "b1"}
    assert g.m.creator == "a1"


def _round_points(g):
    seen = []
    while g.step != "SUMMARY":
        rnd = g.round()
        seen.append((rnd["concept_id"], rnd["point_id"], rnd["total"], rnd["round"]))
        g.play_round()
    return seen


@pytest.mark.parametrize("concepts,rounds,expected", [
    (("c1",), 3, 3),
    (("c1",), 5, 3),           # c1 只有 3 條重點 → 不足全取
    (("c1",), 2, 2),
    (("c1",), 1, 1),
    (("c1", "c2"), 3, 3),
    (("c1", "c3"), 5, 5),
    (("c1", "c2", "c3"), 20, 10),
])
def test_round_count(concepts, rounds, expected):
    g = Fib(teams=TEAMS_2, concept_ids=concepts, rounds=rounds)
    g.start()
    seen = _round_points(g)
    assert len(seen) == expected
    assert [s[3] for s in seen] == list(range(1, expected + 1))
    assert all(s[2] == expected for s in seen)
    keys = [(c, p) for c, p, _, _ in seen]
    assert len(set(keys)) == expected                      # 每條重點最多一輪
    assert all(c in concepts and (c, p) in g.points for c, p in keys)


def test_default_rounds_is_three():
    d = make_pack_dict()
    pack = Pack.model_validate(d)
    m = FibGame(pack, ["c2"], TEAMS_2, "a1", rng=random.Random(1))
    outs = m.start()
    rnd = next(ob.message["payload"] for ob in outs if ob.message["type"] == "FIB_ROUND")
    assert rnd["total"] == 3


def test_deterministic_with_seed():
    def order(seed):
        g = Fib(teams=TEAMS_2, concept_ids=("c1", "c2", "c3"), rounds=5, seed=seed)
        g.start()
        pts = []
        texts = []
        while g.step != "SUMMARY":
            pts.append(g.round()["point_id"] + g.round()["concept_id"])
            g.write_all()
            texts.append([o["text"] for o in g.options("a1")["options"]])
            for u in g.users:
                g.vote(u, g.truth_id(u))
        return pts, texts

    assert order(7) == order(7)


def test_points_are_shuffled_across_seeds():
    firsts = set()
    for seed in range(12):
        g = Fib(teams=TEAMS_2, concept_ids=("c1", "c2", "c3"), rounds=3, seed=seed)
        g.start()
        firsts.add((g.round()["concept_id"], g.round()["point_id"]))
    assert len(firsts) > 1


# ======================================================================
# write → options
# ======================================================================

def test_write_then_options():
    g = Fib()
    g.start()
    g.write("a1")
    assert g.step == "FIB_WRITE"
    assert not g.sent("FIB_OPTIONS")
    g.write("a2")
    assert g.step == "FIB_WRITE"
    g.write("b1")
    assert g.step == "FIB_VOTE"
    assert g.steps()[-1] == "FIB_VOTE"
    step_ob = g.sent("STEP")[-1][0]
    assert step_ob.audience.kind == "all"
    for u in g.users:
        fo = g.msgs(u, "FIB_OPTIONS")
        assert len(fo) == 1
        assert fo[0]["round"] == 1
    # FIB_OPTIONS 每人一則
    for ob, rec in g.sent("FIB_OPTIONS"):
        assert len(rec) == 1
    opts = g.options("a1")["options"]
    assert [o["option_id"] for o in opts] == [f"o{i}" for i in range(1, 5)]
    texts = sorted(o["text"].strip() for o in opts)
    assert texts == sorted([g.truth_text()] + list(FAKES.values()))
    for o in opts:
        assert set(o) >= {"option_id", "text", "mine"}
    # 所有人看到相同的選項（只有 mine 不同）
    strip = lambda os: [(o["option_id"], o["text"]) for o in os]   # noqa: E731
    for u in g.users:
        assert strip(g.options(u)["options"]) == strip(opts)
        mine = [o for o in g.options(u)["options"] if o["mine"]]
        assert len(mine) == 1 and mine[0]["text"].strip() == FAKES[u]
        assert g.opt_by_text(u, g.truth_text())["mine"] is False


def test_options_do_not_reveal_authors():
    g = Fib()
    g.start()
    g.write_all()
    for u in g.users:
        p = g.options(u)
        assert not contains_key(p, REVEALING_KEYS)
        for name in USERNAMES:
            assert not contains_value(p, name)


def test_identical_fakes_are_merged():
    g = Fib()
    g.start()
    same = "同一個假說法喔"
    g.write("a1", same)
    g.write("a2", "  " + same + " ")          # 去掉前後空白後相同 → 合併
    g.write("b1")
    opts = g.options("a1")["options"]
    assert len(opts) == 3
    assert [o["option_id"] for o in opts] == ["o1", "o2", "o3"]
    merged = [o for o in opts if o["text"].strip() == same]
    assert len(merged) == 1
    assert g.opt_by_text("a1", same)["mine"] is True
    assert g.opt_by_text("a2", same)["mine"] is True
    assert g.opt_by_text("b1", same)["mine"] is False


def test_truth_position_is_shuffled():
    positions = set()
    for seed in range(20):
        g = Fib(seed=seed, rounds=1)
        g.start()
        g.write_all()
        ids = [o["option_id"] for o in g.options("a1")["options"]]
        positions.add(ids.index(g.truth_id("a1")))
    assert len(positions) > 1


# ======================================================================
# errors
# ======================================================================

def test_write_errors():
    g = Fib()
    g.start()
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_WRITE", {"round": 2, "text": FAKES["a1"]})
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_VOTE", {"round": 1, "option_id": "o1"})
    g.write("a1")
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "FIB_WRITE", {"round": 1, "text": "另一個不同的假說法"})
    g.err(ErrorCode.NOT_YOUR_TURN, "zz", "FIB_WRITE", {"round": 1, "text": "陌生人的假說法"})
    g.err(ErrorCode.WRONG_STEP, "a2", "RECALL", {"item_id": "d1", "text": "x"})


def test_too_close_is_not_submitted_and_can_rewrite():
    g = Fib()
    g.start()
    g.write("a1")
    g.write("a2")
    truth = g.truth_text()
    g.err(ErrorCode.TOO_CLOSE, "b1", "FIB_WRITE", {"round": 1, "text": truth})
    g.err(ErrorCode.TOO_CLOSE, "b1", "FIB_WRITE", {"round": 1, "text": "我想" + truth})
    assert g.step == "FIB_WRITE"           # 不算送出
    g.write("b1")                          # 可以重寫
    assert g.step == "FIB_VOTE"
    assert g.opt_by_text("b1", FAKES["b1"])["mine"] is True


def test_vote_errors():
    g = Fib()
    g.start()
    g.write_all()
    truth = g.truth_id("a1")
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_WRITE", {"round": 1, "text": "再寫一個假說法"})
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_VOTE", {"round": 2, "option_id": truth})
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "FIB_VOTE", {"round": 1, "option_id": "o99"})
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "FIB_VOTE", {"round": 1, "option_id": g.fake_id("a1", "a1")})
    g.err(ErrorCode.NOT_YOUR_TURN, "zz", "FIB_VOTE", {"round": 1, "option_id": truth})
    g.vote("a1", truth)
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "FIB_VOTE", {"round": 1, "option_id": g.fake_id("a1", "b1")})
    assert g.step == "FIB_VOTE"


def test_cannot_vote_merged_own_option():
    g = Fib()
    g.start()
    same = "同一個假說法喔"
    g.write_all(texts={"a1": same, "a2": same})
    oid = g.opt_by_text("a2", same)["option_id"]
    g.err(ErrorCode.INVALID_MESSAGE, "a1", "FIB_VOTE", {"round": 1, "option_id": oid})
    g.err(ErrorCode.INVALID_MESSAGE, "a2", "FIB_VOTE", {"round": 1, "option_id": oid})
    g.vote("b1", oid)


def test_actions_after_summary_wrong_step():
    g = Fib(teams=TEAMS_2, rounds=1)
    g.start()
    g.play_round()
    assert g.step == "SUMMARY" and g.m.finished
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_VOTE", {"round": 1, "option_id": "o1"})


# ======================================================================
# votes → result → scoring
# ======================================================================

def test_result_and_scoring_basic():
    g = Fib(rounds=1)
    g.start()
    g.write_all()
    truth = g.truth_id("a1")
    a1_fake = g.fake_id("a2", "a1")
    g.vote("a1", truth)                     # +2
    assert not g.sent("FIB_RESULT")
    g.vote("a2", a1_fake)                   # a1 +1
    g.vote("b1", a1_fake)                   # a1 +1
    for ob, rec in g.sent("FIB_RESULT"):
        assert len(rec) == 1
    for u in g.users:
        assert len(g.msgs(u, "FIB_RESULT")) == 1
        r = g.result(u)
        assert r["round"] == 1
        assert r["truth_option_id"] == truth
        assert {o["option_id"]: o["text"] for o in r["options"]} == {
            o["option_id"]: o["text"] for o in g.options(u)["options"]}
        for o in r["options"]:
            assert set(o) >= {"option_id", "text", "is_truth", "votes"}
            assert o["is_truth"] is (o["option_id"] == truth)
        votes = {o["option_id"]: o["votes"] for o in r["options"]}
        assert votes[truth] == 1
        assert votes[a1_fake] == 2
        assert votes[g.fake_id("a1", "a2")] == 0 and votes[g.fake_id("a1", "b1")] == 0
        assert sum(votes.values()) == 3
        rnd = g.round(u)
        pt = g.points[(rnd["concept_id"], rnd["point_id"])]
        assert {k: r["correction"][k] for k in ("name", "content", "source")} == {
            "name": pt["name"], "content": pt["content"], "source": pt["source"]}
        assert not contains_key(r, REVEALING_KEYS)
        for name in USERNAMES:
            assert not contains_value(r, name)
    ra, r2, rb = g.result("a1"), g.result("a2"), g.result("b1")
    assert (ra["my_vote"], ra["fooled"], ra["points"]) == (truth, 2, 4)
    assert (r2["my_vote"], r2["fooled"], r2["points"]) == (a1_fake, 0, 0)
    assert (rb["my_vote"], rb["fooled"], rb["points"]) == (a1_fake, 0, 0)
    assert g.step == "SUMMARY"
    assert g.m.final_xp() == {"a1": 4, "a2": 0, "b1": 0}


def test_merged_duplicate_authors_both_scored():
    g = Fib(rounds=1)
    g.start()
    same = "同一個假說法喔"
    g.write_all(texts={"a1": same, "a2": same})
    merged = g.opt_by_text("b1", same)["option_id"]
    g.vote("a1", g.truth_id("a1"))            # a1 +2
    g.vote("a2", g.fake_id("a2", "b1"))        # b1 +1
    g.vote("b1", merged)                       # a1 +1、a2 +1
    ra, r2, rb = g.result("a1"), g.result("a2"), g.result("b1")
    assert (ra["fooled"], ra["points"]) == (1, 3)
    assert (r2["fooled"], r2["points"]) == (1, 1)
    assert (rb["fooled"], rb["points"]) == (1, 1)
    votes = {o["option_id"]: o["votes"] for o in ra["options"]}
    assert votes[merged] == 1
    assert g.m.final_xp() == {"a1": 3, "a2": 1, "b1": 1}


def test_next_round_after_result():
    g = Fib(rounds=2)
    g.start()
    g.play_round()
    assert g.step == "FIB_WRITE"
    assert g.steps()[-1] == "FIB_WRITE"
    for u in g.users:
        rounds = g.msgs(u, "FIB_ROUND")
        assert [r["round"] for r in rounds] == [1, 2]
        assert rounds[0]["point_id"] != rounds[1]["point_id"] or rounds[0]["concept_id"] != rounds[1]["concept_id"]
    # 上一輪的回合編號不再接受
    g.err(ErrorCode.WRONG_STEP, "a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    g.write("a1")      # 新的一輪可以再寫
    # FIB_RESULT 在下一輪的 FIB_ROUND 之前
    types = [ob.message["type"] for ob, _ in g.log]
    last_result = max(i for i, t in enumerate(types) if t == "FIB_RESULT")
    last_round = max(i for i, t in enumerate(types) if t == "FIB_ROUND")
    assert last_result < last_round


def test_full_game_summary_and_score_report():
    g = Fib(rounds=3)
    g.start()

    def vote_fn(g, u):
        # a1 投真的；a2、b1 都投 a1 的假說法
        return g.truth_id(u) if u == "a1" else g.fake_id(u, "a1")

    for _ in range(3):
        g.play_round(vote_fn)
    assert g.step == "SUMMARY" and g.m.finished
    assert g.steps()[-1] == "SUMMARY"
    for ob, rec in g.sent("SCORE_REPORT"):
        if "xp" in ob.message["payload"]:
            assert len(rec) == 1
    sa, s2, sb = g.score("a1"), g.score("a2"), g.score("b1")
    assert {"xp", "rounds", "truth_hits", "fooled"} <= set(sa)
    assert (sa["xp"], sa["rounds"], sa["truth_hits"], sa["fooled"]) == (12, 3, 3, 6)
    assert (s2["xp"], s2["rounds"], s2["truth_hits"], s2["fooled"]) == (0, 3, 0, 0)
    assert (sb["xp"], sb["truth_hits"], sb["fooled"]) == (0, 0, 0)
    assert g.m.final_xp() == {"a1": 12, "a2": 0, "b1": 0}
    # spec: §7.2「計分（xp_items）」；SCORE_REPORT 只規定 xp、rounds、truth_hits、fooled，若附 xp_items 須一致
    if "xp_items" in sa:
        by = {}
        for it in sa["xp_items"]:
            by[it["reason"]] = by.get(it["reason"], 0) + it["amount"]
        assert by == {"fib_truth": 6, "fib_fool": 6}
        assert all((it["reason"], it["amount"]) in {("fib_truth", 2), ("fib_fool", 1)} for it in sa["xp_items"])


def test_score_report_counts_mixed_rounds():
    g = Fib(teams=TEAMS_2, rounds=3)
    g.start()
    # 第 1 輪：兩人都投真的；第 2 輪：b1 投 a1 的假說法；第 3 輪：a1 投 b1 的，b1 投真的
    plan = [
        {"a1": "truth", "b1": "truth"},
        {"a1": "truth", "b1": "a1"},
        {"a1": "b1", "b1": "truth"},
    ]
    for p in plan:
        g.write_all()
        for u in g.users:
            g.vote(u, g.truth_id(u) if p[u] == "truth" else g.fake_id(u, p[u]))
    sa, sb = g.score("a1"), g.score("b1")
    assert (sa["xp"], sa["truth_hits"], sa["fooled"]) == (2 + 2 + 1, 2, 1)
    assert (sb["xp"], sb["truth_hits"], sb["fooled"]) == (2 + 0 + 1 + 2, 2, 1)
    assert [r["points"] for r in g.msgs("a1", "FIB_RESULT")] == [2, 3, 0]
    assert [r["points"] for r in g.msgs("b1", "FIB_RESULT")] == [2, 0, 3]


# ======================================================================
# ADVANCE
# ======================================================================

def test_advance_only_creator():
    g = Fib()
    g.start()
    g.err(ErrorCode.NOT_CREATOR, "b1", "ADVANCE")
    g.err(ErrorCode.NOT_CREATOR, "a2", "ADVANCE")


def test_advance_in_write_forces_vote():
    g = Fib(rounds=1)
    g.start()
    g.write("a1")
    g.act("a1", "ADVANCE")
    assert g.step == "FIB_VOTE"
    for u in g.users:
        opts = g.options(u)["options"]
        assert len(opts) == 2                   # 只有 a1 的說法與真的
        assert [o["option_id"] for o in opts] == ["o1", "o2"]
    assert all(not o["mine"] for o in g.options("a2")["options"])
    assert all(not o["mine"] for o in g.options("b1")["options"])
    # 沒寫的人該輪沒有選項，但仍可投票
    g.vote("a1", g.truth_id("a1"))
    g.vote("a2", g.fake_id("a2", "a1"))
    g.vote("b1", g.truth_id("b1"))
    assert g.step == "SUMMARY"
    assert g.m.final_xp() == {"a1": 3, "a2": 0, "b1": 2}


def test_advance_in_vote_forces_result():
    g = Fib(rounds=2)
    g.start()
    g.write_all()
    truth = g.truth_id("a1")
    g.vote("a1", truth)
    g.act("a1", "ADVANCE")
    for u in g.users:
        assert len(g.msgs(u, "FIB_RESULT")) == 1
    ra, r2, rb = g.result("a1"), g.result("a2"), g.result("b1")
    assert ra["points"] == 2 and ra["my_vote"] == truth and ra["truth_option_id"] == truth
    assert r2["points"] == 0 and not r2["my_vote"]
    assert rb["points"] == 0 and not rb["my_vote"]
    votes = {o["option_id"]: o["votes"] for o in ra["options"]}
    assert sum(votes.values()) == 1
    # 下一輪
    assert g.step == "FIB_WRITE"
    assert g.round()["round"] == 2
    g.err(ErrorCode.WRONG_STEP, "a2", "FIB_VOTE", {"round": 1, "option_id": "o1"})


def test_advance_through_whole_game():
    g = Fib(rounds=3)
    g.start()
    for _ in range(20):
        if g.step == "SUMMARY":
            break
        g.act("a1", "ADVANCE")
    assert g.step == "SUMMARY" and g.m.finished
    assert all(v >= 0 for v in g.m.final_xp().values())
    for u in g.users:
        assert g.score(u)["xp"] == 0


# ======================================================================
# disconnect / reconnect / grace
# ======================================================================

def _types(outs):
    return [ob.message["type"] for ob in outs]


def test_disconnect_pauses_and_reconnect_syncs():
    g = Fib()
    g.start()
    outs = g.deliver(g.m.on_disconnect("b1"))
    assert g.m.paused and "b1" in g.m.disconnected
    assert {"PEER_DISCONNECTED", "SESSION_PAUSED"} <= set(_types(outs))
    g.err(ErrorCode.SESSION_PAUSED, "a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    outs = g.deliver(g.m.on_reconnect("b1"))
    assert not g.m.paused
    assert {"PEER_RECONNECTED", "SESSION_RESUMED", "SESSION_SYNC"} <= set(_types(outs))
    for ob in outs:
        if ob.message["type"] == "SESSION_SYNC":
            assert g.m.recipients(ob) == {"b1"}
            assert ob.message["payload"].get("step") == "FIB_WRITE"
    g.play_round()


def test_snapshot_is_json_and_hides_authors():
    g = Fib()
    g.start()
    g.write_all()
    snap = g.m.snapshot_for("a1")
    assert isinstance(snap, dict)
    assert snap.get("step") == "FIB_VOTE"
    json.dumps(snap, ensure_ascii=False)
    # 別人的說法不應以作者標示出現
    assert not contains_key(snap, {"author", "authors", "voters"})


def test_member_leaves_mid_vote_settles_only_revealed_rounds():
    g = Fib()
    g.start()
    g.play_round()
    g.write_all()
    for u in ("a1", "a2"):
        g.vote(u, g.truth_id(u))
    before = len(g.inbox["b1"])
    g.deliver(g.m.on_leave("b1"))
    assert g.m.finished and g.step == "SUMMARY" and "b1" not in g.m.active
    assert len(g.inbox["b1"]) == before
    assert g.m.score_public["rounds"] == 1
    assert len(g.m.replay_data()["rounds"]) == 1
    for u in ("a1", "a2"):
        assert g.score(u)["rounds"] == 1 and g.score(u)["xp"] == 2
    for report in g.m.learning_report().values():
        assert report["fib"]["rounds"] == 1 and report["xp"] == 2
    assert g.m.on_leave("a2") == []


def test_member_leaves_while_another_is_disconnected_clears_pause_before_summary():
    g = Fib()
    g.start()
    g.deliver(g.m.on_disconnect("a2"))
    g.deliver(g.m.on_leave("b1"))
    assert g.m.finished and not g.m.paused
    assert [m["type"] for m in g.inbox["a1"]][-3:] == ["SESSION_RESUMED", "STEP", "SCORE_REPORT"]
    assert g.m.on_grace_expired("a2") == []


def test_solo_leave_with_bots_is_still_abandoned():
    g = Fib(teams={"A": ["a1"], "B": []}, ai_seats=3)
    g.start()
    g.deliver(g.m.on_leave("a1"))
    assert g.m.finished and g.m.score_public is None
    assert g.sent("SESSION_END")[-1][0].message["payload"]["reason"] == "ABANDONED"


def test_grace_expired_player_not_awaited_in_write():
    g = Fib(rounds=1)
    g.start()
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_grace_expired("b1"))
    assert not g.m.paused and not g.m.finished
    assert "b1" not in g.m.active
    g.write("a1")
    g.write("a2")
    assert g.step == "FIB_VOTE"
    g.vote("a1", g.truth_id("a1"))
    g.vote("a2", g.fake_id("a2", "a1"))
    assert g.step == "SUMMARY" and g.m.finished


def test_grace_expired_last_voter_triggers_result():
    g = Fib(rounds=1)
    g.start()
    g.write_all()
    g.vote("a1", g.truth_id("a1"))
    g.vote("a2", g.truth_id("a2"))
    assert not g.sent("FIB_RESULT")
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_grace_expired("b1"))
    assert g.sent("FIB_RESULT")
    assert g.result("a1")["points"] == 2
    assert g.step == "SUMMARY"


def test_all_abandon_ends_session():
    g = Fib()
    g.start()
    for u in g.users:
        g.deliver(g.m.on_disconnect(u))
    for u in g.users:
        g.deliver(g.m.on_grace_expired(u))
    assert g.m.finished
    ends = g.sent("SESSION_END")
    assert ends and ends[-1][0].message["payload"]["reason"] == "ABANDONED"


def test_recipients():
    g = Fib()
    msg = server_message("STEP", {"step": "FIB_WRITE"})
    assert g.m.recipients(Outbound(Audience("all"), msg)) == {"a1", "a2", "b1"}
    assert g.m.recipients(Outbound(Audience("user", "b1"), msg)) == {"b1"}


# ======================================================================
# learning_report / replay_data
# ======================================================================

def _played(rounds=3):
    g = Fib(rounds=rounds)
    g.start()

    def vote_fn(g, u):
        return {"a1": g.truth_id(u), "a2": g.fake_id(u, "a1"), "b1": g.truth_id(u)}[u]

    for _ in range(rounds):
        g.play_round(vote_fn)
    return g


def test_learning_report():
    g = _played()
    rep = g.m.learning_report()
    assert set(rep) == {"a1", "a2", "b1"}
    json.dumps(rep, ensure_ascii=False)
    ra = rep["a1"]
    assert ra["mode"] == "fib" and ra["stars"] == 0
    assert ra["xp"] == 9 == g.m.final_xp()["a1"]
    assert ra["concepts"] == [] and ra["calibration"] == [] and ra["flags"] == []
    assert ra["counts"] == {"fog_hits": 3, "fib_fooled": 3}
    assert ra["fib"] == {"rounds": 3, "truth_hits": 3, "fooled": 3}
    r2 = rep["a2"]
    assert r2["xp"] == 0
    assert r2["counts"] == {"fog_hits": 0, "fib_fooled": 0}
    assert r2["fib"] == {"rounds": 3, "truth_hits": 0, "fooled": 0}
    rb = rep["b1"]
    assert rb["xp"] == 6 and rb["counts"]["fog_hits"] == 3 and rb["fib"]["fooled"] == 0


def test_replay_data():
    g = _played()
    rp = g.m.replay_data()
    json.dumps(rp, ensure_ascii=False)
    assert rp["mode"] == "fib"
    assert len(rp["rounds"]) == 3
    rounds_sent = g.msgs("a1", "FIB_ROUND")
    results = g.msgs("a1", "FIB_RESULT")
    for i, r in enumerate(rp["rounds"]):
        assert {"round", "point_id", "prompt", "correction", "options"} <= set(r)
        assert r["round"] == i + 1
        assert r["point_id"] == rounds_sent[i]["point_id"]
        assert r["prompt"] == rounds_sent[i]["prompt"]
        truths = [o for o in r["options"] if o["is_truth"]]
        assert len(truths) == 1
        assert truths[0]["text"].strip() == g.points[(rounds_sent[i]["concept_id"], r["point_id"])]["content"]
        got = sorted((o["text"].strip(), o["votes"]) for o in r["options"])
        want = sorted((o["text"].strip(), o["votes"]) for o in results[i]["options"])
        assert got == want
    assert not contains_key(rp, REVEALING_KEYS | {"mine", "my_vote"})
    for name in USERNAMES:
        assert not contains_value(rp, name)


def test_take_ai_requests_empty():
    g = Fib()
    g.start()
    assert not g.m.take_ai_requests()


# ======================================================================
# v11：AI 船長補位（interfaces §10）
# ======================================================================

from backend.game.fib import BOT_NAMES, alike, bluff_pool, disguise, match_style  # noqa: E402


def ai_requests(m):
    return [r for r in m.take_ai_requests() if r.kind == "fib_bluff"]


def _pool(truth, wrongs=None, seed=0):
    d = make_pack_dict()
    d["concepts"][0]["points"][0]["content"] = truth
    if wrongs is not None:
        d["concepts"][0]["misconceptions"] = [{"id": f"m{i}", "wrong": w, "correct": "對的說法", "why": "因為"} for i, w in enumerate(wrongs)]
    pack = Pack.model_validate(d)
    c = pack.concept("c1")
    return bluff_pool(c, c.points[0], random.Random(seed)), c.points[0]


def test_bluff_pool_number_twin_and_avoids_truth():
    pool, _ = _pool("地軸傾斜約 23.5 度")
    assert "地軸傾斜約 23.5 度" not in pool and len(pool) == len(set(pool))
    assert pool[0] == "地軸傾斜約 66.5 度"                               # 角度改成餘角：最常搞混的數字
    assert "錯誤一" in pool and "錯誤二" not in pool                    # 常見迷思；意思太像的兩句只留一句
    assert sum(1 for t in pool if alike(t, "地軸傾斜約 23.5 度")) == 1       # 和真話很像的最多一句


def test_bluff_pool_flips_cause_or_effect_but_never_both():
    truth = "陽光入射角越大（越直射），單位面積接收的能量越多，溫度越高"
    pool, _ = _pool(truth, wrongs=[])
    assert pool and all(not too_close(t, truth) or "越小" in t or "越少" in t for t in pool)
    # 條件那段換方向時括號一起換（不會出現「越小（越直射）」），結果那段整組一起換
    assert not any("越小（越直射）" in t or "越大（越斜射）" in t for t in pool)
    assert not any("越小" in t and "越少" in t for t in pool)            # 兩邊都換 → 又變成真話，不能用


def test_bluff_pool_swaps_contrast_pairs_consistently():
    pool, _ = _pool("北半球夏至時北極圈內永晝，冬至時北極圈內極夜", wrongs=[])
    flipped = [t for t in pool if "北極圈內" in t]
    assert flipped
    for t in flipped:                                                  # 不會出現兩邊都是「極夜」這種自相矛盾或又變回真話的句子
        assert not ("夏至" in t and t.index("夏至") < t.index("永晝") < t.index("冬至") < t.index("極夜"))
        assert t.count("永晝") <= 1 and t.count("極夜") <= 1


def test_bluff_pool_cleans_tells_and_matches_truth_style():
    truth = "高度角越大，單位面積接收的太陽能量越多"
    pool, point = _pool(truth, wrongs=["所以高度角越小，同一面積得到的陽光能量就越多。", "太陽一定永遠在正上方。"])
    assert all(not t.startswith("所以") and not t.endswith("。") for t in pool)   # 接續詞與句號會露餡
    assert pool.index("太陽一定永遠在正上方") > 0                         # 一看就假的字眼排後面
    assert disguise("高度角越小，同一面積得到的陽光能量越多", truth, point) > disguise("太陽一定永遠在正上方", truth, point)


def test_alike_and_match_style():
    assert alike("北半球冬至白天最長、夏至白天最短", "北半球夏至白天最短、冬至白天最長")   # 字一樣、只是順序不同
    assert not alike("地球離太陽比較近", "高度角越小陽光越強")
    assert match_style("「這是一句話。」", "真話沒有句號") == "這是一句話"
    assert match_style("這是一句話", "真話有句號。") == "這是一句話。"


def test_bots_fill_seats_write_and_vote_without_xp():
    g = Fib(teams={"A": ["a1"], "B": []}, ai_seats=3, team_size=2)
    g.start()
    bots = g.m.bots
    assert bots == list(BOT_NAMES[:3]) and g.m.humans == ["a1"]
    assert sorted(len(v) for v in g.m.teams.values()) == [2, 2]
    assert g.msgs("a1", "GAME_START")[0]["bots"] == bots
    assert len(ai_requests(g.m)) == 1
    g.act("a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    assert g.step == "FIB_VOTE"                                        # AI 船長已經寫好，不用等
    opts = g.options("a1")["options"]
    assert len(opts) >= 3
    theirs = next(o for o in opts if not o["mine"])
    g.act("a1", "FIB_VOTE", {"round": 1, "option_id": theirs["option_id"]})
    res = g.msgs("a1", "FIB_RESULT")[-1]
    assert sum(o["votes"] for o in res["options"]) == 4
    assert all(set(o["ai_authors"]) <= set(bots) for o in res["options"])
    assert all(ob.message["type"] != "AI_STATUS" for ob, _ in g.log)
    assert set(g.m.final_xp()) == {"a1"} and set(g.m.learning_report()) == {"a1"}
    assert all(rec <= {"a1"} for _, rec in g.log)


def test_ai_bluffs_replace_fallback_before_vote_and_late_results_ignored():
    g = Fib(teams={"A": ["a1", "a2"], "B": []}, ai_seats=2, team_size=2)
    g.start()
    req = ai_requests(g.m)[0]
    assert req.data["count"] == 4 and req.data["point"]["content"] == g.truth_text()   # 多寫 2 句再挑
    assert g.m.on_ai_result(req.request_id, {"bluffs": ["海盜說月亮是起司做的", "海盜說星星是船燈"]}) == []
    g.act("a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    g.act("a2", "FIB_WRITE", {"round": 1, "text": FAKES["a2"]})
    texts = {o["text"] for o in g.options("a1")["options"]}
    assert {"海盜說月亮是起司做的", "海盜說星星是船燈"} <= texts
    # 下一輪：AI 的結果在押注開始後才回來 → 沿用備用吹牛
    for u in ("a1", "a2"):
        mine = next(o for o in g.options(u)["options"] if not o["mine"])
        g.act(u, "FIB_VOTE", {"round": 1, "option_id": mine["option_id"]})
    req2 = ai_requests(g.m)[0]
    g.act("a1", "FIB_WRITE", {"round": 2, "text": FAKES["a1"]})
    g.act("a2", "FIB_WRITE", {"round": 2, "text": FAKES["a2"]})
    assert g.m.on_ai_result(req2.request_id, {"bluffs": ["太晚的吹牛"]}) == []
    assert "太晚的吹牛" not in {o["text"] for o in g.options("a1")["options"]}


def test_ai_failure_or_bad_bluffs_are_silent():
    g = Fib(teams={"A": ["a1"], "B": []}, ai_seats=1, team_size=1)
    g.start()
    req = ai_requests(g.m)[0]
    truth = g.truth_text()
    assert g.m.on_ai_result(req.request_id, {"bluffs": [truth]}) == []          # 和真話一樣 → 不採用，也不通知
    g.act("a1", "FIB_WRITE", {"round": 1, "text": FAKES["a1"]})
    opts = g.options("a1")["options"]
    assert sum(1 for o in opts if o["text"] == truth) == 1
    assert all(ob.message["type"] != "AI_STATUS" for ob, _ in g.log)


def test_bot_names_avoid_real_players():
    g = Fib(teams={"A": [BOT_NAMES[0]], "B": []}, ai_seats=1, team_size=1)
    assert g.m.bots == [BOT_NAMES[1]]


def test_ai_bluffs_drop_alike_and_tells_and_pick_most_convincing():
    g = Fib(teams={"A": ["a1"], "B": []}, ai_seats=2, team_size=2)
    g.start()
    req = ai_requests(g.m)[0]
    truth = g.truth_text()
    bluffs = ["所以海盜說月亮是起司做的。", "海盜說月亮是起司做成的", "海盜一定永遠都說星星是船燈", truth[:-1] + "相反"]
    assert g.m.on_ai_result(req.request_id, {"bluffs": bluffs}) == []
    texts = {g.m.fakes[b] for b in g.m.bots}
    assert "海盜說月亮是起司做的" + ("。" if truth.endswith("。") else "") in texts or "海盜說月亮是起司做的" in texts
    assert "海盜說月亮是起司做成的" not in texts                         # 和前一句意思一樣 → 不用
    assert not any(t.startswith("所以") for t in texts)


def test_fake_endings_match_truth_so_punctuation_is_no_tell():
    g = Fib(teams={"A": ["a1", "a2"], "B": []})
    g.start()
    truth = g.truth_text()
    g.act("a1", "FIB_WRITE", {"round": 1, "text": "這是一段很長的假說法。"})
    g.act("a2", "FIB_WRITE", {"round": 1, "text": "這是另一段假的說法"})
    ends = {o["text"][-1] == "。" for o in g.options("a1")["options"]}
    assert ends == {truth.endswith("。")}
