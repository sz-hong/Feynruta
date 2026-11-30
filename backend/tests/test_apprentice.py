"""interfaces §4.5（AI 學徒補位）、§4.7（大廳 ai_fill）；game-rules §5.10。"""
from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.game.machine import Audience, Outbound
from backend.game.scoring import brightness_max
from backend.tests.test_machine import Q_TEXT, other
from backend.tests.test_machine_ai import AIGame
from shared.protocol import CreateRoomPayload, ErrorCode, JoinRoomPayload, ProtocolError, Step, server_message

APP = "AI學徒A"
TEAMS_APP = {"A": ["a1", APP], "B": ["b1", "b2"]}  # A 隊 1 真人 + 1 學徒


def mk(pack, teams=TEAMS_APP, apprentices=(APP,), judge="manual", concept_ids=None):
    return AIGame(pack, teams, concept_ids=concept_ids, judge=judge, apprentices=apprentices)


def questions(g):
    return {ob.message["payload"]["question_id"]: ob.message["payload"] for ob, _ in g.sent("QUESTION_POSTED")}


def answered(g):
    return {ob.message["payload"]["question_id"] for ob, _ in g.sent("ANSWER_POSTED")}


def stone_team(g, sid):
    u = g.users[0]
    for T, stones in g.view(u).items():
        if any(s["stone_id"] == sid for s in stones):
            return T
    raise AssertionError(sid)


def do_qa_app(g):
    """真人提問（必問＋每人自選），再由真人回答所有尚未回答的問題。"""
    assert g.step == Step.QA
    for T in ("A", "B"):
        askers = [u for u in g.teams[other(T)] if u in g.active]
        stones = g.view(askers[0])[T]
        target = next(s for s in stones if not s["chain"])["stone_id"]
        g.act(askers[0], "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "must", "text": Q_TEXT})
        for o in askers:
            g.act(o, "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "example", "text": Q_TEXT})
    for qid, q in questions(g).items():
        if qid in answered(g) or g.step != Step.QA:
            continue
        T = stone_team(g, q["target_stone_id"])
        answerer = next(u for u in g.teams[T] if u in g.active)
        g.act(answerer, "ANSWER", {"question_id": qid, "text": "答案是這樣的"})


def mark_humans(g, verdict="ok"):
    assert g.step == Step.MARK
    for u in g.users:
        g.act(u, "SELF_MARK", g.mark_payload(u, lambda u, s: verdict))


def flags_no_fog(g, final, opp_fn=None):
    """插旗但不插迷霧（避免迷霧紅旗的 +1 影響亮度比較）。"""
    step = Step.DISCUSS if final else Step.FLAG
    assert g.step == step
    for u in g.users:
        if g.step != step:
            break
        g.act(u, "PLACE_FLAGS", {"concept_id": g.cid, "final": final,
                                 "opponent_stone_id": opp_fn(u) if opp_fn else None,
                                 "fog_sentence_id": None, "fog_reason": None})


def play_concept_app(g, verdict="ok", opp_fn=None, fog=True):
    g.do_bet("pre")
    g.do_explain()
    do_qa_app(g)
    g.do_bet("post")
    if fog:
        g.do_flag(opp_fn)
        g.do_discuss(opp_fn)
    else:
        flags_no_fog(g, False, opp_fn)
        flags_no_fog(g, True, opp_fn)
    mark_humans(g, verdict)


def play_all_app(g, verdict="ok", opp_fn=None, fog=True):
    g.start()
    while g.step == Step.BET:
        play_concept_app(g, verdict, opp_fn, fog)
    g.do_interleave()
    g.do_repair()
    assert g.step == Step.SUMMARY


def apprentice_stones(g):
    """A 隊視角中作者為學徒的石頭。"""
    return [s for s in g.view("a1")["A"] if s.get("author") == APP]


# ======================================================================
# membership, actors, recipients
# ======================================================================

def test_humans_and_assignment(pack):
    g = mk(pack)
    assert sorted(g.m.humans) == ["a1", "b1", "b2"]
    g.start()
    # a1 只分到一部分重點（學徒也分到）
    a1_pts = g.assigned("a1")
    assert 0 < len(a1_pts) < len(g.concept().points)
    # 沒有任何訊息送給學徒
    for ob, rec in g.log:
        assert APP not in rec
    assert APP not in g.inbox or not g.inbox[APP]


def test_recipients_exclude_apprentice(pack):
    g = mk(pack)
    msg = server_message("CHAT", {"from": "a1", "text": "x"})
    assert g.m.recipients(Outbound(Audience("all"), msg)) == {"a1", "b1", "b2"}
    assert g.m.recipients(Outbound(Audience("team", "A"), msg)) == {"a1"}
    assert g.m.recipients(Outbound(Audience("user", APP), msg)) == set()


def test_apprentice_never_in_actors(pack):
    g = mk(pack, concept_ids=["c1", "c2"])
    play_all_app(g)
    for ob, _ in g.sent("STEP"):
        assert APP not in ob.message["payload"].get("actors", [])
    assert g.m.finished


def test_final_xp_humans_only(pack):
    g = mk(pack)
    play_all_app(g)
    assert set(g.m.final_xp()) == {"a1", "b1", "b2"}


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
    g.do_bet("pre")
    assert g.step == Step.EXPLAIN


def test_apprentice_auto_stones(pack):
    g = mk(pack)
    g.start()
    a1_pts = set(g.assigned("a1"))
    g.do_bet("pre")
    g.do_explain()  # 只有真人送出
    assert g.step == Step.QA
    mine = apprentice_stones(g)
    app_pts = [p for p in g.concept().points if p.point_id not in a1_pts]
    texts = [s["text"] for s in mine if not s["chain"]]
    assert sorted(texts) == sorted(p.content[:80] for p in app_pts)
    assert sum(1 for s in mine if s["chain"]) == 1
    # 對手隊看到學徒的石頭但無作者
    b_view_ids = {s["stone_id"] for s in g.view("b1")["A"]}
    assert {s["stone_id"] for s in mine} <= b_view_ids
    for s in g.view("b1")["A"]:
        assert not s.get("author")


def test_apprentice_stone_truncated_to_80(pack_dict):
    from backend.packs.schema import Pack
    for p in pack_dict["concepts"][0]["points"]:
        p["content"] = "長" * 120 + p["point_id"]
    pk = Pack.model_validate(pack_dict)
    g = mk(pk)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    for s in apprentice_stones(g):
        if not s["chain"]:
            assert len(s["text"]) == 80


def test_apprentice_asks_rephrase_on_first_human_stone(pack):
    g = mk(pack)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    qs = [q for q in questions(g).values() if q.get("from_team") == "A"]
    assert len(qs) == 1, "學徒在進入 QA 時提出一題自選題"
    q = qs[0]
    assert q["card"] == "rephrase"
    # spec（更新）: 向對方隊「真人」的第一顆非因果鏈石頭提問
    b_order = [s["stone_id"] for s in g.view("b1")["B"]]
    authors = {s["stone_id"]: s.get("author") for s in g.view("b1")["B"]}
    authors.update({s["stone_id"]: s.get("author") for s in g.view("b2")["B"]})
    chain = {s["stone_id"]: s["chain"] for s in g.view("b1")["B"]}
    expected = next(sid for sid in b_order if not chain[sid] and authors[sid] in ("b1", "b2"))
    assert q["target_stone_id"] == expected
    # 不使用必問：a1 仍可提出必問
    target = next(s for s in g.view("a1")["B"] if not s["chain"])["stone_id"]
    g.act("a1", "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "must", "text": Q_TEXT})


def test_apprentice_asks_human_stone_not_apprentice_stone(pack):
    """對方隊也有學徒（其石頭先送出、排在前面）時，仍問真人的石頭。"""
    teams = {"A": ["a1", "AI學徒A"], "B": ["b1", "AI學徒B"]}
    g = mk(pack, teams=teams, apprentices=("AI學徒A", "AI學徒B"))
    g.start()
    g.do_bet("pre")
    g.do_explain()
    qs = questions(g)
    for T, human in (("A", "b1"), ("B", "a1")):
        from_t = [q for q in qs.values() if q.get("from_team") == T]
        assert len(from_t) == 1
        target_team = other(T)
        own_view = g.view(human)[target_team]
        expected = next(s["stone_id"] for s in own_view if not s["chain"] and s.get("author") == human)
        assert from_t[0]["target_stone_id"] == expected
        assert from_t[0]["card"] == "rephrase"


def test_question_answered_by_apprentice_immediately(pack):
    g = mk(pack)
    g.start()
    g.do_bet("pre")
    g.do_explain()
    target = next(s for s in apprentice_stones(g) if not s["chain"])["stone_id"]
    r, outs = g.act("b1", "ASK", {"concept_id": g.cid, "target_stone_id": target, "card": "must", "text": Q_TEXT})
    qid = r["question_id"]
    ans = [ob for ob in outs if ob.message["type"] == "ANSWER_POSTED"]
    assert ans and ans[-1].message["payload"]["question_id"] == qid
    g.err(ErrorCode.ALREADY_SUBMITTED, "a1", "ANSWER", {"question_id": qid, "text": "我也想答"})


def test_full_game_with_apprentice(pack):
    g = mk(pack, concept_ids=["c1", "c2"])
    play_all_app(g)
    assert g.m.finished
    # 學徒的石頭自評為 ok
    reveals = {}
    for ob, _ in g.sent("REVEAL"):
        for v in ob.message["payload"].get("verdicts", []):
            reveals[v["stone_id"]] = v
    # 只檢查最後一個概念（view 為最新的 STONES_REVEALED）
    for s in apprentice_stones(g):
        assert reveals[s["stone_id"]]["verdict"] == "ok"


def test_apprentice_in_ai_mode(pack):
    g = mk(pack, judge="ai")
    g.start()
    g.do_bet("pre")
    g.do_explain()
    r = g.req("verify_bridge")
    ids = {s["stone_id"] for s in r.data["stones"]}
    assert {s["stone_id"] for s in apprentice_stones(g)} <= ids


# ======================================================================
# scoring
# ======================================================================

def test_brightness_max_humans_only(pack):
    g = mk(pack)
    play_all_app(g)
    n = len(g.concept("c1").points)
    a1_n = len(g.assigned("a1", "c1"))
    sc = g.score_for("a1")
    assert sc["max"] == brightness_max([a1_n, n], 3)
    assert sc["brightness"] == sc["max"]
    assert sc["stars"] == 3


def test_apprentice_stones_not_counted(pack):
    """真人全部講錯且不修復 → 亮度 0；學徒的 ✔ 不帶飛。"""
    g = mk(pack)
    g.start()
    play_concept_app(g, verdict="wrong", fog=False)
    assert g.step == Step.INTERLEAVE
    g.act("a1", "ADVANCE")
    assert g.step == Step.REPAIR
    g.act("a1", "ADVANCE")
    assert g.step == Step.SUMMARY
    assert g.score_for("a1")["brightness"] == 0


def test_flag_on_apprentice_ok_stone_scores_minus_one(pack):
    base = mk(pack)
    play_all_app(base, fog=False)
    flagged = mk(pack)

    def opp(u):
        if u == "b1":
            return next(s for s in apprentice_stones(flagged) if not s["chain"])["stone_id"]
        return None
    play_all_app(flagged, opp_fn=opp, fog=False)
    assert base.score_for("a1")["brightness"] == base.score_for("a1")["max"]
    assert flagged.score_for("a1")["brightness"] == base.score_for("a1")["brightness"] - 1
    xb, xf = base.m.final_xp(), flagged.m.final_xp()
    assert xf["b1"] == xb["b1"] - 1
    assert xf["a1"] == xb["a1"] and xf["b2"] == xb["b2"]


def test_apprentice_not_in_repair_or_interleave(pack):
    g = mk(pack)
    g.start()
    play_concept_app(g)
    assert g.step == Step.INTERLEAVE
    assert not any(ob.audience.key == APP for ob, _ in g.sent("INTERLEAVE_ITEM"))
    g.do_interleave()
    assert g.step == Step.REPAIR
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
