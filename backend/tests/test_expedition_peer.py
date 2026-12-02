"""島嶼探險的互問（specs/expedition.md §7、§11）：邀請、出題、作答、評分、計分、限制與取消。"""
from __future__ import annotations

import pytest

from backend.game.expedition.game import HP_LOSS, START_HP
from backend.game.expedition.peer import PEER_REACH
from backend.tests.test_expedition import new_game, play, seasons, send  # noqa: F401  (fixture)
from shared.protocol import ErrorCode, ProtocolError

Q = "為什麼夏天的白天比較長呢？"


def err(code, g, user, t, payload):
    with pytest.raises(ProtocolError) as ei:
        send(g, user, t, payload)
    assert ei.value.code == code, ei.value


def place(g, user, x, z):
    p = g.players[user]
    p.x, p.z = x, z


def views(out, user):
    return [o.message["payload"] for o in out if o.message["type"] == "EXP_PEER" and o.audience.key == user]


def pair(seasons, users=("alice", "bob")):  # noqa: F811
    g = new_game(seasons, users=users)
    for i, u in enumerate(users):
        place(g, u, i * 1.5, 26)
    return g


def start(g, a="alice", b="bob"):
    data, out = send(g, a, "EXP_PEER_INVITE", {"user": b})
    pid = data["peer_id"]
    send(g, b, "EXP_PEER_REPLY", {"peer_id": pid, "accept": True})
    return pid


def point(g, pid):
    return g.peers[pid]["concept_id"], g.pack.concept(g.peers[pid]["concept_id"]).points[0].point_id


def ask_both(g, pid, card_a="explain", card_b="explain"):
    _, p = point(g, pid)
    send(g, "alice", "EXP_PEER_ASK", {"peer_id": pid, "point_id": p, "card": card_a, "text": Q})
    send(g, "bob", "EXP_PEER_ASK", {"peer_id": pid, "point_id": p, "card": card_b, "text": Q})


# ---------------------------------------------------------------------- 邀請


def test_invite_reaches_partner_and_accept_starts(seasons):  # noqa: F811
    g = pair(seasons)
    data, out = send(g, "alice", "EXP_PEER_INVITE", {"user": "bob"})
    pid = data["peer_id"]
    vb = views(out, "bob")[-1]
    assert vb["status"] == "invited" and vb["role"] == "invitee" and vb["partner"] == "alice"
    assert vb["concept"]["concept_id"] == g.world.zones[0].concept_id and vb["concept"]["points"]
    assert views(out, "alice")[-1]["role"] == "inviter"
    _, out = send(g, "bob", "EXP_PEER_REPLY", {"peer_id": pid, "accept": True})
    assert {v["status"] for u in ("alice", "bob") for v in views(out, u)} == {"active"}


def test_decline_closes_and_frees_both(seasons):  # noqa: F811
    g = pair(seasons)
    pid = send(g, "alice", "EXP_PEER_INVITE", {"user": "bob"})[0]["peer_id"]
    err(ErrorCode.WRONG_STEP, g, "alice", "EXP_PEER_REPLY", {"peer_id": pid, "accept": True})   # 只有被邀請的人能回覆
    _, out = send(g, "bob", "EXP_PEER_REPLY", {"peer_id": pid, "accept": False})
    assert views(out, "alice")[-1]["status"] == "declined" and views(out, "alice")[-1]["by"] == "bob"
    assert not g.in_peer("alice") and not g.in_peer("bob")
    send(g, "alice", "EXP_PEER_INVITE", {"user": "bob"})                                     # 被拒絕後可以再邀請


@pytest.mark.parametrize("target,code", [("alice", ErrorCode.INVALID_MESSAGE), ("nobody", ErrorCode.INVALID_MESSAGE)])
def test_invite_invalid_target(seasons, target, code):  # noqa: F811
    g = pair(seasons)
    err(code, g, "alice", "EXP_PEER_INVITE", {"user": target})


def test_invite_too_far(seasons):  # noqa: F811
    g = pair(seasons)
    place(g, "bob", PEER_REACH + 1.0, 26)
    err(ErrorCode.TOO_FAR, g, "alice", "EXP_PEER_INVITE", {"user": "bob"})


def test_busy_in_encounter_or_other_peer(seasons):  # noqa: F811
    g = pair(seasons, users=("alice", "bob", "carol"))
    send(g, "alice", "EXP_PEER_INVITE", {"user": "bob"})
    err(ErrorCode.BUSY, g, "carol", "EXP_PEER_INVITE", {"user": "bob"})          # bob 已經有邀請
    err(ErrorCode.BUSY, g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})   # 互問中不能開始遭遇
    g2 = pair(seasons)
    e = g2.world.encounters["z0-flower-0"]
    send(g2, "alice", "EXP_MOVE", {"x": e.x, "z": e.z + 1, "heading": 0})
    send(g2, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-0"})
    place(g2, "bob", e.x + 1, e.z + 1)
    err(ErrorCode.BUSY, g2, "bob", "EXP_PEER_INVITE", {"user": "alice"})          # 對方在遭遇中


def test_cannot_move_while_active(seasons):  # noqa: F811
    g = pair(seasons)
    start(g)
    send(g, "alice", "EXP_MOVE", {"x": 5, "z": 20, "heading": 0})
    assert (g.players["alice"].x, g.players["alice"].z) == (0, 26)


# ---------------------------------------------------------------------- 出題、作答、評分


def test_full_round_scores_both_sides(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    _, p = point(g, pid)
    err(ErrorCode.WRONG_STEP, g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "答"})   # 還沒有題目
    _, out = send(g, "alice", "EXP_PEER_ASK", {"peer_id": pid, "point_id": p, "card": "why", "text": Q})
    vb = views(out, "bob")[-1]
    assert vb["question"]["card"] == "why" and vb["question"]["text"] == Q and vb["question"]["point_name"]
    assert views(out, "alice")[-1]["asked"] is True and views(out, "alice")[-1]["question"] is None
    err(ErrorCode.ALREADY_SUBMITTED, g, "alice", "EXP_PEER_ASK", {"peer_id": pid, "point_id": p, "card": "why", "text": Q})
    send(g, "bob", "EXP_PEER_ASK", {"peer_id": pid, "point_id": p, "card": "explain", "text": "請說明地軸傾斜是什麼意思"})
    _, out = send(g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 3, "text": "因為太陽直射北半球，日照時間變長"})
    va = views(out, "alice")[-1]
    assert va["to_grade"]["level"] == 3 and va["to_grade"]["answer_card"]["content"]   # 出題的人看答案卡評分
    send(g, "alice", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 1, "text": "地軸傾斜約 23.5 度"})
    lights_a, lights_b = g.players["alice"].lights, g.players["bob"].lights
    _, out = send(g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})
    assert views(out, "bob")[-1]["result"]["verdict"] == "ok" and views(out, "bob")[-1]["result"]["lights"] == 3
    assert g.players["bob"].lights == lights_b + 3                       # 押 3 答對
    assert g.players["alice"].lights == lights_a + 2                     # 出題 +1、「為什麼」卡且對方答對 +1
    assert views(out, "alice")[-1]["bonus"] == 2 and views(out, "alice")[-1]["status"] == "active"
    _, out = send(g, "bob", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "partial"})
    va = views(out, "alice")[-1]
    assert va["status"] == "done" and va["result"]["verdict"] == "partial" and va["result"]["lights"] == 0
    assert views(out, "bob")[-1]["bonus"] == 1                           # 說明卡只有 +1
    assert not g.in_peer("alice") and not g.in_peer("bob")
    assert [t for t in (o.message["type"] for o in out)].count("EXP_STATE") >= 2
    assert g.players["bob"].log[-1]["kind"] == "peer" and g.players["bob"].log[-1]["graded_by"] == "alice"


def test_wrong_answer_costs_hp_and_becomes_a_mistake(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid)
    send(g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 3, "text": "地球離太陽比較近"})
    send(g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "wrong"})
    bob = g.players["bob"]
    assert bob.hp == START_HP - HP_LOSS[3]
    assert bob.mistakes[-1]["wrong"] == "地球離太陽比較近" and not bob.mistakes[-1]["repaired"]


def test_grade_requires_an_answer(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid)
    err(ErrorCode.WRONG_STEP, g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})


def test_same_pair_once_per_zone(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid)
    for u in ("alice", "bob"):
        send(g, u, "EXP_PEER_ANSWER", {"peer_id": pid, "level": 1, "text": "答案"})
    for u in ("alice", "bob"):
        send(g, u, "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})
    err(ErrorCode.ALREADY_SUBMITTED, g, "bob", "EXP_PEER_INVITE", {"user": "alice"})
    assert g.players["alice"].save()["peer_done"] == {"0": ["bob"]}       # 存檔：下次登島仍然記得


# ---------------------------------------------------------------------- 取消、離線、學習紀錄


def test_cancel_frees_both_without_penalty(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid)
    send(g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 3, "text": "答"})
    _, out = send(g, "bob", "EXP_PEER_CANCEL", {"peer_id": pid})
    assert views(out, "alice")[-1]["status"] == "cancelled" and views(out, "alice")[-1]["by"] == "bob"
    assert g.players["bob"].hp == START_HP and not g.in_peer("alice")
    err(ErrorCode.WRONG_STEP, g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "wrong"})
    send(g, "alice", "EXP_PEER_INVITE", {"user": "bob"})                  # 沒有完成：還可以再互問


def test_disconnect_or_leave_cancels(seasons):  # noqa: F811
    g = pair(seasons)
    start(g)
    out = g.on_disconnect("bob")
    assert views(out, "alice")[-1]["status"] == "cancelled" and not g.in_peer("alice")
    g2 = pair(seasons)
    start(g2)
    out = g2.remove_player("alice")
    assert views(out, "bob")[-1]["status"] == "cancelled"


def test_peer_answers_go_into_the_learning_report(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid)
    send(g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "答錯了"})
    send(g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "wrong"})
    g.remove_player("bob")
    reports = dict(g.take_reports())
    pts = reports["bob"]["concepts"][0]["points"]
    assert pts == [{"point_id": pts[0]["point_id"], "bet": 2, "success": False, "wrong_text": "答錯了",
                    "correction": pts[0]["correction"]}]                   # 押 2 答錯 → 錯題本


def test_play_still_works_after_peer(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    send(g, "alice", "EXP_PEER_CANCEL", {"peer_id": pid})
    assert play(g, "alice", "z0-flower-0")["encounter_id"] == "z0-flower-0"
