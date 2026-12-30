"""每種送出訊息 × 每位收件者的金絲雀（AC-EAI-13e 式；SPEC-EXP-LAB §3.5、SYNC §6）：私人欄位
（選項、信心、判定、提示、assist、示範）只出現在本人的訊息；計時放棄凍結（ADR-0001 §5.4）。"""
from __future__ import annotations

import json

from backend.tests.test_lab_kit import Box
from shared.protocol import ExpUseItemPayload


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}/{k}", k, v
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def test_canary_every_outbound_type_to_every_other_recipient_has_no_private_fields():
    """甲用提示卷、放旗（金絲雀 action_id）、揭曉、兩次錯證據進示範；乙丙同組、丁組外。
    乙、丙、丁收到的每一則（EXP_LAB、EXP_STATE、EXP_SCENE、EXP_SHARED、EXP_WORLD、EXP_PLAYERS…）
    都沒有甲的私人欄位；EXP_STATE.private 只屬於收件者本人。"""
    b = Box(("amy", "ben", "cal", "dee"))
    b.p("amy").items["hint"] = 1
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    for u in ("ben", "cal"):
        b.lab(u, "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.run(b.g.handle("amy", "EXP_USE_ITEM", ExpUseItemPayload(item="hint")))
    b.lab("amy", "predict", choice_id="outside", level=3, action_id="CANARY-a7f3")
    b.lab("ben", "predict", choice_id="inside", level=1)
    b.lab("cal", "observe")
    b.noon("amy")
    bad = ["tall@a60", "std@a30", "c_sun_higher", "c_shadow_shorter"]
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=bad)
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=bad)
    b.deliver(b.g.on_disconnect("dee"))
    b.deliver(b.g.on_reconnect("dee"))
    amy_att = b.rec("amy")["attempt_id"]
    seen_types = set()
    for user, msg in b.sent:
        if user == "amy":
            continue
        seen_types.add(msg["type"])
        dumped = json.dumps(msg)
        assert "CANARY-a7f3" not in dumped and amy_att not in dumped, (user, msg["type"])
        for path, key, val in _walk(msg.get("payload", {})):
            if key == "private" and val is not None:
                assert msg["type"] == "EXP_STATE" and val.get("attempt_id") != amy_att, (user, path)
            elif key in ("result", "locked", "demo"):
                assert msg["type"] == "EXP_STATE", (user, msg["type"], path)
    assert {"EXP_LAB", "EXP_STATE", "EXP_SCENE", "EXP_SHARED", "EXP_WORLD"} <= seen_types


def test_adr0001_s5_4_timer_giveup_freezes_due_group_and_drops_it_from_next_deadline():
    """ADR-0001 §5.4、SYNC §8：伺服器端轉移放棄 → 到期的組凍結，next_deadline 不再回它；凍結組的 EXP_LAB → STORAGE_RETRY。"""
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.clock.advance(30)
    assert b.g.next_deadline() <= b.clock.t
    b.g.on_timer_giveup(b.clock.t)
    assert b.g.labs[lab_id].frozen and b.g.next_deadline() is None
    e = b.err(b.lab, "amy", "predict", choice_id="inside", level=1)
    assert e.code.value == "STORAGE_RETRY"
