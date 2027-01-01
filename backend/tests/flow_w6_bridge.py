"""W6-10 (qa-security): the real Client transport layer on top of a real Server socket.

`Bridge` puts a real `client.app.MainWindow` (no web page) on a `flow_harness.FlowUser` socket: the window's
`ws.send(type, payload, cb)` goes to the real Server, the Server's reply goes to the window's own callback, and
every push the Server sent goes through `MainWindow._on_message`, in the order the Server sent them. What the
window hands to the page is in `bridge.win.bridge.sent` (the page bridge records instead of a QWebChannel).

`record_sanitizer` wraps `client.rules.boss.sanitize_payload` so a test can compare every real Server payload
with what the Client kept (`dropped`).
"""
from __future__ import annotations

import itertools
import os
from typing import Any, Optional

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import client  # noqa: E402,F401  (QtWebEngine must load before the QApplication exists)
from shared.protocol import client_message  # noqa: E402


class Bridge:
    """client ws API (send / fire / close) backed by a FlowUser socket."""

    def __init__(self, qtbot, fu) -> None:
        from client.app import MainWindow
        self.fu = fu
        self.win = MainWindow(load_page=False)
        qtbot.addWidget(self.win)
        self.win.ws = self
        self.win.state.user = fu.name
        self.cbs: dict[int, Any] = {}
        self.auth: set[int] = {1}                      # FlowServer.user() connected with req_id 1
        self.seen = 0
        self.sent_types: list[str] = []                # every message type the Client sent, in order
        self.win._on_status("connected")
        self.pump()

    # ------------------------------------------------------------ client ws API
    def send(self, t: str, payload: Optional[dict] = None, cb=None) -> int:
        payload = payload or {}
        client_message(t, payload)                     # the shared protocol must accept what the Client sends
        self.sent_types.append(t)
        rid = self._rid()
        if cb is not None:
            self.cbs[rid] = cb
        start = len(self.fu.frames)
        self.fu.send_raw({"type": t, "req_id": rid, "payload": payload})
        self.fu.reply(rid, since=start)
        self.pump()
        return rid

    def fire(self, t: str, payload: Optional[dict] = None) -> bool:
        self.sent_types.append(t)
        self.fu.send_raw({"type": t, "payload": payload or {}})
        return True

    def close(self) -> None:
        pass

    # ------------------------------------------------------------ helpers
    def _rid(self) -> int:
        n = next(self.fu._req)
        self.fu._req = itertools.count(n + 1)
        return n

    def reconnect(self, token: Optional[str] = None) -> None:
        """Socket back (same window): AUTH as the Client's ws layer does it (req_id 0 for the window)."""
        n = next(self.fu._req)
        self.fu._req = itertools.count(n)
        self.auth.add(n)
        self.fu.connect(token)
        self.win._on_status("connected")
        self.pump()

    def drop(self) -> None:
        self.pump()
        self.fu.disconnect()
        self.win._on_status("disconnected")
        self.pump()

    def pump(self) -> None:
        """Deliver every frame the Server sent since the last pump, in order (re-entrant: a callback may send)."""
        self.fu.drain()
        while self.seen < len(self.fu.frames):
            f = self.fu.frames[self.seen]
            self.seen += 1
            msg = {k: v for k, v in f.items() if k != "_raw"}
            rid = msg.get("req_id")
            if rid in self.cbs:
                self.cbs.pop(rid)(msg)
            elif rid in self.auth:
                self.auth.discard(rid)
                self.win._on_message({**msg, "req_id": 0})
            elif rid:
                continue                               # a request the test made outside the window (harness)
            else:
                self.win._on_message(msg)

    def page(self, kind: str = "exp", t: Optional[str] = None) -> list[dict]:
        return [e for e in self.win.bridge.sent if e["kind"] == kind and (t is None or e.get("type") == t)]

    def page_battles(self) -> list[dict]:
        return [e["payload"] for e in self.page("exp", "EXP_BATTLE")]

    def replies(self, action: str) -> list[dict]:
        return [e for e in self.win.bridge.sent if e["kind"] == "reply" and e["action"] == action]


def record_sanitizer(monkeypatch) -> list[tuple[Any, Any]]:
    """Every (raw, kept) pair that went through client.rules.boss.sanitize_payload (top level calls only)."""
    import copy

    from client.rules import boss as boss_rules
    real = boss_rules.sanitize_payload
    seen: list = []
    depth = [0]

    def wrapped(p, reveal=False):
        depth[0] += 1
        try:
            raw = copy.deepcopy(p)
            out = real(p, reveal=reveal)
        finally:
            depth[0] -= 1
        if depth[0] == 0:
            seen.append((raw, copy.deepcopy(out)))
        return out
    monkeypatch.setattr(boss_rules, "sanitize_payload", wrapped)
    return seen


def dropped(raw: Any, kept: Any, path: str = "") -> list[str]:
    """Paths present in raw but missing or changed in kept (lists compared item by item)."""
    if isinstance(raw, dict):
        if not isinstance(kept, dict):
            return [path or "."]
        out = []
        for k, v in raw.items():
            if k not in kept:
                out.append(f"{path}.{k}")
            else:
                out += dropped(v, kept[k], f"{path}.{k}")
        return out
    if isinstance(raw, list):
        if not isinstance(kept, list) or len(raw) != len(kept):
            return [path]
        out = []
        for i, (a, b) in enumerate(zip(raw, kept)):
            out += dropped(a, b, f"{path}[{i}]")
        return out
    return [] if raw == kept else [path]


def rebind(bridge: Bridge, fu) -> None:
    """Server restarted: the same window, a new socket on the new Server (fu connected with req_id 1)."""
    bridge.fu = fu
    bridge.cbs, bridge.auth, bridge.seen = {}, {1}, 0
    bridge.win._on_status("disconnected")
    bridge.win._on_status("connected")
    bridge.pump()
