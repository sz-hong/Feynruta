"""W5（G10）Client 傳遞層：回港卡、登島目標、檢查學徒、回顧（docs/plans/w5-g10.md、protocol「EAI W5（G10）」、
w4-rulings W5-1..W5-13、AC-JNY-07／AC-JNY-08）。

訊息名稱暫定，集中在 client/rules/port.py。g01-w5 的 shared 模型合併前，送出測試用本機鏡像模型補進 CLIENT_PAYLOADS。
"""
from __future__ import annotations

import json

import pytest

import shared.protocol as sp
from client.rules import port as P
from client.tests.test_lab_app import FakeWs, lab, on_island, toasts  # noqa: F401

CARD = {"pack_id": "astro", "card_id": "pc-1", "kind": "try_yourself", "template_id": "port_try",
        "text": "這次你看了大家量影子，要自己試一次嗎？", "target": {"concept_id": "shadow", "point_id": "p1", "zone": 0},
        "reason_key": "observed_only"}
GOAL = {"goal_id": "g-1", "kind": "try_yourself", "encounter_id": "z0-villager-1", "zone": 0, "template_id": "port_try",
        "text": "這次你看了大家量影子，要自己試一次嗎？", "from_card": True}
RECAP = {"facts": [{"fact_id": "f1", "text": "你選對了同高的兩根桿子。"},
                   {"fact_id": "f2", "text": "第二次你改正了太陽與影子的先後。"}], "source": "rule"}
TC = {"concept_id": "shadow", "point_id": "p1", "speaker": "apprentice",
      "rule": {"name": "太陽越高影子越短", "content": "同一根桿子，太陽越高，影子越短。", "source": "課本 第 2 章"},
      "scene": {"variant_id": "v-tent", "prompt": "學徒想幫村民搭棚，要知道中午棚子的影子多長。"},
      "claim": {"choice_id": "c_short", "text": "中午影子最短。"},
      "shown": [{"card_id": "k_sun", "text": "中午太陽最高。"}],
      "evidence_choices": [{"card_id": "k_pole", "text": "兩次量的是同一根桿子。"}, {"card_id": "k_sun", "text": "中午太陽最高。"}],
      "actions": ["change_condition", "missing_evidence", "finish"], "result": None,
      "no_more_conditions": False, "done": False}


@pytest.fixture
def win(qtbot, monkeypatch):
    from client.app import MainWindow

    monkeypatch.setitem(sp.CLIENT_PAYLOADS, P.PORT_CHOICE, sp.CLIENT_PAYLOADS.get(P.PORT_CHOICE, P.PortChoicePayload))
    monkeypatch.setitem(sp.CLIENT_PAYLOADS, P.TEACH_CHECK, sp.CLIENT_PAYLOADS.get(P.TEACH_CHECK, P.TeachCheckPayload))
    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    w.ws = FakeWs()
    w.state.user = "alice"
    return w


def port_events(w):
    return [e for e in w.bridge.sent if e["kind"] == "port"]


def exp_events(w, t):
    return [e["payload"] for e in w.bridge.sent if e["kind"] == "exp" and e["type"] == t]


def sent(w, t):
    return [p for (tt, p, _cb) in w.ws.sent if tt == t]


def reply_to(w, t, payload, ok=True):
    _tt, _p, cb = [s for s in w.ws.sent if s[0] == t][-1]
    cb({"type": "RESULT" if ok else "ERROR", "payload": payload})


def in_harbor(w):
    w.screen = "lobby"


# ---------------------------------------------------------------------- 回港卡（W5-1、W5-2、AC-JNY-07）

def test_w5_1_port_card_forwarded_with_whitelist_only(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "basis": {"kind": "observed"}, "visit_id": "v9",
                                                        "state": "offered", "score": 3}})
    ev = port_events(win)
    assert len(ev) == 1 and ev[0]["card"] == CARD
    blob = json.dumps(ev, ensure_ascii=False)
    for leak in ("basis", "visit_id", "offered", "score"):
        assert leak not in blob, leak


def test_w5_1_port_card_deduped_by_card_id_and_resent_on_reload(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    win._on_message({"type": P.PORT_CARD, "payload": CARD})          # HARBOR_ENTER 補送同一張
    assert len(port_events(win)) == 1
    win.push_all()                                                    # 畫面重新載入：卡還在
    assert [e["card"]["card_id"] for e in port_events(win)] == ["pc-1", "pc-1"]


def test_w5_1_kind_none_or_invalid_card_shows_nothing(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "card_id": "pc-0", "kind": "none", "target": None}})
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "card_id": "pc-2", "kind": "none"}})   # none 卻有 target
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "card_id": "bad id"}})
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "text": ""}})
    assert port_events(win) == []
    win.push_all()
    assert port_events(win) == []


def test_w5_2_accept_and_decline_send_explicit_choice_then_clear(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    assert win.send(P.PORT_CHOICE, {"card_id": "pc-1", "action": "accept"}) is None
    assert sent(win, P.PORT_CHOICE) == [{"card_id": "pc-1", "action": "accept"}]
    reply_to(win, P.PORT_CHOICE, {"card_id": "pc-1", "state": "chosen", "extra": "x"})
    rep = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == P.PORT_CHOICE][-1]
    assert rep["ok"] and rep["payload"] == {"card_id": "pc-1", "state": "chosen"}
    win._on_message({"type": P.PORT_CARD, "payload": CARD})          # 已選過：之後的補送不再出現
    win.push_all()
    assert len(port_events(win)) == 1


def test_w5_2_decline_is_only_by_explicit_choice(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    assert win.send(P.PORT_CHOICE, {"card_id": "pc-1", "action": "decline"}) is None
    assert sent(win, P.PORT_CHOICE) == [{"card_id": "pc-1", "action": "decline"}]
    win._leave_room()                                                 # 回大廳本身不送任何選擇
    assert sent(win, P.PORT_CHOICE) == [{"card_id": "pc-1", "action": "decline"}]


@pytest.mark.parametrize("payload", [{"card_id": "pc-1", "action": "later"}, {"card_id": "pc-1"},
                                     {"card_id": "pc-9", "action": "accept"},
                                     {"card_id": "pc-1", "action": "accept", "bonus": 1}])
def test_w5_2_bad_choice_not_sent(win, payload):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    assert win.send(P.PORT_CHOICE, payload)
    assert sent(win, P.PORT_CHOICE) == []


def test_w5_2_choice_refused_on_island(win):
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    on_island(win)
    assert win.send(P.PORT_CHOICE, {"card_id": "pc-1", "action": "accept"})
    assert sent(win, P.PORT_CHOICE) == []


def test_w5_2_choice_not_sent_before_shared_has_the_message(win, monkeypatch):
    monkeypatch.delitem(sp.CLIENT_PAYLOADS, P.PORT_CHOICE)
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    assert win.send(P.PORT_CHOICE, {"card_id": "pc-1", "action": "accept"})
    assert sent(win, P.PORT_CHOICE) == []


def test_w5_1_logout_forgets_card(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": CARD})
    win._logout()
    win.screen = "lobby"
    win.push_all()
    assert len(port_events(win)) == 1


# ---------------------------------------------------------------------- 登島目標（W5-3）

def test_w5_3_landing_goal_kept_in_private_and_replayed(win):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": {**GOAL, "basis": "x"}}}})
    assert exp_events(win, "EXP_STATE")[-1]["private"]["landing_goal"] == GOAL
    win.push_all()                                                    # 重連／重新載入：同一份
    assert exp_events(win, "EXP_STATE")[-1]["private"]["landing_goal"] == GOAL


@pytest.mark.parametrize("bad", [{**GOAL, "from_card": "yes"}, {**GOAL, "encounter_id": "<img>"}, {**GOAL, "text": ""}, "g-1"])
def test_w5_3_invalid_landing_goal_dropped(win, bad):
    on_island(win)
    win._on_message({"type": "EXP_STATE", "payload": {"hp": 10, "private": {"landing_goal": bad}}})
    assert exp_events(win, "EXP_STATE")[-1]["private"].get("landing_goal") is None


def test_w5_3_landing_goal_never_taken_from_lab_private(win):
    on_island(win)
    win._on_message({"type": "EXP_LAB", "payload": {"lab": lab(landing_goal=GOAL)}})
    assert "landing_goal" not in json.dumps(exp_events(win, "EXP_LAB"), ensure_ascii=False)


# ---------------------------------------------------------------------- 學徒檢查卡（W5-4、W5-12；g01-w5 EXP_PORT_CHECK）

TC_CARD = {**CARD, "card_id": "pc-t", "kind": "teach_check", "template_id": "port_teach_check",
           "text": "學徒想幫村民搭棚，你要檢查牠的做法嗎？", "teach_check": TC}
RES = {"verdict": "wrong", "picked": "k_sun", "missing": {"card_id": "k_pole", "text": "兩次量的是同一根桿子。"},
       "correction": "先確定量的是同一根桿子。", "source": "課本 第 2 章"}


def test_w5_4_teach_check_card_carries_view_whitelisted(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**TC_CARD, "teach_check": {**TC, "state": {"seen": ["v1"]},
                                                                                   "mastery": True, "bonus": 3}}})
    assert port_events(win)[-1]["card"] == TC_CARD


@pytest.mark.parametrize("bad", [{**TC, "result": RES},                                  # 還能指證據卻已有結果
                                 {**TC, "no_more_conditions": True},                     # 沒條件了卻還能換
                                 {**TC, "actions": ["change_condition"]},                # 沒結束卻不能結束
                                 {**TC, "done": True}])                                  # 結束了還有動作
def test_w5_4_inconsistent_view_dropped_with_card(win, bad):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**TC_CARD, "teach_check": bad}})
    assert port_events(win) == []


def test_w5_4_teach_check_only_on_teach_card(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**CARD, "teach_check": TC}})
    assert port_events(win) == []


def test_w5_4_steps_validated_against_the_view(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": TC_CARD})
    for bad in ({"card_id": "pc-t", "action": "missing_evidence"}, {"card_id": "pc-t", "action": "hint"},
                {"card_id": "pc-t", "action": "finish", "choice_id": "k_pole"},
                {"card_id": "pc-t", "action": "missing_evidence", "choice_id": "k_other"},
                {"card_id": "pc-1", "action": "finish"}, {"card_id": "pc-t", "action": "finish", "bonus": 1}):
        assert win.send(P.TEACH_CHECK, bad), bad
    assert sent(win, P.TEACH_CHECK) == []
    assert win.send(P.TEACH_CHECK, {"card_id": "pc-t", "action": "missing_evidence", "choice_id": "k_pole"}) is None
    (got,) = sent(win, P.TEACH_CHECK)
    assert {k: v for k, v in got.items() if k != "action_id"} == {"card_id": "pc-t", "action": "missing_evidence",
                                                                  "choice_id": "k_pole"}
    assert got["action_id"]


def test_w5_4_change_condition_disabled_once_no_more(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": {**TC_CARD, "teach_check": {
        **TC, "no_more_conditions": True, "actions": ["missing_evidence", "finish"]}}})
    assert win.send(P.TEACH_CHECK, {"card_id": "pc-t", "action": "change_condition"})
    assert sent(win, P.TEACH_CHECK) == []


def test_w5_4_step_reply_whitelisted_and_updates_card(win):
    in_harbor(win)
    win._on_message({"type": P.PORT_CARD, "payload": TC_CARD})
    win.send(P.PORT_CHOICE, {"card_id": "pc-t", "action": "accept"})
    reply_to(win, P.PORT_CHOICE, {"card_id": "pc-t", "state": "chosen"})
    win.send(P.TEACH_CHECK, {"card_id": "pc-t", "action": "missing_evidence", "choice_id": "k_pole"})
    after = {**TC, "result": RES, "actions": ["change_condition", "finish"]}
    reply_to(win, P.TEACH_CHECK, {"card_id": "pc-t", "teach_check": {**after, "result": {**RES, "bonus": 2}, "mastery": True}})
    got = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == P.TEACH_CHECK][-1]["payload"]
    assert got == {"card_id": "pc-t", "teach_check": after}
    win.push_all()                                                    # 重新載入：接著顯示同一步
    assert port_events(win)[-1]["card"]["teach_check"] == after
    win.send(P.TEACH_CHECK, {"card_id": "pc-t", "action": "finish"})
    reply_to(win, P.TEACH_CHECK, {"card_id": "pc-t", "teach_check": {**after, "actions": [], "done": True}})
    n = len(port_events(win))
    win.push_all()
    assert len(port_events(win)) == n                                 # 結束了：卡收起來


def test_w5_4_teach_check_refused_on_island(win):
    win._on_message({"type": P.PORT_CARD, "payload": TC_CARD})
    on_island(win)
    assert win.send(P.TEACH_CHECK, {"card_id": "pc-t", "action": "finish"})
    assert sent(win, P.TEACH_CHECK) == []


# ---------------------------------------------------------------------- 回顧（AC-JNY-08）

def test_ac_jny_08_recap_on_clear_whitelisted(win):
    on_island(win)
    win._on_message({"type": "EXP_CLEAR", "payload": {"stars": 2, "recap": {**RECAP, "model": "x",
                                                                             "facts": RECAP["facts"] + []}}})
    assert exp_events(win, "EXP_CLEAR")[-1]["recap"] == RECAP
    win._on_message({"type": "EXP_CLEAR", "payload": {"stars": 2, "recap": {"facts": [{"fact_id": "f1", "text": "x" * 121}],
                                                                             "source": "rule"}}})
    assert exp_events(win, "EXP_CLEAR")[-1]["recap"] is None


def test_ac_jny_08_recap_on_log_reply_whitelisted(win):
    on_island(win)
    win.send("EXP_LOG", {})
    reply_to(win, "EXP_LOG", {"log": [], "recap": {**RECAP, "facts": [{**RECAP["facts"][0], "score": 9}]}})
    got = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_LOG"][-1]["payload"]
    assert got["recap"] == {"facts": [RECAP["facts"][0]], "source": "rule"}
    win.send("EXP_LOG", {})
    reply_to(win, "EXP_LOG", {"log": [], "recap": {"facts": [], "source": "ai"}})
    got = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_LOG"][-1]["payload"]
    assert got["recap"] is None


def test_fixtures_match_shared_models_when_present():
    """g01-w5 合併後，fixture 要通過 shared 的嚴格模型（現在 shared 還沒有就略過）。"""
    if not hasattr(sp, "PortCard"):
        pytest.skip("shared/protocol.py 還沒有 W5 模型（g01-w5 未合併）")
    sp.PortCard.model_validate(CARD)
    sp.PortCard.model_validate(TC_CARD)
    sp.LandingGoal.model_validate(GOAL)
    sp.Recap.model_validate(RECAP)
