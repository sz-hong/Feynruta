"""Load runs B1 / B2 / X5 / D1–D3: `EXP_LAB draft_view: NOT_YOUR_TURN` after a joint reveal (blind G08 traffic only).

Sequence seen in D3's error_samples: amy, low on HP from boss rounds answered at random, predicted wrong. ben holds the
sun and moves it to noon; at the reveal the server drops amy from `members` (only ben is left, `working`). amy then
asks for ben's draft and gets NOT_YOUR_TURN "not a member of this lab".

That is P12 (specs/expedition-lab.md, transition table: `locked` × HP = 0 after settlement → settle as P11, then
knock out: release the encounter, back to the zone entrance, full HP, out of the group; lab.py `_w_knock`); afterwards every EXP_LAB action of hers in that lab is refused as a non-member (lab.py
`lab_action`). Legitimate game outcome, not a race and not a defect. The load client read only `phase == revealed`
and not its own membership; it now counts "knocked out at reveal (P12)" and skips draft_view and evidence.
"""
from __future__ import annotations

from backend.tests.flow_05c import new_server
from backend.tests.flow_harness import LAB_ENC, PATH, PREDICT_OK, PREDICT_WRONG, Oracle, land, to_lab_zone, walk_to
from tools import loadtest


def test_wrong_prediction_with_last_hp_knocks_out_at_reveal_then_draft_view_is_not_your_turn(tmp_path):
    srv = new_server(tmp_path, "on")
    try:
        o = Oracle(srv)
        amy, ben = users = [srv.user(n) for n in ("amy01", "ben02")]
        land(srv, users)
        to_lab_zone(srv, o, users)
        for u in users:
            walk_to(u, LAB_ENC)
        lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
        ben.lab_ok("join", lab_id)
        amy.lab_ok("start", lab_id)
        o.game("amy01").players["amy01"].hp = 1                       # as after boss rounds lost
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        g = o.game("amy01").labs[lab_id]
        holder = amy if g.holder == "amy01" else ben
        mark = amy.mark()
        rev, last = g.rev, None
        for v in PATH[1:]:
            last = holder.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
            rev = last["lab"]["controls"]["sun"]["rev"]
        assert last["lab"]["phase"] == "revealed"
        amy.drain()
        seen = [f["payload"] for f in amy.frames[mark:] if isinstance(f.get("payload"), dict)]
        lab_view = next(p["lab"] for p in reversed(seen) if isinstance(p.get("lab"), dict) and p["lab"].get("lab_id") == lab_id)
        assert "amy01" not in [m["user"] for m in lab_view["members"]]            # P12: out of the group
        assert any(loadtest.knocked_out(p) for p in seen), [list(p) for p in seen]  # the client is told (result.knocked_out)
        r = amy.lab("draft_view", lab_id, user="ben02")
        assert (r["type"], r["payload"]["code"]) == ("ERROR", "NOT_YOUR_TURN")      # lab_action: non-member
    finally:
        srv.close()


def test_knocked_out_and_membership_helpers():
    assert loadtest.knocked_out({"result": {"knocked_out": {"x": 1, "z": 2}}})
    assert loadtest.knocked_out({"private": {"result": {"knocked_out": {"x": 1, "z": 2}}}})
    assert not loadtest.knocked_out({"result": {"verdict": "wrong"}}) and not loadtest.knocked_out({"private": None})

    class C:
        name = "amy01"
    assert loadtest.still_member(C, {"members": [{"user": "amy01"}]})
    assert not loadtest.still_member(C, {"members": [{"user": "ben02"}]}) and not loadtest.still_member(C, None)
