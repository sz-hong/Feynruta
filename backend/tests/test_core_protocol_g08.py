"""G01 W5 G08：關主作答方式、組句題、迷霧追問、輸入方式的協定模型與私人性（protocol「EAI W5（G08）」）。"""
from __future__ import annotations

import json

import pytest

from shared import protocol as P
from shared.protocol import ErrorCode, ProtocolError, parse_client_message, server_message

OFFER = {"round": 2, "options": ["free", "compose"], "can_skip": True, "left_s": 30}
COMPOSE = {"qtype": "talk", "mode": "compose", "point_id": "p1", "point_name": "地軸傾斜", "prompt": "用證據排出季節的成因。",
           "evidence": [{"evidence_id": "ev_a", "text": "地軸傾斜約 23.5 度。"},
                        {"evidence_id": "ev_b", "text": "夏天太陽高度角比較大。"},
                        {"evidence_id": "ev_c", "text": "地球離太陽的距離一年變化很小。"}],
           "slots": 2}
BATTLE = {"hp": 6, "hp_max": 6, "round": 2, "max_rounds": 8, "members": [], "waiting": [], "last": [], "last_damage": 0}


def msg(t, payload, req_id=1):
    return parse_client_message({"type": t, "req_id": req_id, "payload": payload})


# ---------------------------------------------------------------- C→S EXP_BOSS_MODE

@pytest.mark.parametrize("mode", ["ready", "free", "compose", "skip"])
def test_boss_mode_accepts_the_four_modes(mode):
    m = msg("EXP_BOSS_MODE", {"encounter_id": "z0-boss", "round": 1, "mode": mode})
    assert (m.payload.encounter_id, m.payload.round, m.payload.mode) == ("z0-boss", 1, mode)


@pytest.mark.parametrize("bad", [
    {"encounter_id": "z0-boss", "round": 1, "mode": "auto"},
    {"encounter_id": "z0-boss", "round": 0, "mode": "free"},
    {"encounter_id": "z0-boss", "round": 65, "mode": "free"},
    {"encounter_id": "z0-boss", "round": "1", "mode": "free"},           # 確切型別
    {"encounter_id": "z0-boss", "round": True, "mode": "free"},
    {"encounter_id": "", "round": 1, "mode": "free"},
    {"encounter_id": "z0-boss", "mode": "free"},
    {"encounter_id": "z0-boss", "round": 1, "mode": "free", "extra": 1},
])
def test_boss_mode_is_strict(bad):
    with pytest.raises(ProtocolError) as e:
        msg("EXP_BOSS_MODE", bad)
    assert e.value.code == ErrorCode.INVALID_MESSAGE


# ---------------------------------------------------------------- S→C EXP_BATTLE 本人副本

def test_battle_owner_copy_shapes():
    assert server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "mode_offer": OFFER})
    assert server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE,
                                         "mode_offer": {**OFFER, "left_s": None}})
    assert server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "my_mode": "compose",
                                         "next_question": COMPOSE})
    assert server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "my_mode": "free",
                                         "next_question": {"qtype": "talk", "prompt": "講講看"}})
    assert server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "my_mode": "skip",
                                         "unanswered": {"round": 2, "reason": "skipped"}})
    for why in ("skipped", "timeout", "disconnected"):
        assert server_message("EXP_BATTLE", {"battle": BATTLE, "unanswered": {"round": 1, "reason": why}})


@pytest.mark.parametrize("bad", [
    {"mode_offer": {**OFFER, "options": ["free", "voice"]}},
    {"mode_offer": {**OFFER, "options": ["free", "free"]}},
    {"mode_offer": {**OFFER, "options": []}},
    {"mode_offer": {**OFFER, "point_id": "p1"}},                    # 不透露重點
    {"mode_offer": {**OFFER, "concept_id": "seasons"}},             # 不透露概念
    {"mode_offer": {**OFFER, "left_s": -1}},
    {"mode_offer": {**OFFER, "left_s": 1.5}},
    {"mode_offer": {**OFFER, "can_skip": "yes"}},
    {"mode_offer": {k: v for k, v in OFFER.items() if k != "can_skip"}},
    {"mode_offer": OFFER, "next_question": COMPOSE},                # 先選再看題
    {"mode_offer": OFFER, "my_mode": "free"},
    {"my_mode": "voice"},
    {"my_mode": "free", "next_question": COMPOSE},                  # 方式與題目不符
    {"unanswered": {"round": 1, "reason": "wrong"}},
    {"unanswered": {"round": 1, "reason": "timeout", "ms": 3}},
])
def test_battle_owner_copy_is_strict(bad):
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, **bad})


@pytest.mark.parametrize("leak", ["answers", "answer", "distractor_reason", "examples", "status", "source", "order"])
def test_compose_question_never_carries_answers(leak):
    q = {**COMPOSE, leak: [["ev_a", "ev_b"]] if leak in ("answers", "answer", "order") else "x"}
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {"battle": BATTLE, "my_mode": "compose", "next_question": q})
    ev = {**COMPOSE, "evidence": [{**COMPOSE["evidence"][0], leak: "x"}] + COMPOSE["evidence"][1:]}
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {"battle": BATTLE, "my_mode": "compose", "next_question": ev})


@pytest.mark.parametrize("bad", [
    {**COMPOSE, "slots": 0},
    {**COMPOSE, "slots": 9},
    {**COMPOSE, "evidence": COMPOSE["evidence"][:1]},
    {**COMPOSE, "evidence": [COMPOSE["evidence"][0], COMPOSE["evidence"][0]]},     # 證據 ID 不重複
    {**COMPOSE, "slots": 4},                                                       # slots ≤ 證據張數
    {**COMPOSE, "qtype": "chain"},
])
def test_compose_question_is_strict(bad):
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {"battle": BATTLE, "my_mode": "compose", "next_question": bad})


@pytest.mark.parametrize("key,val", [("mode_offer", OFFER), ("my_mode", "free"), ("next_question", COMPOSE),
                                     ("unanswered", {"round": 1, "reason": "timeout"})])
def test_owner_fields_are_private_only(key, val):
    m = server_message("EXP_BATTLE", {"battle": BATTLE, key: val} if key != "next_question"
                       else {"battle": BATTLE, "my_mode": "compose", key: val})
    assert P.is_private_only(m)
    assert not P.is_private_only(server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE}))


@pytest.mark.parametrize("key,val", [("mode_offer", OFFER), ("my_mode", "free"), ("next_question", COMPOSE),
                                     ("unanswered", {"round": 1, "reason": "timeout"})])
def test_owner_fields_never_in_the_public_battle_or_broadcasts(key, val):
    with pytest.raises(ValueError):
        server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": {**BATTLE, key: val}})
    for t in ("EXP_RALLY", "EXP_ENCOUNTER_UPDATE", "EXP_WORLD", "EXP_PLAYERS", "EXP_SHARED", "EXP_SCENE", "EXP_LAB"):
        with pytest.raises(ValueError):
            server_message(t, {"encounter_id": "z0-boss", "deep": [{key: val}]})


def test_boss_mode_result_shapes():
    P.check_boss_mode_result({"mode_offer": OFFER})
    P.check_boss_mode_result({"my_mode": "compose", "next_question": COMPOSE})
    P.check_boss_mode_result({"my_mode": "free", "next_question": {"qtype": "talk", "prompt": "講講看"}})
    P.check_boss_mode_result({"my_mode": "skip", "unanswered": {"round": 2, "reason": "skipped"}})
    for bad in ({}, {"mode_offer": OFFER, "my_mode": "free"}, {"my_mode": "compose"},
                {"my_mode": "skip", "next_question": COMPOSE}, {"my_mode": "compose", "next_question": {**COMPOSE, "answers": []}},
                {"mode_offer": {**OFFER, "topic": "x"}}, {"my_mode": "free", "next_question": {"q": 1}, "extra": 1}):
        with pytest.raises(ValueError):
            P.check_boss_mode_result(bad)


# ---------------------------------------------------------------- EXP_ANSWER 組句

def test_compose_answer_list_form():
    m = msg("EXP_ANSWER", {"encounter_id": "z0-boss", "level": 2, "answer": ["ev_b", "ev_a"]})
    P.check_compose_answer(m.payload.answer, COMPOSE)
    for bad in (["ev_a"], ["ev_a", "ev_a"], ["ev_a", "ev_x"], ["ev_a", "ev_b", "ev_c"], "ev_a ev_b", 1,
                {"sentence_id": "ev_a"}):
        with pytest.raises(ProtocolError) as e:
            P.check_compose_answer(bad, COMPOSE)
        assert e.value.code == ErrorCode.INVALID_MESSAGE


# ---------------------------------------------------------------- 迷霧追問 asker monster

FOLLOW = {"intent": "counterexample", "asker": "monster", "card": "card_1", "prompt": "哪一筆觀察推翻了這句話？",
          "modality": "choice", "point_name": "地軸傾斜", "bonus_eligible": False,
          "choices": [{"choice_id": "c1", "text": "冬天太陽比較低"}, {"choice_id": "c2", "text": "距離一樣"}]}


def test_followup_asker_monster():
    assert server_message("EXP_STATE", {"talk": {"stage": "followup", "followup": FOLLOW}})
    with pytest.raises(ValueError):
        server_message("EXP_STATE", {"talk": {"stage": "followup", "followup": {**FOLLOW, "asker": "boss"}}})


# ---------------------------------------------------------------- input_mode（G11 預留）

def test_input_mode_on_typed_answers():
    a = msg("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "因為地軸傾斜"})
    assert a.payload.input_mode == "text"
    assert msg("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "因為地軸傾斜",
                              "input_mode": "voice"}).payload.input_mode == "voice"
    t = msg("EXP_TALK", {"encounter_id": "z0-v1", "stage": "retell", "text": "再講一次", "input_mode": "voice"})
    assert t.payload.input_mode == "voice"
    assert msg("EXP_TALK", {"encounter_id": "z0-v1", "stage": "retell", "text": "再講一次"}).payload.input_mode == "text"


@pytest.mark.parametrize("t,payload", [
    ("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "x", "input_mode": "speech"}),
    ("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": 1, "input_mode": "voice"}),          # 沒有文字
    ("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": ["a", "b"], "input_mode": "voice"}),
    ("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "x", "input_mode": None}),
    ("EXP_TALK", {"encounter_id": "z0-v1", "stage": "followup", "choice_id": "c1", "input_mode": "voice"}),
    ("EXP_TALK", {"encounter_id": "z0-v1", "stage": "followup", "skip": True, "input_mode": "voice"}),
    ("EXP_TALK", {"encounter_id": "z0-v1", "stage": "retell", "text": "x", "input_mode": "Voice"}),
])
def test_input_mode_is_strict(t, payload):
    with pytest.raises(ProtocolError):
        msg(t, payload)


def test_input_mode_text_is_the_same_message_as_before():
    """T4：除 input_mode 外逐欄相同；預設 text 不改變其他欄位。"""
    a = msg("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "因為地軸傾斜"}).payload.model_dump()
    b = msg("EXP_ANSWER", {"encounter_id": "z0-v1", "level": 2, "answer": "因為地軸傾斜", "input_mode": "voice"}).payload.model_dump()
    assert {k: v for k, v in a.items() if k != "input_mode"} == {k: v for k, v in b.items() if k != "input_mode"}


def test_followup_allow_text():
    """lab-engine 的迷霧追問 Followup.public() 帶 allow_text（選項之外也可文字回應）；嚴格布林、預設 False。"""
    assert server_message("EXP_STATE", {"talk": {"stage": "followup", "followup": {**FOLLOW, "allow_text": True}}})
    assert P.FollowupView.model_validate(FOLLOW).allow_text is False
    for bad in ("yes", 1, None):
        with pytest.raises(ValueError):
            server_message("EXP_STATE", {"talk": {"stage": "followup", "followup": {**FOLLOW, "allow_text": bad}}})


# ---------------------------------------------------------------- 選方式前不洩題目重點（pick_reason 帶 point_id）

PICK = {"reason_key": "weakest_point", "point_id": "p1"}


def test_battle_owner_copy_rejects_pick_reason_with_mode_offer():
    with pytest.raises(ValueError, match="pick_reason"):
        server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "mode_offer": OFFER,
                                      "pick_reason": PICK})
    server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "pick_reason": PICK})   # 非方式回合照舊
    server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "my_mode": "free",
                                  "next_question": {"qtype": "talk"}, "pick_reason": PICK})          # 選完才可附


def test_boss_mode_result_rejects_pick_reason_with_mode_offer():
    with pytest.raises(ValueError):
        P.check_boss_mode_result({"mode_offer": OFFER, "pick_reason": PICK})


def test_interact_result_check_rejects_pick_reason_with_mode_offer():
    enc = {"encounter_id": "z0-boss"}
    with pytest.raises(ValueError, match="pick_reason"):
        P.check_boss_entry_result({"encounter": enc, "mode_offer": OFFER, "pick_reason": PICK})
    with pytest.raises(ValueError):                                   # 本人欄位一致性同 EXP_BATTLE
        P.check_boss_entry_result({"encounter": enc, "mode_offer": OFFER, "next_question": {"qtype": "talk"}})
    P.check_boss_entry_result({"encounter": enc, "mode_offer": OFFER})
    P.check_boss_entry_result({"encounter": enc, "pick_reason": PICK})
    P.check_boss_entry_result({})


def test_owner_battle_after_the_choice_may_carry_pick_reason():
    """lab-engine：選完 free／compose 後另送本人 EXP_BATTLE {encounter_id, battle, my_mode, next_question, pick_reason}。"""
    for q, m in (({"type": "talk", "point_id": "p1"}, "free"), (COMPOSE, "compose")):
        server_message("EXP_BATTLE", {"encounter_id": "z0-boss", "battle": BATTLE, "my_mode": m, "next_question": q,
                                      "pick_reason": PICK})
