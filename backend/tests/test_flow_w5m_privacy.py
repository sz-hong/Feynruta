"""W5m 隱私掃描（真的 Hub）：SPEC-EXP-LAB §2.5 閘門開著時，離組凍結者被節流的位置、合併的位置
（EXP_PLAYERS_BATCH）都不會送到原組成員，不論成員宣告 pos_batch_v1 與否；組外的人照常看到。
閘門關閉的同一步，成員收到目前位置。flags-off、flags-on 兩邊都跑（flow_flags）。"""
from __future__ import annotations

import pytest

from backend.tests.flow_harness import LAB_ENC, PREDICT_OK, FlowServer, Oracle, land, to_lab_zone, walk_to


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "w5m_privacy.db")
    yield s
    s.close()


def _amy_positions(frames):
    out = []
    for f in frames:
        if f.get("type") == "EXP_PLAYERS" and f["payload"].get("user") == "amy01":
            out.append((f["type"], f["payload"]["x"], f["payload"]["z"]))
        if f.get("type") == "EXP_PLAYERS_BATCH":
            out += [(f["type"], e["x"], e["z"]) for e in f["payload"]["players"] if e["user"] == "amy01"]
    return out


def test_ac_w5m_p2_sweep_throttled_and_batched_positions_of_a_frozen_mover(srv):
    o = Oracle(srv)
    amy, ben, cal, dee = (srv.user(n) for n in ("amy01", "ben02", "cal03", "dee04"))
    code = land(srv, [amy, ben, cal, dee])
    for u in (ben, dee):                                       # 宣告：ben（組員）與 dee（組外）收合併的位置；cal（組員）沒宣告
        u.ok("JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True, "pos_batch_v1": True})
        u.barrier()
    g = o.game("amy01")
    assert g.pos_batch == {"ben02", "dee04"}
    to_lab_zone(srv, o, [amy, ben, cal, dee])
    for u in (amy, ben, cal):
        walk_to(u, LAB_ENC)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    cal.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    srv.advance(2)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    amy.lab_ok("leave", lab_id)
    lab = g.labs[lab_id]
    assert "amy01" in lab.frozen_pos and g._gate_active(lab)
    frozen = tuple(round(v, 2) for v in lab.frozen_pos["amy01"][:2])
    marks = {u.name: u.mark() for u in (ben, cal, dee)}
    p = g.players["amy01"]
    for i in range(6):                                         # 走開：每 0.1 秒一步，中間夾一則 0.02 秒的（節流）
        amy.move(p.x + 1.0, p.z)
        srv.clock.t += 0.02
        amy.ws.send_json({"type": "EXP_MOVE", "payload": {"x": p.x + 0.3, "z": p.z, "heading": 0.0}})
        amy.barrier()
    amy.ok("EXP_LOG", {})                                      # 本人動作前的補送
    srv.advance(0.3)                                           # 計時器的補送與合併
    assert g._gate_active(lab)
    newest = (round(p.x, 2), round(p.z, 2))
    assert newest != frozen
    for u in (ben, cal):                                       # 原組成員：只可能看到凍結位置
        seen = _amy_positions(u.frames[marks[u.name]:])
        assert all((x, z) == frozen for _, x, z in seen), (u.name, seen)
    assert ("EXP_PLAYERS_BATCH",) + newest in _amy_positions(dee.frames[marks["dee04"]:])     # 組外、宣告
    assert not dee.of_type("EXP_PLAYERS", marks["dee04"]) or all(
        f["payload"]["user"] != "amy01" or f["payload"].get("joined") for f in dee.of_type("EXP_PLAYERS", marks["dee04"]))
    m2 = {u.name: u.mark() for u in (ben, cal)}
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=1)
    cal.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=1)   # 最後一位鎖定：閘門關，補送目前位置
    assert not g._gate_active(g.labs.get(lab_id))
    for u in (ben, cal):
        u.barrier()
        seen = _amy_positions(u.frames[m2[u.name]:])
        assert seen and seen[-1][1:] == newest, (u.name, seen)
