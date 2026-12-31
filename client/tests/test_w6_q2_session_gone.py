"""W6-Q2（specs/client-ui.md §7.3「重連時已不在場次」；protocol §2 AUTH `in_session`）。

伺服器重啟或寬限過了：重連後的 AUTH 回 `in_session: false`。視窗在場次畫面時照「離開房間」清乾淨但不送 LEAVE_ROOM，
回到港口、只顯示一次通知（島上多一句「繼續上次進度」）。沒有欄位、第一次登入、true：不做任何事。
同時按了東西：之前送出的動作回覆晚到時不改畫面、不跳錯誤提示。
"""
from __future__ import annotations

import pytest

from client.tests.test_lab_app import WORLD, FakeWs, lab, on_island  # noqa: F401
from client.tests.test_w5_app import win  # noqa: F401
from shared.protocol import error, ErrorCode, result, server_message

pytest.importorskip("PySide6")

GONE = "伺服器重新啟動過，或你離線太久，已經離開原本的場次。"
ISLE = "進度已存檔，再出航就能繼續；如果剛才正在打關主，選「繼續上次進度」會接回那一場。"
FEATS = ["exp_ai_v1", "pos_batch_v1"]


def auth(w, **extra):
    w._on_message(result(0, {"user": {"username": "alice"}, "features": FEATS, **extra}))


def reconnect(w, **extra):
    w._on_status("reconnecting")
    w._on_status("connected")
    auth(w, **extra)


def notices(w):
    return [e for e in w.bridge.sent if e["kind"] == "notice"]


def toasts(w):
    return [e for e in w.bridge.sent if e["kind"] == "toast"]


def sent_types(w):
    return [t for t, _p, _cb in w.ws.sent]


def test_w6_q2_island_gone_after_restart_goes_to_the_harbor_with_one_notice(win):  # noqa: F811
    on_island(win)
    win._exp_code = "ISLE1"
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win.send("EXP_LAB", {"lab_id": "L1", "action_id": "m1", "action": "move", "control_id": "sun", "value_id": "a45", "rev": 0})
    win.ws.sent.clear()
    reconnect(win, in_session=False)
    assert win.screen == "lobby"
    assert "LEAVE_ROOM" not in sent_types(win)
    assert win.exp == {} and win.boss is None and win._lab_inflight == {} and win._exp_code is None and win._redeclare is None
    n = notices(win)
    assert len(n) == 1 and n[0]["text"] == f"{GONE}{ISLE}"
    assert "LIST_ROOMS" in sent_types(win) and "HARBOR_ENTER" in sent_types(win)    # 港口重新出現


@pytest.mark.parametrize("screen", ["naval", "game", "room"])
def test_w6_q2_other_session_screens_get_the_short_notice(win, screen):  # noqa: F811
    win.state.connected = True
    win.set_screen(screen)
    reconnect(win, in_session=False)
    assert win.screen == "lobby" and [e["text"] for e in notices(win)] == [GONE]
    assert "LEAVE_ROOM" not in sent_types(win)


@pytest.mark.parametrize("extra", [{}, {"in_session": True}])
def test_w6_q2_missing_or_true_changes_nothing(win, extra):  # noqa: F811
    on_island(win)
    reconnect(win, **extra)
    assert win.screen == "explore" and "EXP_WORLD" in win.exp and notices(win) == []


def test_w6_q2_first_login_or_already_in_the_harbor_changes_nothing(win):  # noqa: F811
    win.set_screen("lobby")
    auth(win, in_session=False)
    assert win.screen == "lobby" and notices(win) == []


def test_w6_q2_not_strictly_false_is_ignored(win):  # noqa: F811
    on_island(win)
    reconnect(win, in_session=0)
    assert win.screen == "explore" and notices(win) == []


def test_w6_q2_action_pressed_just_before_the_reply_is_quietly_dropped(win):  # noqa: F811
    """玩家剛好按了一下（例如互動）：重連時那則已送到新 Server，回覆在通知之後才到 → 不跳錯誤、不換畫面。"""
    on_island(win)
    win._on_status("reconnecting")
    win.send("EXP_INTERACT", {"encounter_id": "z0-v1"})                # 斷線中按的：排在 outbox
    win._on_message(server_message("EXP_LAB", {"lab": lab()}))
    win.send("EXP_LAB", {"lab_id": "L1", "action_id": "m2", "action": "move", "control_id": "sun", "value_id": "a45", "rev": 0})
    win._on_status("connected")                                        # 重送中的實驗動作
    auth(win, in_session=False)
    n0 = len(win.bridge.sent)
    for t, _p, cb in list(win.ws.sent):
        if cb is not None and t in ("EXP_INTERACT", "EXP_LAB"):
            cb(error(9, ErrorCode.WRONG_STEP, "no room"))
    after = win.bridge.sent[n0:]
    assert toasts(win) == [] and [e for e in after if e["kind"] in ("reply", "exp", "toast")] == []
    assert win.screen == "lobby" and len(notices(win)) == 1


def test_w6_q2_new_session_replies_after_the_cleanup_still_work(win):  # noqa: F811
    on_island(win)
    reconnect(win, in_session=False)
    win.start_expedition({"pack_id": "p", "team_size": 1})
    t, p, cb = win.ws.sent[-1]
    assert t == "CREATE_ROOM" and "fresh" not in p or p.get("fresh") is not True
    cb(result(5, {"code": "NEW1", "exp_ai": 1}))
    assert win._exp_code == "NEW1"
