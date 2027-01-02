"""W5m A 的 Hub 端：pos_batch_v1 跟著目前連線最後一次的宣告（SPEC-PROTO 啟用與版本協商）。

真的 Hub、真的 WebSocket、注入時鐘：宣告的人收 EXP_PLAYERS_BATCH、沒宣告的人照舊；重連、被第二次登入踢掉、
已在房內重送 JOIN_ROOM 都以這次的宣告為準；開關關閉時（一般房）宣告也無效、Server 與 W5k 相同。"""
from __future__ import annotations

from backend.tests.flow_harness import PACK, FlowServer


def _room(srv, host, joiners, exp_ai=True):
    """host 宣告 pos_batch_v1 建探險房；joiners：[(user, 宣告與否)]。"""
    body = {"mode": "expedition", "pack_id": PACK, "team_size": 4, "fresh": True, "pos_batch_v1": True}
    if exp_ai:
        body["exp_ai_v1"] = True
    r = host.ok("CREATE_ROOM", body)
    host.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u, declared in joiners:
        p = {"code": r["code"], "team": "A", "fresh": True}
        if exp_ai:
            p["exp_ai_v1"] = True
        if declared:
            p["pos_batch_v1"] = True
        u.ok("JOIN_ROOM", p)
        u.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in [host] + [u for u, _ in joiners]:
        u.barrier()
    return r["code"]


def _walk(srv, u, n=3):
    g = srv.game_of(u.name)
    p = g.players[u.name]
    for _ in range(n):
        u.move(p.x + 0.4, p.z)
        srv.advance(0.1)
    srv.advance(0.2)
    return round(p.x, 2), round(p.z, 2)


def _seen(viewer, mover, since):
    batch = [e for f in viewer.of_type("EXP_PLAYERS_BATCH", since) for e in f["payload"]["players"]
             if e["user"] == mover]
    single = [f["payload"] for f in viewer.of_type("EXP_PLAYERS", since)
              if f["payload"]["user"] == mover and not f["payload"].get("joined")]
    return batch, single


def test_ac_w5m_a8_declared_viewers_get_batches_others_keep_per_move_frames(tmp_path):
    srv = FlowServer(tmp_path / "flow.db")
    try:
        amy, ben, cal = srv.user("amy01"), srv.user("ben02"), srv.user("cal03")
        _room(srv, amy, [(ben, True), (cal, False)])
        mb, mc = ben.mark(), cal.mark()
        pos = _walk(srv, amy)
        batch, single = _seen(ben, "amy01", mb)
        assert batch and not single and (batch[-1]["x"], batch[-1]["z"]) == pos
        batch, single = _seen(cal, "amy01", mc)
        assert single and not batch and (single[-1]["x"], single[-1]["z"]) == pos
        assert srv.game_of("amy01").pos_batch == {"amy01", "ben02"}
    finally:
        srv.close()


def test_ac_w5m_a8_reconnect_kick_and_rejoin_follow_the_current_declaration(tmp_path):
    srv = FlowServer(tmp_path / "flow.db")
    try:
        amy, ben = srv.user("amy01"), srv.user("ben02")
        code = _room(srv, amy, [(ben, True)])
        g = srv.game_of("amy01")
        ben.disconnect()
        ben.connect()                                             # 重連：新連線在重新宣告前沒有能力
        ben.barrier()
        assert "ben02" not in g.pos_batch
        m = ben.mark()
        _walk(srv, amy)
        batch, single = _seen(ben, "amy01", m)
        assert single and not batch
        ben.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})   # 已在房內重送
        ben.barrier()
        assert "ben02" in g.pos_batch
        m = ben.mark()
        _walk(srv, amy)
        batch, single = _seen(ben, "amy01", m)
        assert batch and not single
        ben.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})                        # 這次沒宣告
        ben.barrier()
        assert "ben02" not in g.pos_batch
        ben.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})
        ben.barrier()
        new_token = srv.login("ben02")                            # 在別處用沒有這個能力的 Client 登入
        ben.drain()
        ben._abandon()
        ben.connect(new_token)
        ben.barrier()
        assert "ben02" not in g.pos_batch
        m = ben.mark()
        _walk(srv, amy)
        batch, single = _seen(ben, "amy01", m)
        assert single and not batch
    finally:
        srv.close()


def test_ac_w5m_a8_switch_off_ignores_the_declaration_and_is_the_w5k_behaviour(tmp_path):
    """一般房、開關關閉：宣告被忽略（features 沒有 pos_batch_v1，正常的 Client 也不會送），完全照舊。"""
    srv = FlowServer(tmp_path / "flow.db")
    srv.hub.settings.exp_ai_enabled = False                     # 開關關閉（FlowServer 預設開）
    try:
        amy, ben = srv.user("amy01", connect=False), srv.user("ben02")
        assert "features" not in amy.connect()["payload"]
        _room(srv, amy, [(ben, True)], exp_ai=False)
        g = srv.game_of("amy01")
        assert g.exp_ai == 0 and g.pos_batch == set()
        m = ben.mark()
        _walk(srv, amy)
        batch, single = _seen(ben, "amy01", m)
        assert single and not batch
        assert g.batch_due is None and not g.pos_dirty
    finally:
        srv.close()
