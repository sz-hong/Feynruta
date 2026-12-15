"""Hub 層：真的 ExpeditionGame（擴充房）＋真的資料庫（ADR-0001 工作單元、SPEC-EXP-SYNC §4 去重、§8 計時）。

session_id 由 Hub 在建立場次後設給遊戲屬於 backend-core 的請求（見報告）；這裡在建立房間後代為設定，
以驗證 lab-engine 的 plan 寫入的證據與存檔確實進了同一筆交易。"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
PACKS = Path(__file__).resolve().parents[2] / "content" / "packs"


@pytest.fixture
async def hub_lab(tmp_path):
    clock = FakeClock()
    hub = main.Hub(settings(tmp_path, PACKS, exp_ai_enabled=True), mono_clock=clock, sleep_until=clock.sleep_until)
    await hub.db.init()
    h = Harness(hub, clock)

    async def island():
        for u in ("alice", "bob"):
            await h.connect(u)
        r = await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons",
                                                 "team_size": 4, "exp_ai_v1": True})
        assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 1, r
        await h.send("bob", "JOIN_ROOM", {"code": r["payload"]["code"], "team": "A", "exp_ai_v1": True})
        room = h.room("alice")
        g = room.game
        g.session_id = room.session_id                 # backend-core 的接線（請求）
        g.opened |= {"z0-boss", "z1-boss"}
        enc_id = next(iter(g.world.activities))
        enc = g.world.encounters[enc_id]
        for u in ("alice", "bob"):
            g.players[u].x, g.players[u].z = enc.x, enc.z + 1
        return room, g, enc_id

    h.island = island
    yield h
    await hub.shutdown()


async def _rows(h, sql, *args):
    return await h.hub.db._run(lambda c: c.execute(sql, args).fetchall())


async def test_hub_extension_room_builds_activity_island_and_group_lab_flows_through_the_unit_of_work(hub_lab):
    """W1 接線、ADR-0001 §5.3：Hub 設 exp_ai = 1 時島上有活動；EXP_INTERACT {path} 與 EXP_LAB 經 LabPlan 交易；
    STALE_REVISION 帶 {control_id, rev}；重送同一 action_id → duplicate；揭曉後 evidence 列在資料庫。"""
    h = hub_lab
    room, g, enc_id = await h.island()
    assert g.world.activities and g.exp_ai == 1
    r = await h.send("alice", "EXP_INTERACT", {"encounter_id": enc_id, "path": "group_lab"})
    lab_id = r["payload"]["lab"]["lab_id"]
    assert (await h.send("bob", "EXP_LAB", {"lab_id": lab_id, "action_id": "j1", "action": "join"}))["type"] == "RESULT"
    await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "s1", "action": "start"})
    p1 = {"lab_id": lab_id, "action_id": "p1", "action": "predict", "choice_id": "inside", "level": 2}
    r1 = await h.send("alice", "EXP_LAB", p1)
    r2 = await h.send("alice", "EXP_LAB", p1)
    assert r2["payload"].get("duplicate") is True and r2["payload"]["private"] == r1["payload"]["private"]
    await h.send("bob", "EXP_LAB", {"lab_id": lab_id, "action_id": "p2", "action": "predict", "choice_id": "outside",
                                    "level": 1})
    e = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "m0", "action": "move", "control_id": "sun",
                                          "value_id": "a45", "rev": 7})
    assert e["type"] == "ERROR" and e["payload"]["code"] == "STALE_REVISION"
    assert e["payload"]["control_id"] == "sun" and e["payload"]["rev"] == 0
    for i, v in enumerate(("a45", "a60")):
        r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": f"m{i + 1}", "action": "move",
                                              "control_id": "sun", "value_id": v, "rev": i})
        assert r["type"] == "RESULT", r
    assert r["payload"]["lab"]["phase"] == "revealed"
    rows = await _rows(h, "SELECT username, verb FROM expedition_evidence WHERE verb = 'predicted' ORDER BY username")
    assert [tuple(x) for x in rows] == [("alice", "predicted"), ("bob", "predicted")]
    saves = await _rows(h, "SELECT username FROM expedition_saves WHERE state LIKE '%eai_v1%' ORDER BY username")
    assert [x[0] for x in saves] == ["alice", "bob"]
    bob_msgs = h.sent("bob")
    assert not any(m.get("payload", {}).get("lab", {}).get("lab_id") == lab_id and '"p1"' in str(m) for m in bob_msgs)


async def test_hub_predict_window_timer_fires_on_the_injected_clock(hub_lab):
    """SYNC §8、P06：Hub 依 next_deadline 排程；第 30 秒窗口到期，未表態者轉觀摩、組進 operate（寫入交易）。"""
    h = hub_lab
    room, g, enc_id = await h.island()
    r = await h.send("alice", "EXP_INTERACT", {"encounter_id": enc_id, "path": "group_lab"})
    lab_id = r["payload"]["lab"]["lab_id"]
    await h.send("bob", "EXP_LAB", {"lab_id": lab_id, "action_id": "j1", "action": "join"})
    await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "s1", "action": "start"})
    await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "p1", "action": "predict", "choice_id": "inside",
                                      "level": 1})
    await h.clock.advance(29)
    assert g.labs[lab_id].phase == "predict"
    await h.clock.advance(1)
    assert g.labs[lab_id].phase == "operate"
    rows = await _rows(h, "SELECT username, verb FROM expedition_evidence WHERE verb = 'skipped'")
    assert [tuple(x) for x in rows] == [("bob", "skipped")]
