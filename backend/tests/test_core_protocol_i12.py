"""G01 W4c：W4 整合裁定 I-12～I-16 的協定模型（protocol「追問、示範與私人欄位」）。"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from shared import protocol as P
from shared.protocol import parse_client_message, server_message

FU = {"intent": "causal_link", "asker": "apprentice", "card": "choice", "prompt": "哪一張先發生？",
      "modality": "choice", "point_name": "太陽高度", "bonus_eligible": False,
      "choices": [{"choice_id": "c1", "text": "正午竿影變短"}, {"choice_id": "c2", "text": "日照時間變長"}]}
TEXT_FU = {k: v for k, v in FU.items() if k != "choices"} | {"modality": "text", "intent": "observe", "card": "observe"}


def talk_state(**talk):
    return {"talk": {"encounter_id": "z1-v1", "stage": "followup", "point_name": "太陽高度", "original": None,
                     "question": "哪一張先發生？", "peer_hint": False, **talk}}


# ---------------------------------------------------------------- I-12 追問（S→C）

@pytest.mark.parametrize("fu", [FU, TEXT_FU, {**TEXT_FU, "asker": "villager", "bonus_eligible": True}])
def test_followup_view_accepts_the_ruled_shapes(fu):
    assert P.FollowupView.model_validate(fu)
    assert server_message("EXP_STATE", talk_state(followup=fu))


@pytest.mark.parametrize("bad", [
    {**FU, "asker": "teacher"},
    {**FU, "modality": "voice"},
    {k: v for k, v in FU.items() if k != "choices"},                 # choice 卻沒有選項
    {**TEXT_FU, "choices": FU["choices"]},                             # text 卻帶選項
    {**FU, "choices": [{"choice_id": "c1", "text": "x", "correct": True}]},
    {**FU, "bonus_eligible": "yes"},
    {k: v for k, v in FU.items() if k != "point_name"},
])
def test_followup_view_is_strict(bad):
    with pytest.raises(ValidationError):
        P.FollowupView.model_validate(bad)


LEAKS = [
    ("answer_card", lambda: talk_state(followup={**FU, "answer_card": {"name": "太陽高度", "content": "CANARY"}})),
    ("answer_choice", lambda: talk_state(followup={**FU, "answer_choice": "c1"})),
    ("correction", lambda: talk_state(followup={**FU, "correction": "CANARY"})),
    ("misconception_id", lambda: talk_state(followup={**FU, "misconception_id": "m-closer"})),
    ("talk.correction", lambda: talk_state(followup=FU, correction="CANARY", source="課本")),   # 略過之前
    ("talk.answer_card", lambda: talk_state(answer_card={"name": "n", "content": "CANARY"})),
    ("private.result.followup", lambda: {"private": {"result": {"followup": {**FU, "correction": "CANARY"}}}}),
    ("misconception_ids", lambda: {"private": {"result": {"misconception_ids": ["m-closer"]}}}),
    ("wrongs", lambda: {"private": {"wrongs": ["CANARY"]}}),
]


@pytest.mark.parametrize("name,payload", LEAKS, ids=[n for n, _ in LEAKS])
@pytest.mark.parametrize("msg_type", ["EXP_STATE", "EXP_LAB", "EXP_WORLD", "EXP_SCENE"])
def test_followup_answer_fields_never_leave_in_pushes_or_state(name, payload, msg_type):
    with pytest.raises(ValueError):
        server_message(msg_type, payload())


def test_after_the_answer_the_talk_result_may_carry_the_correction():
    res = {"encounter_id": "z1-v1", "stage": "followup", "verdict": "wrong",
           "correction": {"correction": "太陽高度角越大，竿影越短。", "source": "課本 p.12"}}
    assert server_message("EXP_TALK", res)
    assert P.check_talk_result({"talk_result": res}) is None
    with pytest.raises(ValidationError):
        P.check_talk_result({"talk_result": {**res, "correction": {"correction": "x", "source": "s", "extra": 1}}})
    with pytest.raises(ValueError):
        server_message("EXP_TALK", {**res, "correction": {"correction": "x"}})


# ---------------------------------------------------------------- I-12 追問（C→S EXP_TALK）

def talk(**pl):
    return parse_client_message({"type": "EXP_TALK", "req_id": 1,
                                 "payload": {"encounter_id": "z1-v1", "stage": "followup", **pl}}).payload


def test_exp_talk_takes_exactly_one_of_text_or_choice_id_or_skip():
    assert talk(text="竿影變短").text == "竿影變短"
    assert talk(choice_id="c1").choice_id == "c1"
    assert talk(skip=True).skip is True
    for bad in ({}, {"text": "竿影", "choice_id": "c1"}, {"choice_id": ""}, {"choice_id": "c 1"},
                {"choice_id": "c1", "stage": "retell"}):
        with pytest.raises(P.ProtocolError) as e:
            talk(**bad)
        assert e.value.code == P.ErrorCode.INVALID_MESSAGE, bad


# ---------------------------------------------------------------- I-13 示範

def guide(line):
    return {"turn_id": 3, "mode": "follow", "memory": [], "line": line}


def test_guide_demo_line_carries_cite():
    line = {"intent_id": "demo", "template_id": "t-demo-1", "text": "看，竿影變短了。", "source": "template",
            "cite": "課本 p.12"}
    assert server_message("EXP_GUIDE", guide(line))
    assert server_message("EXP_GUIDE", guide({**line, "cite": None}))
    assert server_message("EXP_GUIDE", guide({k: v for k, v in line.items() if k != "cite"}))   # 未帶視同 null
    with pytest.raises(ValueError):
        server_message("EXP_GUIDE", guide({**line, "cite": 12}))
    plain = {k: v for k, v in line.items() if k != "cite"} | {"intent_id": "greet"}
    assert server_message("EXP_GUIDE", guide(plain))                    # 其他句不必帶


# ---------------------------------------------------------------- I-14 can_continue_solo

@pytest.mark.parametrize("value,ok", [(True, True), (False, True), ("true", False), (1, False), (None, False)])
def test_can_continue_solo_is_a_strict_bool(value, ok):
    reply = {"lab": {"lab_id": "lab_1"}, "private": {"stage": "locked", "can_continue_solo": value}}
    if ok:
        P.check_lab_result(reply)
        assert server_message("EXP_LAB", reply)
    else:
        with pytest.raises(ValueError):
            P.check_lab_result(reply)
        with pytest.raises(ValueError):
            server_message("EXP_LAB", reply)


# ---------------------------------------------------------------- I-15 draft／draft_view 的 RESULT.private

DRAFT = {"author": "amy", "role": "verifier", "text": "竿影越短太陽越高"}


@pytest.mark.parametrize("action", ["draft", "draft_view"])
def test_draft_result_private_holds_only_the_draft(action):
    P.check_lab_result({"lab": {"lab_id": "lab_1"}, "private": {"draft": DRAFT}}, action=action)
    for private in ({"draft": DRAFT, "stage": "locked"}, {"stage": "locked"}, {}):
        with pytest.raises(ValueError):
            P.check_lab_result({"private": private}, action=action)
    P.check_lab_result({"private": {"draft": DRAFT, "stage": "locked"}}, action="predict")   # 其他動作不限


# ---------------------------------------------------------------- I-16 LabView.notice

def test_lab_view_notice_is_label_and_text_or_null_and_no_current():
    assert P.LabView.model_validate({"model": "evidence_cards", "notice": {"label": "虛構練習", "text": "此題為練習。"}})
    assert P.LabView.model_validate({"model": "evidence_cards", "notice": None})
    for bad in ({"model": "m", "notice": {"label": "虛構練習", "text": "x", "kind": "fictional_practice"}},
                {"model": "m", "notice": {"label": "虛構練習"}},
                {"model": "m", "current": "a45"}):
        with pytest.raises(ValidationError):
            P.LabView.model_validate(bad)


def test_guide_line_dump_omits_a_null_cite_and_keeps_a_real_one():
    base = {"intent_id": "demo", "template_id": "t-demo-1", "text": "看。", "source": "template"}
    assert P.GuideLine.model_validate(base).model_dump() == base
    assert P.GuideLine.model_validate({**base, "cite": "課本"}).model_dump() == {**base, "cite": "課本"}
