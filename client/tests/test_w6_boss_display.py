"""W6-8 Client 傳遞層（specs/client-ui.md §7.3）：關主戰離線等待、回來時沒有我的題、重啟還原的白名單。
欄位由 lab-engine 定義（SPEC-EXP-SYNC §9.4、§9.5）；Client 只留模型內、合格的值，不合格整個丟掉。"""
from __future__ import annotations

import pytest

from client.rules.boss import sanitize_payload
from client.tests.test_lab_app import FakeWs, on_island  # noqa: F401
from client.tests.test_w5_app import exp_events, win  # noqa: F401
from client.tests.test_w5g_app import BATTLE, BOSS, ENC
from shared.protocol import server_message

MEMBERS = [{"user": "alice", "alive": True, "answered": True}, {"user": "bob", "alive": True, "answered": False, "offline": True}]


def bat(**kw):
    return {"encounter_id": BOSS, "battle": {**BATTLE, "members": MEMBERS, **kw}}


def test_w6_8_offline_member_and_wait_pass_through():
    p = sanitize_payload(bat(offline_wait={"users": ["bob"], "left_s": 10, "running": True}))
    assert p["battle"]["offline_wait"] == {"users": ["bob"], "left_s": 10, "running": True}
    assert p["battle"]["members"][1]["offline"] is True and "offline" not in p["battle"]["members"][0]


@pytest.mark.parametrize("bad", [
    {"users": ["mallory"], "left_s": 10, "running": True},          # 不在名單裡的人
    {"users": ["bob"], "left_s": -1, "running": True},
    {"users": ["bob"], "left_s": 601, "running": True},
    {"users": ["bob"], "left_s": 1.5, "running": True},
    {"users": ["bob"], "left_s": 10, "running": "yes"},
    {"users": "bob", "left_s": 10, "running": True},
    {"users": ["bob"], "left_s": 10, "running": True, "answers": {"bob": "x"}},   # 多出來的欄位
    "10",
])
def test_w6_8_bad_offline_wait_is_dropped(bad):
    assert "offline_wait" not in sanitize_payload(bat(offline_wait=bad))["battle"]


def test_w6_8_offline_flag_only_true_and_other_member_fields_still_dropped():
    ms = [{"user": "bob", "alive": True, "answered": False, "offline": "1", "mode": "compose"}]
    p = sanitize_payload({"encounter_id": BOSS, "battle": {**BATTLE, "members": ms}})
    assert p["battle"]["members"] == [{"user": "bob", "alive": True, "answered": False}]


def test_w6_8_sitting_out_alone_is_kept_and_contradictions_drop_it():
    assert sanitize_payload({**bat(), "sitting_out": True})["sitting_out"] is True
    p = sanitize_payload({**bat(), "sitting_out": True, "next_question": {"type": "talk", "prompt": "x", "concept_id": "c1"}})
    assert "sitting_out" not in p and "next_question" not in p
    assert "sitting_out" not in sanitize_payload({**bat(), "sitting_out": "true"})


def test_w6_8_restored_marker_only_true():
    assert sanitize_payload({**bat(), "restored": True})["restored"] is True
    assert "restored" not in sanitize_payload({**bat(), "restored": 1})


def test_w6_8_app_forwards_sitting_out_and_restored_to_the_page(win):  # noqa: F811
    on_island(win)
    win._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": BATTLE, "sitting_out": True}))
    win._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": BATTLE, "restored": True,
                                                  "mode_offer": {"round": 1, "options": ["free"], "can_skip": True, "left_s": 9}}))
    evs = exp_events(win, "EXP_BATTLE")
    assert evs[-2]["sitting_out"] is True and evs[-1]["restored"] is True and evs[-1]["mode_offer"]["left_s"] == 9


# ---------------------------------------------------------------- W6-1：交答的交易沒寫入（STORAGE_RETRY）→ 重送 → ALREADY_SUBMITTED＝已收下
ANSWER = {"encounter_id": BOSS, "level": 2, "answer": "地軸傾斜，所以陽光直射的位置會移動。", "use_charm": False}


def _answers(w):
    return [(p, cb) for (t, p, cb) in w.ws.sent if t == "EXP_ANSWER"]


def _replies(w):
    return [e for e in w.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_ANSWER"]


def _toasts(w):
    return [e for e in w.bridge.sent if e["kind"] == "toast"]


def test_w6_8_storage_retry_on_a_boss_answer_resends_the_same_answer_quietly(win):  # noqa: F811
    from shared.protocol import error, ErrorCode
    on_island(win)
    assert win.send("EXP_ANSWER", dict(ANSWER)) is None
    _answers(win)[0][1](error(1, ErrorCode.STORAGE_RETRY, "retry"))
    assert len(_answers(win)) == 2 and _answers(win)[1][0] == ANSWER        # 同一份答案再送一次
    assert _toasts(win) == [] and _replies(win) == []                       # 還在送：網頁不收到失敗


def test_w6_8_already_submitted_after_a_resend_counts_as_accepted(win):  # noqa: F811
    from shared.protocol import error, ErrorCode
    on_island(win)
    win.send("EXP_ANSWER", dict(ANSWER))
    _answers(win)[0][1](error(1, ErrorCode.STORAGE_RETRY, "retry"))
    win._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": {
        **BATTLE, "members": [{"user": "alice", "alive": True, "answered": True}, {"user": "bob", "alive": True, "answered": False}]}}))
    _answers(win)[1][1](error(2, ErrorCode.ALREADY_SUBMITTED, "already"))
    r = _replies(win)
    assert _toasts(win) == [] and len(r) == 1 and r[0]["ok"] is False and r[0]["payload"].get("accepted") is True


def test_w6_8_already_submitted_on_a_boss_answer_is_never_an_error_toast(win):  # noqa: F811
    from shared.protocol import error, ErrorCode
    on_island(win)
    win.send("EXP_ANSWER", dict(ANSWER))
    _answers(win)[0][1](error(1, ErrorCode.ALREADY_SUBMITTED, "already"))     # 例如重連後又按了一次送出
    assert _toasts(win) == [] and _replies(win)[0]["payload"].get("accepted") is True


def test_w6_8_storage_retry_gives_up_after_three_tries_with_the_usual_text(win):  # noqa: F811
    from shared.protocol import error, ErrorCode
    on_island(win)
    win.send("EXP_ANSWER", dict(ANSWER))
    for i in range(3):
        _answers(win)[i][1](error(i + 1, ErrorCode.STORAGE_RETRY, "retry"))
    assert len(_answers(win)) == 3 and [t["text"] for t in _toasts(win)] == ["存檔忙碌，請再試一次"]
    assert _replies(win)[0]["ok"] is False and not _replies(win)[0]["payload"].get("accepted")
