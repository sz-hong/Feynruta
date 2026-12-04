"""島嶼探險的合作模式（specs/expedition.md §3、§4.1、§6.1）：關卡全隊共用、集合、合作關主戰、拼圖遺跡。"""
from __future__ import annotations

import pytest

from backend.tests.test_expedition import (goto, new_game, play, right_answer, seasons, send, types,  # noqa: F401
                                           wrong_answer)
from shared.protocol import ErrorCode, ProtocolError

BOSS = "z0-boss"
RUIN = "z0-cliff-0"


def msgs(out, t, user=None):
    return [o.message["payload"] for o in out if o.message["type"] == t and (user is None or o.audience.key == user)]


def answer(g, user, eid, correct=True, level=1):
    cur = g.players[user].current
    data, out = send(g, user, "EXP_ANSWER", {"encounter_id": eid, "level": level,
                                             "answer": right_answer(cur) if correct else wrong_answer(cur)})
    if "check" in data:
        data, out2 = send(g, user, "EXP_SELF_MARK", {"encounter_id": eid, "verdict": "ok" if correct else "wrong"})
        out = out + out2
    return data["result"], out


def team_ready(g):
    """alice 和 bob 在 0 區各完成不同的遭遇，合起來 3 個（關主準備度全隊一起算）。"""
    play(g, "alice", "z0-flower-0")
    play(g, "alice", "z0-flower-1")
    play(g, "bob", "z0-monster-0")


def rally_boss(g, users, eid=BOSS):
    last = None
    for u in users:
        goto(g, u, eid)
        last = send(g, u, "EXP_INTERACT", {"encounter_id": eid})
    return last


# ======================================================================
# 關卡全隊共用、準備度
# ======================================================================

def test_boss_readiness_counts_the_whole_team(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    play(g, "alice", "z0-flower-0")
    play(g, "alice", "z0-flower-1")
    assert not g._state(g.players["bob"])["boss_ready"][0]
    play(g, "bob", "z0-monster-0")
    assert g._state(g.players["alice"])["boss_ready"][0] and g._state(g.players["bob"])["boss_ready"][0]


def test_a_saved_zone_boss_opens_the_gate_for_everyone_but_not_the_summit(seasons):
    g = new_game(seasons, users=("alice",))
    assert g.frontier() == 0
    g.add_player("dave", {"bosses": ["z0-boss", "summit-boss"]})
    assert g.opened == {"z0-boss"} and g.frontier(g.players["alice"]) == 1
    assert g._state(g.players["alice"])["bosses"] == ["z0-boss"]


# ======================================================================
# 合作關主戰
# ======================================================================

def test_boss_waits_until_every_online_player_rallies(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    goto(g, "alice", BOSS)
    data, out = send(g, "alice", "EXP_INTERACT", {"encounter_id": BOSS})
    assert data["rally"]["ready"] == ["alice"] and data["rally"]["need"] == ["alice", "bob"]
    assert msgs(out, "EXP_RALLY")[0]["boss_name"]
    # 集合中不能走動、不能開始別的遭遇
    x = g.players["alice"].x
    send(g, "alice", "EXP_MOVE", {"x": x + 1, "z": g.players["alice"].z, "heading": 0})
    assert g.players["alice"].x == x
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-chest-0"})
    # bob 到了：開打，關主體力 = 3 × 2
    goto(g, "bob", BOSS)
    data, out = send(g, "bob", "EXP_INTERACT", {"encounter_id": BOSS})
    assert data["encounter"]["battle"]["hp"] == 6 and data["encounter"]["question"]
    start = msgs(out, "EXP_BATTLE", "alice")[0]
    assert start["start"] and start["encounter"]["question"]["type"] == data["encounter"]["question"]["type"]
    assert msgs(out, "EXP_RALLY")[-1]["closed"]
    assert g.players["alice"].current["key"] is not g.players["bob"].current["key"]


def test_each_round_waits_for_everyone_then_deals_damage(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice", "bob"])
    res, out = answer(g, "alice", BOSS, level=3)
    assert res["battle"]["waiting"] == ["bob"] and res["battle"]["hp"] == 6 and "next_question" not in res
    assert msgs(out, "EXP_BATTLE", "bob")[0]["battle"]["members"][0] == {"user": "alice", "alive": True, "answered": True}
    with pytest.raises(ProtocolError) as e:
        answer(g, "alice", BOSS)
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED
    res, out = answer(g, "bob", BOSS, level=1)
    assert res["battle"]["hp"] == 3 and res["battle"]["round"] == 2 and res["next_question"]   # 押 3 答對 2 下 + 1 下
    pushed = msgs(out, "EXP_BATTLE", "alice")[0]
    assert pushed["next_question"] and {a["user"]: a["damage"] for a in pushed["battle"]["last"]} == {"alice": 2, "bob": 1}


def test_team_win_opens_the_gate_for_everyone_and_late_joiners(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice", "bob"])
    out = []
    for _ in range(3):
        answer(g, "alice", BOSS, level=1)
        res, out = answer(g, "bob", BOSS, level=1)
        if res.get("completed"):
            break
    assert res["completed"] and res["battle"]["won"] and res["gate_opened"] is not None
    assert msgs(out, "EXP_BATTLE", "alice")[0]["battle"]["won"]
    assert {"encounter_id": BOSS, "completed": True} in msgs(out, "EXP_ENCOUNTER_UPDATE")
    assert all(BOSS in g.players[u].bosses and g.players[u].current is None for u in ("alice", "bob"))
    assert BOSS not in g.busy and g.frontier() == 1
    g.add_player("carol")
    assert g._state(g.players["carol"])["frontier"] == 1 and BOSS not in g.players["carol"].bosses
    goto(g, "carol", BOSS)
    with pytest.raises(ProtocolError) as e:
        send(g, "carol", "EXP_INTERACT", {"encounter_id": BOSS})
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED


def test_a_player_who_leaves_mid_round_is_not_credited_and_the_round_still_resolves(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice", "bob"])
    answer(g, "alice", BOSS, level=1)
    _, out = send(g, "bob", "EXP_LEAVE_ENCOUNTER", {})
    pushed = msgs(out, "EXP_BATTLE", "alice")[0]
    assert pushed["battle"]["hp"] == 5 and pushed["next_question"] and pushed["battle"]["waiting"] == ["alice"]
    while g.players["alice"].current is not None:
        res, _ = answer(g, "alice", BOSS, level=3)
    assert res["battle"]["won"] and BOSS in g.players["alice"].bosses and BOSS not in g.players["bob"].bosses
    assert BOSS in g.opened


def test_knocked_out_players_drop_out_but_are_credited(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice", "bob"])
    g.players["bob"].hp = 1
    res, _ = answer(g, "bob", BOSS, correct=False, level=3)
    assert res["knocked_out"] and g.players["bob"].current is None
    assert res["battle"]["members"][1] == {"user": "bob", "alive": False, "answered": True}
    while g.players["alice"].current is not None:
        res, out = answer(g, "alice", BOSS, level=3)
    assert res["battle"]["won"] and BOSS in g.players["bob"].bosses
    assert msgs(out, "EXP_BATTLE", "bob")[0]["battle"]["won"]   # 被擊倒的人也收到勝利


def test_everyone_out_means_retreat(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice", "bob"])
    send(g, "alice", "EXP_LEAVE_ENCOUNTER", {})
    _, out = send(g, "bob", "EXP_LEAVE_ENCOUNTER", {})
    assert BOSS not in g.battles and BOSS not in g.busy and BOSS not in g.opened
    assert {"encounter_id": BOSS, "busy_by": None} in msgs(out, "EXP_ENCOUNTER_UPDATE")


def test_a_new_arrival_must_also_rally_and_a_disconnect_can_complete_it(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice"])
    out = g.add_player("carol")
    assert msgs(out, "EXP_RALLY")[-1]["need"] == ["alice", "bob", "carol"]
    goto(g, "bob", BOSS)
    data, _ = send(g, "bob", "EXP_INTERACT", {"encounter_id": BOSS})
    assert "rally" in data and BOSS not in g.battles
    out = g.on_disconnect("carol")                     # carol 離線：在線的人都到了，開打
    assert BOSS in g.battles and g.battles[BOSS]["hp"] == 6
    assert msgs(out, "EXP_BATTLE", "alice")[0]["start"] and msgs(out, "EXP_BATTLE", "bob")[0]["start"]


def test_rally_reach_is_wider_than_the_interaction_reach(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice"])
    e = g.world.encounters[BOSS]
    send(g, "bob", "EXP_MOVE", {"x": e.x, "z": e.z + 5.5, "heading": 0})
    data, _ = send(g, "bob", "EXP_INTERACT", {"encounter_id": BOSS})
    assert data["encounter"]["battle"]["hp"] == 6


def test_leaving_a_rally_cancels_it_when_empty(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    team_ready(g)
    rally_boss(g, ["alice"])
    _, out = send(g, "alice", "EXP_LEAVE_ENCOUNTER", {})
    assert not g.rallies and g.players["alice"].current is None and msgs(out, "EXP_RALLY")[-1]["closed"]


# ======================================================================
# 拼圖遺跡
# ======================================================================

def start_jigsaw(g, users=("alice", "bob")):
    for u in users:
        goto(g, u, RUIN)
        data, out = send(g, u, "EXP_INTERACT", {"encounter_id": RUIN})
    return data, out


def hands(g):
    j = g.jigsaws[RUIN]
    return {u: [c for c, v in j["cards"].items() if v["owner"] == u] for u in j["members"]}


def fill(g, order=None):
    j = g.jigsaws[RUIN]
    order = order or j["key"]["order"]
    for i, cid in enumerate(order):
        send(g, j["cards"][cid]["owner"], "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": cid, "slot": i})


def test_solo_ruin_is_still_a_normal_chain_question(seasons):
    g = new_game(seasons)
    goto(g, "alice", RUIN)
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    assert data["encounter"]["question"]["type"] == "chain" and not g.rallies


def test_jigsaw_starts_when_everyone_rallies_and_splits_the_stones(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    goto(g, "alice", RUIN)
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    assert data["rally"]["min"] == 2 and data["rally"]["kind"] == "cliff"
    data, out = start_jigsaw(g, ["bob"])
    view = data["jigsaw"]
    assert view["members"] == ["alice", "bob"] and all(s is None for s in view["slots"])
    alice_view = msgs(out, "EXP_JIGSAW", "alice")[0]
    assert alice_view["start"]
    n = len(g.jigsaws[RUIN]["cards"])
    assert len(view["hand"]) + len(alice_view["hand"]) == n and abs(len(view["hand"]) - len(alice_view["hand"])) <= 1
    assert not {c["card_id"] for c in view["hand"]} & {c["card_id"] for c in alice_view["hand"]}
    with pytest.raises(ProtocolError) as e:
        send(g, "bob", "EXP_ANSWER", {"encounter_id": RUIN, "level": 1, "answer": ["c0"]})
    assert e.value.code == ErrorCode.WRONG_STEP


def test_only_your_own_stones_and_occupied_slots_are_protected(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    start_jigsaw(g)
    h = hands(g)
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": h["bob"][0], "slot": 0})
    assert e.value.code == ErrorCode.INVALID_MESSAGE
    data, out = send(g, "bob", "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": h["bob"][0], "slot": 0})
    assert data["jigsaw"]["slots"][0]["owner"] == "bob"
    assert msgs(out, "EXP_JIGSAW", "alice")[0]["slots"][0]["card_id"] == h["bob"][0]   # 放上去的大家都看得到
    with pytest.raises(ProtocolError) as e:
        send(g, "alice", "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": h["alice"][0], "slot": 0})
    assert e.value.code == ErrorCode.BUSY
    data, _ = send(g, "bob", "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": h["bob"][0], "slot": -1})
    assert data["jigsaw"]["slots"][0] is None and h["bob"][0] in [c["card_id"] for c in data["jigsaw"]["hand"]]


def test_everyone_agrees_then_each_scores_with_their_own_confidence(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    start_jigsaw(g)
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 3})
    fill(g)
    data, out = send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 3})
    assert data["jigsaw"]["agreed"] == ["alice"] and data["jigsaw"]["full"]
    data, out = send(g, "bob", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 1})
    mine, hers = data["jigsaw"]["result"], msgs(out, "EXP_JIGSAW", "alice")[0]["result"]
    assert mine["verdict"] == hers["verdict"] == "ok"
    assert (mine["lights"], hers["lights"]) == (1, 3)
    assert mine["reward"] == hers["reward"] == {"hp_max": 1}
    assert all(RUIN in g.players[u].done and g.players[u].current is None for u in ("alice", "bob"))
    assert RUIN not in g.busy and RUIN not in g.jigsaws


def test_moving_a_stone_clears_agreement_and_a_wrong_order_costs_by_confidence(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    start_jigsaw(g)
    order = g.jigsaws[RUIN]["key"]["order"]
    fill(g, list(reversed(order)))
    send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 3})
    j = g.jigsaws[RUIN]
    cid = j["slots"][0]
    owner = j["cards"][cid]["owner"]
    send(g, owner, "EXP_JIGSAW_PLACE", {"encounter_id": RUIN, "card_id": cid, "slot": 0})   # 原地不動也算重新確認
    assert g.jigsaws[RUIN]["agreed"] == {}
    g.players["alice"].lights = 5
    send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 3})
    data, out = send(g, "bob", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 1})
    hers = msgs(out, "EXP_JIGSAW", "alice")[0]["result"]
    assert data["jigsaw"]["result"]["verdict"] != "ok" and RUIN not in g.players["bob"].done
    assert hers["lights"] < 0 and data["jigsaw"]["result"]["lights"] == 0


def test_a_leaver_hands_over_their_stones_and_two_people_are_needed(seasons):
    g = new_game(seasons, users=("alice", "bob", "carol"))
    goto(g, "alice", RUIN)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    goto(g, "bob", RUIN)
    data, _ = send(g, "bob", "EXP_INTERACT", {"encounter_id": RUIN})
    assert "rally" in data and RUIN not in g.jigsaws               # carol 還沒來，但 2 人可以先按開始
    with pytest.raises(ProtocolError):
        send(g, "carol", "EXP_RALLY_START", {"encounter_id": RUIN})
    data, out = send(g, "bob", "EXP_RALLY_START", {"encounter_id": RUIN})
    assert data["jigsaw"]["members"] == ["alice", "bob"] and msgs(out, "EXP_JIGSAW", "alice")[0]["start"]
    goto(g, "carol", RUIN)
    with pytest.raises(ProtocolError) as e:
        send(g, "carol", "EXP_INTERACT", {"encounter_id": RUIN})
    assert e.value.code == ErrorCode.BUSY
    _, out = send(g, "bob", "EXP_LEAVE_ENCOUNTER", {})
    view = msgs(out, "EXP_JIGSAW", "alice")[0]
    assert view["cancelled"] and g.players["alice"].current is None and RUIN not in g.busy


def test_three_player_jigsaw_survives_one_leaver(seasons):
    g = new_game(seasons, users=("alice", "bob", "carol"))
    start_jigsaw(g, ("alice", "bob", "carol"))
    n = len(g.jigsaws[RUIN]["cards"])
    g.on_disconnect("carol")
    h = hands(g)
    assert set(h) == {"alice", "bob"} and len(h["alice"]) + len(h["bob"]) == n
    fill(g)
    send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 2})
    data, _ = send(g, "bob", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 2})
    assert data["jigsaw"]["result"]["completed"] and RUIN not in g.players["carol"].done


def test_a_helper_who_already_fixed_the_ruin_gets_lights_but_no_reward(seasons):
    g = new_game(seasons, users=("alice",))
    goto(g, "alice", RUIN)
    play(g, "alice", RUIN)                                       # 單人修好
    g.add_player("bob")
    goto(g, "alice", RUIN)
    with pytest.raises(ProtocolError) as e:                      # 自己修好過，不能發起
        send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED
    start_jigsaw(g, ("bob", "alice"))                            # bob 發起後可以來幫忙
    fill(g)
    send(g, "bob", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 2})
    data, out = send(g, "alice", "EXP_JIGSAW_AGREE", {"encounter_id": RUIN, "level": 2})
    assert data["jigsaw"]["result"]["lights"] == 2 and data["jigsaw"]["result"]["reward"] is None
    assert msgs(out, "EXP_JIGSAW", "bob")[0]["result"]["reward"] == {"hp_max": 1}


def test_a_ruin_rally_is_cancelled_when_only_one_player_is_left(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    goto(g, "alice", RUIN)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    out = g.remove_player("bob")
    assert not g.rallies and g.players["alice"].current is None and msgs(out, "EXP_RALLY")[-1]["closed"]
    data, _ = send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    assert data["encounter"]["question"]["type"] == "chain"


def test_world_lists_open_rallies_for_newcomers(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    goto(g, "alice", RUIN)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": RUIN})
    out = g.add_player("carol")
    world = msgs(out, "EXP_WORLD", "carol")[0]
    assert world["rallies"][0]["encounter_id"] == RUIN and world["rallies"][0]["need"] == ["alice", "bob", "carol"]
