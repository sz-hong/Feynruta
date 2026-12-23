"""W4 acceptance helpers (qa-security): database canary scan, lab setup, private-text sweep.

Rule sources are cited at each call site in the tests. Nothing here changes product behaviour.
"""
from __future__ import annotations

import json
import sqlite3
import zlib
from typing import Optional

from backend.tests.flow_harness import LAB_ENC, FlowServer, FlowUser, Oracle, land, to_lab_zone, walk_to

NAMES = ("amy01", "ben02", "cal03", "dee04")


def _text(v) -> str:
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        try:
            return zlib.decompress(b).decode("utf-8")          # R-2 packed JSON columns
        except zlib.error:
            return b.decode("utf-8", "replace")
    return "" if v is None else str(v)


def scan_db(path: str, needle: str) -> list[tuple]:
    """Every (table, first-two-columns) row whose any column contains `needle`, packed columns unpacked."""
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        hits = []
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            for row in c.execute(f"SELECT * FROM {t}"):
                if any(needle in _text(v) for v in row):
                    rec = dict(zip(cols, row))
                    hits.append((t, rec.get("username"), rec.get("action")))
        return hits
    finally:
        c.close()


def lab_users(srv: FlowServer, n: int):
    o = Oracle(srv)
    users = [srv.user(name) for name in NAMES[:n]]
    land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    return o, users


def group_to_operate(members: list[FlowUser], choice: str) -> str:
    """members[0] creates the group lab, the rest join, everyone predicts → operate (L04, L06)."""
    lab_id = members[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in members[1:]:
        u.lab_ok("join", lab_id)
    if len(members) > 1:
        members[0].lab_ok("start", lab_id)
    for u in members:
        last = u.lab_ok("predict", lab_id, choice_id=choice, level=2)
    assert last["lab"]["phase"] == "operate", last["lab"]
    return lab_id


def frames_text(frames: list[dict]) -> str:
    return json.dumps(frames, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------- W4 end-to-end helpers

W4_FLAGS = ("lab_roles", "lab_continue_solo", "strategy_registry_enabled", "cross_pack_recall")
SIDES = {"off": {f: False for f in W4_FLAGS}, "on": {f: True for f in W4_FLAGS}}


def reconnect(srv: FlowServer, u: FlowUser, gap: float = 2.0) -> list[dict]:
    """Drop the socket, wait inside grace, reconnect; return the reconnect frames (SPEC-EXP-AI §4.1 step 6)."""
    u.disconnect()
    srv.advance(gap)
    m = len(u.frames)
    u.connect()
    u.barrier()
    snap = u.frames[m:]
    assert snap and any(f["type"] == "EXP_WORLD" for f in snap), [f["type"] for f in snap]
    return snap


def holder_of(o: Oracle, lab_id: str, users: list[FlowUser], control: str = "sun") -> FlowUser:
    g = o.game(users[0].name)
    lab = g.labs[lab_id]
    h = lab.holder
    assert h is not None, "operate without a holder (SPEC-EXP-AI 4.1 step 5: nobody waits on an empty role)"
    return next(u for u in users if u.name == h)


def draft_author(lab: dict) -> Optional[str]:
    """First member whose seat includes verifier or explainer (protocol 424)."""
    for m in lab.get("members", []):
        r = m.get("role") or ""
        if "verifier" in r or "explainer" in r:
            return m["user"]
    return None
