"""G01 W5（G10）：回港卡、登島目標、回顧的協定模型與私人性（protocol「EAI W5（G10）」）。"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared import protocol as P
from shared.protocol import parse_client_message, server_message

CARD = {"pack_id": "test-pack", "card_id": "card_1", "kind": "supported_retry", "template_id": "port_retry_1",
        "text": "下次先自己再試一次日影的排序。", "target": {"concept_id": "seasons", "point_id": "p1", "zone": 1},
        "reason_key": "corrected_once"}
GOAL = {"goal_id": "goal_1", "kind": "supported_retry", "state": "swapped", "encounter_id": "z1-v2", "zone": 1,
        "template_id": "goal_retry_1", "text": "到第一區找村民再排一次。", "from_card": True}
RECAP = {"facts": [{"fact_id": "f_ok_1", "text": "你排對了竿影的順序。"}], "source": "rule"}


def test_port_card_shapes():
    assert server_message("EXP_PORT_CARD", CARD)
    assert server_message("EXP_PORT_CARD", {**CARD, "target": {"concept_id": "seasons", "point_id": "p1"}})
    assert server_message("EXP_PORT_CARD", {**CARD, "kind": "none", "target": None})
    assert "EXP_PORT_CARD" in P.PRIVATE_ONLY_TYPES and P.is_private_only({"type": "EXP_PORT_CARD"})
    assert set(P.PORT_KINDS) == {"try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due",
                                "sure_wrong", "none"}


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
    for bad in ({**RECAP, "source": "teacher"}, {**RECAP, "facts": [{"fact_id": "f", "kind": "boast", "text": "x"}]},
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
    {"x": {"seen_variants": ["sa-p2-bamboo"]}},
    {"x": {"teach_check": {"claim": {}}}},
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
        P.check_port_check_result({"teach_check": v})
    P.check_port_check_result({"teach_check": None})                 # 新島上沒有可示範的新場景
    assert views[0]["result"] is None and views[1]["result"]["verdict"] in ("ok", "wrong")
    for bad in ({}, {"teach_check": views[0], "state": tc.state}, {"teach_check": {**views[0], "answer": "x"}}):
        with pytest.raises(ValueError):
            P.check_port_check_result(bad)


def test_the_card_no_longer_carries_a_view(tc):
    with pytest.raises(ValueError):
        server_message("EXP_PORT_CARD", {**TC_CARD, "teach_check": tc.public()})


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
    assert check().action is None                                       # 開始（已開始就重送同一畫面）
    assert check(action="change_condition").choice_id is None
    assert check(action="missing_evidence", choice_id="c_sun_higher").choice_id == "c_sun_higher"
    assert check(action="finish").action == "finish"
    for bad in ({"action": "missing_evidence"}, {"action": "finish", "choice_id": "c1"}, {"choice_id": "c1"},
                {"action": "accept"}, {"card_id": "card_1", "action": "finish"}, {"action": "finish", "action_id": "a"}):
        with pytest.raises(P.ProtocolError) as e:
            check(**bad)
        assert e.value.code == P.ErrorCode.INVALID_MESSAGE


# ---------------------------------------------------------------- lab-engine 的真卡（port.choose_card／port_card_of）

from types import SimpleNamespace                                       # noqa: E402

from backend.game.expedition import port                                # noqa: E402

LAB_NEXT = ("next.lesson_due", "next.sure_wrong", "next.supported", "next.try_yourself", "next.transfer")


def lab_card(pack, template_id=None, teach=False):
    nxt = {"concept_id": "solar-altitude", "next": {"template_id": template_id, "point_id": "p2", "basis": ["e1"]}}
    ctx = SimpleNamespace(context_key="sa-p2-two-poles", variant_id="sa-p2-two-poles", prompt="兩根竿子哪根影子長？",
                          variant_kind=("reverse",))
    c = port.choose_card({"concepts": [nxt] if template_id else []}, pack, eai={}, declined=[], visit_id="v1",
                         created_at=1.0, transfer_seam=lambda *a: ctx,
                         teach_seam=(lambda *a: "p2") if teach else (lambda *a: None))
    return {**port.PortMixin.port_card_of(None, "amy", {"eai_v1": {"port": {"card": c}}}), "pack_id": pack.pack_id}


def test_every_lab_card_fits_the_model(seasons):
    got = [lab_card(seasons, t) for t in LAB_NEXT] + [lab_card(seasons, teach=True), lab_card(seasons)]
    assert [c["kind"] for c in got] == ["lesson_due", "sure_wrong", "supported_retry", "try_yourself", "transfer",
                                        "teach_check", "none"]
    for c in got:
        assert server_message("EXP_PORT_CARD", c)
    assert set(got[4]["target"]) == {"concept_id", "point_id", "context_id", "variant_id"}
    assert got[-1]["text"] == "" and got[-1]["target"] is None
    with pytest.raises(ValueError):
        server_message("EXP_PORT_CARD", {**got[0], "text": ""})          # 只有 none 可以沒有句子


def test_lab_goals_and_recaps_fit_the_models(seasons):
    """lab-engine 的實際形狀：句框 ID 帶點、事實 ID 是事件 ID（帶冒號）、事實有 kind、沒有可說的事實時 facts 為空。"""
    goals = [{"goal_id": port.goal_id_for("v1", "z1-v2"), "kind": "try_yourself", "state": "landed",
              "encounter_id": "z1-v2", "zone": 1, "template_id": "next.try_yourself", "text": "自己試一次", "from_card": True},
             {"goal_id": port.goal_id_for("v1", "teach:pc_1"), "kind": "teach_check", "state": "landed",
              "encounter_id": None, "zone": None, "template_id": "port.teach_check", "text": "檢查學徒", "from_card": True}]
    for g in goals:
        assert server_message("EXP_STATE", state(g))
    with pytest.raises(ValueError):
        server_message("EXP_STATE", state({**goals[0], "zone": None}))     # 綁遭遇的目標一定有區域
    ev = [{"verb": "answered", "verdict": "ok", "concept_id": "solar-altitude", "point_id": "p1",
           "event_id": "att_a:answered:1"},
          {"verb": "answered", "verdict": "wrong", "concept_id": "solar-altitude", "point_id": "p2",
           "event_id": "att_a:answered:3"},                     # W5-19：修正要先有答錯
          {"verb": "variant", "verdict": "ok", "concept_id": "solar-altitude", "point_id": "p2",
           "event_id": "att_a:variant:2"}]
    for recap in (port.rule_recap(None, ev, seasons), port.rule_recap(None, [], seasons)):
        assert server_message("EXP_CLEAR", {"recap": recap})
        P.check_log_result({"log": [], "recap": recap})
    assert [f["kind"] for f in port.rule_recap(None, ev, seasons)["facts"]] == ["success", "repair"]


def test_w5_17_landing_goal_state_is_required():
    assert server_message("EXP_STATE", state({**GOAL, "state": "landed"}))
    free = {**GOAL, "state": "free", "encounter_id": None, "zone": None}
    assert server_message("EXP_STATE", state(free))                       # 自由探索：重新載入也看得到
    for bad in ({k: v for k, v in GOAL.items() if k != "state"},          # 必填
                {**GOAL, "state": "offered"},
                {**free, "zone": 1}, {**free, "encounter_id": "z1-v2"},  # free 不帶遭遇與區域
                {**free, "text": ""},
                {**GOAL, "state": "landed", "zone": None}):              # 綁遭遇一定有區域
        with pytest.raises(ValueError):
            server_message("EXP_STATE", state(bad))


# ---------------------------------------------------------------- W5-16：EXP_RECAP（AI 改寫的回顧，只送本人）

AI_RECAP = {"facts": [{"fact_id": "att_a:answered:1", "kind": "success", "text": "你獨立完成了「正午」。"}],
            "source": "ai"}


def test_w5_16_exp_recap_is_private_and_strict():
    assert server_message("EXP_RECAP", {"visit_id": "v_1", "recap": AI_RECAP})
    assert "EXP_RECAP" in P.PRIVATE_ONLY_TYPES and P.is_private_only({"type": "EXP_RECAP"})
    for bad in ({"visit_id": "v_1", "recap": {**AI_RECAP, "source": "rule"}},     # 只送 AI 採用的版本
                {"visit_id": "v_1", "recap": None},
                {"recap": AI_RECAP},
                {"visit_id": "v_1", "recap": AI_RECAP, "user": "bob"},
                {"visit_id": "v 1", "recap": AI_RECAP}):
        with pytest.raises(ValueError):
            server_message("EXP_RECAP", bad)
