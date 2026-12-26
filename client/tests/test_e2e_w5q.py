"""W5q 端對端：真的 Server（uvicorn，exp_ai_enabled）＋兩個 PySide6 Client。
兩人同島、都收合併位置 → amy 斷線重連（寬限內，Server 放回原島）→ amy 重新宣告 →
ben 走動時 amy 只收到 EXP_PLAYERS_BATCH，沒有逐則的移動 EXP_PLAYERS；網頁只收到一次重連快照（specs/protocol.md W5q）。"""
from __future__ import annotations

import time

import pytest

from client.tests.test_e2e import _WINDOWS, _close_windows, _exp_events, _helpers, _login, _start_server, PACK  # noqa: F401

uvicorn = pytest.importorskip("uvicorn")


@pytest.fixture
def lab_server(tmp_path):
    srv, thread, url = _start_server(tmp_path, exp_ai_enabled=True)
    yield url
    srv.should_exit = True
    thread.join(timeout=5)


def _moves_of(w, user):
    single = [p for p in _exp_events(w, "EXP_PLAYERS") if p.get("user") == user and not p.get("joined")]
    batched = [q for p in _exp_events(w, "EXP_PLAYERS_BATCH") for q in p.get("players", []) if q.get("user") == user]
    return single, batched


def _walk(until, qapp, w, n=6):
    x, z = w.exp["EXP_WORLD"]["me"]["x"], w.exp["EXP_WORLD"]["me"]["z"]
    for i in range(n):
        time.sleep(0.07)                                  # Server 的移動節流
        qapp.processEvents()
        w.exp_move(x + 0.3 * (i + 1), z, 0.0)


def test_w5q_after_a_drop_and_reconnect_a_groupmates_moves_arrive_only_batched(qapp, lab_server):
    until, _ = _helpers(qapp)
    wins = _login(until, lab_server, ("amy", "ben"))
    amy, ben = wins["amy"], wins["ben"]
    assert "pos_batch_v1" in amy.features
    amy.start_expedition({"pack_id": PACK, "team_size": 2})
    until(lambda: amy.screen == "explore" and "EXP_STATE" in amy.exp)
    ben.rooms = []
    ben._refresh_rooms()
    until(lambda: any(r.get("mode") == "expedition" for r in ben.rooms))
    code = next(r["code"] for r in ben.rooms if r.get("mode") == "expedition")
    ben.start_expedition({"code": code})
    until(lambda: ben.screen == "explore" and "EXP_STATE" in ben.exp)

    _walk(until, qapp, ben)                                 # 斷線前：amy 收合併位置
    until(lambda: _moves_of(amy, "ben")[1], sec=5)
    assert _moves_of(amy, "ben")[0] == []

    raw: list = []
    amy.ws.message.connect(lambda m: raw.append(m.get("type")))
    amy.bridge.sent.clear()
    amy.ws._sock.abort()                                    # 網路斷線（寬限期內）→ 自動重連 → Server 放回原島
    until(lambda: amy.state.connected and "EXP_WORLD" in raw, sec=20)
    first = amy.exp["EXP_WORLD"]
    end = time.time() + 1.5                                 # 讓重新宣告的 JOIN_ROOM 往返
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert raw.count("EXP_WORLD") == 2, raw                 # 登入時的快照＋重新宣告後 Server 重送的那一輪
    assert amy.exp["EXP_WORLD"] is first                    # 重送的那一輪被丟掉，快取還是登入時那一則
    assert amy.screen == "explore" and not [e for e in amy.bridge.sent if e["kind"] == "toast"]

    _walk(until, qapp, ben)
    until(lambda: _moves_of(amy, "ben")[1], sec=5)
    end = time.time() + 0.5
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    single, batched = _moves_of(amy, "ben")
    assert batched and single == [], (len(single), len(batched))
