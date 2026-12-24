"""The private copy's noon move after the rest of the group has left (load G4: `EXP_LAB solo move: INVALID_MESSAGE`).

Sequence (2 players, real Hub over WebSocket): amy predicts (locked) and goes into her private copy, by
`continue_solo` (flag on, w4-lab §2.2) or by P09 leave + P24 solo_lab (flag off). Ben then leaves the group lab.
Amy's next move in her copy that reveals it (noon, P30) is refused with INVALID_MESSAGE "action_id reused" though the
action_id is fresh, and every retry gets the same, so a real player cannot finish the copy.

Cause, as observed: ben's leave settles amy's first answer (`<attempt_id>:predicted:1`, SPEC-EXP-SYNC §1). The copy's
reveal settles the same attempt again; the guard insert affects no row, the commit raises Duplicate and main.py maps
every Duplicate in `_run_action_plan` to "action_id reused".

Rules: w4-lab §2.2 "首答仍是原鎖定那一筆，結算一次（以 `attempt_id` 跳過）" (settle once, skip by attempt_id);
P30 personal early reveal; SPEC-EXP-SYNC §4.2 (INVALID_MESSAGE only for the same action_id with another hash).
Owner: lab-engine (backend/game/expedition/lab.py: the copy's settlement does not skip a settled attempt_id).
"""
from __future__ import annotations

import pytest

from backend.tests.flow_05c import new_server
from backend.tests.flow_harness import LAB_ENC, PREDICT_WRONG, Oracle, land, to_lab_zone, walk_to

XFAIL = pytest.mark.xfail(strict=True, reason="lab-engine: private copy re-settles an attempt already settled when the "
                                               "group closed; noon move refused as 'action_id reused' (w4-lab §2.2)")


def _two_at_lab(tmp_path, flags):
    srv = new_server(tmp_path, flags)
    o = Oracle(srv)
    users = [srv.user(n) for n in ("amy01", "ben02")]
    land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    amy, ben = users
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
    return srv, o, amy, ben, lab_id


def _copy(amy, lab_id, flags):
    if flags == "on":
        return amy.lab_ok("continue_solo", lab_id)["lab"]
    amy.lab_ok("leave", lab_id)                                                    # P09
    return amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]   # P24


def _predicted_rows(srv, user):
    return srv.rows("SELECT event_id FROM expedition_evidence WHERE username=? AND verb='predicted'", user)


@pytest.mark.parametrize("flags", ["on", "off"])
def test_copy_reveals_alone_control(tmp_path, flags):
    """Control: with ben still in the group, the copy's noon move reveals it (P30) and settles once."""
    srv, o, amy, ben, lab_id = _two_at_lab(tmp_path, flags)
    try:
        solo = _copy(amy, lab_id, flags)
        m = amy.lab("move", solo["lab_id"], control_id="sun", value_id="a60", rev=solo["controls"]["sun"]["rev"])
        assert m["type"] == "RESULT", m["payload"]
        assert len(_predicted_rows(srv, "amy01")) == 1
    finally:
        srv.close()


@XFAIL
@pytest.mark.parametrize("flags", ["on", "off"])
def test_copy_reveals_after_the_group_is_left(tmp_path, flags):
    srv, o, amy, ben, lab_id = _two_at_lab(tmp_path, flags)
    try:
        solo = _copy(amy, lab_id, flags)
        ben.lab_ok("leave", lab_id)
        sid, rev = solo["lab_id"], solo["controls"]["sun"]["rev"]
        replies = [amy.lab("move", sid, control_id="sun", value_id="a60", rev=rev) for _ in range(2)]   # fresh ids
        assert [r["type"] for r in replies][0] == "RESULT", [r["payload"] for r in replies]     # P30, §4.2
        assert len(_predicted_rows(srv, "amy01")) == 1                                         # settle once (§2.2)
    finally:
        srv.close()
