"""G01 W4c：實驗草稿（protocol「EAI P1-A」的 draft／draft_view）與虛構練習標示（notice）的協定模型。

- C→S：draft {text}（strip_unsafe、去標記、去頭尾空白後 1–200 字）、draft_view {user}。
- RESULT.private.draft = {author, role, text}（ExpLabDraft）。
- members[] 白名單（LabMember）加 has_draft: bool；草稿內容永遠不出現在 EXP_LAB 推播、EXP_STATE、EXP_WORLD（重連快照）。
- view 白名單（LabView）加 notice {label, text}（PM-3 虛構練習標示）。"""
from __future__ import annotations

import pytest

from shared import protocol as P
from shared.protocol import ProtocolError, parse_client_message, server_message


def lab(action, **kw):
    return parse_client_message({"type": "EXP_LAB", "req_id": 1, "payload": {
        "lab_id": "lab_1", "action_id": "a1", "action": action, **kw}}).payload


# ---------------------------------------------------------------- C→S

def test_draft_text_is_cleaned_and_trimmed():
    assert lab("draft", text="  日期比較早，所以先建成。 ").text == "日期比較早，所以先建成。"
    assert lab("draft", text="a\u202eb\x07c").text == "abc"                 # strip_unsafe
    assert lab("draft", text="<b>粗</b>體<script>x</script>").text == "粗體x"   # 去標記
    assert lab("draft", text="第一行\n第二行").text == "第一行\n第二行"
    assert len(lab("draft", text="字" * 200).text) == 200


@pytest.mark.parametrize("text", ["", "   ", "\u202e\u202c", "<i></i>", "字" * 201, 5, None])
def test_draft_text_bounds(text):
    with pytest.raises(ProtocolError):
        lab("draft", text=text)


def test_draft_and_draft_view_fields_are_strict():
    assert lab("draft_view", user="bob").user == "bob"
    for action, kw in (("draft", {}), ("draft", {"text": "x", "user": "bob"}), ("draft_view", {}),
                       ("draft_view", {"user": "bob", "text": "x"}), ("draft_view", {"user": ""}),
                       ("draft_view", {"user": "b" * 41}), ("predict", {"choice_id": "c", "level": 1, "text": "x"})):
        with pytest.raises(ProtocolError):
            lab(action, **kw)


def test_draft_actions_are_listed():
    assert {"draft", "draft_view"} <= set(P.LAB_ACTIONS_P1A)
    assert "draft" not in P.LAB_ACTIONS                                    # P0 清單不變
    assert set(P.LAB_ACTIONS_ALL) == set(P._LAB_FIELDS)


def test_new_fields_do_not_change_existing_hashes():
    """text／user 只在帶了才進雜湊：W2d 以來的既有 action 雜湊不變（帳本裡的列仍能去重）。"""
    from backend.game.plan import payload_hash
    pl = lab("predict", choice_id="inside", level=2)
    dumped = {k: v for k, v in pl.model_dump(mode="json").items() if k not in ("text", "user")}
    from backend.game.plan import jcs
    import hashlib
    assert payload_hash(pl) == hashlib.sha256(jcs(dumped).encode()).hexdigest()


def test_same_text_after_cleaning_hashes_the_same():
    from backend.game.plan import payload_hash
    assert payload_hash(lab("draft", text=" 先建成 ")) == payload_hash(lab("draft", text="先建成"))


# ---------------------------------------------------------------- RESULT.private.draft

DRAFT = {"author": "alice", "role": "explainer", "text": "日期比較早。"}


def test_draft_result_model():
    assert P.ExpLabDraft.model_validate(DRAFT).text == "日期比較早。"
    for bad in ({**DRAFT, "seen_by": ["bob"]}, {k: v for k, v in DRAFT.items() if k != "role"},
                {**DRAFT, "text": "字" * 201}, {**DRAFT, "text": ""}, {**DRAFT, "author": 1}):
        with pytest.raises(ValueError):
            P.ExpLabDraft.model_validate(bad)
    P.check_lab_result({"lab": {"lab_id": "lab_1"}, "private": {"stage": "done", "draft": DRAFT}})
    with pytest.raises(ValueError):
        P.check_lab_result({"private": {"draft": {**DRAFT, "verdict": "ok"}}})
    P.check_lab_result({"lab": {"lab_id": "lab_1"}})                       # 沒有草稿照舊


# ---------------------------------------------------------------- members[] 白名單

MEMBERS = [{"user": "alice", "status": "working", "online": True, "role": "explainer", "has_draft": True},
           {"user": "bob", "status": "joined", "online": False}]


def test_members_whitelist_allows_has_draft():
    P.check_lab_members({"lab_id": "lab_1", "members": MEMBERS})
    assert P.LabMember.model_validate({**MEMBERS[0], "role": None}).role is None
    assert P.LabMember.model_validate({**MEMBERS[0], "role": "operator+observer"}).role == "operator+observer"


@pytest.mark.parametrize("bad", [{"has_draft": "yes"}, {"draft": "日期比較早。"}, {"draft_text": "x"},
                                 {"has_draft": True, "text": "x"}, {"choice_id": "inside"}])
def test_members_whitelist_rejects_anything_else(bad):
    with pytest.raises(ValueError):
        P.check_lab_members({"lab_id": "lab_1", "members": [{**MEMBERS[1], **bad}]})
    with pytest.raises(ValueError):
        P.check_lab_result({"lab": {"lab_id": "lab_1", "members": [{**MEMBERS[1], **bad}]}})


# ---------------------------------------------------------------- 草稿內容不得出現在推播與快照

CANARY = "CANARY-draft-5d1"
LEAKS = [
    ("EXP_LAB", {"lab": {"lab_id": "lab_1", "draft": {"author": "alice", "role": "explainer", "text": CANARY}}}),
    ("EXP_LAB", {"lab": {"lab_id": "lab_1"}, "private": {"draft": {"author": "alice", "role": "r", "text": CANARY}}}),
    ("EXP_LAB", {"lab": {"lab_id": "lab_1", "members": [{**MEMBERS[0], "draft": CANARY}]}}),
    ("EXP_STATE", {"private": {"stage": "done", "draft": {"author": "alice", "role": "r", "text": CANARY}}}),
    ("EXP_STATE", {"private": {"labs": {"lab_1": {"drafts": {"alice": CANARY}}}}}),
    ("EXP_WORLD", {"labs": [{"lab_id": "lab_1", "members": ["alice"], "draft": CANARY}]}),
    ("EXP_WORLD", {"me": {"user": "alice"}, "lab": {"members": [{"user": "alice", "draft_text": CANARY}]}}),
    ("EXP_SCENE", {"effects": [], "labs": [{"lab_id": "lab_1", "drafts": [CANARY]}]}),
]


@pytest.mark.parametrize("msg_type,payload", LEAKS, ids=[f"{t}-{i}" for i, (t, _) in enumerate(LEAKS)])
def test_draft_cannot_ride_on_pushes_or_snapshots(msg_type, payload):
    with pytest.raises(ValueError, match="draft"):
        server_message(msg_type, payload)


def test_result_may_carry_the_draft():
    """RESULT 只給請求者：可以帶 private.draft。"""
    msg = P.result(7, {"private": {"draft": DRAFT}})
    assert msg["payload"]["private"]["draft"] == DRAFT


# ---------------------------------------------------------------- notice（PM-3）

NOTICE = {"label": "虛構練習", "text": "虛構的港史練習資料。"}


def test_view_carries_the_practice_notice():
    view = {"model": "evidence_cards", "cards": [{"card_id": "c1", "title": "碼頭", "seen": False}], "seen": [],
            "notice": NOTICE}
    assert server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "view": view}})["payload"]["lab"]["view"] == view


@pytest.mark.parametrize("bad", [{**NOTICE, "kind": "x", "answer": "a"}, {"label": "虛構練習"}, {**NOTICE, "text": ""},
                                 {**NOTICE, "text": "字" * 81}, {**NOTICE, "label": "字" * 21}, "虛構練習"])
def test_notice_is_strict(bad):
    view = {"model": "evidence_cards", "notice": bad}
    with pytest.raises(ValueError):
        server_message("EXP_LAB", {"lab": {"lab_id": "lab_1", "view": view}})


# ---------------------------------------------------------------- W4d：精確比對草稿內容鍵

CONTROL = {"holder": "alice", "value_id": "v1", "rev": 1, "idle_ms": 0, "idle_limit_ms": 15000}


@pytest.mark.parametrize("msg_type", ["EXP_LAB", "EXP_STATE", "EXP_WORLD", "EXP_SCENE"])
def test_registered_control_ids_and_lookalike_keys_are_not_draft_content(msg_type):
    assert "reason_draft" in P.LAB_CONTROL_IDS
    assert server_message(msg_type, {"lab": {"lab_id": "lab_1", "controls": {"reason_draft": CONTROL}}})
    assert server_message(msg_type, {"lab": {"lab_id": "lab_1", "members": [{**MEMBERS[0], "has_draft": True}]}})
    assert server_message(msg_type, {"private": {"draft_peer": True, "redraft_count": 2}})


@pytest.mark.parametrize("payload", [
    {"private": {"draft": DRAFT}},
    {"x": {"draft": CANARY}},
    {"lab": {"controls": {"reason_draft": {**CONTROL, "draft": CANARY}}}},    # 控制項的值照樣檢查
    {"lab": {"controls": {"draft": CONTROL}}},                               # 沒登錄的 draft 不是控制項
    {"labs": [{"drafts": {"alice": CANARY}}]},
    {"members": [{"user": "alice", "draft_text": CANARY}]},
])
@pytest.mark.parametrize("msg_type", ["EXP_LAB", "EXP_STATE", "EXP_WORLD", "EXP_SCENE"])
def test_draft_content_keys_still_raise(msg_type, payload):
    with pytest.raises(ValueError, match="draft"):
        server_message(msg_type, payload)


@pytest.mark.parametrize("bad", ["draft", "drafts", "draft_text"])
def test_a_draft_content_key_cannot_be_registered_as_a_control_id(bad):
    before = set(P.LAB_CONTROL_IDS)
    with pytest.raises(ValueError):
        P.register_lab_control_ids(["ok_one", bad])
    assert P.LAB_CONTROL_IDS == before
