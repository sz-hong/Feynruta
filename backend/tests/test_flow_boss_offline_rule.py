"""SPEC-EXP-SYNC §9.4 (W5t) 離線列: a battle participant who goes offline "回來之後同上一列；寬限期滿離島，離島即退出戰鬥"
— i.e. leaves the battle only at grace expiry. Found by the load test (W5.17, RP2): a player kicked right after
answering its round left the battle at once (game.py on_disconnect → _release; only an undecided mode round is kept by
boss_keep_on_disconnect), although it was back 0.1 s later, inside grace.

Ambiguity, not decided here: specs/protocol.md G08 「重連」 says 「已作答者照現行等待結算」, and the pre-G08 offline
rule released at once. Owner: lab-engine (game.py / coop.py). Strict xfail until ruled.
"""
from __future__ import annotations

import pytest

from backend.tests import flow_g08 as g
from backend.tests import flow_w4 as w


@pytest.mark.xfail(strict=True, reason="lab-engine: answered participant leaves the battle on disconnect, not at grace "
                                       "expiry (SPEC-EXP-SYNC §9.4 離線列); ruling pending vs protocol.md G08 重連")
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
