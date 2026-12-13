"""島嶼探險（specs/expedition.md）：島的產生、題目、狀態機、存檔與學習紀錄。"""
from __future__ import annotations

import math
import random
from pathlib import Path

import pytest

from backend.game.base import ALL
from backend.game.expedition import ExpeditionGame, build_world
from backend.game.expedition.game import BOSS_MAX_ROUNDS, START_HP, Player, level_for
from backend.game.expedition.questions import auto_quiz, chain_steps, grade, make_question
from backend.packs.loader import load_packs
from backend.packs.schema import QuizItem
from shared.protocol import ErrorCode, ProtocolError, parse_client_message

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def seasons():
    return load_packs(str(ROOT / "content" / "packs"))["jh-science-seasons"]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 1.0
        return self.t


def new_game(pack, judge="manual", users=("alice",)):
    g = ExpeditionGame(pack, users[0], judge=judge, rng=random.Random(7), clock=Clock())
    for u in users:
        g.add_player(u)
    return g


def send(g, user, t, payload):
    m = parse_client_message({"type": t, "payload": payload})
    return g.handle(user, t, m.payload)


def goto(g, user, eid):
    e = g.world.encounters[eid]
    send(g, user, "EXP_MOVE", {"x": e.x, "z": e.z + 1, "heading": 0})


def right_answer(cur):
    key, qt = cur["key"], cur["qtype"]
    if qt in ("quiz", "scenario"):
        return key["answer"]
    if qt == "fog":
        return {"sentence_id": key["error_id"], "choice": key["correct_choice"]}
    if qt == "chain":
        return key["order"]
    return key["answer_card"]["content"]          # 講給村民聽：自動比對會判 ok


def partial_answer(cur):
    """只講到重點名稱（自動比對判 partial）。"""
    return f"這個和{cur['key']['answer_card']['name']}有關係"


def wrong_answer(cur):
    key, qt = cur["key"], cur["qtype"]
    if qt in ("quiz", "scenario"):
        return (key["answer"] + 1) % 2
    if qt == "fog":
        return {"sentence_id": "nope", "choice": None}
    if qt == "chain":
        return list(reversed(key["order"]))
    return "不知道"


def play(g, user, eid, level=2, correct=True, verdict=None):
    """走過去、開始遭遇、作答（talk 沒有 AI 時自動比對）。回傳 result。"""
    goto(g, user, eid)
    send(g, user, "EXP_INTERACT", {"encounter_id": eid})
    cur = g.players[user].current
    ans = right_answer(cur) if correct else wrong_answer(cur)
    if verdict and cur["qtype"] == "talk":           # 指定講給村民聽的結果：給一句會被判成那樣的話
        ans = {"ok": right_answer, "partial": partial_answer, "wrong": wrong_answer}[verdict](cur)
    data, _ = send(g, user, "EXP_ANSWER", {"encounter_id": eid, "level": level, "answer": ans})
    return data["result"]


def types(out):
    return [o.message["type"] for o in out]


# ======================================================================
# 島的產生
# ======================================================================

def test_world_is_deterministic_per_pack(seasons):
    a, b = build_world(seasons), build_world(seasons)
    assert [e.public() for e in a.encounters.values()] == [e.public() for e in b.encounters.values()]


def test_one_zone_per_concept_and_a_summit(seasons):
    w = build_world(seasons)
    assert [z.concept_id for z in w.zones] == [c.concept_id for c in seasons.concepts]
    assert all(z.south - z.north == 26 for z in w.zones)
    assert w.encounters["summit-boss"].zone == -1
    assert w.encounters["summit-boss"].ref["hp"] == 4
    assert w.summit_north < w.zones[-1].north


def test_each_zone_has_6_to_8_encounters_a_boss_and_the_scholar_in_zone_one(seasons):
    w = build_world(seasons)
    for z in w.zones:
        enc = [e for e in w.zone_encounters(z.index) if e.kind != "scholar"]
        assert 6 <= len(enc) <= 8
        assert {e.kind for e in enc} >= {"villager", "monster", "flower"}
        assert f"z{z.index}-boss" in w.encounters
    assert w.encounters["scholar"].zone == 0


def test_encounters_stay_inside_their_zone_and_apart(seasons):
    w = build_world(seasons)
    for z in w.zones:
        pts = [(e.x, e.z) for e in w.zone_encounters(z.index)]
        for e in w.zone_encounters(z.index):
            assert z.north < e.z < z.south and abs(e.x) <= 22
        for i, a in enumerate(pts):
            for b in pts[i + 1:]:
                assert math.hypot(a[0] - b[0], a[1] - b[1]) >= 7 - 1e-6


def test_test_pack_without_new_fields_still_builds(pack):
    w = build_world(pack)
    assert w.zones and all(6 <= len([e for e in w.zone_encounters(z.index) if e.kind != "scholar"]) <= 8 for z in w.zones)


# ======================================================================
# 主題包與題目
# ======================================================================

def test_quiz_schema_checks_answer_range():
    with pytest.raises(ValueError):
        QuizItem(quiz_id="x", prompt="?", choices=["a", "b"], answer=2)


def test_auto_quiz_adds_true_points_and_false_misconceptions(seasons):
    c = seasons.concepts[0]
    q = {x["quiz_id"]: x for x in auto_quiz(c)}
    assert q["auto-p1"]["answer"] == 0 and q["auto-m1"]["answer"] == 1
    assert "q1" in q   # 主題包自己寫的題目優先保留


def test_chain_steps_prefers_causal_steps_and_falls_back_to_chain(seasons, pack):
    assert chain_steps(seasons.concepts[0])[0].startswith("地球自轉軸")
    assert len(chain_steps(pack.concepts[0])) >= 3        # 測試主題包：p1→p2→p3


def test_grading_closed_questions(seasons):
    rng = random.Random(1)
    c = seasons.concepts[0]
    _, fog = make_question(seasons, "fog", c.concept_id, {}, 0, rng)
    assert grade("fog", fog, {"sentence_id": fog["error_id"], "choice": fog["correct_choice"]})[0] == "ok"
    assert grade("fog", fog, {"sentence_id": fog["error_id"], "choice": (fog["correct_choice"] + 1) % 3})[0] == "partial"
    assert grade("fog", fog, {"sentence_id": "s9", "choice": None})[0] == "wrong"
    _, ch = make_question(seasons, "chain", c.concept_id, {}, 0, rng)
    order = ch["order"]
    assert grade("chain", ch, order)[0] == "ok"
    half = order[:3] + list(reversed(order[3:]))
    assert grade("chain", ch, half)[0] == "partial"
    assert grade("chain", ch, list(reversed(order)))[0] == "wrong"
    pub, qz = make_question(seasons, "quiz", c.concept_id, {}, 0, rng)
    assert "answer" not in pub
    assert grade("quiz", qz, qz["answer"])[0] == "ok"


def test_public_question_never_contains_the_answer(seasons):
    rng = random.Random(2)
    c = seasons.concepts[1]
    for qt in ("talk", "fog", "chain", "quiz", "scenario"):
        pub, key = make_question(seasons, qt, c.concept_id, {}, 0, rng)
        text = str(pub)
        assert "answer" not in pub and "is_error" not in text and "error_id" not in text
        if qt == "chain":
            assert [x["card_id"] for x in pub["cards"]] != key["order"]


def test_level_thresholds():
    assert [level_for(n) for n in (0, 9, 10, 24, 25, 44, 45)] == [1, 1, 2, 2, 3, 3, 4]


# ======================================================================
# 狀態機：移動與遭遇
# ======================================================================

def test_join_sends_world_and_state(seasons):
    g = ExpeditionGame(seasons, "alice", rng=random.Random(1), clock=Clock())
    out = g.add_player("alice")
    assert types(out)[:2] == ["EXP_WORLD", "EXP_STATE"]
    world = out[0].message["payload"]
    assert world["me"]["z"] == pytest.approx(28.0) and len(world["zones"]) == 3
    assert all("ref" not in e for e in world["encounters"])


def test_cannot_walk_past_a_locked_gate(seasons):
    g = new_game(seasons)
    send(g, "alice", "EXP_MOVE", {"x": 0, "z": -60, "heading": 0})
    assert g.players["alice"].z == pytest.approx(g.world.zones[0].north + 1)


def test_moves_are_broadcast_and_throttled(seasons):
    g = ExpeditionGame(seasons, "alice", rng=random.Random(1), clock=lambda: 5.0)
    g.add_player("alice")
    _, out = send(g, "alice", "EXP_MOVE", {"x": 1, "z": 20, "heading": 0})
    assert types(out) == ["EXP_PLAYERS"]
    _, out = send(g, "alice", "EXP_MOVE", {"x": 2, "z": 20, "heading": 0})
    assert out == []      # 同一時間內的第二次移動被節流


def test_interact_requires_being_close(seasons):
    g = new_game(seasons)
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    assert e.value.code == ErrorCode.TOO_FAR


def test_locked_zone_and_unready_boss(seasons):
    g = new_game(seasons)
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "z1-flower-0"})
    assert e.value.code == ErrorCode.LOCKED
    goto(g, "alice", "z0-boss")
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-boss"})
    assert e.value.code == ErrorCode.LOCKED


def test_encounter_is_busy_for_other_players(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    goto(g, "alice", "z0-flower-0")
    _, out = send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    assert out[0].message == {"type": "EXP_ENCOUNTER_UPDATE", "req_id": None,
                              "payload": {"encounter_id": "z0-flower-0", "busy_by": "alice"}}
    goto(g, "bob", "z0-flower-0")
    with pytest.raises(ProtocolError) as e:
        send(g, "bob", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    assert e.value.code == ErrorCode.BUSY
    send(g, "alice", "EXP_LEAVE_ENCOUNTER", {})
    send(g, "bob", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    assert g.players["bob"].current is not None


# ======================================================================
# 信心計分、體力、道具
# ======================================================================

@pytest.mark.parametrize("level,correct,lights,hp_loss", [
    (1, True, 1, 0), (2, True, 2, 0), (3, True, 3, 0),
    (1, False, 0, 0), (2, False, -1, 1), (3, False, -3, 3),
])
def test_confidence_table(seasons, level, correct, lights, hp_loss):
    g = new_game(seasons)
    g.players["alice"].lights = 10
    res = play(g, "alice", "z0-monster-0", level=level, correct=correct)
    assert (res["lights"], res["hp_loss"]) == (lights, hp_loss)          # 答錯也照信心扣燈火（§5）
    assert g.players["alice"].hp == START_HP - hp_loss and g.players["alice"].lights == 10 + lights


def test_partial_gives_partial_lights_and_does_not_complete(seasons):
    g = new_game(seasons)
    res = play(g, "alice", "z0-villager-0", level=3, verdict="partial")
    assert res["verdict"] == "partial" and res["lights"] == 1 and not res["completed"]
    assert "z0-villager-0" not in g.players["alice"].done


def test_rewards_per_encounter_kind(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    p.hp = 5
    assert play(g, "alice", "z0-flower-0")["reward"] == {"heal": 2}
    assert p.hp == 7
    assert play(g, "alice", "z0-villager-0")["reward"] == {"item": "hint"}
    assert play(g, "alice", "z0-chest-0")["reward"] == {"item": "charm"}
    assert {"z0-flower-0", "z0-villager-0", "z0-chest-0"} <= p.done


def test_completed_encounter_cannot_be_repeated(seasons):
    g = new_game(seasons)
    play(g, "alice", "z0-flower-0")
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED


def test_failed_monster_asks_a_different_segment_next_time(seasons):
    g = new_game(seasons)
    play(g, "alice", "z0-monster-0", correct=False)
    first = g.players["alice"].log[-1]["prompt"]
    goto(g, "alice", "z0-monster-0")
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-monster-0"})
    assert " ".join(s["text"] for s in data["encounter"]["question"]["sentences"]) != first


def test_hint_caps_lights_at_two(seasons):
    g = new_game(seasons)
    g.players["alice"].items["hint"] = 1
    goto(g, "alice", "z0-flower-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    data, _ = send(g, "alice", "EXP_USE_ITEM", {"item": "hint"})
    assert data["hint"]
    cur = g.players["alice"].current
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 3, "answer": right_answer(cur)})
    assert data["result"]["lights"] == 2


def test_charm_cancels_hp_loss(seasons):
    g = new_game(seasons)
    g.players["alice"].items["charm"] = 1
    goto(g, "alice", "z0-flower-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    cur = g.players["alice"].current
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 3, "answer": wrong_answer(cur),
                                              "use_charm": True})
    assert data["result"]["hp_loss"] == 0 and data["result"]["charm_used"]
    assert g.players["alice"].items["charm"] == 0


def test_honey_and_map(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    p.hp, p.items["honey"], p.items["map"] = 4, 1, 1
    send(g, "alice", "EXP_USE_ITEM", {"item": "honey"})
    assert p.hp == 7
    data, _ = send(g, "alice", "EXP_USE_ITEM", {"item": "map"})
    assert "z0-flower-0" in data["revealed"]
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_USE_ITEM", {"item": "honey"})


def test_knock_out_returns_to_zone_entrance_and_keeps_progress(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", "z0-flower-0")
    p.hp = 2
    res = play(g, "alice", "z0-monster-0", level=3, correct=False)
    assert res["knocked_out"] == {"x": 0.0, "z": 28.0}
    assert p.hp == p.hp_max and "z0-flower-0" in p.done


def test_level_up_raises_max_hp(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    p.lights = 9
    res = play(g, "alice", "z0-flower-0", level=3)
    assert res["level_up"] == 2 and p.hp_max == START_HP + 1


# ======================================================================
# 錯題與老學者
# ======================================================================

def test_high_confidence_mistake_goes_to_scholar(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", "z0-flower-0", level=1, correct=False)
    assert p.mistakes == []                 # 押 1 答錯不進錯題
    play(g, "alice", "z0-flower-1", level=3, correct=False)
    assert len(p.mistakes) == 1
    p.hp = 3
    goto(g, "alice", "scholar")
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": "scholar"})
    q = data["encounter"]["question"]
    assert q["type"] == "talk" and q["original"]
    res = play(g, "alice", "scholar", level=1)
    assert res["reward"] == {"heal": 3} and p.mistakes[0]["repaired"] and p.hp == 6


def test_scholar_with_nothing_to_fix(seasons):
    g = new_game(seasons)
    goto(g, "alice", "scholar")
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": "scholar"})
    assert data["encounter"]["question"] is None and g.players["alice"].current is None


# ======================================================================
# AI 判定
# ======================================================================

def test_talk_is_judged_by_ai_when_available(seasons):
    g = new_game(seasons, judge="ai")
    drop_fog_requests(g)
    goto(g, "alice", "z0-villager-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-villager-0"})
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-villager-0", "level": 2, "answer": "地軸傾斜 23.5 度"})
    assert data == {"pending": "ai"}
    (req,) = g.take_ai_requests()
    assert req.kind == "verify_repair" and req.data["items"][0]["text"] == "地軸傾斜 23.5 度"
    out = g.on_ai_result(req.request_id, {"items": [{"key": "z0-villager-0", "verdict": "ok"}]})
    res = next(o.message["payload"] for o in out if o.message["type"] == "EXP_RESULT")
    assert res["verdict"] == "ok" and res["lights"] == 2


def test_ai_failure_falls_back_to_auto_judge_not_self_check(seasons):
    g = new_game(seasons, judge="ai")
    drop_fog_requests(g)
    goto(g, "alice", "z0-villager-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-villager-0"})
    card = g.players["alice"].current["key"]["answer_card"]
    send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-villager-0", "level": 2, "answer": card["content"]})
    (req,) = g.take_ai_requests()
    out = g.on_ai_failed(req.request_id)
    res = next(o.message["payload"] for o in out if o.message["type"] == "EXP_RESULT")
    assert "check" not in res                                            # 不再讓玩家看答案卡自評
    assert res["verdict"] == "ok" and res["detail"]["judge"] == "auto" and res["completed"]


def test_ai_verdict_is_marked_as_ai(seasons):
    g = new_game(seasons, judge="ai")
    drop_fog_requests(g)
    goto(g, "alice", "z0-villager-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-villager-0"})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-villager-0", "level": 1, "answer": "地軸是斜的"})
    (req,) = g.take_ai_requests()
    out = g.on_ai_result(req.request_id, {"items": [{"key": "z0-villager-0", "verdict": "partial"}]})
    res = next(o.message["payload"] for o in out if o.message["type"] == "EXP_RESULT")
    assert res["verdict"] == "partial" and res["detail"] == {"judge": "ai"}


def test_without_ai_talk_is_judged_automatically(seasons):
    g = new_game(seasons)
    goto(g, "alice", "z0-villager-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-villager-0"})
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-villager-0", "level": 2, "answer": "不知道"})
    res = data["result"]
    assert res["verdict"] == "wrong" and res["detail"]["judge"] == "auto" and res["detail"]["feedback"]
    assert not g.take_ai_requests()
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_SELF_MARK", {"encounter_id": "z0-villager-0", "verdict": "ok"})


# ======================================================================
# 關主戰、通關
# ======================================================================

def ready_zone(g, user, zone):
    for kind in ("flower-0", "flower-1", "monster-0"):
        play(g, user, f"z{zone}-{kind}")


def fight(g, user, boss, correct=True, level=1):
    goto(g, user, boss)
    send(g, user, "EXP_INTERACT", {"encounter_id": boss})
    res = None
    for _ in range(BOSS_MAX_ROUNDS):
        cur = g.players[user].current
        if cur is None:
            break
        ans = right_answer(cur) if correct else wrong_answer(cur)
        data, _ = send(g, user, "EXP_ANSWER", {"encounter_id": boss, "level": level, "answer": ans})
        res = data["result"]
    return res


def test_boss_needs_three_encounters_then_falls_in_three_hits(seasons):
    g = new_game(seasons)
    ready_zone(g, "alice", 0)
    res = fight(g, "alice", "z0-boss")
    assert res["battle"]["won"] and res["gate_opened"] == "木門"
    assert g.frontier(g.players["alice"]) == 1


def test_bet_three_hits_the_boss_twice(seasons):
    g = new_game(seasons)
    ready_zone(g, "alice", 0)
    goto(g, "alice", "z0-boss")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-boss"})
    cur = g.players["alice"].current
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-boss", "level": 3, "answer": right_answer(cur)})
    assert data["result"]["battle"]["hp"] == 1


def test_boss_questions_do_not_repeat_type_back_to_back(seasons):
    g = new_game(seasons)
    ready_zone(g, "alice", 0)
    p = g.players["alice"]
    p.hp, p.lights = 99, 0
    goto(g, "alice", "z0-boss")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-boss"})
    seen = []
    for _ in range(BOSS_MAX_ROUNDS):
        cur = p.current
        if cur is None:
            break
        seen.append(cur["qtype"])
        send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-boss", "level": 1,
                                        "answer": partial_answer(cur) if cur["qtype"] == "talk" else wrong_answer(cur)})
    assert all(a != b for a, b in zip(seen, seen[1:]))
    assert len(seen) == BOSS_MAX_ROUNDS and p.current is None and "z0-boss" not in p.bosses   # 8 回合後撤退


def test_summit_is_locked_until_every_zone_boss_falls_then_clear(seasons):
    g = new_game(seasons)
    goto(g, "alice", "summit-boss")
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "summit-boss"})
    for z in range(3):
        ready_zone(g, "alice", z)
        fight(g, "alice", f"z{z}-boss")
    goto(g, "alice", "summit-boss")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "summit-boss"})
    out = []
    p = g.players["alice"]
    for _ in range(BOSS_MAX_ROUNDS):
        cur = p.current
        if cur is None:
            break
        data, out = send(g, "alice", "EXP_ANSWER", {"encounter_id": "summit-boss", "level": 1, "answer": right_answer(cur)})
    clear = next(o.message["payload"] for o in out if o.message["type"] == "EXP_CLEAR")
    assert p.cleared and 1 <= clear["stars"] <= 3 and clear["log"]
    assert clear["exploration"]["total"] == len([e for e in g.world.encounters.values() if e.kind not in ("boss", "scholar")])


# ======================================================================
# 多人、存檔、學習紀錄
# ======================================================================

def test_progress_is_per_player(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    play(g, "alice", "z0-flower-0")
    assert "z0-flower-0" not in g.players["bob"].done
    play(g, "bob", "z0-flower-0")


def test_broadcasts_go_only_to_online_players(seasons):
    g = new_game(seasons, users=("alice", "bob", "carol"))
    g.on_disconnect("carol")
    assert g.recipients(type("O", (), {"audience": ALL})()) == {"alice", "bob"}


def test_save_round_trip_resumes_at_zone_entrance(seasons):
    g = new_game(seasons)
    ready_zone(g, "alice", 0)
    fight(g, "alice", "z0-boss")
    p = g.players["alice"]
    p.items["map"] = 2
    saved = p.save()
    q = Player.load("alice", saved)
    assert q.done == p.done and q.bosses == p.bosses and q.lights == p.lights and q.items["map"] == 2
    g2 = ExpeditionGame(seasons, "alice", rng=random.Random(1), clock=Clock())
    out = g2.add_player("alice", saved)
    me = out[0].message["payload"]["me"]
    assert (me["x"], me["z"]) == g2.world.zones[1].entrance        # 從已解鎖的最北一區入口登島
    assert g2.frontier(g2.players["alice"]) == 1


def test_each_completed_encounter_queues_a_save(seasons):
    g = new_game(seasons)
    play(g, "alice", "z0-flower-0")
    saves = g.take_saves()
    assert saves and saves[-1][0] == "alice" and "z0-flower-0" in saves[-1][1]["done"]


def test_leaving_produces_a_learning_report_and_ends_when_empty(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    play(g, "alice", "z0-villager-0", level=3, verdict="wrong")
    play(g, "alice", "z0-flower-0", level=2)
    out = g.remove_player("alice")
    assert types(out) == ["EXP_PLAYER_LEFT", "EXP_STATE"] and not g.finished   # 留下的人的狀態也更新（關主準備度全隊一起算）
    (user, report), = g.take_reports()
    assert user == "alice" and report["mode"] == "expedition"
    assert report["xp"] == 2 and len(report["calibration"]) == 2
    pts = report["concepts"][0]["points"]
    assert any(p["bet"] == 3 and not p["success"] for p in pts)   # 錯題本的來源
    g.remove_player("bob")
    assert g.finished
    assert g.take_reports() == []          # bob 這一趟沒有作答：不寫學習紀錄


def test_disconnect_does_not_pause_and_reconnect_resends_world(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    g.on_disconnect("bob")
    assert not g.paused
    play(g, "alice", "z0-flower-0")     # 其他人照常探索
    out = g.on_reconnect("bob")
    assert types(out)[:2] == ["EXP_WORLD", "EXP_STATE"]
    assert g.on_grace_expired("alice") == []


def drop_fog_requests(g):
    """開島時的 generate_fog 請求（expedition.md §12.1）和這裡要測的判定無關，先拿掉。"""
    reqs = g.take_ai_requests()
    assert reqs and all(r.kind == "generate_fog" for r in reqs)
