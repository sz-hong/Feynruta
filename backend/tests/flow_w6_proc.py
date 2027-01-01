"""W6-10 (qa-security): a real Server process for the boss restart acceptance (SPEC-EXP-SYNC §9.5, §9.6).

`Proc` runs tools/loadserver (the real create_app, real Database file, real ExpeditionGame, FakeAI "fast") under
uvicorn in a child process and stops it with SIGTERM or SIGKILL. The launcher only fixes the island map seeds
(as flow_harness does in-process), seeds each island's room rng and makes round 1 of a boss battle a talk round (the
boss_phases flag redraws round types, so a seed alone does not give a mode-choice point on both flag sides), so the
same script gives the same islands, questions and damage in every run:
a run with a restart can be compared field by field with a reference run without one.

Players are real WebSocket clients (`Player`); the answer key comes from the load-test seam (`/_loadtest/boss_state`,
as tools/loadtest.py); `/_loadtest/boss_peek` is read-only state for the assertions.
"""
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
from typing import Optional

import httpx

from backend.tests.flow_harness import wire

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "w6-restart-seam-token-0123456789"
BOSS, ZONE = "z2-boss", 2
PACK = "jh-science-seasons"

LAUNCHER = r'''
import itertools, random, sys
import uvicorn
from backend.game.expedition import game as game_mod
seeds = itertools.count(int(sys.argv[2]))
game_mod.new_seed = lambda rng=None: next(seeds)
rngs = itertools.count(int(sys.argv[2]))
_init = game_mod.ExpeditionGame.__init__
def _seeded(self, *a, rng=None, **k):          # the room rng (question draws) seeded per island, in order
    _init(self, *a, rng=rng or random.Random(next(rngs)), **k)
game_mod.ExpeditionGame.__init__ = _seeded
from backend.game.expedition import coop        # round 1 of a boss battle is a talk round (mode choice) on both
_t, _ph, _pl = coop.boss_round_type, coop.boss_phase_round, coop.boss_plain_round   # flag sides; later rounds and
def _type(pack, cids, rn, last, rng, exclude=None, *a, **k):                       # concept and phase: the real draw
    cid, q = _t(pack, cids, rn, last, rng, exclude, *a, **k)
    return cid, ("talk" if rn == 0 else q)
def _phase(pack, cids, rn, last, last_phase, rng, exclude=None, drop=()):
    cid, q, ph = _ph(pack, cids, rn, last, last_phase, rng, exclude=exclude, drop=drop)
    return cid, ("talk" if rn == 0 and q is not None else q), ph
def _plain(pack, cids, rn, last, rng, exclude=None, drop=()):
    cid, q = _pl(pack, cids, rn, last, rng, exclude=exclude, drop=drop)
    return cid, ("talk" if rn == 0 and q is not None else q)
coop.boss_round_type, coop.boss_phase_round, coop.boss_plain_round = _type, _phase, _plain
from tools import loadserver
uvicorn.run(loadserver.app(), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", ws="websockets",
            ws_max_size=65536)
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Proc:
    def __init__(self, tmp_path, packs_dir, seed: int = 14, **flags) -> None:
        self.db = str(tmp_path / "w6proc.db")
        self.script = tmp_path / "w6launch.py"
        self.script.write_text(LAUNCHER)
        self.log = tmp_path / "w6proc.log"
        self.seed = seed
        self.env = {**os.environ, "PYTHONPATH": str(ROOT), "FEYNRUTA_LOADTEST_SEAM": "1", "FEYNRUTA_LOADTEST_TOKEN": TOKEN,
                    "FEYNRUTA_FAKE_AI": "fast", "FEYNRUTA_DB_PATH": self.db, "FEYNRUTA_PACKS_DIR": str(packs_dir),
                    "FEYNRUTA_EXP_AI_ENABLED": "1", "FEYNRUTA_BOSS_EXPLAIN_MODES": "1",
                    "FEYNRUTA_LOGIN_PER_MIN": "0", "FEYNRUTA_REGISTER_PER_HOUR": "0",
                    "FEYNRUTA_REGISTER_GLOBAL_HOUR": "0", "FEYNRUTA_LOGIN_FAIL_PER_USER": "0"}
        self.env.pop("FEYNRUTA_AI", None)
        for k, v in flags.items():
            self.env["FEYNRUTA_" + k.upper()] = str(v)
        self.proc: Optional[subprocess.Popen] = None
        self.starts = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self.port = free_port()
        self.starts += 1
        with open(self.log, "a") as fh:
            fh.write(f"--- start {self.starts}\n")
        self.proc = subprocess.Popen([sys.executable, str(self.script), str(self.port), str(self.seed)], cwd=str(ROOT),
                                     env=self.env, stdout=open(self.log, "a"), stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError(f"server exited: {self.log.read_text()[-2000:]}")
            try:
                if httpx.get(f"{self.url}/healthz", timeout=1).status_code < 500:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise AssertionError("server did not start")

    def stop(self, sig=signal.SIGTERM) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.send_signal(sig)
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
            raise AssertionError("server did not stop on " + signal.Signals(sig).name)

    def seam(self, path: str, body: dict) -> dict:
        r = httpx.post(f"{self.url}/_loadtest/{path}", json=body, headers={"Authorization": f"Bearer {TOKEN}"},
                       timeout=10)
        r.raise_for_status()
        return r.json()

    def token(self, user: str) -> str:
        httpx.post(f"{self.url}/auth/register", json={"username": user, "password": "password123"}, timeout=10)
        r = httpx.post(f"{self.url}/auth/login", json={"username": user, "password": "password123"}, timeout=10)
        assert r.status_code == 200, r.text
        return r.json()["token"]

    def rows(self, sql: str, *args) -> list[tuple]:
        c = sqlite3.connect(self.db)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()


class Player:
    def __init__(self, srv: Proc, name: str) -> None:
        from websockets.sync.client import ClientConnection, connect
        self.srv, self.name = srv, name
        self.ws: ClientConnection = connect(f"ws://127.0.0.1:{srv.port}/ws", max_size=None)
        self.n = 0
        self.frames: list[dict] = []
        r = self.req("AUTH", {"token": srv.token(name)})
        assert r["type"] == "RESULT", r
        self.features = r["payload"].get("features") or []
        self.world: Optional[dict] = None

    def _recv(self, timeout: float) -> Optional[dict]:
        try:
            m = json.loads(self.ws.recv(timeout=timeout))
        except TimeoutError:
            return None
        self.frames.append(m)
        if m.get("type") == "EXP_WORLD":
            self.world = m["payload"]
        return m

    def drain(self, wait: float = 0.05) -> None:
        while self._recv(wait) is not None:
            pass

    def req(self, t: str, payload: Optional[dict] = None) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"type": t, "req_id": self.n, "payload": wire(t, payload)}))
        give_up = time.monotonic() + 15
        while time.monotonic() < give_up:
            m = self._recv(1.0)
            if m is not None and m.get("req_id") == self.n and m["type"] in ("RESULT", "ERROR"):
                return m
        raise AssertionError(f"{self.name}: no reply to {t}")

    def ok(self, t: str, payload: Optional[dict] = None) -> dict:
        r = self.req(t, payload)
        assert r["type"] == "RESULT", (self.name, t, r)
        return r["payload"]

    def wait_world(self) -> dict:
        give_up = time.monotonic() + 15
        while self.world is None and time.monotonic() < give_up:
            self._recv(0.5)
        assert self.world is not None, f"{self.name}: no EXP_WORLD"
        return self.world

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:                                    # noqa: BLE001
            pass

    def text(self) -> str:
        return json.dumps(self.frames, ensure_ascii=False)


def land(srv: Proc, players: list[Player], fresh: bool, code: Optional[str] = None) -> str:
    """First player creates an extension island (or everyone joins `code`), the others join it."""
    rest = players
    if code is None:
        host, rest = players[0], players[1:]
        host.world = None
        r = host.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": PACK, "team_size": 4, "exp_ai_v1": True,
                                    "fresh": fresh})
        assert r["exp_ai"] == 1, r
        code = r["code"]
        host.wait_world()
    for p in rest:
        p.world = None
        p.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "fresh": fresh})
        p.wait_world()
    return code


def peek(srv: Proc, p: Player) -> dict:
    return srv.seam("boss_peek", {"user": p.name, "encounter_id": BOSS})


def state(srv: Proc, p: Player) -> dict:
    return srv.seam("boss_state", {"user": p.name})


def to_boss(srv: Proc, players: list[Player]) -> None:
    """Gates of zones 0 and 1 open, zone 2 boss ready (seams, as tools/loadtest --g08-traffic); everyone walks up
    and interacts (the rally fills when the last one joins)."""
    srv.seam("open_gates", {"user": players[0].name})
    for p in players:
        srv.seam("boss_ready", {"user": p.name, "zone": ZONE, "persist": True})
    enc = next(e for e in players[0].world["encounters"] if e["encounter_id"] == BOSS)
    for p in players:
        for _ in range(20):
            p.ws.send(json.dumps({"type": "EXP_MOVE", "payload": {"x": enc["x"], "z": enc["z"] + 1, "heading": 0}}))
            time.sleep(0.15)
            r = p.req("EXP_INTERACT", {"encounter_id": BOSS})
            if r["type"] == "RESULT":
                break
            assert r["payload"].get("code") == "TOO_FAR", (p.name, r)
        else:
            raise AssertionError(f"{p.name}: never reached the boss")
    wait_for(lambda: all((peek(srv, p).get("battle") or {}).get("alive") for p in players), "battle start")


def wait_for(pred, what: str, timeout: float = 15.0):
    give_up = time.monotonic() + timeout
    while time.monotonic() < give_up:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out: {what}")


def act(srv: Proc, p: Player, mode: str = "compose", correct: bool = True, level: int = 2) -> Optional[str]:
    """One settled step for p this round: choose a mode if offered, then answer. Returns the reply code
    (None = RESULT). Waits until the Server has p in `answered` (AI judged)."""
    s = state(srv, p)
    if not s.get("in_battle") or s.get("answered") or not s.get("alive"):
        return "NOTHING"
    rnd = s["round"]
    if s.get("mode") == "offered":
        r = p.req("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": rnd, "mode": mode})
        assert r["type"] == "RESULT", (p.name, r)
        s = state(srv, p)
    ans = s.get("answer")
    assert ans is not None, (p.name, s)
    if not correct:
        ans = wrong(ans)
    r = p.req("EXP_ANSWER", {"encounter_id": BOSS, "level": level, "answer": ans})
    code = None if r["type"] == "RESULT" else r["payload"].get("code")
    wait_for(lambda: (lambda b: not b or b.get("over") or b["round"] + 1 != rnd or p.name in b["answered"]
                      or p.name not in b["alive"])(
        peek(srv, p).get("battle")), f"{p.name} settled in round {rnd}")
    return code


def wrong(ans):
    if isinstance(ans, int):
        return (ans + 1) % 3
    if isinstance(ans, list):
        return ans[1:] + ans[:1]        # rotate: no card stays in place (reversing 3 keeps the middle one = partial, no HP loss)
    if isinstance(ans, dict):                        # fog: the wrong sentence too (right sentence, wrong fix = partial)
        return {"sentence_id": "s1" if ans["sentence_id"] != "s1" else "s2", "choice": (ans["choice"] + 1) % 3}
    return "我不知道"


def boss_summary(srv: Proc, names: list[str]) -> dict:
    """The facts that must count exactly once (read from the stopped Server's database)."""
    out = {}
    for n in names:
        (state_json,) = srv.rows("SELECT state FROM expedition_saves WHERE username=? AND pack_id=?", n, PACK)[0]
        st = json.loads(state_json)
        xp = dict(srv.rows("SELECT reason_code, SUM(amount) FROM xp_ledger WHERE username=? GROUP BY reason_code", n))
        ev = srv.rows("SELECT verb, qtype, concept_id, outcome FROM expedition_evidence WHERE username=? "
                      "AND encounter_id=? ORDER BY t_ms", n, BOSS) if _has_col(srv, "outcome") else \
            srv.rows("SELECT verb, qtype, concept_id FROM expedition_evidence WHERE username=? AND encounter_id=? "
                     "ORDER BY t_ms", n, BOSS)
        out[n] = {"lights": st.get("lights"), "hp": st.get("hp"), "zone_lights": st.get("zone_lights"),
                  "boss_wins": st.get("boss_wins"), "xp": xp, "evidence": sorted(map(tuple, ev))}
    return out


def _has_col(srv: Proc, col: str) -> bool:
    return any(r[1] == col for r in srv.rows("PRAGMA table_info(expedition_evidence)"))
