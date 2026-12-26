"""W5.18: classify FX1's `JOIN_ROOM ALREADY_IN_ROOM` for a real player.

A player kicked by a REST re-login whose LEAVE_ROOM never reached the server is still on the island after the
reconnect (SPEC-EXP-SYNC §6.2: a kick is a disconnect with grace; AUTH cancels the timer and reconnects). Joining another
room then answers ALREADY_IN_ROOM (specs/protocol.md JOIN_ROOM: 「在別的房才回 ALREADY_IN_ROOM」). The player is not stuck:
LEAVE_ROOM works and the JOIN after it succeeds.
"""
from __future__ import annotations

from backend.tests import flow_g08 as g
from backend.tests import flow_harness as fh


def test_kicked_player_is_back_on_the_island_and_can_leave_then_join(tmp_path, monkeypatch):
    srv = g.g08_server(tmp_path, 2)
    try:
        amy, ben = srv.user("amy01"), srv.user("ben02")
        code1 = fh.land(srv, [amy, ben])
        new_token = srv.login("amy01")                                   # kicked; LEAVE_ROOM never sent
        amy.drain()
        assert amy.closed_code == 4000
        amy._abandon()
        amy.connect(new_token)
        amy.barrier()
        assert srv.hub.lobby.room_of("amy01").code == code1               # §6.2: back on the old island
        assert ben.req("LEAVE_ROOM", {})["type"] == "RESULT"
        r = ben.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": fh.PACK, "team_size": 4, "exp_ai_v1": True,
                                   "fresh": True})
        code2 = r["code"]
        j = amy.req("JOIN_ROOM", {"code": code2, "team": "A", "exp_ai_v1": True, "fresh": True})
        assert j["type"] == "ERROR" and j["payload"]["code"] == "ALREADY_IN_ROOM", j
        assert amy.req("LEAVE_ROOM", {})["type"] == "RESULT"                # not stuck: leave again …
        m = amy.mark()
        amy.ok("JOIN_ROOM", {"code": code2, "team": "A", "exp_ai_v1": True, "fresh": True})   # … then join
        amy.wait(lambda f: f.get("type") == "EXP_WORLD", since=m)
        assert srv.hub.lobby.room_of("amy01").code == code2
    finally:
        srv.close()
