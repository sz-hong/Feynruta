"""tools/loadtest.py and tools/loadserver.py for W5m (batched positions) and the room-churn option.

- protocol.md "啟用與版本協商" (W5m): the client declares `pos_batch_v1` on CREATE_ROOM / JOIN_ROOM exactly when
  the AUTH features carry it (client/app.py `_declare`). The tool does the same with `--pos-batch auto` (the
  default) and keeps the legacy path with `--pos-batch off`.
- expedition.md EXP_PLAYERS_BATCH row: `players` holds 1–16 entries `{user, x, z, heading, age_ms}`, possibly the
  recipient itself; the client skips itself.
- SPEC-EXP-SYNC §11.2 describes the lab cycle only. The CREATE_ROOM / JOIN_ROOM / LEAVE_ROOM churn between rounds
  is the tool's. `--no-room-churn` keeps the room and island, and the `/_loadtest/reset_round` seam returns the
  villager record to idle, as a new island's pending key would be.
"""
from __future__ import annotations

import asyncio
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from backend.tests.flow_harness import PASSWORD
from tools import loadserver, loadtest

ROOT = pathlib.Path(__file__).resolve().parents[2]
TOKEN = "loadtest-token-0123456789"


def _args(*argv: str):
    return loadtest.build_parser().parse_args(["--scenario", "lab", *argv])


def _room(args, names=("a", "b", "c", "d")):
    st = loadtest.LabStats()
    cs = [loadtest.LabClient(n, st, None, "ws://unused", "pw") for n in names]
    return loadtest.Room(0, cs, st, args, seam=None), st, cs


# ------------------------------------------------------------------ declaration

def test_declares_pos_batch_only_when_auth_offers_it():
    room, _, (a, *_) = _room(_args())
    a.features = ["exp_ai_v1", "pos_batch_v1"]
    assert room.declare(a, {"code": "X"})["pos_batch_v1"] is True
    a.features = ["exp_ai_v1"]                                       # old server or flag off
    assert "pos_batch_v1" not in room.declare(a, {"code": "X"})


def test_pos_batch_off_keeps_the_legacy_client():
    room, _, (a, *_) = _room(_args("--pos-batch", "off"))
    a.features = ["exp_ai_v1", "pos_batch_v1"]
    assert "pos_batch_v1" not in room.declare(a, {"code": "X"})
    with pytest.raises(SystemExit):
        _args("--pos-batch", "maybe")


def test_room_churn_is_the_default_and_cannot_combine_with_g08_check():
    assert _args().no_room_churn is False
    assert _args("--no-room-churn").no_room_churn is True
    with pytest.raises(SystemExit):
        loadtest.validate_args(_args("--no-room-churn", "--g08-traffic"))
    loadtest.validate_args(_args("--no-room-churn", "--w4-traffic"))


# ------------------------------------------------------------------ frames

class _WS:
    def __init__(self, frames):
        self.frames = [json.dumps(f) for f in frames]

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for f in self.frames:
            yield f


def test_batch_and_single_frames_update_the_last_seen_positions():
    _, st, (a, *_) = _room(_args())
    frames = [
        {"type": "EXP_PLAYERS", "payload": {"user": "c", "x": 1.0, "z": 2.0, "heading": 0, "joined": True}},
        {"type": "EXP_PLAYERS", "payload": {"user": "d", "x": 3.0, "z": 4.0, "heading": 0}},
        {"type": "EXP_PLAYERS_BATCH", "payload": {"players": [
            {"user": "a", "x": 9.0, "z": 9.0, "heading": 0, "age_ms": 0},              # myself: skipped
            {"user": "c", "x": 5.5, "z": 6.5, "heading": 0, "age_ms": 40},
            {"user": "d", "x": 7.25, "z": 8.0, "heading": 0, "age_ms": 90}]}},
    ]
    a.ws = object()                                                  # not the socket being read: no disconnect error
    asyncio.run(a._read(_WS(frames)))
    assert a.seen_pos == {"c": (5.5, 6.5), "d": (7.25, 8.0)}
    assert st.pos == {"EXP_PLAYERS frames (per move)": 1, "EXP_PLAYERS_BATCH frames": 1,
                      "EXP_PLAYERS_BATCH entries": 2}


def test_final_position_check_counts_seen_and_missing(monkeypatch):
    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)
    room, st, (a, b, c, d) = _room(_args())
    for x in (a, b, c, d):
        x.task = asyncio.Future(loop=asyncio.new_event_loop())        # alive: a task that is not done
    c.last_sent, d.last_sent = (1.004, 2.0), (3.0, 4.0)
    for o in (a, b, d):
        o.seen_pos["c"] = (1.0, 2.0)                                 # the server rounds to 2 decimals
    for o in (a, c):
        o.seen_pos["d"] = (3.0, 4.0)
    b.seen_pos["d"] = (2.5, 4.0)                                     # b holds an older position of d
    asyncio.run(room.check_final_positions([0, 0, 0, 0]))
    assert st.pos == {"final position seen": 5, "final position MISSING": 1}
    assert st.samples[0]["observer"] == "b" and st.samples[0]["mover"] == "d"


def test_final_position_check_skips_clients_with_an_injected_close(monkeypatch):
    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)
    room, st, (a, b, c, d) = _room(_args())
    for x in (a, b, c, d):
        x.task = asyncio.Future(loop=asyncio.new_event_loop())
    c.last_sent = (1.0, 2.0)
    b.injected_codes.append(1000)                                    # b was dropped and reconnected in the round
    a.seen_pos["c"] = d.seen_pos["c"] = (1.0, 2.0)
    asyncio.run(room.check_final_positions([0, 0, 0, 0]))
    assert st.pos == {"final position seen": 2}


# ------------------------------------------------------------------ reset_round seam

def test_reset_round_returns_the_villager_record_to_idle_and_reopens_the_boss(tmp_path, monkeypatch):
    env = {"FEYNRUTA_DB_PATH": str(tmp_path / "seam.db"), "FEYNRUTA_PACKS_DIR": str(ROOT / "content" / "packs"),
           "FEYNRUTA_LOADTEST_SEAM": "1", "FEYNRUTA_LOADTEST_TOKEN": TOKEN, "FEYNRUTA_EXP_AI_ENABLED": "1"}
    for k, v in env.items():                                         # build_app reads Settings from os.environ
        monkeypatch.setenv(k, v)
    app = loadserver.build_app(env)
    h = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as tc:
        r = tc.post("/auth/register", json={"username": "amy01", "password": PASSWORD})
        assert r.status_code in (201, 409), r.text                  # as flow_harness.FlowServer.register
        r = tc.post("/auth/login", json={"username": "amy01", "password": PASSWORD})
        assert r.status_code == 200, r.text
        tok = r.json()["token"]
        with tc.websocket_connect("/ws") as ws:
            ws.send_json({"type": "AUTH", "req_id": 1, "payload": {"token": tok}})
            auth = ws.receive_json()
            assert "pos_batch_v1" in auth["payload"]["features"]
            ws.send_json({"type": "CREATE_ROOM", "req_id": 2, "payload": {
                "mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4, "exp_ai_v1": True,
                "fresh": True, "pos_batch_v1": True}})
            while True:
                m = ws.receive_json()
                if m.get("req_id") == 2:
                    assert m["type"] == "RESULT", m
                    break
            hub = app.state.hub
            g = hub.lobby.room_of("amy01").game
            p = g.players["amy01"]
            item = g.activity_for(p, loadtest.LAB_ENC)
            assert item is not None
            p.eai.setdefault("pending", {}).setdefault(g._pkey(), {})[item] = {"stage": "done"}
            g.opened.add(loadtest.G08_BOSS)
            r = tc.post("/_loadtest/reset_round", headers=h,
                        json={"user": "amy01", "encounter_id": loadtest.LAB_ENC, "boss": loadtest.G08_BOSS})
            assert r.status_code == 200 and r.json() == {"cleared": 1}
            assert g._rec_ro(p, g._pkey(), item)["stage"] == "idle"
            assert loadtest.G08_BOSS not in g.opened
            r = tc.post("/_loadtest/reset_round", headers=h, json={"user": "amy01", "encounter_id": loadtest.LAB_ENC})
            assert r.json() == {"cleared": 0}                       # nothing left to clear; boss untouched
