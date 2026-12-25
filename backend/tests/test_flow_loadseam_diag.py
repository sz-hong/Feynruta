"""Diagnostic load seams (qa W5): /_loadtest/owners sizes memory by owner; /_loadtest/txlog breaks every write
transaction down (label, statements, bytes, checkpoint/executor/lock waits, execution, resume). Diagnostic runs only."""
from pathlib import Path

from fastapi.testclient import TestClient

from backend.tests.flow_harness import PASSWORD
from tools import loadserver

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t0123456789abcdef0123"


def _app(tmp_path, monkeypatch, **extra):
    env = {"FEYNRUTA_DB_PATH": str(tmp_path / "diag.db"), "FEYNRUTA_PACKS_DIR": str(ROOT / "content" / "packs"),
           "FEYNRUTA_LOADTEST_SEAM": "1", "FEYNRUTA_LOADTEST_TOKEN": TOKEN, "FEYNRUTA_EXP_AI_ENABLED": "1", **extra}
    for k, v in env.items():                                         # build_app reads Settings from os.environ
        monkeypatch.setenv(k, v)
    return loadserver.build_app(env)


def _island(tc):
    r = tc.post("/auth/register", json={"username": "amy01", "password": PASSWORD})
    assert r.status_code in (201, 409), r.text
    tok = tc.post("/auth/login", json={"username": "amy01", "password": PASSWORD}).json()["token"]
    ws = tc.websocket_connect("/ws").__enter__()
    ws.send_json({"type": "AUTH", "req_id": 1, "payload": {"token": tok}})
    ws.receive_json()
    ws.send_json({"type": "CREATE_ROOM", "req_id": 2, "payload": {
        "mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4, "exp_ai_v1": True, "fresh": True}})
    while ws.receive_json().get("req_id") != 2:
        pass
    return ws


def test_owners_sizes_the_ledger_and_the_players_of_a_live_room(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    h = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as tc:
        assert tc.get("/_loadtest/owners").status_code == 401
        ws = _island(tc)
        g = app.state.hub.lobby.room_of("amy01").game
        g.action_ledger.record("amy01", "a1", "d", {"lab": {"x": "y" * 1000}})
        o = tc.get("/_loadtest/owners", headers=h).json()
        assert o["rooms"] == 1 and o["ledger entries"] == 1
        assert o["action_ledger"] > 1000                             # the stored RESULT copy is counted
        assert "eai" not in o["player attrs top"] or o["player attrs top"]["eai"] == 0   # eai counted once, above
        assert {"LearningHistory._win", "LearningHistory._prefix", "game attrs top", "proc"} <= set(o)
        ws.__exit__(None, None, None)


def test_txlog_records_each_write_with_its_waits_and_clears(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, FEYNRUTA_LOADTEST_TXLOG="1")
    h = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as tc:
        ws = _island(tc)                                             # creating the room writes
        r = tc.get("/_loadtest/txlog?min_ms=0", headers=h).json()
        assert r["n_total"] >= 1 and r["over"]
        rec = r["over"][-1]
        for k in ("label", "total_ms", "ckpt_wait_ms", "path", "exec_ms", "exec_wait_ms", "lock_wait_ms",
                  "resume_ms", "wal_hold_overlap_ms", "gc_overlap", "throttled_during", "holder_at_start"):
            assert k in rec
        assert rec["path"] in ("inline", "thread")
        assert "gc_timeline" in r and "now" in r and "loop_stalls" in r and "wall" in r
        assert any(x.get("stmts") for x in r["over"])                # unit-of-work commits carry statement counts
        assert tc.get("/_loadtest/txlog?min_ms=0", headers=h).json()["over"] == []   # cleared
        ws.__exit__(None, None, None)
