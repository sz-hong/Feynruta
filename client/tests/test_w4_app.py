"""W4 P1-A 的 Client 傳遞層（protocol「EAI P1-A（W4）」）：新訊息只轉白名單、重連依序重送、不合格的不轉。

fixture 用 shared/protocol.py 的嚴格模型驗證過的真實形狀；Server 誤送多餘欄位時，Client 要再過濾一次（縱深防禦）。
"""
from __future__ import annotations

import json

import pytest

from shared.protocol import ExpDirectorMsg, ExpGuideMsg, LabView, server_message
from client.tests.test_lab_app import FakeWs, lab, on_island  # noqa: F401  (fixture 共用)

DIRECTOR = {"suggestion_id": "sg-1", "intent": "lesson_due", "reason_key": "director.lesson_due",
            "text": "〈季節成因〉上次答錯，去日晷村民那裡再試一次？", "option_id": "z1-villager-2", "point_id": "p1"}
GUIDE = {"turn_id": 3, "mode": "follow", "memory": [{"concept_id": "seasons", "point_id": "p1", "state": "ready"}],
         "line": {"intent_id": "demo", "template_id": "t-demo-1", "text": "我來試試看：太陽越高，影子越短。", "source": "template"}}
VIEW = {"model": "evidence_cards", "cards": [
    {"card_id": "k1", "title": "港務日誌", "seen": True, "text": "1820 年……", "date": "1820", "source": "港史館"},
    {"card_id": "k2", "title": "商船名冊", "seen": False}], "seen": ["k1"]}


@pytest.fixture
def win(qtbot):
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    w.ws = FakeWs()
    w.state.user = "alice"
    return w


def exp_events(w, t):
    return [e["payload"] for e in w.bridge.sent if e["kind"] == "exp" and e["type"] == t]


def test_fixtures_match_protocol_models():
    ExpDirectorMsg.model_validate(DIRECTOR)
    ExpGuideMsg.model_validate(GUIDE)
    LabView.model_validate(VIEW)


def test_w4_lab_roles_controls_and_view_pass_through(win):
    on_island(win)
    L = lab(role_set_id="rs-archive", members=[{"user": "alice", "status": "locked", "online": True, "role": "reader"},
                                               {"user": "bob", "status": "locked", "online": True, "role": None}],
            controls={"sun": {"holder": None, "value_id": "a30", "rev": 0, "idle_ms": None},
                      "page": {"holder": "alice", "holder_role": "reader", "value_id": "k1", "rev": 4, "idle_ms": 0,
                               "idle_limit_ms": 15000}},
            view=VIEW)
    win._on_message(server_message("EXP_LAB", {"lab": L}))
    got = exp_events(win, "EXP_LAB")[-1]["lab"]
    assert got["role_set_id"] == "rs-archive"
    assert [m["role"] for m in got["members"]] == ["reader", None]
    assert got["controls"]["page"] == {"holder": "alice", "holder_role": "reader", "value_id": "k1", "rev": 4,
                                       "idle_ms": 0, "idle_limit_ms": 15000}
    assert got["view"] == VIEW


def test_w4_lab_view_whitelist_drops_answers_and_unknown_controls(win):
    """LabView 白名單：判準、正解、order、exclude、他人選項都不進畫面；未登錄的控制項也拿掉。"""
    on_island(win)
    bad_view = {"model": "evidence_cards", "order": ["k2", "k1"], "exclude": ["k3"],
                "cards": [{"card_id": "k1", "title": "港務日誌", "seen": True, "text": "x", "correct": True, "choice_of": {"bob": "k1"}},
                          {"card_id": "bad id", "title": "?", "seen": False}],
                "seen": ["k1", "<img>"], "answer": "k2"}
    L = lab(view=bad_view, controls={"sun": {"holder": None, "value_id": "a30", "rev": 0}, "nope": {"holder": "x"},
                                     "a b": {"holder": "x"}})
    win._on_message({"type": "EXP_LAB", "payload": {"lab": L}})     # 不經 server_message：模擬 Server 出錯多送
    got = exp_events(win, "EXP_LAB")[-1]["lab"]
    blob = json.dumps(got, ensure_ascii=False)
    for leak in ("order", "exclude", "correct", "choice_of", "answer", "bad id", "<img>"):
        assert leak not in blob, leak
    assert got["view"]["cards"] == [{"card_id": "k1", "title": "港務日誌", "seen": True, "text": "x"}]
    assert set(got["controls"]) == {"sun"}


def test_w4_director_forwarded_only_when_valid(win):
    on_island(win)
    win._on_message(server_message("EXP_DIRECTOR", DIRECTOR))
    win._on_message({"type": "EXP_DIRECTOR", "payload": {**DIRECTOR, "user": "bob", "score": 3}})
    win._on_message({"type": "EXP_DIRECTOR", "payload": {"text": "缺欄位"}})
    got = exp_events(win, "EXP_DIRECTOR")
    assert got[0] == DIRECTOR
    assert got[1:] == [DIRECTOR]            # 多餘欄位剝掉後照轉；缺欄位的不轉


def test_w4_guide_cached_and_replayed_after_state(win):
    """擴充房重連順序 EXP_WORLD → EXP_LAB → EXP_STATE → EXP_GUIDE；畫面重新載入時照同樣順序重送。"""
    on_island(win)
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win._on_message(server_message("EXP_GUIDE", GUIDE))
    win._on_message({"type": "EXP_GUIDE", "payload": {"turn_id": -1, "mode": "dance"}})   # 不合格：不轉、不快取
    assert exp_events(win, "EXP_GUIDE") == [GUIDE]
    win.screen = "explore"
    win.bridge.sent.clear()
    win.push_all()
    order = [e["type"] for e in win.bridge.sent if e["kind"] == "exp"]
    assert order == ["EXP_WORLD", "EXP_LAB", "EXP_STATE", "EXP_GUIDE"]
    assert exp_events(win, "EXP_GUIDE") == [GUIDE]


def test_w4_new_world_drops_cached_guide(win):
    on_island(win)
    win._on_message(server_message("EXP_GUIDE", GUIDE))
    from client.tests.test_lab_app import WORLD
    win._on_message(server_message("EXP_WORLD", WORLD))
    assert "EXP_GUIDE" not in win.exp


def test_w4_battle_pick_reason_whitelisted(win):
    on_island(win)
    ok = {"encounter_id": "z1-boss", "battle": {"round": 1}, "pick_reason": {"reason_key": "boss.misconception", "point_id": "p2"}}
    win._on_message(server_message("EXP_BATTLE", ok))
    win._on_message({"type": "EXP_BATTLE", "payload": {**ok, "pick_reason": {"reason_key": "x", "point_id": "p2", "user": "bob"}}})
    win._on_message({"type": "EXP_BATTLE", "payload": {**ok, "pick_reason": "free text"}})
    got = exp_events(win, "EXP_BATTLE")
    assert got[0]["pick_reason"] == {"reason_key": "boss.misconception", "point_id": "p2"}
    assert got[1]["pick_reason"] == {"reason_key": "x", "point_id": "p2"}
    assert got[2]["pick_reason"] is None


def test_w4_guide_and_idle_sent_and_results_forwarded(win):
    on_island(win)
    assert win.send("EXP_GUIDE", {"action": "hidden"}) is None
    win.ws.sent[-1][2](server_message("RESULT", {"guide": {**GUIDE, "mode": "hidden"}}) | {"req_id": 1})
    r = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_GUIDE"][-1]
    assert r["ok"] is True and r["payload"]["guide"]["mode"] == "hidden"
    assert win.send("EXP_IDLE", {}) is None
    win.ws.sent[-1][2](server_message("RESULT", {"landmark": {"landmark_id": "lm-tower", "zone": 1}}) | {"req_id": 2})
    r = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_IDLE"][-1]
    assert r["payload"]["landmark"] == {"landmark_id": "lm-tower", "zone": 1}
    assert win.send("EXP_GUIDE", {"action": "dance"})           # Client 先擋


def test_w4_idle_result_landmark_whitelisted(win):
    """protocol §3 EXP_IDLE RESULT：landmark 只留 IdleLandmark 欄位；形狀不對 → null（縱深防禦，AC-EAI-08）。"""
    on_island(win)
    win.send("EXP_IDLE", {})
    win.ws.sent[-1][2](server_message("RESULT", {"landmark": {"landmark_id": "lm-tower", "zone": 1, "who": "乙"}}) | {"req_id": 3})
    r = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_IDLE"][-1]
    assert r["payload"]["landmark"] == {"landmark_id": "lm-tower", "zone": 1}
    win.send("EXP_IDLE", {})
    win.ws.sent[-1][2](server_message("RESULT", {"landmark": {"landmark_id": "<b>", "zone": "x"}}) | {"req_id": 4})
    r = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_IDLE"][-1]
    assert r["payload"]["landmark"] is None



def test_w4_draft_marker_notice_and_draft_only_in_replies(win):
    """protocol §3 EAI P1-A（aa5a347）：members[].has_draft 只是布林標記；草稿內容只在 EXP_LAB RESULT.private.draft，
    推播與快取都不留；view／item 的 notice（PM-3 虛構練習）只留 {label, text}。"""
    on_island(win)
    L = lab(members=[{"user": "alice", "status": "working", "online": True, "has_draft": True, "draft": "LEAK1"},
                     {"user": "bob", "status": "working", "online": True, "has_draft": "yes"}],
            view={**VIEW, "notice": {"label": "虛構練習", "text": "虛構港史練習資料，不作史實引用", "x": "LEAK2"}})
    win._on_message({"type": "EXP_LAB", "payload": {"lab": L}})
    got = exp_events(win, "EXP_LAB")[-1]["lab"]
    assert [m.get("has_draft") for m in got["members"]] == [True, False]
    assert got["view"]["notice"] == {"label": "虛構練習", "text": "虛構港史練習資料，不作史實引用"}
    assert "LEAK" not in json.dumps(got, ensure_ascii=False)
    priv = {"lab_id": "L1", "stage": "evidence", "draft": {"author": "bob", "role": "reader", "text": "LEAK3"},
            "item": {"item_id": "hh", "notice": {"label": "虛構練習", "text": "t"}}}
    win._on_message({"type": "EXP_STATE", "payload": {**win.exp.get("EXP_STATE", {}), "private": priv}})
    st = exp_events(win, "EXP_STATE")[-1]
    assert "LEAK3" not in json.dumps(st, ensure_ascii=False) and st["private"]["item"]["notice"]["label"] == "虛構練習"
    # shared/protocol.py 的 ExpLabPayload 還沒有 draft／draft_view（已回報），這裡用任一合法 EXP_LAB 動作的 RESULT 驗回覆路徑：
    # 重連後作者本人的草稿就在 EXP_LAB 回覆的 private.draft
    assert win.send("EXP_LAB", {"lab_id": "L1", "action_id": "o-1", "action": "observe"}) is None
    win.ws.sent[-1][2](server_message("RESULT", {"private": {"lab_id": "L1", "stage": "evidence",
                                                             "draft": {"author": "alice", "role": "reader", "text": "日期先後", "score": 3}}}) | {"req_id": 5})
    r = [e for e in win.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_LAB"][-1]
    assert r["payload"]["private"]["draft"] == {"author": "alice", "role": "reader", "text": "日期先後"}
    assert "draft" not in (win.exp["EXP_STATE"].get("private") or {})       # 不進快取（重連快照不得帶草稿）


FOLLOWUP = {"intent": "counterexample", "asker": "apprentice", "card": "why", "prompt": "如果太陽更低，影子會怎樣？",
            "modality": "choice", "point_name": "一天中的變化", "bonus_eligible": True,
            "choices": [{"choice_id": "c_yes", "text": "變長"}, {"choice_id": "c_no", "text": "變短"}]}


def test_w4b_followup_whitelisted_and_continue_flag_and_demo_cite(win):
    """protocol「追問、示範與私人欄位」：talk.followup 只留 Followup.public() 欄位（不帶答案或更正）；
    private.can_continue_solo 只收布林；EXP_GUIDE.line.cite 保留（字串或 null）。"""
    on_island(win)
    talk = {"encounter_id": "z1-v1", "stage": "followup", "point_name": "一天中的變化", "question": "q",
            "followup": {**FOLLOWUP, "answer_choice": "c_yes", "correction": "LEAK-C", "choices": FOLLOWUP["choices"] + [{"choice_id": "c_x", "text": "x", "correct": True}]}}
    priv = {"lab_id": "L1", "stage": "locked", "can_continue_solo": True}
    win._on_message({"type": "EXP_STATE", "payload": {**win.exp.get("EXP_STATE", {}), "talk": talk, "private": priv}})
    st = exp_events(win, "EXP_STATE")[-1]
    f = st["talk"]["followup"]
    assert "answer_choice" not in f and "LEAK-C" not in json.dumps(st, ensure_ascii=False) and "correct" not in json.dumps(f["choices"])
    assert f["choices"][:2] == FOLLOWUP["choices"] and f["asker"] == "apprentice" and f["modality"] == "choice"
    assert st["private"]["can_continue_solo"] is True
    win._on_message({"type": "EXP_STATE", "payload": {**st, "private": {**priv, "can_continue_solo": "yes"}}})
    assert exp_events(win, "EXP_STATE")[-1]["private"]["can_continue_solo"] is False
    g = {**GUIDE, "line": {**GUIDE["line"], "intent_id": "demo", "cite": "國中自然 第三冊"}}
    win._on_message({"type": "EXP_GUIDE", "payload": g})
    assert exp_events(win, "EXP_GUIDE")[-1]["line"]["cite"] == "國中自然 第三冊"
    win._on_message({"type": "EXP_GUIDE", "payload": {**g, "line": {**g["line"], "cite": 3}}})
    assert exp_events(win, "EXP_GUIDE")[-1]["line"]["cite"] is None
