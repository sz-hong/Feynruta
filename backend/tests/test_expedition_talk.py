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
    drop_fog_requests(g)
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
    drop_fog_requests(g)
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
    drop_fog_requests(g)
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


# ---------------------------------------------------------------------- Rework 第 1 輪（uxredesign §9 R1、R2、R5、#6、#8）

def _farm_round(g, user, followup_text=None):
    """同一位村民：信心 1 亂答 → 隨便重講 → 照答案卡回答反問（審查 #1 的刷法）。"""
    play(g, user, V0, level=1, verdict="wrong")
    talk(g, user, "retell", "隨便說說")
    return talk(g, user, "followup", followup_text or answer_of(g, user))[0]["talk_result"]


def test_followup_bonus_cannot_be_farmed_and_never_opens_the_boss_gate(seasons):
    base = new_game(seasons)                                 # 對照組：一樣的 8 輪，但不回答反問
    for _ in range(8):
        play(base, "alice", V0, level=1, verdict="wrong")
        talk(base, "alice", "retell", "隨便說說")
        talk(base, "alice", "followup", skip=True)
    g = new_game(seasons)
    p = g.players["alice"]
    lights0 = p.lights
    results = [_farm_round(g, "alice") for _ in range(8)]
    assert [r["verdict"] for r in results] == ["ok"] * 8
    assert [r["lights"] for r in results] == [1] + [0] * 7    # 每位村民每次登島最多一次
    assert p.lights == lights0 + 1
    bp = base.players["alice"]
    assert p.zone_lights == bp.zone_lights                   # 反問燈火不算進區域燈火
    assert g._boss_ready(p, 0) == base._boss_ready(bp, 0) is False
    assert p.done == set()


def test_followup_bonus_is_counted_once_per_villager(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, verdict="ok")
    assert talk(g, "alice", "followup", answer_of(g, "alice"))[0]["talk_result"]["lights"] == 1
    v1 = next(e for e in sorted(g.world.encounters) if "villager" in e and e != V0 and e.startswith("z0-"))   # D1：每個重點一位村民
    play(g, "alice", v1, verdict="ok")
    assert talk(g, "alice", "followup", answer_of(g, "alice"), eid=v1)[0]["talk_result"]["lights"] == 1
    assert p.talk_bonus == {V0, v1}


def test_stale_ai_result_is_dropped_after_resubmitting(seasons):
    g = new_game(seasons, judge="ai")
    drop_fog_requests(g)
    p = g.players["alice"]
    goto(g, "alice", V0)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": V0})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": V0, "level": 2, "answer": "地軸傾斜"})
    (req,) = g.take_ai_requests()
    g.on_ai_result(req.request_id, {"items": [{"key": V0, "verdict": "ok"}]})
    talk(g, "alice", "followup", "第一次的回答")
    (old,) = g.take_ai_requests()
    g.on_disconnect("alice")                                 # 判定中斷線 → 回來重新送
    g.on_reconnect("alice")
    talk(g, "alice", "followup", "第二次的回答")
    (new,) = g.take_ai_requests()
    lights = p.lights
    assert g.on_ai_result(old.request_id, {"items": [{"key": f"talk:{V0}", "verdict": "ok"}]}) == []
    assert p.lights == lights and p.talk["awaiting"] == "ai"   # 舊結果沒有套到新的回答
    out = g.on_ai_result(new.request_id, {"items": [{"key": f"talk:{V0}", "verdict": "wrong"}]})
    r = next(o.message["payload"] for o in out if o.message["type"] == "EXP_TALK")
    assert r["verdict"] == "wrong" and p.lights == lights


def test_followup_auto_judge_needs_the_key_idea(seasons):
    from backend.game.judge import judge_followup
    card = {"name": "地軸傾斜", "content": "地球自轉軸相對公轉軌道面傾斜約 23.5 度"}
    v, _ = judge_followup("冬天地球比較接近太陽，所以季節不是因為距離", card, ["季節是因為地球離太陽的遠近"])
    assert v != "ok"                                         # 審查 R5 的例子
    assert judge_followup("因為地球自轉軸傾斜約 23.5 度", card, [])[0] == "ok"
    v, _ = judge_followup("季節是因為地球離太陽的遠近不同", card, ["季節是因為地球離太陽的遠近"])
    assert v == "wrong"                                      # 講成迷思


def test_failed_interact_keeps_the_villager_step(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, verdict="ok")
    with pytest.raises(ProtocolError):
        send(g, "alice", "EXP_INTERACT", {"encounter_id": "summit-boss"})   # 太遠、沒開門：檢查失敗
    assert p.talk is not None and p.talk["stage"] == "followup"


def test_report_log_is_in_time_order(seasons):
    g = new_game(seasons)
    p = g.players["alice"]
    play(g, "alice", V0, level=2, verdict="wrong")
    talk(g, "alice", "retell", answer_of(g, "alice"))
    play(g, "alice", "z0-flower-0", verdict="ok")             # 開始別的遭遇：村民的下一步結束
    play(g, "alice", V0, level=2, verdict="ok")
    talk(g, "alice", "followup", answer_of(g, "alice"))
    kinds = [(v["qtype"], v.get("encounter_id")) for v in g._visit_report(p)["log"]]
    assert [k for k, _ in kinds][:1] == ["talk"] and [k for k, _ in kinds][1] == "retell"
    assert [k for k, _ in kinds][-2:] == ["talk", "followup"]


def test_state_reports_points_explained_to_villagers(seasons):
    """uxredesign M2：EXP_STATE.understood 是唯讀的「講懂了」計量；重講講對不算，要再正式講對。"""
    g = new_game(seasons)
    p = g.players["alice"]
    u0 = g._state(p)["understood"][0]
    villagers = [e for e in g.world.encounters.values() if e.kind == "villager" and e.zone == 0]
    assert u0["points"] == [] and u0["total"] == len({e.ref["point_id"] for e in villagers})   # v12.2 P5：分母＝村民想聽的重點數
    play(g, "alice", V0, level=2, verdict="wrong")
    talk(g, "alice", "retell", answer_of(g, "alice"))
    assert g._state(p)["understood"][0]["points"] == []
    play(g, "alice", V0, level=2, verdict="ok")
    assert len(g._state(p)["understood"][0]["points"]) == 1
    assert g._state(p)["understood"][0]["villagers"][V0] == "地軸傾斜"


def test_skip_while_waiting_for_ai_drops_the_late_result(seasons):
    """uxredesign R3：判定中可以先離開（skip），之後回來的 AI 結果不套用。"""
    g = new_game(seasons, judge="ai")
    drop_fog_requests(g)
    p = g.players["alice"]
    goto(g, "alice", V0)
    send(g, "alice", "EXP_INTERACT", {"encounter_id": V0})
    send(g, "alice", "EXP_ANSWER", {"encounter_id": V0, "level": 2, "answer": "地軸傾斜"})
    (req,) = g.take_ai_requests()
    g.on_ai_result(req.request_id, {"items": [{"key": V0, "verdict": "ok"}]})
    talk(g, "alice", "followup", answer_of(g, "alice"))
    (req,) = g.take_ai_requests()
    lights = p.lights
    assert talk(g, "alice", "followup", skip=True)[0] == {} and p.talk is None
    assert g.on_ai_result(req.request_id, {"items": [{"key": f"talk:{V0}", "verdict": "ok"}]}) == []
    assert p.lights == lights


def test_understood_reaches_full_when_every_villager_is_told(seasons):
    """RUN-uxredesign-005 P5：講完這一區所有村民，「講懂了」是 n/n（分母不含沒人問的重點）。"""
    g = new_game(seasons)
    p = g.players["alice"]
    vs = sorted(e.encounter_id for e in g.world.encounters.values() if e.kind == "villager" and e.zone == 0)
    u0 = g._state(p)["understood"][0]
    assert u0["total"] == len(vs) <= len(seasons.concept(u0["concept_id"]).points)
    for eid in vs:
        play(g, "alice", eid, level=2, verdict="ok")
        talk(g, "alice", "followup", skip=True, eid=eid)
    u0 = g._state(p)["understood"][0]
    assert len(u0["points"]) == u0["total"] == len(vs)


def test_followup_bonus_is_saved_with_the_island(seasons):
    """RUN-uxredesign-005 P7：反問加成的紀錄跟著存檔；離開同一座島再回來不能再拿一次，換島（新的一趟）才清空。"""
    from backend.game.expedition.game import Player
    g = new_game(seasons, users=("alice", "bob"))
    assert _farm_round(g, "alice")["lights"] == 1             # 答錯（村民沒完成）→ 重講 → 反問答對
    save = g.players["alice"].save()
    assert save["talk_bonus"] == [V0]
    g.remove_player("alice")
    g.add_player("alice", save)                              # 同一座島：保留
    assert g.players["alice"].talk_bonus == {V0}
    assert _farm_round(g, "alice")["lights"] == 0             # 再回來同一位村民，不能再拿一次
    other = Player.load("alice", save)
    other.move_to_island(save["island"] + 1)                 # 重新出航到另一座島：清空
    assert other.talk_bonus == set()
    old = {k: v for k, v in save.items() if k != "talk_bonus"}
    assert Player.load("alice", old).talk_bonus == set()     # 舊存檔沒有這個欄位


def drop_fog_requests(g):
    """開島時的 generate_fog 請求（expedition.md §12.1）和這裡要測的判定無關，先拿掉。"""
    reqs = g.take_ai_requests()
    assert reqs and all(r.kind == "generate_fog" for r in reqs)
