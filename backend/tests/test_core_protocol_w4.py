"""G01 W4 X-8：P1-A 的新協定訊息（protocol「EAI P1-A（W4）」）。嚴格模型：多餘欄位、錯型別、未知值一律拒絕。"""
from __future__ import annotations

import pytest

from shared import protocol as P
from shared.protocol import ProtocolError, parse_client_message, server_message


def parse(t, payload):
    return parse_client_message({"type": t, "req_id": 1, "payload": payload})


def lab(action, **kw):
    return {"lab_id": "lab_1", "action_id": "a1", "action": action, **kw}


# ---------------------------------------------------------------- C→S

@pytest.mark.parametrize("action", ["follow", "hidden", "muted", "help"])
def test_exp_guide_request_actions(action):
    assert parse("EXP_GUIDE", {"action": action}).payload.action == action


@pytest.mark.parametrize("payload", [{}, {"action": "dance"}, {"action": "follow", "user": "bob"}, {"action": 1}])
def test_exp_guide_request_is_strict(payload):
    with pytest.raises(ProtocolError):
        parse("EXP_GUIDE", payload)


def test_exp_idle_takes_no_fields():
    assert parse("EXP_IDLE", {}).type == "EXP_IDLE"
    with pytest.raises(ProtocolError):
        parse("EXP_IDLE", {"zone": 2})


@pytest.mark.parametrize("action", ["continue_solo", "role_yield"])
def test_new_lab_actions_take_only_the_common_fields(action):
    assert parse("EXP_LAB", lab(action)).payload.action == action
    with pytest.raises(ProtocolError):
        parse("EXP_LAB", lab(action, control_id="sun"))
    with pytest.raises(ProtocolError):
        parse("EXP_LAB", lab(action, rev=1))


@pytest.mark.parametrize("cid", ["sun", "page", "mark", "compare", "reason_draft"])
def test_move_and_take_accept_registered_controls(cid):
    assert parse("EXP_LAB", lab("move", control_id=cid, value_id="v", rev=0)).payload.control_id == cid
    assert parse("EXP_LAB", lab("take", control_id=cid, rev=0)).payload.control_id == cid


def test_unregistered_control_is_rejected_until_registered(monkeypatch):
    monkeypatch.setattr(P, "LAB_CONTROL_IDS", set(P.LAB_CONTROL_IDS))
    with pytest.raises(ProtocolError):
        parse("EXP_LAB", lab("take", control_id="dial", rev=0))
    P.register_lab_control_ids(["dial"])
    assert parse("EXP_LAB", lab("take", control_id="dial", rev=0)).payload.control_id == "dial"
    with pytest.raises(ValueError):
        P.register_lab_control_ids(["bad id!"])


# ---------------------------------------------------------------- S→C

DIRECTOR = {"suggestion_id": "s1", "intent": "counterexample", "reason_key": "director.sure_wrong",
            "text": "去看看另一根桿子？", "option_id": "enc-2", "point_id": None}
GUIDE = {"turn_id": 3, "mode": "follow", "memory": [{"concept_id": "c1", "point_id": "p1", "state": "practising"}],
         "line": {"intent_id": "ask_why", "template_id": "t1", "text": "為什麼？", "source": "template"}}


def test_exp_director_payload_is_strict():
    assert server_message("EXP_DIRECTOR", DIRECTOR)["payload"] == DIRECTOR
    for bad in ({**DIRECTOR, "user": "amy"}, {k: v for k, v in DIRECTOR.items() if k != "reason_key"},
                {**DIRECTOR, "option_id": 3}):
        with pytest.raises(ValueError):
            server_message("EXP_DIRECTOR", bad)


def test_exp_guide_push_is_strict():
    assert server_message("EXP_GUIDE", GUIDE)["payload"] == GUIDE
    assert server_message("EXP_GUIDE", {**GUIDE, "line": None})["payload"]["line"] is None
    for bad in ({**GUIDE, "mode": "loud"}, {**GUIDE, "line": {**GUIDE["line"], "source": "peer"}},
                {**GUIDE, "memory": [{"concept_id": "c1", "point_id": "p1", "state": "x", "who": "bob"}]},
                {**GUIDE, "secret": 1}):
        with pytest.raises(ValueError):
            server_message("EXP_GUIDE", bad)


def test_battle_pick_reason_is_validated_when_present():
    base = {"encounter_id": "b1", "battle": {"hp": 3}}
    assert server_message("EXP_BATTLE", base)["payload"] == base           # 既有的副本照舊
    ok = {**base, "pick_reason": {"reason_key": "boss.sure_wrong_new_context", "point_id": "p1"}}
    assert server_message("EXP_BATTLE", ok)["payload"] == ok
    assert server_message("EXP_BATTLE", {**base, "pick_reason": None})["payload"]["pick_reason"] is None
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {**base, "pick_reason": {"reason_key": "x", "point_id": "p1", "user": "amy"}})


def test_lab_view_whitelist():
    view = {"model": "evidence_cards", "seen": ["c1"],
            "cards": [{"card_id": "c1", "title": "碼頭", "seen": True, "text": "…", "date": "1901-02-03", "source": "港誌"},
                      {"card_id": "c2", "title": "船廠", "seen": False}]}
    msg = server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "view": view}})
    assert msg["payload"]["lab"]["view"] == view
    for bad in ({**view, "order": ["c1", "c2"]}, {**view, "answer": "a_first"},
                {**view, "cards": [{"card_id": "c1", "title": "碼頭", "seen": True, "exclude": True}]}):
        with pytest.raises(ValueError):
            server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "view": bad}})
    assert server_message("EXP_LAB", {"lab": {"lab_id": "lab_1"}})       # 沒有 view（日影 P0）照舊


def test_idle_and_guide_results_have_models():
    assert P.ExpIdleResult.model_validate({"landmark": {"landmark_id": "lm1", "zone": 2}}).landmark.zone == 2
    assert P.ExpIdleResult.model_validate({"landmark": None}).landmark is None
    with pytest.raises(ValueError):
        P.ExpIdleResult.model_validate({"landmark": {"landmark_id": "lm1", "zone": 2, "x": 1.0}})
    assert P.ExpGuideResult.model_validate({"guide": GUIDE}).guide.turn_id == 3


def test_private_only_types():
    assert P.PRIVATE_ONLY_TYPES == {"EXP_DIRECTOR", "EXP_GUIDE", "EXP_PORT_CARD", "EXP_RECAP"}   # W5：回港卡
    assert P.is_private_only({"type": "EXP_BATTLE", "payload": {"pick_reason": None}})
    assert not P.is_private_only({"type": "EXP_BATTLE", "payload": {"battle": {}}})
    assert P.is_private_only({"type": "EXP_DIRECTOR", "payload": DIRECTOR})


def test_lab_action_lists():
    """P0 清單不變（客戶端 SPEC-UI §7.1 依它檢查）；W4 新增的另列，伺服器接受兩者的聯集。"""
    assert "continue_solo" not in P.LAB_ACTIONS and "role_yield" not in P.LAB_ACTIONS
    assert P.LAB_ACTIONS_P1A == ("continue_solo", "role_yield", "draft", "draft_view")
    assert P.LAB_ACTIONS_ALL == P.LAB_ACTIONS + P.LAB_ACTIONS_P1A
    assert set(P.LAB_ACTIONS_ALL) == set(P._LAB_FIELDS)
