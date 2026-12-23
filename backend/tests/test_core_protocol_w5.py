"""G01 W5（G10）：回港卡、登島目標、回顧的協定模型與私人性（protocol「EAI W5（G10）」）。"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared import protocol as P
from shared.protocol import parse_client_message, server_message

CARD = {"pack_id": "test-pack", "card_id": "card_1", "kind": "supported_retry", "template_id": "port_retry_1",
        "text": "下次先自己再試一次日影的排序。", "target": {"concept_id": "seasons", "point_id": "p1", "zone": 1},
        "reason_key": "corrected_once"}
GOAL = {"goal_id": "goal_1", "kind": "supported_retry", "encounter_id": "z1-v2", "zone": 1,
        "template_id": "goal_retry_1", "text": "到第一區找村民再排一次。", "from_card": True}
RECAP = {"facts": [{"fact_id": "f_ok_1", "text": "你排對了竿影的順序。"}], "source": "rule"}


def test_port_card_shapes():
    assert server_message("EXP_PORT_CARD", CARD)
    assert server_message("EXP_PORT_CARD", {**CARD, "target": {"concept_id": "seasons", "point_id": "p1"}})
    assert server_message("EXP_PORT_CARD", {**CARD, "kind": "none", "target": None})
    assert "EXP_PORT_CARD" in P.PRIVATE_ONLY_TYPES and P.is_private_only({"type": "EXP_PORT_CARD"})
    assert set(P.PORT_KINDS) == {"try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due", "none"}


@pytest.mark.parametrize("bad", [
    {**CARD, "kind": "boss"},
    {**CARD, "kind": "none"},                                       # none 不帶 target
    {**CARD, "target": None},                                       # 非 none 必須有 target
    {**CARD, "target": {**CARD["target"], "encounter_id": "z1-v2"}},   # 新島沒有舊的遭遇點
    {**CARD, "score": 3},
    {**CARD, "text": ""},
    {**CARD, "card_id": "card 1"},
    {k: v for k, v in CARD.items() if k != "pack_id"},
])
def test_port_card_is_strict(bad):
    with pytest.raises(ValueError):
        server_message("EXP_PORT_CARD", bad)


def choice(**pl):
    return parse_client_message({"type": "EXP_PORT_CHOICE", "req_id": 1, "payload": pl}).payload


def test_port_choice_payload():
    assert choice(card_id="card_1", action="accept").action == "accept"
    assert choice(card_id="card_1", action="decline").action == "decline"
    for bad in ({"card_id": "card_1"}, {"card_id": "card_1", "action": "later"}, {"action": "accept"},
                {"card_id": "card_1", "action": "accept", "pack_id": "x"}, {"card_id": "", "action": "accept"}):
        with pytest.raises(P.ProtocolError) as e:
            choice(**bad)
        assert e.value.code == P.ErrorCode.INVALID_MESSAGE


def state(goal):
    return {"private": {"stage": "idle", "landing_goal": goal}}


def test_landing_goal_in_private_state():
    assert server_message("EXP_STATE", state(GOAL))
    assert server_message("EXP_STATE", state({**GOAL, "encounter_id": None, "from_card": False}))
    assert server_message("EXP_STATE", state(None))
    for bad in ({**GOAL, "from_card": "yes"}, {**GOAL, "kind": "x"}, {**GOAL, "extra": 1},
                {k: v for k, v in GOAL.items() if k != "zone"}):
        with pytest.raises(ValueError):
            server_message("EXP_STATE", state(bad))


def test_recap_on_clear_and_log_result():
    assert server_message("EXP_CLEAR", {"recap": RECAP})
    assert server_message("EXP_CLEAR", {"recap": None})
    P.check_log_result({"log": [], "recap": RECAP})
    P.check_log_result({"log": []})
    for bad in ({**RECAP, "source": "teacher"}, {**RECAP, "facts": []},
                {**RECAP, "facts": [{"fact_id": "f", "text": "x"}] * 4},
                {**RECAP, "facts": [{"fact_id": "f", "text": "x", "user": "bob"}]}):
        with pytest.raises(ValueError):
            server_message("EXP_CLEAR", {"recap": bad})
        with pytest.raises(ValueError):
            P.check_log_result({"log": [], "recap": bad})


LEAKS = [
    {"lab": {"members": [{"user": "a", "status": "x", "online": True}]}, "port_card": CARD},
    {"players": [{"user": "a", "landing_goal": GOAL}]},
    {"me": {"port": {"card": CARD}}},
    {"recap": RECAP},
    {"x": {"declined": [["supported_retry", "seasons", "p1"]]}},
    {"x": {"last_context": {"seasons/p1": "ctx1"}}},
    {"x": {"recap_used": ["f1"]}},
]


@pytest.mark.parametrize("payload", LEAKS)
@pytest.mark.parametrize("msg_type", ["EXP_LAB", "EXP_WORLD", "EXP_SCENE"])
def test_port_fields_never_ride_on_shared_pushes(msg_type, payload):
    with pytest.raises(ValueError, match="port|landing_goal|recap|declined|last_context"):
        server_message(msg_type, payload)


# ---------------------------------------------------------------- 學徒檢查（W5-4、W5-12）

from backend.game.expedition import apprentice as ap          # noqa: E402
from backend.tests.test_expedition import seasons  # noqa: E402,F401（fixture）


@pytest.fixture
def tc(seasons):
    eai: dict = {}
    ap.on_settled(eai, seasons, ap.Fact(kind="talk_answered", concept_id="solar-altitude", point_id="p2",
                                        event_id="att_a:answered:1", verdict="ok"))
    return ap.teach_check_start(eai, seasons, concept_id="solar-altitude")


TC_CARD = {**CARD, "kind": "teach_check", "target": {"concept_id": "solar-altitude", "point_id": "p2"}}


def test_teach_check_views_from_companion_fit_the_model(tc, seasons):
    views = [tc.public()]
    pick = ap.teach_check_act(seasons, tc.state, "missing_evidence", choice_id=tc.view["evidence_choices"][0]["card_id"])
    views.append(pick.public())
    views.append(ap.teach_check_act(seasons, pick.state, "change_condition").public())
    views.append(ap.teach_check_act(seasons, tc.state, "finish").public())
    for v in views:
        assert P.TeachCheckView.model_validate(v)
        assert server_message("EXP_PORT_CARD", {**TC_CARD, "teach_check": v})
    assert views[0]["result"] is None and views[1]["result"]["verdict"] in ("ok", "wrong")


def test_teach_check_only_on_a_teach_check_card(tc):
    with pytest.raises(ValueError):
        server_message("EXP_PORT_CARD", {**CARD, "teach_check": tc.public()})
    assert server_message("EXP_PORT_CARD", {**TC_CARD, "teach_check": None})


def bad_views(v):
    res = {"verdict": "ok", "picked": v["evidence_choices"][0]["card_id"], "missing": v["evidence_choices"][0],
           "correction": "同一根桿子、太陽變高，影子就變短。", "source": "課本"}
    return [
        {**v, "result": res},                                                   # 還能指證據時不得有 result
        {**v, "actions": ["change_condition"], "result": {**res, "picked": "c_nope"}},
        {**v, "actions": ["change_condition"], "result": {**res, "verdict": "maybe"}},
        {**v, "actions": ["finish"], "done": True},                             # done 時沒有動作
        {**v, "actions": ["change_condition", "missing_evidence"]},             # 沒 done 一定能 finish
        {**v, "no_more_conditions": True},                                      # 沒有條件可換卻給 change_condition
        {**v, "speaker": "villager"},
        {**v, "answer": "c_sun_higher"},
        {**v, "actions": ["finish", "finish"]},
        {k: x for k, x in v.items() if k != "result"},
    ]


def test_teach_check_view_is_strict(tc):
    for bad in bad_views(tc.public()):
        with pytest.raises(ValidationError):
            P.TeachCheckView.model_validate(bad)


def check(**pl):
    return parse_client_message({"type": "EXP_PORT_CHECK", "req_id": 1, "payload": pl}).payload


def test_port_check_payload():
    assert check(card_id="card_1", action_id="a1", action="change_condition").choice_id is None
    assert check(card_id="card_1", action_id="a1", action="missing_evidence", choice_id="c_sun_higher").choice_id
    assert check(card_id="card_1", action_id="a1", action="finish").action == "finish"
    for bad in ({"card_id": "card_1", "action_id": "a1", "action": "missing_evidence"},
                {"card_id": "card_1", "action_id": "a1", "action": "finish", "choice_id": "c1"},
                {"card_id": "card_1", "action": "finish"},
                {"card_id": "card_1", "action_id": "a1", "action": "accept"}):
        with pytest.raises(P.ProtocolError) as e:
            check(**bad)
        assert e.value.code == P.ErrorCode.INVALID_MESSAGE
