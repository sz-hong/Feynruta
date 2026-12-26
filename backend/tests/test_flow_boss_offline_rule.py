"""SPEC-EXP-SYNC §9.4 (W5u): a battle participant who settled its round and goes offline stays in the battle until the
round settles; back before that, it is still in. Found by the load test (W5.17, RP2): a player kicked right after
answering its round left the battle at once (game.py on_disconnect → _release; only an undecided mode round is kept by
boss_keep_on_disconnect), although it was back 0.1 s later, inside grace.

Ruled (W5u): specs/protocol.md G08 「重連」 「已作答者照現行等待結算」 is binding — a settled participant stays in the
battle until the round settles (SPEC-EXP-SYNC §9.4, as corrected in W5u). Fixed in boss_keep_on_disconnect; the
strict xfail is now a normal test. More cases: test_lab_w5u_boss_offline.py.
"""
from __future__ import annotations

from backend.tests import flow_g08 as g
from backend.tests import flow_w4 as w


def test_answered_participant_back_inside_grace_is_still_in_the_battle(tmp_path, monkeypatch):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 3)
    try:
        o, (amy, ben, cal) = g.users_at_boss(srv, 3)
        g.start_battle([amy, ben, cal])
        assert g.mode(amy, "skip", 1)["type"] == "RESULT"                 # amy has settled round 1
        assert amy.name in (g.battle(o, amy.name) or {}).get("answered", {})
        w.reconnect(srv, amy, gap=0.5)                                     # back well inside grace
        b = g.battle(o, amy.name)
        assert b is not None and amy.name in b["alive"], "amy left the battle on a 0.5 s disconnect"
    finally:
        srv.close()
