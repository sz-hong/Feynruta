"""protocol §4.4、client-ui §1.1：港口裡的船（Client 端）。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WEB = Path(__file__).resolve().parents[1] / "web"


@pytest.fixture
def win(qtbot):
    pytest.importorskip("PySide6")
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    return w


class FakeWs:
    def __init__(self):
        self.sent, self.fired = [], []

    def send(self, t, payload=None, cb=None):
        self.sent.append((t, payload, cb))
        return len(self.sent)

    def fire(self, t, payload=None):
        self.fired.append((t, payload))
        return True


def test_boat_messages_go_to_page_not_state(win):
    win._on_message({"type": "BOAT_UPDATE", "req_id": None, "payload": {"user": "bob", "x": 1, "z": 2, "heading": 0.5}})
    win._on_message({"type": "BOAT_LEFT", "req_id": None, "payload": {"user": "bob"}})
    boats = [e for e in win.bridge.sent if e["kind"] == "boat"]
    assert boats[0] == {"kind": "boat", "type": "BOAT_UPDATE", "user": "bob", "x": 1, "z": 2, "heading": 0.5}
    assert boats[1] == {"kind": "boat", "type": "BOAT_LEFT", "user": "bob"}
    assert not [e for e in win.bridge.sent if e["kind"] == "state"]


def test_boat_batch_goes_to_page_as_one_event(win):
    batch = [{"user": "bob", "x": 1, "z": 2, "heading": 0.5}, {"user": "carol", "x": 3, "z": 4, "heading": 0}]
    win._on_message({"type": "BOAT_BATCH", "req_id": None, "payload": {"boats": batch}})
    boats = [e for e in win.bridge.sent if e["kind"] == "boat"]
    assert boats == [{"kind": "boat", "type": "BOAT_BATCH", "boats": batch}]


def test_harbor_enter_forwards_snapshot(win):
    win.ws = FakeWs()
    win.bridge.harborEnter()
    t, payload, cb = win.ws.sent[-1]
    assert t == "HARBOR_ENTER" and payload == {}
    cb({"type": "RESULT", "payload": {"me": {"user": "alice"}, "boats": [{"user": "alice"}, {"user": "bob"}]}})
    ev = win.bridge.sent[-1]
    assert ev["kind"] == "harbor" and ev["me"] == {"user": "alice"} and len(ev["boats"]) == 2


def test_boat_move_and_leave_are_fire_and_forget(win):
    win.ws = FakeWs()
    win.bridge.boatMove(1.5, -2.0, 0.3)
    win.bridge.harborLeave()
    assert win.ws.fired == [("BOAT_MOVE", {"x": 1.5, "z": -2.0, "heading": 0.3}), ("HARBOR_LEAVE", {})]
    assert win.ws.sent == []


def test_ws_fire_drops_when_not_connected():
    pytest.importorskip("PySide6")
    from client.net.ws import WsClient

    ws = WsClient()
    assert ws.fire("BOAT_MOVE", {"x": 0, "z": 0, "heading": 0}) is False
    assert ws._pending == {} and ws._outbox == []


def test_page_loads_harbor_script_and_lobby_uses_it():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert index.index('src="js/harbor.js"') < index.index('src="js/screens/lobby.js"')
    lobby = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    assert "APP.harbor.start(" in lobby and "APP.harbor.stop()" in lobby
    assert "onHarbor" in lobby and "onBoat" in lobby
    harbor = (WEB / "js" / "harbor.js").read_text(encoding="utf-8")
    assert "boatMove" in harbor and "harborEnter" in harbor and "harborLeave" in harbor


def test_sea_bounds_match_server():
    import re

    from backend.game import harbor as h

    js = (WEB / "js" / "harbor.js").read_text(encoding="utf-8")
    m = re.search(r"SEA = \{ x0: (-?\d+), x1: (-?\d+), z0: (-?\d+), z1: (-?\d+) \}", js)
    assert m and tuple(float(v) for v in m.groups()) == (h.X_MIN, h.X_MAX, h.Z_MIN, h.Z_MAX)


def test_lobby_camera_follows_own_boat():
    world = (WEB / "js" / "world.js").read_text(encoding="utf-8")
    harbor = (WEB / "js" / "harbor.js").read_text(encoding="utf-8")
    assert "follow(fn)" in world
    assert "APP.world.follow(() =>" in harbor and "APP.world.follow(null)" in harbor


def test_sea_map_in_corner():
    harbor = (WEB / "js" / "harbor.js").read_text(encoding="utf-8")
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert "function buildMap" in harbor and "function drawMap" in harbor
    assert ".seamap" in index and "right: 16px" in index[index.index(".seamap"):index.index(".seamap") + 200]


def test_logbook_is_collapsible_and_scroll_rods_stay_put():
    lobby = (WEB / "js" / "screens" / "lobby.js").read_text(encoding="utf-8")
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert "logbook" in lobby and "feyn.logbook.folded" in lobby and ".logbook.folded .logbody" in index
    # 卷軸的上下木軸畫在邊框上（不會跟著內容捲動）
    assert "border-image-source" in index and ".scroll::before" not in index
