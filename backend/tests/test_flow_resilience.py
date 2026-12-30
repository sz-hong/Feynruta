"""W3 P0 驗收：斷線／重連、寬限期滿、被踢、重啟、重送、舊版次、儲存故障，全部經真的 WebSocket（flow_harness）。

規格：SPEC-EXP-LAB §2.2（P08–P11）、§3.2（L06–L16）、§3.3、§5.1；SPEC-EXP-SYNC §3.2、§4.2、§6、§8；
SPEC-DELIVERY AC-FLOW-01（多人另測離線接手）。"""
from __future__ import annotations

import contextlib
import math

import pytest

from backend.store.db import StorageError
from backend.tests.flow_harness import (ITEM, LAB_ENC, PREDICT_OK, PREDICT_WRONG, FlowServer, Oracle, lab_noon,
                                        land, to_lab_zone, walk_to)


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "flow.db")
    yield s
    s.close()


def _group(srv, names, start=True):
    o = Oracle(srv)
    users = [srv.user(n) for n in names]
    code = land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    lab_id = users[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    if start:
        users[0].lab_ok("start", lab_id)
    return o, users, lab_id, code


def _predicted(srv, user):
    return srv.rows("SELECT attempt_id, verdict FROM expedition_evidence WHERE username = ? AND verb = 'predicted' "
                    "AND item_id = ?", user, ITEM)


def _flaky(srv, fails: int):
    """注入：之後 fails 筆交易在 COMMIT 前失敗（StorageError，ADR-0001 §5.4）。"""
    db = srv.hub.db
    orig = db.transaction
    box = {"n": fails}

    @contextlib.asynccontextmanager
    async def tx():
        if box["n"] > 0:
            box["n"] -= 1
            raise StorageError("injected")
        async with orig() as t:
            yield t
    db.transaction = tx
    return box


def test_ac_flow_01_offline_takeover_and_reconnect_within_grace(srv):
    """AC-FLOW-01（離線接手）、SPEC-EXP-LAB §5.1 (a)(i)、AC-SYNC-22、AC-SYNC-10、AC-SYNC-11。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    l0 = o.player("amy01").lights
    a1 = {"choice_id": PREDICT_OK, "level": 2}
    first = amy.lab("predict", lab_id, action_id="a1", **a1)
    assert first["type"] == "RESULT"
    m = ben.mark()
    amy.disconnect()                                                   # P08：仍是組員、離線
    left = ben.of_type("EXP_PLAYER_LEFT", m)
    assert left and left[-1]["payload"]["user"] == "amy01"
    labs = [f for f in ben.frames[m:] if f["type"] == "EXP_LAB"]
    assert labs and {"user": "amy01", "status": "locked", "online": False} in labs[-1]["payload"]["lab"]["members"]
    r = ben.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=1)    # 乙不必等（§5.1 結論）
    assert r["lab"]["phase"] == "operate" and r["lab"]["controls"]["sun"]["holder"] == "ben02"   # L08：甲離線
    srv.advance(10)
    lab_noon(ben, lab_id)                                               # 揭曉：甲在離線中結算一次
    assert o.player("amy01").lights == l0 + 2 and len(_predicted(srv, "amy01")) == 1
    srv.advance(5)                                                      # 寬限內（60 秒）回來
    m = len(amy.frames)
    amy.connect()
    amy.barrier()
    order = [f["type"] for f in amy.frames[m:] if f["type"] in ("RESULT", "EXP_WORLD", "EXP_LAB", "EXP_STATE",
                                                                 "SESSION_SYNC")]
    assert order[:4] == ["RESULT", "EXP_WORLD", "EXP_LAB", "EXP_STATE"], order   # AC-SYNC-22 / §6.1
    assert "SESSION_SYNC" not in order
    st = next(f for f in amy.frames[m:] if f["type"] == "EXP_STATE")["payload"]
    assert st["private"]["stage"] == "evidence" and st["private"]["result"]["verdict"] == "ok"
    assert st["lights"] == l0 + 2                                       # 不重算（§5.1 (i)）
    mb = ben.mark()
    dup = amy.lab("predict", lab_id, action_id="a1", **a1)              # AC-SYNC-10：同 id 同內容
    assert dup["type"] == "RESULT" and dup["payload"]["duplicate"] is True
    assert dup["payload"]["private"] == first["payload"]["private"]
    assert not [f for f in ben.frames[mb:] if f["type"] != "RESULT" or f.get("req_id")] or \
        all(f["type"] == "RESULT" for f in ben.frames[mb:])            # 乙沒有收到新訊息（自己的 barrier 除外）
    assert [f for f in ben.frames[mb:] if f["type"] != "RESULT"] == []
    bad = amy.lab("predict", lab_id, action_id="a1", choice_id=PREDICT_WRONG, level=2)   # AC-SYNC-11
    assert bad["type"] == "ERROR" and bad["payload"]["code"] == "INVALID_MESSAGE"
    again = amy.lab("predict", lab_id, **a1)                            # 新 action_id：ALREADY_SUBMITTED（§5.1 (i)）
    assert again["type"] == "ERROR" and again["payload"]["code"] in ("ALREADY_SUBMITTED", "WRONG_STEP")
    assert o.player("amy01").lights == l0 + 2 and len(_predicted(srv, "amy01")) == 1


def test_grace_expiry_departed_settles_once_then_rejoin(srv):
    """SPEC-EXP-LAB §5.1 (ii)(iii)、L12、L15、AC-SYNC-31a：甲寬限期滿離島後才揭曉，甲的結算寫進存檔一次。"""
    o, (amy, ben), lab_id, code = _group(srv, ("amy01", "ben02"))
    l0 = o.player("amy01").lights
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=1)
    g = o.game("ben02")
    assert g.labs[lab_id].holder == "amy01"                             # L08：最早鎖定
    m = ben.mark()
    amy.disconnect()
    assert g.labs[lab_id].holder is None                                # L12：立即釋出，不等 15 秒
    assert any(f["payload"]["lab"]["controls"]["sun"]["holder"] is None for f in ben.of_type("EXP_LAB", m))
    rev = g.labs[lab_id].rev
    ben.lab_ok("take", lab_id, control_id="sun", rev=rev)               # L11：holder null 可接手
    srv.advance(59)
    assert "amy01" in g.labs[lab_id].members                            # AC-SYNC-31a：59 秒仍在名單
    srv.advance(2)
    assert "amy01" not in g.players and "amy01" not in g.labs[lab_id].members
    ended = srv.rows("SELECT detail FROM expedition_evidence WHERE username = 'amy01' AND verb = 'visit_ended'")
    assert ended and "grace_expired" in ended[0][0]
    assert _predicted(srv, "amy01") == []                               # 還沒揭曉：未結算
    lab_noon(ben, lab_id, start_rev=g.labs[lab_id].rev)
    assert len(_predicted(srv, "amy01")) == 1                           # 分支 (iii)：延後結算寫入
    save = srv.call(srv.hub.db.get_expedition_save, "amy01", "jh-science-seasons")
    assert save["lights"] == l0 + 2
    amy.connect()                                                       # 重新登入、回到同一場次
    amy.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    st = amy.wait(lambda f: f["type"] == "EXP_STATE")["payload"]
    amy.barrier()
    st = amy.last_state()
    assert st["lights"] == l0 + 2                                       # 不重答、不重扣（§5.1 (ii) 第 200 秒）
    walk_to(amy, LAB_ENC)
    r = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})
    assert r["lab"]["phase"] == "revealed" and r["private"]["stage"] == "evidence"     # P23
    assert len(_predicted(srv, "amy01")) == 1 and o.player("amy01").lights == l0 + 2


def test_kick_by_rest_login_is_a_disconnect_and_old_socket_is_dead(srv):
    """SPEC-EXP-LAB §3.3、SPEC-EXP-SYNC §6.2、AC-SYNC-24：REST 重新登入踢掉舊連線 → 視同斷線、控制立即釋出。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game("amy01")
    assert g.labs[lab_id].holder == "amy01"
    old_token = amy.token
    mb = ben.mark()
    new_token = srv.login("amy01")                                      # 在別處登入
    amy.drain()
    assert amy.of_type("KICKED") and amy.closed_code == 4000
    left = ben.of_type("EXP_PLAYER_LEFT", mb)
    assert left and left[-1]["payload"]["user"] == "amy01"
    assert g.labs[lab_id].holder is None                                # 立即釋出
    assert "amy01" in g.disconnected
    assert srv.get("amy01", "/me/profile", token=old_token).status_code == 401   # 舊 token 失效
    assert srv.get("amy01", "/me/profile", token=new_token).status_code == 200
    amy._abandon()
    amy.connect(new_token)                                              # 新裝置連上：取消寬限、重連快照
    amy.barrier()
    srv.advance(61)
    assert "amy01" in g.players and "amy01" in g.labs[lab_id].members


def test_second_websocket_same_token_keeps_control(srv):
    """AC-SYNC-23：同一 token 從另一條 WebSocket AUTH：乙沒有收到 EXP_PLAYER_LEFT，holder 不變、rev 不變。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game("amy01")
    rev = g.labs[lab_id].rev
    mb = ben.mark()
    second = type(amy)(srv, "amy01", amy.token)
    srv.users["amy01#2"] = second
    second.connect()
    second.barrier()
    assert ben.of_type("EXP_PLAYER_LEFT", mb) == []
    assert g.labs[lab_id].holder == "amy01" and g.labs[lab_id].rev == rev
    order = [f["type"] for f in second.frames if f["type"] in ("EXP_WORLD", "EXP_LAB", "EXP_STATE")]
    assert order[:3] == ["EXP_WORLD", "EXP_LAB", "EXP_STATE"]
    amy.drain()
    r = second.lab("move", lab_id, control_id="sun", value_id="a45", rev=rev)
    assert r["type"] == "RESULT"


def test_restart_mid_lab_closes_unsettled_lock_as_restart_closed(tmp_path):
    """AC-SYNC-07、AC-SYNC-09、SPEC-EXP-SYNC §3.2：組在 operate 時重啟（同一資料庫重建 Hub）。"""
    srv = FlowServer(tmp_path / "restart.db")
    try:
        o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
        ben.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        before = {u: (o.player(u).lights, o.player(u).hp, len(o.player(u).mistakes)) for u in ("amy01", "ben02")}
        save = srv.call(srv.hub.db.get_expedition_save, "amy01", "jh-science-seasons")
        pend = save["eai_v1"]["pending"]
        rec = next(iter(pend.values()))[ITEM]
        assert rec["stage"] == "locked" and rec["settled"] is False
        locked_at = rec["locked_at"]
    finally:
        srv.close()
    srv2 = FlowServer(tmp_path / "restart.db")                          # 重啟
    try:
        o2 = Oracle(srv2)
        users = [srv2.user("amy01"), srv2.user("ben02")]
        land(srv2, users, fresh=False)
        g = o2.game("amy01")
        assert not g.labs                                               # AC-SYNC-09：沒有組、沒有 holder
        for name in ("amy01", "ben02"):
            assert o2.rec(name) == {} or o2.rec(name).get("stage") in (None, "idle")
            p = o2.player(name)
            assert (p.lights, p.hp, len(p.mistakes)) == before[name]    # 不扣不獎
        users[0].barrier()
        sk = srv2.rows("SELECT occurred_at, choice_ids, confidence, detail FROM expedition_evidence "
                       "WHERE username = 'amy01' AND verb = 'skipped'")
        assert sk and "restart_closed" in sk[-1][3] and sk[-1][0] == locked_at
        assert sk[-1][1] in (None, "[]", "null") and sk[-1][2] is None   # 不帶選項與信心
        assert _predicted(srv2, "amy01") == []
    finally:
        srv2.close()


def test_stale_revision_and_concurrent_take(srv):
    """SPEC-EXP-LAB §3.3、§5.4、AC-SYNC-12、AC-SYNC-13：控制者斷線、兩人同 rev 接手，先到者得、後到者 STALE_REVISION＋快照。"""
    o, (amy, ben, cal), lab_id, _ = _group(srv, ("amy01", "ben02", "cal03"))
    for u in (amy, ben, cal):
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=1)
    g = o.game("amy01")
    amy.lab_ok("move", lab_id, control_id="sun", value_id="a45", rev=0)
    amy.disconnect()
    rev = g.labs[lab_id].rev
    assert rev == 2 and g.labs[lab_id].holder is None                    # §5.4 第 20 秒
    r1 = ben.lab("take", lab_id, control_id="sun", rev=rev)
    mc = cal.mark()
    r2 = cal.lab("take", lab_id, control_id="sun", rev=rev)
    assert r1["type"] == "RESULT" and r1["payload"]["lab"]["controls"]["sun"]["holder"] == "ben02"
    assert r2["type"] == "ERROR" and r2["payload"]["code"] == "STALE_REVISION" and r2["payload"]["rev"] == rev + 1
    after = [f["type"] for f in cal.frames[mc:]]
    assert after.index("ERROR") < after.index("EXP_LAB")                # 先 ERROR 再快照（§4.2）
    r3 = cal.lab("move", lab_id, control_id="sun", value_id="a60", rev=rev + 1)   # 新 rev 但不是 holder
    assert r3["type"] == "ERROR" and r3["payload"]["code"] == "NOT_YOUR_TURN"
    assert g.labs[lab_id].phase == "operate"


def test_storage_fault_on_predict_then_resend_same_action(srv):
    """AC-SYNC-16、§4.2「交易失敗」：STORAGE_RETRY {action_id}、記憶體不變、組員收不到；同 action_id 重送成功。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    box = _flaky(srv, 1)
    mb = ben.mark()
    r = amy.lab("predict", lab_id, action_id="a3", choice_id=PREDICT_OK, level=2)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY" and r["payload"]["action_id"] == "a3"
    assert o.rec("amy01").get("stage", "predicting") == "predicting"
    assert [f for f in ben.frames[mb:] if f["type"] != "RESULT"] == []
    assert box["n"] == 0
    r = amy.lab("predict", lab_id, action_id="a3", choice_id=PREDICT_OK, level=2)
    assert r["type"] == "RESULT" and not r["payload"].get("duplicate")
    assert [f for f in ben.frames[mb:] if f["type"] == "EXP_LAB"]


def test_storage_fault_on_window_timeout_retries(srv):
    """AC-SYNC-31：預測窗口到期時交易失敗 → 乙仍 predicting；storage_retry_s 後重試成功，轉 observing、組進 operate。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game("amy01")
    hp, lights = o.player("ben02").hp, o.player("ben02").lights
    _flaky(srv, 1)
    srv.advance(30)
    assert g.labs[lab_id].phase == "predict" and o.rec("ben02").get("stage", "predicting") == "predicting"
    srv.advance(1)
    assert g.labs[lab_id].phase == "operate" and o.rec("ben02")["stage"] == "observing"
    assert (o.player("ben02").hp, o.player("ben02").lights) == (hp, lights)


def test_storage_fault_on_reveal_keeps_memory_and_no_shared(srv):
    """SPEC-EXP-LAB §3.4：一次揭曉的所有寫入在同一筆交易；失敗回 STORAGE_RETRY、記憶體不變、沒有 EXP_SHARED；重送後一次結算。"""
    o, (amy, ben), lab_id, _ = _group(srv, ("amy01", "ben02"))
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game("amy01")
    amy.lab_ok("move", lab_id, control_id="sun", value_id="a45", rev=0)
    l0 = {u: o.player(u).lights for u in ("amy01", "ben02")}
    _flaky(srv, 1)
    mb = ben.mark()
    r = amy.lab("move", lab_id, action_id="noon1", control_id="sun", value_id="a60", rev=1)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    assert g.labs[lab_id].phase == "operate" and {u: o.player(u).lights for u in l0} == l0
    assert ben.of_type("EXP_SHARED", mb) == []
    r = amy.lab("move", lab_id, action_id="noon1", control_id="sun", value_id="a60", rev=1)
    assert r["type"] == "RESULT" and r["payload"]["lab"]["phase"] == "revealed"
    assert {u: o.player(u).lights for u in l0} == {u: v + 2 for u, v in l0.items()}
    assert len(ben.of_type("EXP_SHARED", mb)) == 1


def test_ac_lab_37_release_gate_freezes_departed_position_and_holds_shared(srv):
    """SPEC-EXP-LAB §2.5 發布閘門、P24、P30、AC-LAB-37、SYNC §7.4 第 6 點：
    甲鎖定後離組、自己提前揭曉；原組仍有人在 predicting 時，組員看不到甲的新位置與任何 EXP_SHARED；組外者照常看到位置。
    預測關閉的那一刻發布一則 EXP_SHARED 並補送位置。"""
    o = Oracle(srv)
    users = [srv.user(n) for n in ("amy01", "ben02", "cal03", "dee04")]
    amy, ben, cal, dee = users
    land(srv, users)
    to_lab_zone(srv, o, users)
    for u in (amy, ben, cal):
        walk_to(u, LAB_ENC)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    cal.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    frozen = (o.player("amy01").x, o.player("amy01").z)                 # 離組當下的位置（§2.5 凍結值）
    amy.lab_ok("leave", lab_id)                                         # P09：掛 departed
    marks = {u.name: u.mark() for u in users}
    l0 = o.player("amy01").lights
    c = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})     # P24：個人續做
    sid = c["lab"]["lab_id"]
    assert c["lab"]["phase"] == "operate" and c["lab"]["continues"] and c["lab"]["controls"]["sun"]["holder"] == "amy01"
    lab_noon(amy, sid)                                                  # P30：個人提前揭曉
    assert o.player("amy01").lights == l0 + 2                           # 本人立即結算
    amy.lab_ok("leave", sid)                                            # 收尾點 ②
    # 走到第 2 區離凍結位置最遠的遭遇旁：新位置與凍結位置一定分得開（不依賴地圖剛好怎麼排）
    e = max((x for x in amy.world["encounters"] if x["encounter_id"].startswith("z2-")),
            key=lambda x: math.dist((x["x"], x["z"] + 1), frozen))
    new_pos = (e["x"], e["z"] + 1)
    assert math.dist(new_pos, frozen) > 2, (new_pos, frozen)            # 前提
    amy.move(*new_pos)                                                  # 本人不延後：可立即走開
    for u in (ben, cal):                                                # 原組仍可預測：全部暫緩
        u.barrier()
        assert u.of_type("EXP_SHARED", marks[u.name]) == []
        assert [f for f in u.of_type("EXP_PLAYERS", marks[u.name]) if f["payload"]["user"] == "amy01"] == []
    assert dee.of_type("EXP_SHARED", marks["dee04"]) == []
    assert [f for f in dee.of_type("EXP_PLAYERS", marks["dee04"]) if f["payload"]["user"] == "amy01"]   # 組外照常
    ben.disconnect()                                                    # 重連快照也用凍結值（§2.5）
    srv.advance(1)
    bm = len(ben.frames)
    ben.connect()
    ben.barrier()
    world = next(f for f in ben.frames[bm:] if f["type"] == "EXP_WORLD")["payload"]
    seen = next(p for p in world["players"] if p["user"] == "amy01")
    assert math.dist((seen["x"], seen["z"]), frozen) < 0.01            # 是凍結值
    assert math.dist((seen["x"], seen["z"]), new_pos) > 2               # 不是甲的新位置
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=1)
    cm = cal.mark()
    cal.lab_ok("observe", lab_id)                                       # 全員表態 → 預測關閉 → 發布
    for u in (ben, cal, dee):
        u.barrier()
    shared = cal.of_type("EXP_SHARED", cm)
    assert len(shared) == 1
    assert [f for f in cal.of_type("EXP_PLAYERS", cm) if f["payload"]["user"] == "amy01"]   # 補送位置
