"""G01 協定模型：EXP_LAB 嚴格模型、EXP_INTERACT.path、EXP_RALLY_SKIP、版本協商欄位與新錯誤碼
（specs/protocol.md「EAI 草案」、specs/expedition-sync.md §4、§5）。"""
from __future__ import annotations

import json

import pytest

from shared.protocol import (
    _LAB_FIELDS,
    ErrorCode,
    ProtocolError,
    client_message,
    error,
    parse_client_message,
    server_message,
)


def lab(action, **extra):
    return {"type": "EXP_LAB", "req_id": 1,
            "payload": {"lab_id": "lab_1", "action_id": "a1", "action": action, **extra}}


def bad(raw):
    with pytest.raises(ProtocolError) as e:
        parse_client_message(raw)
    assert e.value.code == ErrorCode.INVALID_MESSAGE


# ---------------------------------------------------------------- 錯誤碼（protocol §7、SPEC-EXP-SYNC §4.2）

def test_new_error_codes_exist():
    assert ErrorCode.STALE_REVISION.value == "STALE_REVISION"
    assert ErrorCode.CLIENT_OUTDATED.value == "CLIENT_OUTDATED"
    assert ErrorCode.STORAGE_RETRY.value == "STORAGE_RETRY"


def test_ac_sync_12_stale_revision_error_carries_control_and_rev():
    """AC-SYNC-12（協定部分）：ERROR STALE_REVISION {control_id, rev: 目前值}。"""
    exc = ProtocolError(ErrorCode.STALE_REVISION, "stale", detail={"control_id": "sun", "rev": 4})
    msg = error(7, exc.code, exc.message, exc.detail)
    assert msg["type"] == "ERROR" and msg["req_id"] == 7
    assert msg["payload"] == {"code": "STALE_REVISION", "message": "stale", "control_id": "sun", "rev": 4}


def test_error_detail_cannot_override_code_or_message():
    msg = error(None, ErrorCode.STORAGE_RETRY, "", {"code": "X", "message": "Y", "action_id": "a3"})
    assert msg["payload"] == {"code": "STORAGE_RETRY", "message": "STORAGE_RETRY", "action_id": "a3"}


def test_protocol_error_detail_defaults_to_empty():
    assert ProtocolError(ErrorCode.BUSY).detail == {}
    assert error(None, ErrorCode.BUSY)["payload"] == {"code": "BUSY", "message": "BUSY"}


# ---------------------------------------------------------------- EXP_LAB（protocol「EAI 草案」action 表）

@pytest.mark.parametrize("action,extra", [
    ("join", {}), ("start", {}), ("observe", {}), ("leave", {}), ("yield", {}),
    ("predict", {"choice_id": "inside", "level": 2}),
    ("predict", {"choice_id": "inside", "level": 3, "use_charm": True}),
    ("move", {"control_id": "sun", "value_id": "noon", "rev": 3}),
    ("take", {"control_id": "sun", "rev": 0}),
    ("evidence", {"item_id": "e1", "choice_ids": ["a", "b"]}),
    ("transfer", {"item_id": "v1", "choice_ids": ["c"]}),
])
def test_exp_lab_accepts_every_p0_action(action, extra):
    msg = parse_client_message(lab(action, **extra))
    assert msg.type == "EXP_LAB" and msg.payload.action == action and msg.payload.action_id == "a1"


@pytest.mark.parametrize("action,extra", [
    ("join", {"rev": None}), ("start", {"choice_id": None}), ("observe", {"level": None}),
    ("take", {"control_id": "sun", "rev": 1, "value_id": None}),
])
def test_ac_sync_14_explicit_null_for_foreign_field_is_invalid(action, extra):
    """AC-SYNC-14、§4.2「join、start 帶 rev → INVALID_MESSAGE（多餘欄位）」：寫成 null 也算帶了這個欄位。"""
    bad(lab(action, **extra))


def test_predict_use_charm_null_is_normalised_to_default():
    a = parse_client_message(lab("predict", choice_id="c", level=1, use_charm=None)).payload
    assert a.use_charm is False


def test_ac_sync_14_join_with_rev_is_invalid():
    """AC-SYNC-14：join 帶 rev → INVALID_MESSAGE；不帶 → 成功。"""
    bad(lab("join", rev=0))
    assert parse_client_message(lab("join")).payload.action == "join"


@pytest.mark.parametrize("action,extra", [
    ("start", {"rev": 1}),
    ("observe", {"choice_id": "x"}),
    ("leave", {"level": 1}),
    ("yield", {"control_id": "sun"}),
    ("predict", {"choice_id": "x", "level": 2, "rev": 1}),
    ("move", {"control_id": "sun", "value_id": "noon", "rev": 1, "choice_id": "x"}),
    ("take", {"control_id": "sun", "rev": 1, "value_id": "noon"}),
    ("evidence", {"item_id": "e1", "choice_ids": ["a"], "level": 1}),
])
def test_exp_lab_rejects_fields_not_belonging_to_action(action, extra):
    bad(lab(action, **extra))


@pytest.mark.parametrize("action,extra", [
    ("predict", {"choice_id": "x"}),                       # 缺 level
    ("predict", {"level": 2}),                             # 缺 choice_id
    ("predict", {"choice_id": "x", "level": 4}),           # level 1..3
    ("predict", {"choice_id": "x", "level": 0}),
    ("move", {"control_id": "sun", "value_id": "noon"}),   # 缺 rev
    ("move", {"control_id": "moon", "value_id": "noon", "rev": 1}),   # P0 只有 sun
    ("move", {"control_id": "sun", "value_id": "noon", "rev": -1}),
    ("take", {"control_id": "sun"}),
    ("evidence", {"item_id": "e1", "choice_ids": []}),     # 1–8 個
    ("evidence", {"item_id": "e1", "choice_ids": ["a"] * 2}),        # 不得重複
    ("evidence", {"item_id": "e1", "choice_ids": [str(i) for i in range(9)]}),
    ("transfer", {"choice_ids": ["a"]}),
    ("split", {}),                                         # P0 刪除 split
    ("hack", {}),
])
def test_exp_lab_rejects_missing_or_out_of_range_fields(action, extra):
    bad(lab(action, **extra))


@pytest.mark.parametrize("action_id", ["", "a" * 65, "a b", "a/b", "名字", "a.b"])
def test_exp_lab_action_id_format(action_id):
    raw = lab("join")
    raw["payload"]["action_id"] = action_id
    bad(raw)


def test_exp_lab_action_id_allows_uuid_like_values():
    raw = lab("join")
    raw["payload"]["action_id"] = "A_z-09" + "x" * 58
    assert parse_client_message(raw).payload.action_id.startswith("A_z-09")


@pytest.mark.parametrize("extra", [{"user": "bob"}, {"damage": 3}, {"answer": "inside"}, {"verdict": "ok"}])
def test_exp_lab_rejects_identity_or_outcome_fields(extra):
    bad(lab("observe", **extra))


def test_exp_lab_lab_id_required_and_bounded():
    bad({"type": "EXP_LAB", "payload": {"action_id": "a1", "action": "join"}})
    raw = lab("join")
    raw["payload"]["lab_id"] = "x" * 65
    bad(raw)


def test_ac_sync_15_predict_default_use_charm_is_normalised():
    """AC-SYNC-15（模型部分）：補齊預設值後，省略 use_charm 與明寫 false 的 dump 相同。"""
    a = parse_client_message(lab("predict", choice_id="c", level=1)).payload.model_dump(mode="json")
    b = parse_client_message(lab("predict", choice_id="c", level=1, use_charm=False)).payload.model_dump(mode="json")
    assert a == b


def test_client_message_builds_exp_lab():
    m = client_message("EXP_LAB", {"lab_id": "lab_1", "action_id": "a1", "action": "take", "control_id": "sun", "rev": 2})
    assert m["payload"]["rev"] == 2 and m["payload"]["action"] == "take"


# ---------------------------------------------------------------- EXP_INTERACT.path、EXP_RALLY_SKIP

def test_exp_interact_path_is_optional_and_enumerated():
    assert parse_client_message({"type": "EXP_INTERACT", "payload": {"encounter_id": "e"}}).payload.path is None
    for path in ("solo_lab", "group_lab"):
        assert parse_client_message(
            {"type": "EXP_INTERACT", "payload": {"encounter_id": "e", "path": path}}).payload.path == path
    bad({"type": "EXP_INTERACT", "payload": {"encounter_id": "e", "path": "talk"}})


def test_exp_rally_skip():
    assert parse_client_message({"type": "EXP_RALLY_SKIP", "payload": {"encounter_id": "z1-boss"}}).payload.encounter_id
    bad({"type": "EXP_RALLY_SKIP", "payload": {}})
    bad({"type": "EXP_RALLY_SKIP", "payload": {"encounter_id": "z", "user": "x"}})


# ---------------------------------------------------------------- 版本協商欄位（SPEC-EXP-SYNC §5）

def test_create_and_join_accept_exp_ai_v1_flag():
    c = parse_client_message({"type": "CREATE_ROOM", "payload": {"mode": "expedition", "pack_id": "p", "exp_ai_v1": True}})
    assert c.payload.exp_ai_v1 is True
    j = parse_client_message({"type": "JOIN_ROOM", "payload": {"code": "R", "team": "A", "exp_ai_v1": True}})
    assert j.payload.exp_ai_v1 is True
    assert parse_client_message({"type": "JOIN_ROOM", "payload": {"code": "R", "team": "A"}}).payload.exp_ai_v1 is False
    bad({"type": "JOIN_ROOM", "payload": {"code": "R", "team": "A", "exp_ai_v1": "yes please"}})


def test_server_types_include_lab_messages():
    assert server_message("EXP_LAB", {"lab": {}})["type"] == "EXP_LAB"
    assert server_message("EXP_SCENE", {"effects": []})["type"] == "EXP_SCENE"


# ---------------------------------------------------------------- W2d：EAI 訊息只接受確切的 JSON 型別（不轉型）

@pytest.mark.parametrize("action,fields", [
    ("predict", {"choice_id": "inside", "level": "2"}),
    ("predict", {"choice_id": "inside", "level": True}),
    ("predict", {"choice_id": "inside", "level": 2.0}),
    ("predict", {"choice_id": "inside", "level": 2, "use_charm": "yes"}),
    ("predict", {"choice_id": "inside", "level": 2, "use_charm": "true"}),
    ("predict", {"choice_id": "inside", "level": 2, "use_charm": 1}),
    ("predict", {"choice_id": "inside", "level": 2, "use_charm": 0}),
    ("predict", {"choice_id": 5, "level": 2}),
    ("take", {"control_id": "sun", "rev": "3"}),
    ("take", {"control_id": "sun", "rev": True}),
    ("take", {"control_id": "sun", "rev": 3.0}),
    ("move", {"control_id": "sun", "value_id": 45, "rev": 0}),
    ("evidence", {"item_id": 1, "choice_ids": ["c1"]}),
    ("evidence", {"item_id": "i1", "choice_ids": [1]}),
    ("evidence", {"item_id": "i1", "choice_ids": "c1"}),
])
def test_w2d_exp_lab_rejects_coerced_types(action, fields):
    bad(lab(action, **fields))


@pytest.mark.parametrize("payload", [
    {"lab_id": 1, "action_id": "a1", "action": "join"},
    {"lab_id": "lab_1", "action_id": 7, "action": "join"},
])
def test_w2d_exp_lab_rejects_coerced_ids(payload):
    bad({"type": "EXP_LAB", "req_id": 1, "payload": payload})


@pytest.mark.parametrize("msg_type,payload", [
    ("EXP_INTERACT", {"encounter_id": 5}),
    ("EXP_INTERACT", {"encounter_id": "z1-v1", "path": True}),
    ("EXP_RALLY_SKIP", {"encounter_id": 12}),
    ("EXP_RALLY_START", {"encounter_id": 12}),
])
def test_w2d_interact_and_rally_reject_coerced_types(msg_type, payload):
    bad({"type": msg_type, "req_id": 1, "payload": payload})


def test_w2d_boolean_req_id_is_invalid():
    bad({"type": "EXP_LAB", "req_id": True, "payload": {"lab_id": "lab_1", "action_id": "a1", "action": "join"}})


def test_w2d_omitted_use_charm_still_normalises_to_false():
    m = parse_client_message(lab("predict", choice_id="inside", level=2))
    assert m.payload.use_charm is False


@pytest.mark.parametrize("fields,digest", [   # 收緊前算好的值：合法 payload 的去重雜湊不變（SYNC §4.1）
    ({"action": "predict", "choice_id": "inside", "level": 2},
     "844fc5ec82f80c44c1bedde8332a8ff149076e94fa183163d642f3e5e5cd78f6"),
    ({"action": "predict", "choice_id": "inside", "level": 3, "use_charm": True},
     "175e76a566d15fd80884e31298c02b1558ac466b4b6731ccb8b5904de9046fa7"),
    ({"action": "take", "control_id": "sun", "rev": 4},
     "7ff786228eda5b1f01b8957cd0f232d7ee88041deca887678ca9204ea04ba2ce"),
    ({"action": "move", "control_id": "sun", "value_id": "a45", "rev": 0},
     "5e708d88a843e3d913c4d14ca6eb664efe27b5a81c1526df0fafece9a17d3b38"),
    ({"action": "evidence", "item_id": "i1", "choice_ids": ["c1", "c2"]},
     "bc54b3af5574d11391aaa09ee4131ed7abaac1dc31085df570f40c431555cccd"),
    ({"action": "join"}, "ab3ea205fb9c35b08edc0e6846d2335cf8f98eeb9d9a18f2720472695bb6b869"),
])
def test_w2d_strictness_does_not_change_hashes_of_valid_payloads(fields, digest):
    from backend.game.plan import payload_hash
    m = parse_client_message({"type": "EXP_LAB", "req_id": 1, "payload": {"lab_id": "lab_1", "action_id": "a1", **fields}})
    assert payload_hash(m.payload) == digest


# ---------------------------------------------------------------- Client 實際送出的內容（client_message → parse）

_LAB_VALUES = {"choice_id": "outside", "level": 2, "use_charm": True, "control_id": "sun", "value_id": "a45", "rev": 0,
               "item_id": "sa-p2-ev", "choice_ids": ["a", "b"], "text": "上午<中午", "user": "ben"}


@pytest.mark.parametrize("with_optional", [False, True])
@pytest.mark.parametrize("action", sorted(_LAB_FIELDS))
def test_what_the_client_sends_for_every_exp_lab_action_is_accepted(action, with_optional):
    """PR #72 驗收：client_message 曾把沒填的欄位寫成 null 送出，14 種動作全部被 Server 拒絕。"""
    required, optional = _LAB_FIELDS[action]
    fields = {k: _LAB_VALUES[k] for k in (required | optional if with_optional else required)}
    payload = {"lab_id": "lab_1", "action_id": "a1", "action": action, **fields}
    wire = json.loads(json.dumps(client_message("EXP_LAB", payload, req_id=7)))
    assert None not in wire["payload"].values()
    got = parse_client_message(wire)
    assert got.payload == parse_client_message({"type": "EXP_LAB", "req_id": 7, "payload": payload}).payload


@pytest.mark.parametrize("t,payload", [
    ("EXP_INTERACT", {"encounter_id": "e"}),
    ("EXP_INTERACT", {"encounter_id": "e", "path": "solo_lab"}),
    ("EXP_TALK", {"encounter_id": "e", "stage": "followup", "choice_id": "c1"}),
    ("EXP_TALK", {"encounter_id": "e", "stage": "retell", "text": "因為地軸傾斜"}),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 2, "answer": {"sentence_id": "s1", "choice": 0}}),
    ("EXP_ANSWER", {"encounter_id": "e", "level": 2, "answer": 0}),
])
def test_what_the_client_sends_is_what_was_filled_in(t, payload):
    wire = client_message(t, payload)
    assert wire["payload"] == payload
    assert parse_client_message(wire).payload == parse_client_message({"type": t, "payload": payload}).payload
