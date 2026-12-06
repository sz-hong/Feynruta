"""村民的「講 → 被問 → 修」（specs/expedition.md §4.2，v12；docs uxredesign C2、C3、AC2、AC3、AC4、AC6）。

再講一次：不給燈火、不扣體力、不算完成，講對記為已修正。反問：範本產生（迷思或問題卡），答對燈火 +1，答錯不扣分。
"""
from __future__ import annotations

import copy

import pytest

from backend.game.expedition.questions import followup_question
from backend.packs.schema import Pack
from backend.tests.conftest import make_pack_dict
from backend.tests.test_expedition import goto, new_game, play, seasons, send  # noqa: F401（seasons 是 fixture）
from shared.protocol import ErrorCode, ProtocolError

V0 = "z0-villager-0"


def talk(g, user, stage, text=None, skip=False, eid=V0):
    payload = {"encounter_id": eid, "stage": stage, "skip": skip}
    if text is not None:
        payload["text"] = text
    return send(g, user, "EXP_TALK", payload)


def answer_of(g, user):
    """目前這一步的正確回應（答案卡內容；自動比對會判 ok）。"""
    return g.players[user].talk["key"]["answer_card"]["content"]


# ---------------------------------------------------------------------- 反問的題目（AC2）

def test_followup_uses_the_closest_misconception(seasons):
    c = seasons.concept("day-length")
    pub, key = followup_question(c, "p2")                    # 夏至與冬至 ↔ 「冬至時北極整天都是白天」
    m = next(m for m in c.misconceptions if m.id == "m1")
    assert pub["card"] == "misconception"
    assert pub["prompt"].startswith("可是，") and m.wrong in pub["prompt"] and pub["prompt"].endswith("不是嗎？")
    assert key["original"] == m.wrong and key["answer_card"]["content"] == m.correct
    assert m.why in key["correction"] and key["wrongs"] == [m.wrong]


def test_followup_without_a_matching_misconception_uses_question_cards():
    pack = Pack.model_validate(copy.deepcopy(make_pack_dict()))
    c = pack.concept("c1")                                   # 迷思「錯誤一」和重點內容沒有共用的兩個字
    pub1, key1 = followup_question(c, "p1")
    pub2, _ = followup_question(c, "p2")
    assert pub1["card"] == "why" and pub1["prompt"] == "為什麼「概念一重點1」會是這樣？"
    assert pub2["card"] == "whatif" and pub2["prompt"] == "如果沒有「概念一重點2」，會發生什麼事？"
    assert key1["answer_card"]["content"] == c.point("p1").content and key1["original"] is None


# ---------------------------------------------------------------------- 講對 → 反問

def test_every_villager_answer_is_followed_by_a_question(seasons):
    g = new_game(seasons)
    res = play(g, "alice", V0, level=2, verdict="ok")
    assert res["completed"] and res["talk"]["stage"] == "followup"
    assert res["talk"]["question"] and res["talk"]["point_name"] == "地軸傾斜"
    assert g._state(g.players["alice"])["talk"]["stage"] == "followup"
    assert g.players["alice"].current is None and V0 not in g.busy        # 不占用村民，可以走動


def test_followup_right_gives_one_bonus_light_and_is_logged_apart(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=2, verdict="ok")
    lights, visit, cal = p.lights, len(p.visit), [v["calibration"] for v in p.visit]
    data, out = talk(g, "alice", "followup", answer_of(g, "alice"))
    r = data["talk_result"]
    assert r["verdict"] == "ok" and r["lights"] == 1 and p.lights == lights + 1 and r["talk"] is None
    assert p.talk is None and any(o.message["type"] == "EXP_STATE" for o in out)
    assert p.log[-1]["qtype"] == "followup" and p.log[-1]["lights"] == 1
    assert len(p.visit) == visit and [v["calibration"] for v in p.visit] == cal   # 不算進校準與星等
    assert g._visit_report(p)["expedition"]["answers"] == visit


def test_followup_wrong_costs_nothing(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=3, verdict="ok")
    hp, lights = p.hp, p.lights
    r = talk(g, "alice", "followup", "不知道耶")[0]["talk_result"]
    assert r["verdict"] == "wrong" and r["lights"] == 0 and p.hp == hp and p.lights == lights
    assert r["correction"]                                   # 還是給答案卡


# ---------------------------------------------------------------------- 講錯 → 再講一次 → 反問（C3）

def test_wrong_villager_answer_offers_one_retell(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    res = play(g, "alice", V0, level=1, verdict="wrong")
    t = res["talk"]
    assert not res["completed"] and t["stage"] == "retell" and t["original"] == "不知道"
    hp, lights, done = p.hp, p.lights, set(p.done)
    r = talk(g, "alice", "retell", answer_of(g, "alice"))[0]["talk_result"]
    assert r["verdict"] == "ok" and r["repaired"] and r["original"] == "不知道" and r["point_name"] == "地軸傾斜"
    assert r["lights"] == 0 and p.hp == hp and p.lights == lights and p.done == done   # 不算完成、不給燈火
    assert p.log[-1]["qtype"] == "retell" and p.log[-1]["repaired"] is True
    assert r["talk"]["stage"] == "followup"                  # 修完接著反問
    with pytest.raises(ProtocolError) as e:                  # 只有一次
        talk(g, "alice", "retell", "再試一次")
    assert e.value.code == ErrorCode.WRONG_STEP


def test_partial_answer_also_offers_retell_and_failed_retell_still_moves_on(seasons):
    g = new_game(seasons)
    res = play(g, "alice", V0, level=1, verdict="partial")
    assert res["talk"]["stage"] == "retell"
    r = talk(g, "alice", "retell", "不知道")[0]["talk_result"]
    assert r["verdict"] == "wrong" and not r["repaired"] and r["talk"]["stage"] == "followup"


def test_retell_does_not_change_mistakes_or_scholar(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=2, verdict="wrong")
    assert sum(not m.get("repaired") for m in p.mistakes) == 1
    talk(g, "alice", "retell", answer_of(g, "alice"))
    assert sum(not m.get("repaired") for m in p.mistakes) == 1    # 錯題本與老學者照舊


def test_skip_leave_and_other_encounters_end_the_talk(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, verdict="ok")
    assert talk(g, "alice", "followup", skip=True)[0] == {} and p.talk is None
    g2 = new_game(seasons)
    play(g2, "alice", V0, verdict="wrong")
    send(g2, "alice", "EXP_LEAVE_ENCOUNTER", {})
    assert g2.players["alice"].talk is None
    g3 = new_game(seasons)
    play(g3, "alice", V0, verdict="wrong")
    play(g3, "alice", "z0-flower-0")
    assert g3.players["alice"].talk is None


def test_talk_errors(seasons):
    g = new_game(seasons)
    with pytest.raises(ProtocolError) as e:
        talk(g, "alice", "followup", "沒有村民問我")
    assert e.value.code == ErrorCode.WRONG_STEP
    play(g, "alice", V0, verdict="ok")
    with pytest.raises(ProtocolError) as e:
        talk(g, "alice", "retell", "不是這一步")
    assert e.value.code == ErrorCode.WRONG_STEP


def test_scholar_and_boss_talk_have_no_extra_steps(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=2, verdict="wrong")
    res = play(g, "alice", "scholar", level=2, verdict="ok")
    assert "talk" not in res and p.talk is None


def test_teammate_in_the_same_zone_gets_the_peer_hint(seasons):
    g = new_game(seasons, users=("alice", "bob"))
    res = play(g, "alice", V0, verdict="ok")
    assert res["talk"]["peer_hint"] is True
    solo = new_game(seasons)
    assert play(solo, "alice", V0, verdict="ok")["talk"]["peer_hint"] is False


# ---------------------------------------------------------------------- AI 判定

def test_followup_is_judged_by_verify_repair_with_the_misconception(seasons):
    g = new_game(seasons, judge="ai")
    p = g.players["alice"]
    p.talk = None
    goto(g, "alice", V0)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": V0})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": V0, "level": 2, "answer": "地軸傾斜 23.5 度"})
    (req,) = g.take_ai_requests()
    g.on_ai_result(req.request_id, {"items": [{"key": V0, "verdict": "wrong"}]})
    assert p.talk["stage"] == "retell"
    assert talk(g, "alice", "retell", "地球自轉軸傾斜約 23.5 度")[0] == {"pending": "ai"}
    assert g._state(p)["talk"]["awaiting"] is True
    with pytest.raises(ProtocolError) as e:
        talk(g, "alice", "retell", "再送一次")
    assert e.value.code == ErrorCode.ALREADY_SUBMITTED
    (req,) = g.take_ai_requests()
    item = req.data["items"][0]
    assert req.kind == "verify_repair" and item["original"] == "地軸傾斜 23.5 度" and item["key"] == f"talk:{V0}"
    out = g.on_ai_result(req.request_id, {"items": [{"key": f"talk:{V0}", "verdict": "ok"}]})
    r = next(o.message["payload"] for o in out if o.message["type"] == "EXP_TALK")
    assert r["repaired"] and r["detail"] == {"judge": "ai"} and r["talk"]["stage"] == "followup"


def test_ai_failure_on_followup_falls_back_to_auto(seasons):
    g = new_game(seasons, judge="ai")
    p = g.players["alice"]
    goto(g, "alice", V0)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": V0})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": V0, "level": 2, "answer": "地軸傾斜"})
    (req,) = g.take_ai_requests()
    g.on_ai_result(req.request_id, {"items": [{"key": V0, "verdict": "ok"}]})
    talk(g, "alice", "followup", answer_of(g, "alice"))
    (req,) = g.take_ai_requests()
    out = g.on_ai_failed(req.request_id)
    r = next(o.message["payload"] for o in out if o.message["type"] == "EXP_TALK")
    assert r["detail"]["judge"] == "auto" and r["verdict"] == "ok" and p.talk is None


# ---------------------------------------------------------------------- 斷線重連（AC6）

def test_reconnect_returns_to_the_same_step(seasons):
    g = new_game(seasons, judge="ai")
    p = g.players["alice"]
    goto(g, "alice", V0)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": V0})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": V0, "level": 1, "answer": "不知道"})
    (req,) = g.take_ai_requests()
    g.on_ai_result(req.request_id, {"items": [{"key": V0, "verdict": "wrong"}]})
    talk(g, "alice", "retell", "地軸傾斜")                    # 判定中斷線
    (req,) = g.take_ai_requests()
    g.on_disconnect("alice")
    assert g.on_ai_result(req.request_id, {"items": [{"key": f"talk:{V0}", "verdict": "ok"}]}) == []
    out = g.on_reconnect("alice")
    state = next(o.message["payload"] for o in out if o.message["type"] == "EXP_STATE")
    assert state["talk"]["stage"] == "retell" and state["talk"]["original"] == "不知道" and "awaiting" not in state["talk"]
    assert talk(g, "alice", "retell", "地軸傾斜")[0] == {"pending": "ai"}   # 可以重新作答這一步
    assert p.talk["awaiting"] == "ai"


# ---------------------------------------------------------------------- 學習紀錄

def test_report_log_includes_retell_and_followup_but_scores_ignore_them(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=2, verdict="wrong")
    talk(g, "alice", "retell", answer_of(g, "alice"))
    talk(g, "alice", "followup", answer_of(g, "alice"))
    rep = g._visit_report(p)
    kinds = [v["qtype"] for v in rep["log"]]
    assert kinds == ["talk", "retell", "followup"]
    assert rep["log"][1]["repaired"] is True and rep["log"][1]["original"] == "不知道"
    assert len(rep["calibration"]) == 1 and rep["expedition"]["answers"] == 1
    assert all(pt["point_id"] for c in rep["concepts"] for pt in c["points"])
    assert sum(len(c["points"]) for c in rep["concepts"]) == 1   # 錯題本只看原本那一題


def test_talk_payload_needs_text_unless_skipping():
    from shared.protocol import parse_client_message
    for bad in ({"encounter_id": V0, "stage": "followup"}, {"encounter_id": V0, "stage": "followup", "text": "  "},
                {"encounter_id": V0, "stage": "talk", "text": "地軸"}, {"encounter_id": V0, "stage": "retell", "text": "字" * 161}):
        with pytest.raises(ProtocolError):
            parse_client_message({"type": "EXP_TALK", "payload": bad})
    assert parse_client_message({"type": "EXP_TALK", "payload": {"encounter_id": V0, "stage": "retell", "skip": True}})
