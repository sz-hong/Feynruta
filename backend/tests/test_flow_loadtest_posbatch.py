"""tools/loadtest.py and tools/loadserver.py for W5m (batched positions) and the room-churn option.

- protocol.md "啟用與版本協商" (W5m): the client declares `pos_batch_v1` on CREATE_ROOM / JOIN_ROOM exactly when
  the AUTH features carry it (client/app.py `_declare`). The tool does the same with `--pos-batch auto` (the
  default) and keeps the legacy path with `--pos-batch off`.
- expedition.md EXP_PLAYERS_BATCH row: `players` holds 1–16 entries `{user, x, z, heading, age_ms}`, possibly the
  recipient itself; the client skips itself.
- SPEC-EXP-SYNC §11.2 describes the lab cycle only. The CREATE_ROOM / JOIN_ROOM / LEAVE_ROOM churn between rounds
  is the tool's. `--no-room-churn` keeps the room and island, and the `/_loadtest/reset_round` seam returns the
  villager record to idle, as a new island's pending key would be, and clears done/attempts as move_to_island does.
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
    room.final_wait_s = 0
    asyncio.run(room.check_final_positions([0, 0, 0, 0]))
    assert st.pos == {"final position seen": 5, "final position MISSING after 5 s": 1}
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
            recs = p.eai.setdefault("pending", {}).setdefault(g._pkey(), {})
            recs[item] = {"stage": "done"}
            recs["group-item"] = {"stage": "evidence"}              # a member follows the group's item, not its own
            held = recs                                              # a copy-on-write plan may hold the old dict
            p.done.add(loadtest.LAB_ENC)                             # lab_action join: done → ALREADY_SUBMITTED
            g.opened.add(loadtest.G08_BOSS)
            r = tc.post("/_loadtest/reset_round", headers=h,
                        json={"user": "amy01", "encounter_id": loadtest.LAB_ENC, "boss": loadtest.G08_BOSS})
            assert r.status_code == 200 and r.json() == {"cleared": 2, "skipped": []}
            assert g._rec_ro(p, g._pkey(), item)["stage"] == "idle"
            assert g._rec_ro(p, g._pkey(), "group-item")["stage"] == "idle"
            assert held == {item: {"stage": "done"}, "group-item": {"stage": "evidence"}}   # replaced, not mutated
            assert loadtest.LAB_ENC not in p.done and p.attempts == {}   # as Player.move_to_island
            assert loadtest.G08_BOSS not in g.opened
            r = tc.post("/_loadtest/reset_round", headers=h, json={"user": "amy01", "encounter_id": loadtest.LAB_ENC})
            assert r.json() == {"cleared": 0, "skipped": []}        # nothing left to clear; boss untouched


# ------------------------------------------------------------------ §2.5 frozen position (SPEC-EXP-LAB release gate)

def test_frozen_position_is_checked_only_while_the_group_still_predicts():
    """SPEC-EXP-LAB §2.5: while the original group is in `predict`, its members see the departed player's position
    frozen at departure. A different position is a leak; after `predict` closes the watch ends."""
    _, st, (a, b, *_) = _room(_args())
    a.labs["L"] = {"lab_id": "L", "phase": "predict", "members": [{"user": "a", "status": "predicting"}]}
    a.frozen_watch["b"] = ("L", (1.0, 2.0))
    a._frozen_check("b", (1.0, 2.0), "EXP_PLAYERS")                 # same value again: fine
    a._frozen_check("b", (4.0, 2.0), "EXP_PLAYERS_BATCH")           # a new position reached the group: leak
    assert st.pos == {"frozen position resent unchanged": 1, "frozen position LEAKED": 1}
    assert st.samples[0]["departed"] == "b" and st.samples[0]["frame"] == "EXP_PLAYERS_BATCH"
    a.labs["L"]["phase"] = "operate"                                # predict closed: the current position is due
    a._frozen_check("b", (9.0, 9.0), "EXP_PLAYERS")
    assert "b" not in a.frozen_watch and st.pos["frozen position LEAKED"] == 1


def test_final_position_check_expects_the_island_bound_clamp(monkeypatch):
    """SPEC-EXP §EXP_MOVE: the server keeps the latest position clamped to the island; a mover whose circle crosses
    x = 22 is seen at 22.0, which is its correct final position, not a missing one."""
    from backend.game.expedition.world import HALF_WIDTH
    assert loadtest.ISLAND_HALF_WIDTH == HALF_WIDTH
    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)
    room, st, (a, b, c, d) = _room(_args())
    for x in (a, b, c, d):
        x.task = asyncio.Future(loop=asyncio.new_event_loop())
    c.last_sent, d.last_sent = (23.2, -19.54), (5.0, 1.0)
    for o in (a, b, d):
        o.seen_pos["c"] = (22.0, -19.54)
    for o in (a, b, c):
        o.seen_pos["d"] = (5.0, 1.0)
    asyncio.run(room.check_final_positions([0, 0, 0, 0]))
    assert st.pos.get("final position seen") == 6 and "final position MISSING" not in st.pos


def test_chat_timer_survives_rounds_on_a_kept_island(monkeypatch):
    """SPEC-EXP §7 chat: at most one message per CHAT_INTERVAL per player on the island. Without room churn the next
    round runs on the same island, so the tool must not chat again right after the previous round's chat."""
    sent = []
    room, st, (a, b, c, d) = _room(_args())
    async def probe(cl, t, payload, expect=()):
        sent.append((cl.name, t))
    async def move_to(self, x, z):
        return None
    monkeypatch.setattr(room, "_probe", probe)
    monkeypatch.setattr(loadtest.LabClient, "move_to", move_to)
    for x in (a, b, c, d):
        x.task = asyncio.Future(loop=asyncio.new_event_loop())

    async def two_rounds():
        for _r in range(2):
            stop = asyncio.Event()
            t = asyncio.create_task(room.movers({"x": 0.0, "z": 0.0}, stop))
            await asyncio.sleep(0.05)
            stop.set()
            await t
    asyncio.run(two_rounds())
    chats = [n for n, t in sent if t == "EXP_CHAT"]
    assert sorted(chats) == ["c", "d"]                            # one chat each, not one per round


def test_a_final_position_that_arrives_after_half_a_second_counts_as_late_not_missing(monkeypatch):
    """The 0.5 s check is ours, not the spec's (EXP_PLAYERS_BATCH every 0.1 s, SPEC-EXP §EXP_MOVE); a position that
    arrives later is reported as late with its delay, so a slow server is not mistaken for a lost position."""
    real_sleep = asyncio.sleep
    calls = {"n": 0}
    room, st, (a, b, c, d) = _room(_args())
    for x in (a, b, c, d):
        x.task = asyncio.Future(loop=asyncio.new_event_loop())
    c.last_sent, d.last_sent = (1.0, 2.0), (3.0, 4.0)
    for o in (a, b, d):
        o.seen_pos["c"] = (1.0, 2.0)
    for o in (a, c):
        o.seen_pos["d"] = (3.0, 4.0)
    b.seen_pos["d"] = (2.5, 4.0)

    async def fake_sleep(t, *k):
        calls["n"] += 1
        if calls["n"] == 3:                                          # the batch reaches b on the second poll
            b.seen_pos["d"] = (3.0, 4.0)
            b.seen_at["d"] = loadtest.time.perf_counter()
        await real_sleep(0)
    monkeypatch.setattr(loadtest.asyncio, "sleep", fake_sleep)
    room.final_wait_s = 5.0
    asyncio.run(room.check_final_positions([0, 0, 0, 0]))
    assert st.pos == {"final position seen": 5, "final position late (0.5–5 s)": 1}
    assert len(st.pos_late) == 1 and st.pos_late[0] >= 0
    assert len(st.pos_late_at) == 1 and st.pos_late_at[0][1] == 0     # wall time of the stop, room index, delay


# ------------------------------------------------------------------ W5q re-declaration after a reconnect

class _FakeWs:
    def __init__(self, msgs):
        self.msgs = [json.dumps(m) for m in msgs]

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.msgs:
            raise StopAsyncIteration
        return self.msgs.pop(0)


def _redeclare_run(c, msgs):
    sent = []

    async def req(t, payload, kind=None, timeout=30):
        sent.append((t, payload))
        return {"type": "RESULT", "payload": {"room": {"code": payload.get("code")}}}
    c.req = req

    async def go():
        c.ws = _FakeWs(msgs)
        c.expect_close = True
        await c._read(c.ws)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    asyncio.run(go())
    return sent


def test_reconnect_back_on_the_island_re_declares_once_on_the_first_exp_world():
    """SPEC-PROTO (W5q): after a reconnect back to the island, on the first EXP_WORLD of the new login, send one
    JOIN_ROOM {code, team A, exp_ai_v1, pos_batch_v1: true} without fresh; at most once per login."""
    room, st, (a, *_) = _room(_args())
    a.redeclare = "armed"
    a.room_code = "R1"
    sent = _redeclare_run(a, [{"type": "EXP_WORLD", "payload": {"seed": 1}}, {"type": "EXP_WORLD", "payload": {"seed": 1}}])
    assert sent == [("JOIN_ROOM", {"code": "R1", "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})]
    assert "fresh" not in sent[0][1] and a.redeclare == "sent"
    assert st.pos == {"re-declare after reconnect: RESULT": 1}


def test_no_re_declaration_on_a_first_login_or_after_the_client_sent_create_or_join():
    """W5q rules: not on the first login (no island code yet); not when the client itself sent CREATE/JOIN."""
    room, st, (a, *_) = _room(_args())
    assert a.redeclare is None and a.room_code is None               # a first login: nothing armed
    assert _redeclare_run(a, [{"type": "EXP_WORLD", "payload": {}}]) == []
    a.features = ["pos_batch_v1"]
    a.redeclare, a.room_code = "armed", "R1"
    room.declare(a, {"code": "R2"})                                   # the client joins by itself
    assert a.redeclare is None and a.pos_batch_auto is True
    assert _redeclare_run(a, [{"type": "EXP_WORLD", "payload": {}}]) == []


# ------------------------------------------------------------------ additional variant: realistic rounds per island

def test_rounds_per_island_needs_no_room_churn_and_is_not_negative():
    with pytest.raises(SystemExit):
        loadtest.validate_args(_args("--rounds-per-island", "8"))
    with pytest.raises(SystemExit):
        loadtest.validate_args(_args("--no-room-churn", "--rounds-per-island", "-1"))
    loadtest.validate_args(_args("--no-room-churn", "--rounds-per-island", "8"))


def test_after_n_rounds_on_one_island_the_room_leaves_and_a_new_island_follows(monkeypatch):
    """Additional variant (not the §11.2 condition): a real visit allows about 6-8 group rounds per lab activity;
    after N kept-island rounds the tool closes the island (LEAVE_ROOM with the kept outcomes) and starts a new one."""
    room, st, clients = _room(_args("--no-room-churn", "--rounds-per-island", "2"))
    calls = []

    async def leave_all(outcomes):
        calls.append(("leave", dict(outcomes)))
        room.code = None
    monkeypatch.setattr(room, "leave_all", leave_all)
    room.code, room.island_rounds = "R1", 2
    room.kept_outcomes.update({("a", "answered"): 1})

    async def stop_after_decision():
        try:
            await room.round()
        except Exception:                                            # noqa: BLE001 - the fake clients cannot go on
            pass
    asyncio.run(stop_after_decision())
    assert calls == [("leave", {("a", "answered"): 1})]
    assert room.island_rounds == 1 and st.pos.get("islands finished after --rounds-per-island") == 1
