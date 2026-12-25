"""W5k 經真的 Hub：一般探險房（exp_ai 0）也有節流後待送位置的計時器（之前一般房沒有房間計時器）；
送完就停；一般房的斷線寬限仍只由自己的 task 處理（房間計時器不碰）。擴充房的行為由既有 resilience 測試覆蓋。"""
from __future__ import annotations

from backend.tests.flow_harness import FlowServer, Oracle


def _general(tmp_path):
    srv = FlowServer(tmp_path / "flow.db")
    amy, ben = srv.user("amy01"), srv.user("ben02")
    r = amy.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4})
    assert r.get("exp_ai", 0) == 0, r
    amy.wait(lambda f: f.get("type") == "EXP_WORLD")
    ben.ok("JOIN_ROOM", {"code": r["code"], "team": "A"})
    ben.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in (amy, ben):
        u.barrier()
    return srv, amy, ben, Oracle(srv)


def _send(u, x, z):
    u.ws.send_json({"type": "EXP_MOVE", "payload": {"x": x, "z": z, "heading": 0.0}})
    u.barrier()


def test_w5k_general_room_sends_the_pending_position_once_then_the_timer_stops(tmp_path):
    srv, amy, ben, o = _general(tmp_path)
    try:
        p = o.player("amy01")
        x, z = p.x, p.z
        srv.advance(0.2)
        _send(amy, x + 0.5, z)
        mark = ben.mark()
        srv.clock.t += 0.02
        _send(amy, x + 1.0, z)
        assert (o.player("amy01").x) == x + 1.0                   # 立即套用
        room = srv.room_of("amy01")
        assert srv.hub.room_timer_task(room) is not None          # 只為待送的位置排
        srv.advance(0.1)
        seen = [f["payload"] for f in ben.of_type("EXP_PLAYERS", since=mark) if f["payload"]["user"] == "amy01"]
        assert [(s["x"], s["z"]) for s in seen] == [(round(x + 1.0, 2), round(z, 2))], seen
        assert not [f for f in amy.of_type("EXP_PLAYERS", since=mark) if f["payload"]["user"] == "amy01"]
        assert srv.hub.room_timer_task(room) is None              # 送完就不再醒
        assert room.game.next_deadline() is None
    finally:
        srv.close()


def test_w5k_general_room_grace_is_still_handled_by_its_own_task(tmp_path, monkeypatch):
    srv, amy, ben, o = _general(tmp_path)
    try:
        room = srv.room_of("amy01")
        calls = []
        real = srv.hub._expire_grace

        async def spy(r, user):
            calls.append((user, srv.hub.grace_tasks.get(user) is None))
            return await real(r, user)
        monkeypatch.setattr(srv.hub, "_expire_grace", spy)
        ben.disconnect()
        assert "ben02" in srv.hub.grace_tasks                       # 一般房：每人一個 task
        assert srv.hub._room_deadline(room) is None                 # 房間計時器不算一般房的寬限
        p = o.player("amy01")
        srv.advance(0.2)
        _send(amy, p.x + 0.5, p.z)
        srv.clock.t += 0.02
        _send(amy, p.x + 0.5, p.z + 0.5)                            # 待送：房間計時器排在 0.05 秒後
        srv.advance(srv.settings.grace_sec + 1)
        assert calls == [("ben02", True)]                           # 只由 _grace_timer 呼叫一次（它先移除自己的 task）
        assert "ben02" not in room.game.players
    finally:
        srv.close()
