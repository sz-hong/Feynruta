"""W4 驗收缺陷（docs/plans/w4-rulings.md §6）：W4-SEC-3、W4-SEC-4、W4-SEC-7、港口角色。

流程層重現在 test_flow_w4_security.py／test_flow_w4_e2e.py（QA）；這裡在狀態機層先紅後綠。
"""
from __future__ import annotations

import json

from backend.game.expedition import lab as lab_mod
from backend.game.expedition import roles as lab_roles
from backend.game.plan import LabPlan
from backend.tests.test_lab_drafts import FOUR, SECRET, _act, _amy_private_draft, _group
from backend.tests.test_lab_kit import EV_OK, Box, FakeTx
from shared.protocol import ExpGuidePayload


# ---------------------------------------------------------------- W4-SEC-4：草稿只在 draft／draft_view 回覆

def _has_secret(reply) -> bool:
    return SECRET in json.dumps(reply, ensure_ascii=False)


def test_w4_sec_4_author_draft_rides_only_on_draft_and_draft_view_results():
    """W4-SEC-4：作者送出草稿後，其他 EXP_LAB 回覆（evidence、leave、重進的快照）都不帶草稿；draft_view 仍帶。"""
    b, lab = _group()
    sid, r = _amy_private_draft(b, lab)
    assert r["private"]["draft"]["text"] == SECRET                       # draft 回覆
    assert _act(b, "amy", sid, "draft_view", user="amy")["private"]["draft"]["text"] == SECRET
    b.noon("amy")
    ev = b.lab("amy", "evidence", lab_id=sid, item_id="sa-p2-ev", choice_ids=EV_OK)
    assert not _has_secret(ev), "evidence RESULT carries the author's draft"
    snap = b.interact("amy", "solo_lab") if b.p("amy").current is None else \
        b.run(b.g.lab_interact("amy", type("P", (), {"encounter_id": b.enc_id, "path": "solo_lab"})()))
    assert not _has_secret(snap), "re-entry snapshot carries the author's draft"
    left = b.leave("amy")
    assert not _has_secret(left), "leave RESULT carries the author's draft"


# ---------------------------------------------------------------- W4-SEC-3：事件表只記有送出與字數

def test_w4_sec_3_event_log_payload_redacts_draft_text_keeps_length():
    """W4-SEC-3：Hub 寫 events 的 EXP_LAB 列用 event_log_payload：草稿文字換成 text_len；其他欄位不變。"""
    raw = {"lab_id": "L1", "action_id": "a1", "action": "draft", "text": f"  {SECRET}\x07 ", "user": None}
    out = lab_mod.event_log_payload("EXP_LAB", raw)
    assert SECRET not in json.dumps(out) and "text" not in out
    assert out["text_len"] == len(SECRET) and out["action"] == "draft" and out["lab_id"] == "L1"
    assert raw["text"].strip(" \x07") == SECRET                           # 不改呼叫端的 dict
    plain = {"lab_id": "L1", "action_id": "a2", "action": "move", "text": None}
    assert lab_mod.event_log_payload("EXP_LAB", plain) == plain
    other = {"text": "hello"}
    assert lab_mod.event_log_payload("EXP_CHAT", other) == other


# ---------------------------------------------------------------- W4-SEC-7：模式沒變不寫存檔

def _guide(b, user, action):
    plan = b.g.handle(user, "EXP_GUIDE", ExpGuidePayload(action=action))
    assert isinstance(plan, LabPlan)
    tx = FakeTx()
    plan.writes(tx)
    plan.apply()
    return plan.reply, tx


def test_w4_sec_7_guide_mode_unchanged_writes_no_save():
    b = Box(("amy",))
    r1, tx1 = _guide(b, "amy", "muted")
    assert [u for u, _ in tx1.saves] == ["amy"]
    r2, tx2 = _guide(b, "amy", "muted")
    assert tx2.saves == [] and r2["guide"]["mode"] == r1["guide"]["mode"] == "muted"
    _, tx3 = _guide(b, "amy", "follow")
    assert [u for u, _ in tx3.saves] == ["amy"]


def test_w4_sec_7_default_mode_follow_is_unchanged_on_first_follow():
    b = Box(("amy",))
    _, tx = _guide(b, "amy", "follow")
    assert tx.saves == []


# ---------------------------------------------------------------- 港口角色：第三、四人共同查證

def test_harbor_roles_seats_three_and_four_both_verify():
    """w4-rulings §6 港口角色、SPEC-EXP-AI §4.1 第 4 步、w4-lab §2.1：史料卡 reader／organizer，第三、四人
    共同擔任查證者，不得為 role null；日影盤四角色不變。"""
    harbor = ("reader", "organizer")
    assert lab_roles.labels(harbor, 4) == ["reader", "organizer", "verifier", "verifier"]
    assert lab_roles.labels(harbor, 3) == ["reader", "organizer", "verifier"]
    assert lab_roles.labels(harbor, 2) == ["reader", "organizer"]
    assert lab_roles.labels(harbor, 1) == ["reader+organizer"]
    members = ["a", "b", "c", "d"]
    asg = lab_roles.assign(members, harbor)
    assert all(asg.values())
    assert lab_roles.role_set_id(asg, members) == "reader/organizer/verifier/verifier"
    assert lab_roles.owner("page", asg) == "a"
    solar = ("operator", "observer", "verifier", "explainer")
    assert lab_roles.labels(solar, 4) == list(solar)
    assert lab_roles.labels(solar, 2) == ["operator+observer", "verifier+explainer"]
