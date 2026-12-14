"""SPEC-UI §7.1「兩端的範圍」validate_expedition 列：擴充房實驗訊息在送出前就要擋下格式不對的動作。

每一筆「合法」的例子同時以 shared/protocol.py 的 ExpLabPayload／ExpInteractPayload 驗證，確保
Client 端的檢查不會比協定寬（不合法的不送），也不會擋下協定允許的動作（fixture 不會漂移）。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from client.rules.validate import LAB_ACTIONS_P0, validate_expedition
from shared.protocol import CLIENT_PAYLOADS, LAB_ACTIONS

OK_LAB = [
    {"lab_id": "L1", "action_id": "a-1", "action": "join"},
    {"lab_id": "L1", "action_id": "a-2", "action": "start"},
    {"lab_id": "L1", "action_id": "a-3", "action": "predict", "choice_id": "inside", "level": 2},
    {"lab_id": "L1", "action_id": "a-4", "action": "predict", "choice_id": "outside", "level": 3, "use_charm": True},
    {"lab_id": "L1", "action_id": "a-5", "action": "observe"},
    {"lab_id": "L1", "action_id": "a-6", "action": "leave"},
    {"lab_id": "L1", "action_id": "a-7", "action": "move", "control_id": "sun", "value_id": "a45", "rev": 1},
    {"lab_id": "L1", "action_id": "a-8", "action": "yield"},
    {"lab_id": "L1", "action_id": "a-9", "action": "take", "control_id": "sun", "rev": 0},
    {"lab_id": "L1", "action_id": "a_10", "action": "evidence", "item_id": "sa-p2-ev",
     "choice_ids": ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]},
    {"lab_id": "L1", "action_id": "A" * 64, "action": "transfer", "item_id": "sa-p2-bamboo", "choice_ids": ["b_09"]},
]

BAD_LAB = [
    ("lab_id 空", {"lab_id": "", "action_id": "a", "action": "join"}),
    ("lab_id 65 字", {"lab_id": "L" * 65, "action_id": "a", "action": "join"}),
    ("lab_id 不合字元", {"lab_id": "L 1", "action_id": "a", "action": "join"}),
    ("action_id 缺", {"lab_id": "L1", "action": "join"}),
    ("action_id 65 字", {"lab_id": "L1", "action_id": "a" * 65, "action": "join"}),
    ("action_id <script>", {"lab_id": "L1", "action_id": "<script>", "action": "join"}),
    ("action 不在 P0", {"lab_id": "L1", "action_id": "a", "action": "split"}),
    ("action 缺", {"lab_id": "L1", "action_id": "a"}),
    ("predict level 0", {"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 0}),
    ("predict level 4", {"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 4}),
    ("predict level bool", {"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": True}),
    ("predict 沒選旗", {"lab_id": "L1", "action_id": "a", "action": "predict", "level": 2}),
    ("predict use_charm 非布林", {"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 2,
                                "use_charm": "yes"}),
    ("move 沒 rev", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "value_id": "a45"}),
    ("move rev 字串", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "value_id": "a45", "rev": "1"}),
    ("move rev 負", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "value_id": "a45", "rev": -1}),
    ("move rev 布林", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "value_id": "a45", "rev": True}),
    ("move 沒 control_id", {"lab_id": "L1", "action_id": "a", "action": "move", "value_id": "a45", "rev": 1}),
    ("move control_id 不是 sun", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "moon", "value_id": "a45",
                                 "rev": 1}),
    ("move 沒 value_id", {"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "rev": 1}),
    ("take 沒 rev", {"lab_id": "L1", "action_id": "a", "action": "take", "control_id": "sun"}),
    ("take 沒 control_id", {"lab_id": "L1", "action_id": "a", "action": "take", "rev": 2}),
    ("join 帶 rev（AC-SYNC-14）", {"lab_id": "L1", "action_id": "a", "action": "join", "rev": 0}),
    ("start 帶 choice_id", {"lab_id": "L1", "action_id": "a", "action": "start", "choice_id": "inside"}),
    ("predict 帶判定", {"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 1,
                       "verdict": "ok"}),
    ("evidence 0 個", {"lab_id": "L1", "action_id": "a", "action": "evidence", "item_id": "ev", "choice_ids": []}),
    ("evidence 9 個", {"lab_id": "L1", "action_id": "a", "action": "evidence", "item_id": "ev",
                      "choice_ids": [f"c{i}" for i in range(9)]}),
    ("evidence 重複", {"lab_id": "L1", "action_id": "a", "action": "evidence", "item_id": "ev", "choice_ids": ["x", "x"]}),
    ("evidence 不是清單", {"lab_id": "L1", "action_id": "a", "action": "evidence", "item_id": "ev", "choice_ids": "x"}),
    ("evidence 空字串", {"lab_id": "L1", "action_id": "a", "action": "evidence", "item_id": "ev", "choice_ids": ["", "y"]}),
    ("evidence 沒 item_id", {"lab_id": "L1", "action_id": "a", "action": "evidence", "choice_ids": ["x", "y"]}),
    ("transfer 非字串", {"lab_id": "L1", "action_id": "a", "action": "transfer", "item_id": "v", "choice_ids": [1]}),
]


# 協定模型（非 strict）會轉型接受，但 Client 不送錯型別（已回報技術主管：建議 ExpLabPayload 用 strict）
LAX_COERCED = {"predict level bool", "predict use_charm 非布林", "move rev 字串", "move rev 布林"}


def test_p0_action_list_matches_protocol():
    """SPEC-UI §7.1：`action` 屬 P0 清單（與 shared/protocol.LAB_ACTIONS 相同，不含已刪除的 split）。"""
    assert tuple(LAB_ACTIONS_P0) == tuple(LAB_ACTIONS)
    assert "split" not in LAB_ACTIONS_P0


@pytest.mark.parametrize("payload", OK_LAB, ids=[p["action"] + "-" + p["action_id"][:6] for p in OK_LAB])
def test_ui71_valid_lab_actions_pass_and_match_protocol(payload):
    assert validate_expedition("EXP_LAB", payload, True) is None
    CLIENT_PAYLOADS["EXP_LAB"].model_validate(payload)       # 協定也接受


@pytest.mark.parametrize("why,payload", BAD_LAB, ids=[b[0] for b in BAD_LAB])
def test_ui71_malformed_lab_actions_rejected_before_send(why, payload):
    problem = validate_expedition("EXP_LAB", payload, True)
    assert isinstance(problem, str) and problem.strip(), why
    if why in LAX_COERCED:      # pydantic 寬鬆模式會把 "1"、True、"yes" 轉型接受；Client 送出前一律要求原型別
        CLIENT_PAYLOADS["EXP_LAB"].model_validate(payload)
        return
    with pytest.raises(ValidationError):           # Client 擋下的，協定本來也不收（不會比協定嚴而誤擋）
        CLIENT_PAYLOADS["EXP_LAB"].model_validate(payload)


def test_ui71_lab_requires_island():
    assert validate_expedition("EXP_LAB", OK_LAB[0], False) is not None


@pytest.mark.parametrize("payload,ok", [
    ({"encounter_id": "z2-villager-1", "path": "solo_lab"}, True),
    ({"encounter_id": "z2-villager-1", "path": "group_lab"}, True),
    ({"encounter_id": "z2-villager-1"}, True),                  # 省略走原講解
    ({"encounter_id": "z2-villager-1", "path": "split"}, False),
    ({"encounter_id": "z2-villager-1", "path": ""}, False),
    ({"encounter_id": "z2-villager-1", "path": None}, False),
])
def test_ui71_interact_path(payload, ok):
    """SPEC-UI §7.1：`EXP_INTERACT.path ∈ {solo_lab, group_lab}`。"""
    assert (validate_expedition("EXP_INTERACT", payload, True) is None) is ok


@pytest.mark.parametrize("payload,ok", [
    ({"encounter_id": "z1-boss"}, True),
    ({}, False),
    ({"encounter_id": ""}, False),
])
def test_rally_skip_needs_encounter(payload, ok):
    """SPEC-EXP-LAB §3.7：先不參戰送 `EXP_RALLY_SKIP {encounter_id}`。"""
    assert (validate_expedition("EXP_RALLY_SKIP", payload, True) is None) is ok


@pytest.mark.parametrize("payload,ok", [
    ({"lab_id": "L1", "action_id": "a", "action": "join", "rev": None}, False),
    ({"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 2, "choice_ids": None}, False),
    ({"lab_id": "L1", "action_id": "a", "action": "move", "control_id": "sun", "value_id": "a45", "rev": 1,
      "item_id": None}, False),
    ({"lab_id": "L1", "action_id": "a", "action": "take", "control_id": "sun", "rev": None}, False),
    ({"lab_id": "L1", "action_id": "a", "action": "predict", "choice_id": "inside", "level": 2, "use_charm": None}, True),
])
def test_sync42_explicit_null_counts_as_present(payload, ok):
    """AC-SYNC-14、SPEC-EXP-SYNC §4.2：寫成 null 的欄位也算帶了；不屬於該 action 的欄位要省略，不能送 null。
    predict 的 use_charm: null 仍視為 false。結果與協定模型一致。"""
    assert (validate_expedition("EXP_LAB", payload, True) is None) is ok
    if ok:
        CLIENT_PAYLOADS["EXP_LAB"].model_validate(payload)
    else:
        with pytest.raises(ValidationError):
            CLIENT_PAYLOADS["EXP_LAB"].model_validate(payload)
