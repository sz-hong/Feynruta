"""interfaces §6.3（學徒自動動作）、§4.5、§4.7（大廳 ai_fill）；game-rules v8 §3.3。

補位學徒：句子一定正確、不計分；會送出一次挑戰（why 卡、不插旗），並立即回答針對自己句子的問題。
"""
from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.game.machine import Audience, Outbound
from backend.tests.test_machine import other
from backend.tests.test_machine_ai import AIGame
from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, Step, server_message

APP = "AI學徒A"
TEAMS_APP = {"A": ["a1", APP], "B": ["b1", "b2"]}  # A 隊 1 真人 + 1 學徒


def mk(pack, teams=TEAMS_APP, apprentices=(APP,), judge="manual", **kw):
    return AIGame(pack, teams, judge=judge, apprentices=apprentices, **kw)


def apprentice_stones(g, app=APP):
    """學徒所在隊的真人視角中，作者為學徒的石頭。"""
    T = g.team_of[app]
    human = next(u for u in g.teams[T] if u in g.users)
    return [s for s in g.view(human)[T] if s.get("author") == app]


def questions_from(g, team):
    return [q for q in g.questions().values() if q.get("from_team") == team]


# ======================================================================
# membership, actors, recipients
# ======================================================================

def test_humans_and_assignment(pack):
    g = mk(pack)
    assert sorted(g.m.humans) == ["a1", "b1", "b2"]
    assert APP in g.m.members
    g.start()
    a1_pts = g.assigned("a1")
    assert 0 < len(a1_pts) < len(g.concept().points)
    for ob, rec in g.log:
        assert APP not in rec
    assert not g.inbox.get(APP)


def test_recipients_exclude_apprentice(pack):
    g = mk(pack)
    msg = server_message("CHAT", {"from": "a1", "text": "x"})
    assert g.m.recipients(Outbound(Audience("all"), msg)) == {"a1", "b1", "b2"}
    assert g.m.recipients(Outbound(Audience("team", "A"), msg)) == {"a1"}
    assert g.m.recipients(Outbound(Audience("user", APP), msg)) == set()


def test_apprentice_never_in_actors(pack):
    g = mk(pack).play(verdict_fn=lambda u, pid: "wrong")
    for ob, _ in g.sent("STEP"):
        assert APP not in ob.message["payload"].get("actors", [])
    assert g.m.finished


def test_final_xp_and_report_humans_only(pack):
    g = mk(pack).play()
    assert set(g.m.final_xp()) == {"a1", "b1", "b2"}
    assert set(g.m.learning_report()) == {"a1", "b1", "b2"}


def test_game_start_teams_include_apprentice(pack):
    g = mk(pack)
    g.start()
    gs = g.msgs("a1", "GAME_START")[-1]["payload"]
    assert APP in gs["teams"]["A"]


# ======================================================================
# automatic actions
# ======================================================================

def test_bet_only_humans_needed(pack):
    g = mk(pack)
    g.start()
    g.do_bet()
    assert g.step == Step.EXPLAIN


def test_apprentice_auto_stones(pack):
    g = mk(pack)
    g.start()
    a1_pts = set(g.assigned("a1"))
    g.do_bet()
    g.do_explain()  # 只有真人送出
    assert g.step == Step.CHALLENGE
    mine = apprentice_stones(g)
    app_pts = [p for p in g.concept().points if p.point_id not in a1_pts]
    texts = [s["text"] for s in mine if not s["chain"]]
    assert sorted(texts) == sorted(p.content[:80] for p in app_pts)
    assert sum(1 for s in mine if s["chain"]) == 1
    b_view_ids = {s["stone_id"] for s in g.view("b1")["A"]}
    assert {s["stone_id"] for s in mine} <= b_view_ids
    for s in g.view("b1")["A"]:
        assert not s.get("author")


def test_apprentice_stone_truncated_to_80(pack_dict):
    from backend.packs.schema import Pack
    for p in pack_dict["concepts"][0]["points"]:
        p["content"] = "長" * 120 + p["point_id"]
    g = mk(Pack.model_validate(pack_dict))
    g.start()
    g.do_bet()
    g.do_explain()
    non_chain = [s for s in apprentice_stones(g) if not s["chain"]]
    assert non_chain
    for s in non_chain:
        assert len(s["text"]) == 80


def test_apprentice_challenges_first_human_stone_with_why(pack):
    g = mk(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    qs = questions_from(g, "A")
    assert len(qs) == 1, "學徒在進入 CHALLENGE 時送出一次挑戰"
    q = qs[0]
    assert q["card"] == "why"
    order = [s["stone_id"] for s in g.view("b1")["B"]]
    authors = {s["stone_id"]: s.get("author") for u in ("b1", "b2") for s in g.view(u)["B"] if s.get("author")}
    chain = {s["stone_id"]: s["chain"] for s in g.view("b1")["B"]}
    expected = next(sid for sid in order if not chain[sid] and authors.get(sid) in ("b1", "b2"))
    assert q["target_stone_id"] == expected
    # 學徒不插旗：揭曉時沒有任何石頭被插旗
    g.do_challenge()
    g.do_mark()
    assert all(v["flag_count"] == 0 for v in g.verdicts().values())


def test_apprentice_challenge_targets_human_not_apprentice(pack):
    teams = {"A": ["a1", "AI學徒A"], "B": ["b1", "AI學徒B"]}
    g = mk(pack, teams=teams, apprentices=("AI學徒A", "AI學徒B"))
    g.start()
    g.do_bet()
    g.do_explain()
    for T, human in (("A", "b1"), ("B", "a1")):
        from_t = questions_from(g, T)
        assert len(from_t) == 1
        own_view = g.view(human)[other(T)]
        expected = next(s["stone_id"] for s in own_view if not s["chain"] and s.get("author") == human)
        assert from_t[0]["target_stone_id"] == expected
        assert from_t[0]["card"] == "why"


def test_question_answered_by_apprentice_immediately(pack):
    g = mk(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    target = next(s for s in apprentice_stones(g) if not s["chain"])["stone_id"]
    r, outs = g.act("b1", "CHALLENGE", g.challenge_payload("b1", target))
    qid = r["question_id"]
    ans = [ob for ob in outs if ob.message["type"] == "ANSWER_POSTED"]
    assert ans and ans[-1].message["payload"]["question_id"] == qid
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "ANSWER", {"question_id": qid, "text": "我也想答"})


def test_challenge_completes_with_apprentice_question_answered(pack):
    g = mk(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    for u in g.users:
        g.act(u, "CHALLENGE", g.challenge_payload(u))
    assert g.step == Step.CHALLENGE        # 學徒與真人的問題都還沒被回答
    g.answer_all()
    assert g.step == Step.MARK


def test_full_game_apprentice_verdicts_ok(pack):
    g = mk(pack).play()
    assert g.m.finished
    v = g.verdicts()
    for s in apprentice_stones(g):
        assert v[s["stone_id"]]["verdict"] == "ok"


def test_apprentice_in_ai_mode(pack):
    g = mk(pack, judge="ai")
    g.start()
    g.do_bet()
    g.do_explain()
    r = g.req("verify_bridge")
    ids = {s["stone_id"] for s in r.data["stones"]}
    # spec §6.3-5：verify_bridge 的 stones 只含真人的石頭
    assert ids.isdisjoint({s["stone_id"] for s in apprentice_stones(g)})
    human_ids = {s["stone_id"] for u in g.users for s in g.own_stones(u)}
    assert ids == human_ids
    # 學徒的問題不送 judge_question
    assert g.reqs("judge_question") == []
    g.resolve_bridge()
    g.do_challenge()
    assert len(g.reqs("judge_question")) == len(g.users)
    assert g.step == Step.SUMMARY
    for s in apprentice_stones(g):
        assert g.verdicts()[s["stone_id"]]["verdict"] == "ok"


# ======================================================================
# scoring
# ======================================================================

def test_brightness_max_humans_only(pack):
    g = mk(pack).play()
    a1_n = len(g.assigned("a1"))
    sc = g.score_for("a1")
    assert sc["max"] == 3 * (a1_n + 3) + 3
    assert sc["brightness"] == sc["max"] and sc["stars"] == 3


def test_apprentice_stones_not_counted(pack):
    """真人全部講錯且不修復 → 亮度 0；學徒的 ✔ 不帶飛。"""
    g = mk(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    g.do_challenge()
    g.do_mark(lambda u, pid: "wrong")
    assert g.step == Step.REPAIR
    g.act("a1", "ADVANCE")
    assert g.step == Step.SUMMARY
    assert g.score_for("a1")["brightness"] == 0


def test_flag_on_apprentice_ok_stone_scores_minus_one(pack):
    base = mk(pack).play()
    flagged = mk(pack)

    def flag(u):
        if u == "b1":
            return next(s for s in apprentice_stones(flagged) if not s["chain"])["stone_id"]
        return None
    flagged.play(flag_fn=flag)
    xb, xf = base.m.final_xp(), flagged.m.final_xp()
    assert xf["b1"] == xb["b1"] - 1
    assert xf["a1"] == xb["a1"] and xf["b2"] == xb["b2"]
    # v8：紅旗不影響亮度
    assert flagged.score_for("a1")["brightness"] == base.score_for("a1")["brightness"]


def test_apprentice_not_in_repair(pack):
    g = mk(pack)
    g.start()
    g.do_bet()
    g.do_explain()
    g.do_challenge()
    g.do_mark(lambda u, pid: "wrong")
    assert g.step == Step.REPAIR
    assert APP not in g.repair_actors()
    assert not any(ob.audience.key == APP for ob, _ in g.sent("REPAIR_TODO"))
    g.do_repair()
    assert g.step == Step.SUMMARY


# ======================================================================
# abandonment
# ======================================================================

def test_abandoned_only_when_all_humans_gone(pack):
    teams = {"A": ["a1", "AI學徒A"], "B": ["b1", "AI學徒B"]}
    g = mk(pack, teams=teams, apprentices=("AI學徒A", "AI學徒B"))
    g.start()
    g.deliver(g.m.on_disconnect("a1"))
    g.deliver(g.m.on_grace_expired("a1"))
    assert not g.m.finished and not g.m.paused
    assert not g.sent("SESSION_END")
    g.deliver(g.m.on_disconnect("b1"))
    g.deliver(g.m.on_grace_expired("b1"))
    assert g.m.finished
    assert g.sent("SESSION_END")[-1][0].message["payload"]["reason"] == "ABANDONED"


# ======================================================================
# lobby ai_fill (§4.7)
# ======================================================================

lobby_mod = pytest.importorskip("backend.game.lobby")


@pytest.fixture
def lobby(packs):
    codes = (f"R{i:03d}" for i in itertools.count(1))
    return lobby_mod.Lobby(packs, code_factory=lambda: next(codes))


def create(lobby, user, team_size=1, ai_fill=False):
    return lobby.create_room(user, CreateRoomPayload(pack_id="test-pack", concept_ids=["c1"], team_size=team_size,
                                                     ai_fill=ai_fill))


def join(lobby, user, code, team):
    return lobby.join_room(user, JoinRoomPayload(code=code, team=team))


def last_status(outs):
    sts = [ob.message["payload"] for ob in outs if ob.message["type"] == "LOBBY_STATUS"]
    assert sts
    return sts[-1]


def err(code, fn, *args):
    with pytest.raises(ProtocolError) as ei:
        fn(*args)
    assert ei.value.code == code


def test_ai_fill_slots_need_human_on_both_teams(lobby):
    room, outs = create(lobby, "alice", team_size=2, ai_fill=True)
    assert room.ai_fill is True
    st = last_status(outs)
    assert st["missing"] == 3 and st["ai_fill_slots"] == 0 and st["can_start"] is False
    err(ErrorCode.NOT_READY, lobby.start_game, "alice")
    _, outs = join(lobby, "bob", room.code, "B")
    st = last_status(outs)
    assert st["missing"] == 2 and st["ai_fill_slots"] == 2 and st["can_start"] is True


def test_ai_fill_start_creates_apprentices(lobby):
    room, _ = create(lobby, "alice", team_size=2, ai_fill=True)
    join(lobby, "bob", room.code, "B")
    outs = lobby.start_game("alice")
    assert room.status == "PLAYING"
    assert sorted(room.apprentices) == ["AI學徒A", "AI學徒B"]
    assert room.teams == {"A": ["alice", "AI學徒A"], "B": ["bob", "AI學徒B"]}
    assert sorted(room.game.humans) == ["alice", "bob"]
    for ob in outs:
        rec = lobby.recipients(room, ob)
        assert not any(u.startswith("AI學徒") for u in rec)
        if ob.message["type"] == "GAME_START":
            assert rec == {"alice", "bob"}


def test_ai_fill_one_side_partial(lobby):
    room, _ = create(lobby, "alice", team_size=2, ai_fill=True)
    join(lobby, "bob", room.code, "B")
    _, outs = join(lobby, "carol", room.code, "A")
    st = last_status(outs)
    assert st["missing"] == 1 and st["ai_fill_slots"] == 1 and st["can_start"] is True
    lobby.start_game("alice")
    assert room.apprentices == ["AI學徒B"]
    assert room.teams["B"] == ["bob", "AI學徒B"]
    assert room.teams["A"] == ["alice", "carol"]


def test_ai_fill_1v1_no_opponent_not_ready(lobby):
    room, outs = create(lobby, "alice", team_size=1, ai_fill=True)
    st = last_status(outs)
    assert st["missing"] == 1 and st["ai_fill_slots"] == 0 and st["can_start"] is False
    err(ErrorCode.NOT_READY, lobby.start_game, "alice")
    assert room.status == "LOBBY"


def test_no_ai_fill_slots_zero(lobby):
    room, outs = create(lobby, "alice", team_size=2, ai_fill=False)
    assert room.ai_fill is False
    _, outs = join(lobby, "bob", room.code, "B")
    st = last_status(outs)
    assert st["ai_fill_slots"] == 0 and st["can_start"] is False
    err(ErrorCode.NOT_READY, lobby.start_game, "alice")


def test_ai_fill_full_room_no_apprentices(lobby):
    room, _ = create(lobby, "alice", team_size=1, ai_fill=True)
    _, outs = join(lobby, "bob", room.code, "B")
    st = last_status(outs)
    assert st["missing"] == 0 and st["ai_fill_slots"] == 0 and st["can_start"] is True
    lobby.start_game("alice")
    assert list(room.apprentices) == []
    assert room.teams == {"A": ["alice"], "B": ["bob"]}


@pytest.fixture
def client(tmp_path, packs_dir):
    from backend import main
    app = main.create_app(Settings(db_path=str(tmp_path / "ap.db"), packs_dir=str(packs_dir)))
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("name", ["AI學徒A", "AI學徒", "AI學徒B2", "AI學徒xyz"])
def test_register_reserved_apprentice_names(client, name):
    r = client.post("/auth/register", json={"username": name, "password": "password123"})
    assert r.status_code == 409 and r.json()["code"] == "USERNAME_TAKEN"


def test_register_name_containing_but_not_starting(client):
    r = client.post("/auth/register", json={"username": "我是AI學徒", "password": "password123"})
    assert r.status_code == 201
