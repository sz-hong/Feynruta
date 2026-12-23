"""AC-EXT-05c（SPEC-COOP §3，P1，W4 PM 指定）：四人整合案例，經真的 Hub 與 WebSocket（flow_harness）。

四人：甲（amy01）提早進私人副本並送出草稿，乙（ben02）仍在預測，丙（cal03）觀摩，丁（dee04）斷線後重連。
共同揭曉後乙先看草稿再交、丁先交再看。另跑全員提早表態（early）、自然逾時（timeout）兩條路徑，與 1、2、3 人版本。
旗標 `lab_roles`、`lab_continue_solo` 開、關兩側都跑（SPEC-EXP-SYNC §12、w4-rulings PM-2）。

必須觀察到（AC-EXT-05c 欄；每條斷言旁註規則出處）：
1. 共同揭曉前乙、丙、丁實收的每一則訊框與丁的重連快照都沒有草稿內容（金絲雀）。PM-4、SPEC-EXP-AI §4.1 第 4、6 步。
2. 只有乙看草稿後提交的那一步列 `peer` 協助；不回寫已鎖定的獨立預測。PM-4。
3. 丙不因觀摩推進學徒狀態（仍 `new`），但記錄看過（`assist` 含 `seen_solution`／`peer`）。PM-6。
4. 甲可繼續探索，且只結算一次。SPEC-EXP-AI §4.1 第 3 步、SYNC §2.3。
5. 各人數都能完成，沒有空缺職位造成等待。SPEC-EXP-AI §4.1 第 4、5 步。

旗標開的一側依賴 lab-engine 在 g04-w4 尚未合併的行為（角色、`continue_solo`、草稿），以 strict xfail 標記：
行為合併後這些測試會轉綠，xfail 會被回報為 XPASS 而失敗，提醒拿掉標記。旗標關的一側與 P0 離組續做現在就要通過。
草稿的訊息形狀是假設（見 flow_05c 模組說明），定案後只改 flow_05c。
"""
from __future__ import annotations

import pytest

from backend.tests.flow_05c import (FLAGS, apprentice_state, assert_nothing_private_from, assert_roles, canary,
                                    draft_text, finish_private, lab_snapshot, new_server, peer_steps, predicted,
                                    private_copy, submit_draft, view_draft)
from backend.tests.flow_harness import (EV_OK, LAB_ENC, PREDICT_OK, PREDICT_WRONG, FlowUser, Oracle, land,
                                        play_encounter, to_lab_zone, walk_to)

PENDING = ("lab-engine g04-w4 not merged: lab_roles / lab_continue_solo behaviour (roles, continue_solo private copy, "
           "PM-4 drafts) is not implemented at 989a016 (SPEC-EXP-AI 4.1 steps 3-4, w4-rulings PM-2/PM-4)")
ON_XFAIL = pytest.mark.xfail(strict=True, raises=AssertionError, reason=PENDING)
FLAG_SIDES = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on", marks=ON_XFAIL)]
NAMES = ("amy01", "ben02", "cal03", "dee04")


@pytest.fixture
def make_srv(tmp_path):
    made = []

    def make(flags: str):
        s = new_server(tmp_path, flags)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


def _setup(srv, n: int):
    o = Oracle(srv)
    users = [srv.user(name) for name in NAMES[:n]]
    land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    return o, users


def _explore(srv, o, amy: FlowUser) -> None:
    """甲離開副本後繼續探索：在第三區另做一個遭遇（SPEC-EXP-AI §4.1 第 3 步「其餘成員照常作答」，甲不被綁住）。"""
    g = o.game(amy.name)
    enc = next(e["encounter_id"] for e in amy.world["encounters"]
               if e["encounter_id"].startswith("z2-") and e["kind"] in ("flower", "chest")
               and e["encounter_id"] not in g.players[amy.name].done)
    play_encounter(srv, o, amy, enc, level=1)
    assert enc in g.players[amy.name].done


def _holder(o, lab_id: str, users: list[FlowUser]) -> FlowUser:
    h = o.game(users[0].name).labs[lab_id].holder
    assert h is not None, "operate without a holder: an empty role makes everyone wait (SPEC-EXP-AI 4.1 step 5)"
    return next(u for u in users if u.name == h)


def _reveal_by(u: FlowUser, lab_id: str, noon_any: bool = False) -> dict:
    """控制者一步步轉到正午；noon_any（L14）時任一組員直接送正午（L09）。"""
    rev = lab_snapshot(u, lab_id)["controls"]["sun"]["rev"]
    last = None
    for v in (("a60",) if noon_any else ("a45", "a60")):
        last = u.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
        rev = last["lab"]["controls"]["sun"]["rev"]
    assert last["lab"]["phase"] == "revealed", last["lab"]                     # L09 → L16 共同揭曉
    return last


# ====================================================================== 四人

@pytest.mark.parametrize("path", ["main", "early", "timeout"])
@pytest.mark.parametrize("flags", FLAG_SIDES)
def test_ac_ext_05c_four_players(make_srv, flags, path):
    srv = make_srv(flags)
    o, users = _setup(srv, 4)
    amy, ben, cal, dee = users
    # 加入順序 乙、丁、甲、丙（旗標開時依序 operator、observer、verifier、explainer：甲是查證者，可寫草稿）
    lab_id = ben.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in (dee, amy, cal):
        u.lab_ok("join", lab_id)
    ben.lab_ok("start", lab_id)
    marks = {u.name: u.mark() for u in users}
    secret = canary("amy01", "draft")
    window = srv.settings.lab_predict_window_s

    def amy_private() -> int:
        """甲：鎖定 → 私人副本 → 草稿（開）／私人欄位金絲雀（關）→ 個人提前揭曉 → 送出 → 離開副本、繼續探索。回燈火。"""
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        sid = private_copy(srv, amy, lab_id, flags)
        if flags == "on":
            submit_draft(amy, sid, secret)
            for u in (ben, dee):                                     # PM-4：作者送出但原組未共同揭曉 → 不可展開
                assert draft_text(view_draft(u, lab_id, "amy01")) is None
        else:                                                         # P0 沒有草稿：金絲雀放在只回本人的欄位
            bad = amy.lab("evidence", sid, item_id="sa-p2-ev", choice_ids=[secret])
            assert bad["type"] == "ERROR"
        finish_private(srv, o, amy, sid, wrong=True)
        if flags == "on":                                             # PM-4：個人提前揭曉不解鎖原組
            assert draft_text(view_draft(ben, lab_id, "amy01")) is None
        amy.lab_ok("leave", sid)
        _explore(srv, o, amy)
        return o.player("amy01").lights

    def dee_reconnects() -> list[dict]:
        dee.disconnect()                                              # L07：窗口照走
        srv.advance(2)
        m = len(dee.frames)
        dee.connect()
        dee.barrier()
        snap = dee.frames[m:]
        assert any(f["type"] == "EXP_WORLD" for f in snap)            # SPEC-EXP-AI §4.1 第 6 步：先世界快照
        return snap

    if path == "early":                                               # 全員提早表態（L06：全員表態即結束窗口）
        snap = dee_reconnects()                                       # 丁一開始就斷線重連，回來立刻表態
        cal.lab_ok("observe", lab_id)
        dee.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        amy_lights = amy_private()
    else:
        amy_lights = amy_private()                                   # 乙仍在預測
        if path == "main":
            cal.lab_ok("observe", lab_id)
        snap = dee_reconnects()
        dee.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        if path == "timeout":                                         # M3：丙未表態，窗口到期轉觀摩
            srv.advance(window + 1)
            assert o.game("ben02").labs[lab_id].status["cal03"] == "observing"
    for u in users:
        u.barrier()
    g = o.game("ben02")
    assert g.labs[lab_id].phase == "operate"
    op_lab = lab_snapshot(ben, lab_id)
    assert_roles(op_lab, flags)
    hu = _holder(o, lab_id, [ben, dee])

    # 1. 共同揭曉前：乙、丙、丁實收的每一則訊框與丁的重連快照沒有甲的草稿／私人內容
    for u in (ben, cal, dee):
        assert_nothing_private_from(u.frames[marks[u.name]:], [secret], u.name)
    assert_nothing_private_from(snap, [secret], "dee04 reconnect snapshot")

    if path == "timeout":                                             # L14：控制者不轉，noon_any 後任一組員揭曉
        srv.advance(srv.settings.lab_noon_any_s + 1)
        assert lab_snapshot(ben, lab_id)["controls"]["sun"]["noon_any"] is True
        revealer = ben if hu is not ben else dee
        assert revealer is not hu
        _reveal_by(revealer, lab_id, noon_any=True)
    else:
        _reveal_by(hu, lab_id)
    for u in users:
        u.barrier()
    locked = {u: predicted(srv, u) for u in NAMES}

    # 共同揭曉後：乙先看草稿再交、丁先交再看
    if flags == "on":
        assert secret in (draft_text(view_draft(ben, lab_id, "amy01")) or "")
    assert ben.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    assert dee.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    if flags == "on":
        assert secret in (draft_text(view_draft(dee, lab_id, "amy01")) or "")

    # 2. 只有乙該步列 peer；已鎖定的獨立預測不回寫
    steps = peer_steps(srv)
    if flags == "on":
        assert [(u, verb) for u, verb, *_ in steps] == [("ben02", "provided_evidence")], steps
    else:
        assert steps == [], steps                                     # P0 沒有草稿，沒有任何受同伴協助的步驟
    for u in NAMES:
        assert predicted(srv, u) == locked[u], u                      # 揭曉後的看與交不改 predicted 列
    assert [len(locked[u]) for u in NAMES] == [1, 1, 0, 1]            # 甲、乙、丁各一筆；丙觀摩沒有
    for u in ("ben02", "dee04"):
        assert o.rec(u)["choice_id"] == PREDICT_OK                      # 鎖定的選項不變

    # 3. 丙：觀摩不推進學徒，但記錄看過
    assert apprentice_state(o, "cal03") == "new"
    assert {"seen_solution", "peer"} & set(o.rec("cal03").get("assist", [])), o.rec("cal03")

    # 4. 甲：可繼續探索（_explore 已做），且只結算一次
    assert len(predicted(srv, "amy01")) == 1
    assert o.player("amy01").lights == amy_lights                    # 共同揭曉不再加減甲的燈火
    assert LAB_ENC in o.player("amy01").done

    # 5. 沒有卡住的組；每個 attempt 只有一筆 predicted
    for u in (ben, dee):
        u.lab_ok("leave", lab_id)
    cal.lab_ok("leave", lab_id)
    assert lab_id not in g.labs or g.labs[lab_id].phase == "closed"
    assert srv.rows("SELECT username, attempt_id FROM expedition_evidence WHERE verb = 'predicted' "
                    "GROUP BY 1, 2 HAVING COUNT(*) > 1") == []


# ====================================================================== 1、2、3 人

# 單人旗標開：一人身兼四角，不涉草稿與私人副本，g04-w4 步驟 3 合併後已轉綠（XPASS 提醒後移除標記）。
SMALL_GROUP_CASES = [
    pytest.param("off", 1, id="flags-off-1"),
    pytest.param("off", 2, id="flags-off-2"),
    pytest.param("off", 3, id="flags-off-3"),
    pytest.param("on", 1, id="flags-on-1"),
    pytest.param("on", 2, id="flags-on-2", marks=ON_XFAIL),
    pytest.param("on", 3, id="flags-on-3", marks=ON_XFAIL),
]


@pytest.mark.parametrize("flags,n", SMALL_GROUP_CASES)
def test_ac_ext_05c_one_two_three_players(make_srv, flags, n):
    """各人數都能完成，沒有空缺職位造成等待：不推時鐘（只有走路的 0.1 秒）就能從開始走到共同揭曉。"""
    srv = make_srv(flags)
    o, users = _setup(srv, n)
    amy = users[0]
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    t0 = srv.clock()
    secret = canary("amy01", "draft")
    rest = users[1:]
    if n == 1:
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        remaining = [amy]
    else:
        marks = {u.name: u.mark() for u in rest}
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        sid = private_copy(srv, amy, lab_id, flags)
        if flags == "on":
            submit_draft(amy, sid, secret)
        finish_private(srv, o, amy, sid, wrong=True)
        amy.lab_ok("leave", sid)
        if n == 3:
            users[2].lab_ok("observe", lab_id)
        users[1].lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        for u in rest:
            u.barrier()
            assert_nothing_private_from(u.frames[marks[u.name]:], [secret], u.name)
        remaining = rest
    assert o.game("amy01").labs[lab_id].phase == "operate"
    assert_roles(lab_snapshot(remaining[0], lab_id), flags)
    hu = _holder(o, lab_id, remaining)
    _reveal_by(hu, lab_id)
    assert srv.clock() - t0 < srv.settings.lab_control_idle_s       # 沒有等任何逾時（接手、noon_any、窗口）
    solver = users[1] if n >= 2 else amy
    if flags == "on" and n >= 2:
        assert secret in (draft_text(view_draft(solver, lab_id, "amy01")) or "")
    assert solver.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    steps = peer_steps(srv)
    assert [(u, v) for u, v, *_ in steps] == ([("ben02", "provided_evidence")] if flags == "on" and n >= 2 else [])
    assert len(predicted(srv, "amy01")) == 1
    if n == 3:
        assert apprentice_state(o, "cal03") == "new"
    for u in remaining:
        u.lab_ok("leave", lab_id)
    g = o.game("amy01")
    assert lab_id not in g.labs or g.labs[lab_id].phase == "closed"


# ====================================================================== PM-2：旗標不得移除 P0 離組續做

@pytest.mark.parametrize("flags", list(FLAGS))
def test_p0_leave_and_continue_still_works_with_either_flag_side(make_srv, flags):
    """PM-2：「私人副本旗標不得移除既有離組續做」。兩側都能 leave → solo_lab 續做（P24）→ 個人提前揭曉（P30），
    只結算一次；原組照常揭曉。"""
    srv = make_srv(flags)
    o, users = _setup(srv, 2)
    amy, ben = users
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    sid = private_copy(srv, amy, lab_id, "off")                      # 一律走 P0 路徑
    l0 = o.player("amy01").lights
    finish_private(srv, o, amy, sid, wrong=False)
    assert o.player("amy01").lights == l0 + 2                          # P30：本人立即結算
    amy.lab_ok("leave", sid)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    _reveal_by(_holder(o, lab_id, [ben]), lab_id)
    assert o.player("amy01").lights == l0 + 2                          # 原組揭曉不再結算甲
    assert len(predicted(srv, "amy01")) == 1 and len(predicted(srv, "ben02")) == 1
