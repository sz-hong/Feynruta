"""G01 W6-1：真正的 Server 行程在關主戰中停止（SIGTERM 正常關機、SIGKILL），再啟動、登島還原（AC-SYNC-50）。

狀態機用 test_core_boss_restart.BossStub（lab-engine 的 §9.5 介面）；行程由下方的啟動程式跑 uvicorn。"""
from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

websockets_sync = pytest.importorskip("websockets.sync.client")

ROOT = Path(__file__).resolve().parents[2]

LAUNCHER = r'''
import sys, uvicorn
from backend import main
from backend.config import Settings
from backend.tests.test_core_boss_restart import BossStub
db, packs, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
real = main.default_machine
def machine(pack, room, judge="manual", items=None, **kw):
    if room.mode == "expedition":
        return BossStub(pack, room.creator, judge=judge, grace_sec=kw.get("grace_sec", 60))
    return real(pack, room, judge=judge, items=items, **kw)
main.default_machine = machine
app = main.create_app(Settings(db_path=db, packs_dir=packs, exp_ai_enabled=True))
app.state.hub.pack_supports_lab = lambda pack: True
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", ws="websockets")
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, tmp_path, packs_dir):
        self.db, self.packs = str(tmp_path / "proc.db"), str(packs_dir)
        self.script = tmp_path / "launch.py"
        self.script.write_text(LAUNCHER)
        self.proc = None

    def start(self):
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, str(self.script), self.db, self.packs, str(self.port)],
                                     cwd=str(ROOT), env={**os.environ, "PYTHONPATH": str(ROOT)})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{self.url}/healthz", timeout=1).status_code < 500:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise AssertionError("server did not start")

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self, sig):
        self.proc.send_signal(sig)
        self.proc.wait(timeout=30)

    def token(self, user):
        httpx.post(f"{self.url}/auth/register", json={"username": user, "password": "password123"})
        r = httpx.post(f"{self.url}/auth/login", json={"username": user, "password": "password123"})
        return r.json()["token"]


class Client:
    def __init__(self, srv, user):
        self.ws = websockets_sync.connect(f"ws://127.0.0.1:{srv.port}/ws")
        self.n = 0
        self.frames: list = []
        assert self.req("AUTH", {"token": srv.token(user)})["type"] == "RESULT"

    def recv(self):
        m = json.loads(self.ws.recv(timeout=10))
        self.frames.append(m)
        return m

    def req(self, t, payload):
        self.n += 1
        self.ws.send(json.dumps({"type": t, "req_id": self.n, "payload": payload}))
        while True:
            m = self.recv()
            if m.get("req_id") == self.n and m["type"] in ("RESULT", "ERROR"):
                return m

    def wait(self, pred):
        for m in self.frames:
            if pred(m):
                return m
        for _ in range(100):
            m = self.recv()
            if pred(m):
                return m
        raise AssertionError("message not found")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


ANSWER = {"encounter_id": "boss_1", "level": 1, "answer": 0}


def rows(path):
    c = sqlite3.connect(path)
    return c.execute("SELECT owner_session, snapshot FROM boss_battles").fetchall()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL], ids=["sigterm", "sigkill"])
def test_real_process_stop_keeps_battle_and_restores(tmp_path, packs_dir, sig):
    srv = Server(tmp_path, packs_dir)
    srv.start()
    amy = bob = None
    try:
        amy, bob = Client(srv, "amy"), Client(srv, "bob")
        code = amy.req("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                       "exp_ai_v1": True})["payload"]["code"]
        assert bob.req("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})["type"] == "RESULT"
        assert amy.req("EXP_ANSWER", ANSWER)["type"] == "RESULT"
        bob.wait(lambda m: m["type"] == "EXP_BATTLE")
    finally:
        srv.stop(sig)
        for c in (amy, bob):
            if c is not None:
                c.close()
    (row,) = rows(srv.db)
    assert "CANARY-PRIVATE-ANSWER-amy" in row[1]                       # 關機不刪、最後提交的快照留著
    srv.start()
    try:
        amy = Client(srv, "amy")
        amy.req("CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4, "exp_ai_v1": True})
        m = amy.wait(lambda m: m["type"] == "EXP_BATTLE")
        assert m["payload"] == {"restored": True, "my_answer": "CANARY-PRIVATE-ANSWER-amy"}
        (row,) = rows(srv.db)
        assert row[0] is not None                                       # 新場次已認領
        amy.close()
    finally:
        srv.stop(signal.SIGTERM)
