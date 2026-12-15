"""Hub 層＋真的 ExpeditionGame：伺服器端轉移（on_timer 的 LabPlan）寫 lesson_attempts 撞 Conflict（SYNC §2.6、
ADR-0001 §5.4；技術主管 W2c）：Hub 只為 plan.users 重讀 → 重新規劃一次 → 結算恰一次、嘗試恰一列。"""
from __future__ import annotations

from datetime import timedelta

from backend.tests.test_core_lab_wiring import DATE, island, real_lab, rows  # noqa: F401
from backend.tests.test_lab_kit import PACK

ITEM = "sa-p2-flagpole"


def _concept_point():
    c, a = next((c, a) for c, a in PACK.activities() if a.item_id == ITEM)
    return c.concept_id, a.point_id


async def test_sync_2_6_timer_settlement_conflict_reloads_the_settled_player_then_settles_once(real_lab):  # noqa: F811
    """SYNC §2.6、ADR-0001 §5.4：甲單人鎖定後斷線、寬限期滿離島 → 佇列的關組結算（on_timer）寫甲的 (L, 1, d1)；
    登島後每日一橋先寫了這一輪 → Conflict。Hub 只為 plan.users = (甲,) 重讀（甲已不在 players），重新規劃後
    challenge() 看到既有嘗試 → 不寫；甲的 predicted 恰一列、lesson_attempts 恰一列（daily）、沒有走 storage_retry。"""
    h = await real_lab()
    cid, pid = _concept_point()
    lid = await h.hub.db.add_lesson("alice", PACK.pack_id, cid, pid, "q", "c", 3, DATE - timedelta(days=2),
                                    DATE - timedelta(days=1), DATE + timedelta(days=5))
    room, g, enc_id = await island(h)
    assert [e["id"] for e in g.learning_ctx["alice"]["lessons"]] == [lid]
    async with h.hub.db.transaction() as tx:
        tx.add_lesson_attempt(lid, 1, "d1", True, DATE, "daily", f"daily:{lid}", 4, DATE)
    reloads: list[str] = []
    real_reload = g.reload_learning

    async def spy(user):
        reloads.append(user)
        await real_reload(user)
    g.reload_learning = spy
    r = await h.send("alice", "EXP_INTERACT", {"encounter_id": enc_id, "path": "solo_lab"})
    lab_id = r["payload"]["lab"]["lab_id"]
    r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "p1", "action": "predict",
                                         "choice_id": "inside", "level": 2})
    assert r["type"] == "RESULT", r
    await h.disconnect("alice")
    await h.clock.advance(h.hub.settings.grace_sec + 1)
    assert reloads == ["alice"]
    assert [tuple(x) for x in await rows(h, "SELECT source, round_no, window FROM lesson_attempts WHERE lesson_id=?",
                                         lid)] == [("daily", 1, "d1")]
    pred = await rows(h, "SELECT username FROM expedition_evidence WHERE verb='predicted'")
    assert [x[0] for x in pred] == ["alice"]
    assert h.hub._timer(room).retry_at is None
    await h.clock.advance(60)
    assert len(await rows(h, "SELECT 1 FROM expedition_evidence WHERE verb='predicted'")) == 1
