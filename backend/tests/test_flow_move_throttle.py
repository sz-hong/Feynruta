"""SOAK / TF1 (357573c): `EXP_INTERACT boss: TOO_FAR` with the client standing at the boss.

Samples from the load client (docs/security/eai-p0-load.md §W5.12) show the server keeping an older position.
- The client's last EXP_MOVE reached the server less than MOVE_INTERVAL (0.05 s) after the previous processed move.
- `_on_exp_move` returned early and dropped the newer position: x, z and `last_move` are unchanged.
- The newer position is not applied later, and a client that has stopped walking sends nothing more.
- EXP_INTERACT is then judged against the older position.

The real client:
- It sends EXP_MOVE at most every 100 ms while walking, and only when the position changed.
- On Enter it sends one more EXP_MOVE, then EXP_INTERACT 80 ms later (client/web/js/screens/explore.js `sendPos`,
  interact).
- If that last move falls inside the 0.05 s window, the player is told "離得太遠了，再走近一點。" (client-ui.md
  TOO_FAR) while standing inside the Enter prompt.

Spec:
- expedition.md §95: the prompt shows at distance <= 2.5. The server checks that the player is really near, with
  REACH 3.5 ("1 unit for network latency").
- expedition.md EXP_MOVE row: the server processes at most one move per person per 0.05 s.
- protocol.md §3 (inbox): only the latest position counts.
- client-ui.md §1 (遭遇): on Enter the client "sends the latest position once, then EXP_INTERACT".
- Ambiguity, reported and not decided here: the spec does not say whether a throttled move is dropped or
  applied later. Dropping the latest position is what breaks "only the latest position counts".

Owner: lab-engine (backend/game/expedition/game.py `_on_exp_move`).
"""
from __future__ import annotations

import math

import pytest

from backend.tests.flow_harness import FlowServer, Oracle, land

NEAR_SPEC = 2.5          # expedition.md §95: the prompt distance
REACH = 3.5              # expedition.md EXP_INTERACT: TOO_FAR when distance > 3.5


def _setup(tmp_path):
    srv = FlowServer(tmp_path / "flow.db")
    u = srv.user("amy01")
    land(srv, [u])
    o = Oracle(srv)
    g = o.game(u.name)
    b = g.world.bounds()
    enc = next(e for e in u.world["encounters"] if e.get("zone") == 0 and e["kind"] in ("flower", "chest", "monster")
               and e["x"] + REACH + 1 < b["x1"])
    return srv, u, o, enc


def _send_move(u, x: float, z: float) -> None:
    u.ws.send_json({"type": "EXP_MOVE", "payload": {"x": x, "z": z, "heading": 0.0}})
    u.barrier()


def _approach(srv, u, o, enc):
    """Walk in from outside REACH; the last step lands inside the prompt distance 0.02 s after the previous one."""
    far = (enc["x"] + REACH + 0.1, enc["z"])           # last move the server processed: just outside REACH
    near = (enc["x"] + 2.0, enc["z"])                   # where the player stops: inside the 2.5 prompt
    srv.advance(0.2)
    _send_move(u, *far)
    p = o.player(u.name)
    assert (p.x, p.z) == far
    srv.clock.t += 0.02                                 # next frame's move reaches the server 20 ms later
    _send_move(u, *near)
    srv.clock.t += 0.08                                 # explore.js: EXP_INTERACT 80 ms after the last sendPos
    return far, near


@pytest.mark.xfail(strict=True, reason="lab-engine: a move inside MOVE_INTERVAL is dropped, not applied later; "
                                       "EXP_INTERACT is judged on the older position (TOO_FAR at the boss)")
def test_interact_uses_the_latest_position_even_if_it_came_inside_the_move_interval(tmp_path):
    srv, u, o, enc = _setup(tmp_path)
    try:
        far, near = _approach(srv, u, o, enc)
        assert math.hypot(near[0] - enc["x"], near[1] - enc["z"]) <= NEAR_SPEC
        r = u.req("EXP_INTERACT", {"encounter_id": enc["encounter_id"]})
        assert r["type"] == "RESULT", r["payload"]          # expedition.md §95: the player is near
    finally:
        srv.close()


def test_the_dropped_move_leaves_the_server_on_the_old_position_until_the_next_move(tmp_path):
    """The current behaviour, pinned: server and client disagree until the client sends again (second Enter)."""
    srv, u, o, enc = _setup(tmp_path)
    try:
        far, near = _approach(srv, u, o, enc)
        p = o.player(u.name)
        assert (p.x, p.z) == far                            # the newer position was dropped
        r = u.req("EXP_INTERACT", {"encounter_id": enc["encounter_id"]})
        assert (r["type"], r["payload"].get("code")) == ("ERROR", "TOO_FAR")
        srv.clock.t += 1.0                                  # standing still: the client sends nothing more
        assert (o.player(u.name).x, o.player(u.name).z) == far
        _send_move(u, *near)                                # second Enter: sendPos again, now outside the window
        srv.clock.t += 0.08
        r = u.req("EXP_INTERACT", {"encounter_id": enc["encounter_id"]})
        assert r["type"] == "RESULT", r["payload"]
    finally:
        srv.close()
