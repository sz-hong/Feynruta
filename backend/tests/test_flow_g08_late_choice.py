"""SOAK (6b9b465, stalled server): 5 x `EXP_BOSS_MODE: ALREADY_SUBMITTED` the load client did not classify.

The choice arrives after the player's own deadline (ready + boss_mode_timeout_s) but before the server's timer has
recorded the timeout. The server refuses it by the deadline (boss_modes `_on_exp_boss_mode`: `now >= deadline` →
ALREADY_SUBMITTED, ruling (a) of docs/plans/w5-g08-contract.md §G), while the player's mode still reads `offered`; the
timer then records `unanswered {reason: timeout}` (§G.1). Legitimate race, no defect; one outcome per player and round.
The real client turns ALREADY_SUBMITTED for EXP_BOSS_MODE into the neutral notice "這一回合的作答方式已經定了。"
(client/app.py, client/rules/boss.py SETTLED_TEXT) and then shows the timeout it gets pushed.
"""
from __future__ import annotations

from backend.tests import flow_g08 as g


def test_choice_after_own_deadline_before_the_timer_is_refused_then_timed_out(tmp_path, monkeypatch):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2)
    try:
        o, (amy, ben) = g.users_at_boss(srv, 2)
        g.start_battle([amy, ben])
        assert g.mode(amy, "ready", 1)["type"] == "RESULT"
        srv.clock.t += g.TIMEOUT_S + 0.5                     # past amy's deadline; no timer has run yet
        r = g.mode(amy, "compose", 1)
        assert (r["type"], r["payload"]["code"]) == ("ERROR", "ALREADY_SUBMITTED")    # ruling (a)
        assert g.battle(o, "amy01")["modes"]["amy01"]["state"] == "offered"           # what a poll sees now
        srv.advance(0.1)                                     # the timer runs
        rows = [r for r in g.evidence_rows(srv, "amy01") if r.get("verb") == "unanswered"]
        b = g.battle(o, "amy01")
        state = (b or {}).get("modes", {}).get("amy01", {}).get("state")
        assert len(rows) == 1 and rows[0].get("unanswered_reason") == "timeout", (rows, state)   # §G.1, one row
        assert not [r for r in g.evidence_rows(srv, "amy01") if r.get("verb") == "answered"]
    finally:
        srv.close()
