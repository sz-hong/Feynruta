"""W4 步驟 3：G09 動態四角色（`lab_roles`）與「自己繼續」私人副本（`lab_continue_solo`）。

AC-EXT-05a、05b（SPEC-COOP §3；docs/plans/w4-lab.md §2；protocol「EAI P1-A」）。兩個旗標預設關（PM-2），
關閉時 P0 行為與 EXP_LAB 酬載不變。史料卡模型尚未登錄，這裡只跑日影（單一控制項 sun → operator）。
"""
from __future__ import annotations

import json

import pytest

from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode

FOUR = ("amy", "ben", "cal", "dan")


def _group(users, roles=False, solo=False, lock=True):
    b = Box(users)
    b.g.flags["lab_roles"] = roles
    b.g.flags["lab_continue_solo"] = solo
    b.interact(users[0], "group_lab")
    lab = b.lab_id(users[0])
    for u in users[1:]:
        b.lab(u, "join", lab_id=lab)
    b.lab(users[0], "start")
    if lock:
        for u in users:
            b.lab(u, "predict", choice_id="inside", level=1)
    return b, lab


def _pub(b, lab):
    return b.g._lab_public(b.g.labs[lab])


def _roles(pub):
    return [m.get("role") for m in pub["members"]]


# ---------------------------------------------------------------- 旗標關閉（預設）

def test_ac_ext05a_flags_off_keep_p0_payload_and_reject_new_actions():
    """PM-2：旗標預設關；EXP_LAB 不帶角色欄位；role_yield／continue_solo 回 WRONG_STEP。"""
    b, lab = _group(("amy", "ben"))
    assert b.g.flags["lab_roles"] is False and b.g.flags["lab_continue_solo"] is False
    pub = _pub(b, lab)
    assert "role_set_id" not in pub and all("role" not in m for m in pub["members"])
    assert "holder_role" not in pub["controls"]["sun"]
    for action in ("role_yield", "continue_solo"):
        assert b.err(b.lab, "amy", action).code == ErrorCode.WRONG_STEP


# ---------------------------------------------------------------- AC-EXT-05a

@pytest.mark.parametrize("n,want", [
    (1, ["operator+observer+verifier+explainer"]),
    (2, ["operator+observer", "verifier+explainer"]),
    (3, ["operator", "observer", "verifier+explainer"]),
    (4, ["operator", "observer", "verifier", "explainer"]),
])
def test_ac_ext05a_roles_by_join_order_for_1_to_4_players(n, want):
    """AC-EXT-05a：1–4 人依加入順序分派（人少時兼任的合併組合）；操作者拿到 sun；必要步驟可達（轉到正午揭曉）。"""
    users = FOUR[:n]
    b, lab = _group(users, roles=True)
    pub = _pub(b, lab)
    assert _roles(pub) == want
    assert pub["role_set_id"] == "/".join(want)
    assert pub["controls"]["sun"]["holder"] == "amy" and pub["controls"]["sun"]["holder_role"] == want[0]
    b.noon("amy")
    assert b.g.labs[lab].phase == "revealed"


def test_ac_ext05a_operator_offline_is_replaced_then_yield_and_race_take():
    """AC-EXT-05a：四人局操作者離線 → 立即依名單遞補（新操作者當 holder）；遞補者 role_yield 後兩人同時接手
    只一人成功、舊 rev 回 STALE_REVISION；最後一人可完成。"""
    b, lab = _group(FOUR, roles=True)
    b.deliver(b.g.on_disconnect("amy"))
    pub = _pub(b, lab)
    assert pub["controls"]["sun"]["holder"] == "ben" and pub["controls"]["sun"]["holder_role"] == "operator"
    assert _roles(pub) == [None, "operator", "observer", "verifier+explainer"]
    b.lab("ben", "role_yield")
    assert b.g.labs[lab].holder is None
    rev = b.rev("cal")
    b.lab("cal", "take", control_id="sun", rev=rev)
    e = b.err(b.lab, "dan", "take", control_id="sun", rev=rev)
    assert e.code == ErrorCode.STALE_REVISION
    assert b.g.labs[lab].holder == "cal"
    b.noon("cal")
    assert b.g.labs[lab].phase == "revealed"


def test_ac_ext05a_role_yield_needs_a_held_control():
    """role_yield：本人沒有拿著控制項 → NOT_YOUR_TURN（同 P0 yield）。"""
    b, lab = _group(("amy", "ben"), roles=True)
    assert b.err(b.lab, "ben", "role_yield").code == ErrorCode.NOT_YOUR_TURN


# ---------------------------------------------------------------- AC-EXT-05b

def test_ac_ext05b_continue_solo_private_copy_and_isolation():
    """AC-EXT-05b：甲鎖定後 continue_solo 轉入同一題的私人副本（首答仍是原鎖定那一筆）；乙尚未表態並重連，
    丙在別的實例：乙丙收到的訊息都不含甲的結果，全島燈火在原組揭曉前不變（發布閘門）；
    甲完成後重送 continue_solo 被拒，只有一筆 predicted、一次獎勵。"""
    b = Box(("amy", "ben", "cal"))
    b.g.flags["lab_continue_solo"] = True
    for u in ("amy", "ben", "cal"):
        b.p(u).lights = b.p(u).peak = 5
    b.interact("cal", "solo_lab")                                  # 丙：別的實例
    cal_lab = b.lab_id("cal")
    cal_before = _pub(b, cal_lab)
    b.interact("amy", "group_lab")
    l1 = b.lab_id("amy")
    b.lab("ben", "join", lab_id=l1)
    b.lab("amy", "start")
    att = b.rec("amy")["attempt_id"]
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.clear_sent()
    total = b.g.shared_total
    r = b.lab("amy", "continue_solo")
    s1 = r["lab"]
    assert s1["path"] == "solo_lab" and s1["continues"] == att and s1["controls"]["sun"]["holder"] == "amy"
    assert "amy" in b.g.labs[l1].departed and "amy" not in b.g.labs[l1].members
    b.deliver(b.g.on_disconnect("ben"))
    b.deliver(b.g.on_reconnect("ben"))
    r = b.noon("amy")
    assert r["result"]["verdict"] == "ok" and b.p("amy").lights == 7
    assert b.g.shared_total == total
    assert b.err(b.lab, "amy", "continue_solo").code == ErrorCode.WRONG_STEP
    assert len([e for e in b.events("predicted") if e["username"] == "amy"]) == 1
    for u in ("ben", "cal"):
        dump = json.dumps(b.got(u))
        assert '"verdict"' not in dump and '"choice_id": "inside", "level": 2' not in dump   # 甲的結果與鎖定
        assert not [m for m in b.got(u, "EXP_SHARED") if m["payload"]["total"] != total]
    assert _pub(b, cal_lab) == cal_before
    assert b.rec("ben")["stage"] == "predicting"


def test_ac_ext05b_continue_solo_needs_locked_first_answer():
    """continue_solo：未鎖定（predicting）的人不能轉入私人副本（WRONG_STEP）。"""
    b, lab = _group(("amy", "ben"), solo=True, lock=False)
    assert b.err(b.lab, "amy", "continue_solo").code == ErrorCode.WRONG_STEP


@pytest.mark.parametrize("solo_flag", [False, True])
def test_pm2_p0_leave_then_continue_alone_kept_with_flag_on_and_off(solo_flag):
    """PM-2：lab_continue_solo 不取代 P0「離組後一人續做」（P09 → P24 → P30）；旗標開關都可走完，首答一筆。"""
    b, l1 = _group(("amy", "ben"), solo=solo_flag, lock=False)
    att = b.rec("amy")["attempt_id"]
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.leave("amy")
    assert b.rec("amy")["stage"] == "locked" and "amy" in b.g.labs[l1].departed
    s1 = b.interact("amy", None)["lab"]
    assert s1["path"] == "solo_lab" and s1["continues"] == att
    r = b.noon("amy")
    assert r["result"]["verdict"] == "ok"
    assert len([e for e in b.events("predicted") if e["username"] == "amy"]) == 1


def test_ac_ext05a_roles_rotate_first_seat_and_owner():
    """w4-lab §2.1：同一組人下一次開組輪換首位；多於角色數的人共同查證（w4-rulings §6）；控制項擁有者依角色。"""
    from backend.game.expedition import roles
    R = ("operator", "observer", "verifier", "explainer")
    assert roles.assign(["a", "b"], R, rotate=1) == {"b": "operator+observer", "a": "verifier+explainer"}
    # w4-rulings §6 港口角色：多出的座位共同查證，不是 None
    assert roles.assign(["a", "b", "c"], ("reader", "organizer")) == {"a": "reader", "b": "organizer", "c": "verifier"}
    assert roles.owner("sun", roles.assign(["a", "b"], R, rotate=1)) == "b"
    assert roles.owner("dial", {"a": "operator"}) is None


def test_i6_continue_solo_records_a_leave_latency_sample():
    """I-6（G03 審查）：continue_solo 就是旗標開時的離組續做，和 leave 一樣記一筆離開回應延遲（§7.2 _leave_pairs）。"""
    b, lab = _group(("amy", "ben"), solo=True, lock=False)
    b.lab("amy", "predict", choice_id="inside", level=2)
    n = len(b.g._leave_pairs)
    b.lab("amy", "continue_solo")
    assert len(b.g._leave_pairs) == n + 1
