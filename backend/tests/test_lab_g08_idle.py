"""G08 §G.8：閒置指路的順序（docs/plans/w5-g08-contract.md §G.8；SPEC-JOURNEY §1 登島、回到自由探索）。

先找可續做的活動，再選本區可達、已解鎖、免打字且未完成的目標（奇花、可操作教具優先，其次遺跡、寶箱、
教材迷霧）；沒有候選就回 null。要打字的村民、學者、關主不指；不打斷作答；同一趟同一區只回一次。
"""
from __future__ import annotations

import pytest

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from shared.protocol import EmptyPayload, ErrorCode, ProtocolError


def _idle(b, user="amy"):
    res = b.g.handle(user, "EXP_IDLE", EmptyPayload())
    if isinstance(res, LabPlan):
        return b.run(res)
    return res[0]


def _in_zone(b, zone, user="amy"):
    p = b.p(user)
    z = b.g.world.zones[zone]
    p.x, p.z = z.entrance


def _kind(b, enc_id):
    return b.g.world.encounters[enc_id].kind


def test_g8_resumable_activity_comes_first_even_from_another_zone():
    """可續做（已有首答、證據／變式未完）先；在第 1 區閒置也指回第 3 區的教具。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="outside", level=2)
    b.noon("amy")                                                # 揭曉 → evidence（未交）
    b.leave("amy")
    _in_zone(b, 0)
    r = _idle(b)
    assert r["landmark"] == {"landmark_id": b.enc_id, "zone": b.enc.zone}


def test_g8_current_zone_typing_free_undone_flower_first_no_villager_or_scholar():
    b = Box(("amy",))
    _in_zone(b, 1)
    r = _idle(b)
    lm = r["landmark"]
    assert lm["zone"] == 1 and _kind(b, lm["landmark_id"]) == "flower"


def test_g8_done_flowers_fall_back_to_ruins_chest_or_fog_never_typing_villager():
    b = Box(("amy",))
    p = b.p("amy")
    p.done |= {e.encounter_id for e in b.g.world.zone_encounters(1) if e.kind == "flower"}
    _in_zone(b, 1)
    lm = _idle(b)["landmark"]
    assert lm and _kind(b, lm["landmark_id"]) in ("cliff", "chest", "monster")
    b2 = Box(("amy",))
    p2 = b2.p("amy")
    p2.done |= {e.encounter_id for e in b2.g.world.zone_encounters(1) if e.kind != "villager"}
    _in_zone(b2, 1)
    assert _idle(b2) == {"landmark": None}                       # 只剩要打字的村民 → 不指（回退：沒有建議）


def test_g8_lab_activity_counts_as_typing_free_in_its_zone():
    b = Box(("amy",))
    p = b.p("amy")
    p.done |= {e.encounter_id for e in b.g.world.zone_encounters(2) if e.kind == "flower"}
    _in_zone(b, 2)
    assert _idle(b)["landmark"]["landmark_id"] == b.enc_id


def test_g8_locked_zone_gives_nothing_and_never_during_an_answer():
    b = Box(("amy",))
    b.g.opened = set()                                           # 只有第 1 區開
    _in_zone(b, 2)
    assert _idle(b) == {"landmark": None}
    b2 = Box(("amy",))
    flower = next(e for e in b2.g.world.zone_encounters(2) if e.kind == "flower")
    p = b2.p("amy")
    p.x, p.z = flower.x, flower.z + 1
    b2.g.handle("amy", "EXP_INTERACT", type("P", (), {"encounter_id": flower.encounter_id, "path": None})())
    with pytest.raises(ProtocolError) as ei:
        _idle(b2)
    assert ei.value.code == ErrorCode.WRONG_STEP


def test_g8_one_landmark_per_zone_per_visit_still_holds():
    b = Box(("amy",))
    _in_zone(b, 1)
    assert _idle(b)["landmark"]
    assert _idle(b) == {"landmark": None}
