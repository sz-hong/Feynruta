"""SPEC-EXP-LAB §5.6 的 1–4 人參數化矩陣（AC-LAB-29：M1–M8 × N = 1–4）。"""
from __future__ import annotations

import json

import pytest

from backend.tests.test_lab_kit import Box
from shared.protocol import ErrorCode, ExpEncounterPayload, ExpInteractPayload

NAMES = ("amy", "ben", "cal", "dee")


def _lab(n, extra=()):
    users = NAMES[:n]
    b = Box(users + tuple(extra))
    if n == 1:
        b.interact("amy", "solo_lab")
    else:
        b.interact("amy", "group_lab")
        for u in users[1:]:
            b.lab(u, "join", lab_id=b.lab_id("amy"))
        b.lab("amy", "start")
    return b, users, b.lab_id("amy")


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m1_everyone_observes(n):
    """M1：N = 1 observe → WRONG_STEP；N ≥ 2 最後一人觀摩時 closed、無人結算、無 seen_solution、無 EXP_SHARED。"""
    b, users, lab_id = _lab(n)
    if n == 1:
        assert b.err(b.lab, "amy", "observe").code == ErrorCode.WRONG_STEP
        return
    b.clear_sent()
    for u in users:
        b.lab(u, "observe")
    assert lab_id not in b.g.labs and not b.events("predicted")
    assert all("seen_solution" not in b.rec(u).get("assist", []) for u in users)
    assert not [m for _, m in b.sent if m["type"] == "EXP_SHARED"]


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m2_one_predicts_others_observe(n):
    """M2：該人提交即 operate（不等窗口），只結算一人；觀摩者 seen_solution。"""
    b, users, lab_id = _lab(n)
    for u in users[1:]:
        b.lab(u, "observe")
    b.lab("amy", "predict", choice_id="inside", level=2)
    assert b.g.labs[lab_id].phase == "operate"
    b.noon("amy")
    assert [e["username"] for e in b.events("predicted")] == ["amy"]
    assert all("seen_solution" in b.rec(u)["assist"] for u in users[1:])


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m3_timeout(n):
    """M3：N = 1 無窗口；N ≥ 2 第 30 秒未表態者轉 observing、不判錯不扣體力；已鎖者照常 operate。"""
    b, users, lab_id = _lab(n)
    b.lab("amy", "predict", choice_id="inside", level=2)
    if n == 1:
        assert b.g.next_deadline() is None or b.g.labs[lab_id].phase == "operate"
        return
    hp = {u: b.p(u).hp for u in users}
    b.tick(30)
    assert b.g.labs[lab_id].phase == "operate"
    assert all(b.rec(u)["stage"] == "observing" and b.p(u).hp == hp[u] for u in users[1:])


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m4_holder_disconnects_others_take(n):
    """M4：N = 1 斷線後實例保留到寬限期滿（L15）；N ≥ 2 只有一人取得 holder，其他 STALE_REVISION。"""
    b, users, lab_id = _lab(n)
    for u in users:
        b.lab(u, "predict", choice_id="inside", level=1)
    b.deliver(b.g.on_disconnect("amy"))
    if n == 1:
        assert lab_id in b.g.labs
        b.clock.advance(60)
        b.deliver(b.g.on_grace_expired("amy"))
        b.tick()
        assert lab_id not in b.g.labs and len(b.events("predicted")) == 1
        return
    rev = b.g.labs[lab_id].rev
    codes = []
    for u in users[1:]:
        try:
            b.lab(u, "take", control_id="sun", rev=rev)
            codes.append("ok")
        except Exception as e:               # noqa: BLE001
            codes.append(e.code)
    assert codes[0] == "ok" and all(c == ErrorCode.STALE_REVISION for c in codes[1:])
    assert b.g.labs[lab_id].holder == users[1]


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m5_boss_invite_shared_deadline(n):
    """M5：本次集合共用截止；未回應者 T−1 仍在 need、T 時不在；已鎖首答保留。N = 1 本人 skip 列 excused。"""
    b, users, lab_id = _lab(n, extra=("eve",))
    for u in users:
        b.lab(u, "predict", choice_id="inside", level=1)
    boss = b.g.world.encounters["z2-boss"]
    eve = b.p("eve")
    eve.x, eve.z = boss.x, boss.z + 1
    eve.zone_lights[2] = 6
    t0 = b.clock.t
    b.deliver(b.g.handle("eve", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss"))[1])
    if n == 1:
        reply, _ = b.g.handle("amy", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z2-boss"))
        assert "amy" not in reply["rally"]["need"]
    else:
        b.tick(t0 + 29 - b.clock.t)
        assert set(users) <= set(b.g._rally_public(b.g.rallies["z2-boss"])["need"])
        b.tick(1)
    assert "z2-boss" in b.g.battles and b.g.battles["z2-boss"]["members"] == ["eve"]
    assert all(b.rec(u)["stage"] in ("locked", "evidence") for u in users)


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m6_initiator_leaves_while_forming(n):
    """M6：N = 1 實例關閉；N ≥ 2 發起權依加入順序遞補，新發起人可 start。"""
    users = NAMES[:n]
    b = Box(users)
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    for u in users[1:]:
        b.lab(u, "join", lab_id=lab_id)
    b.lab("amy", "leave", lab_id=lab_id)
    if n == 1:
        assert lab_id not in b.g.labs
        return
    assert b.g.labs[lab_id].initiator == "ben"
    r = b.lab("ben", "start", lab_id=lab_id)
    assert r["lab"]["phase"] == "predict"


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_lab_29_m7_reveal_settles_once_and_each_gets_only_own_result(n):
    """M7：一筆交易結算 ≤ N 筆首答；EXP_SHARED 一則；每位組員只收到自己的 result。"""
    b, users, lab_id = _lab(n, extra=("eve",))
    for i, u in enumerate(users):
        b.lab(u, "predict", choice_id="inside", level=1 + i % 3)
    b.clear_sent()
    before = len(b.txs)
    b.noon("amy")
    assert len(b.txs) == before + 2                 # a45 一筆、a60 揭曉一筆
    assert len([r for r in b.txs[-1].evidence if r["verb"] == "predicted"]) == n
    assert len(b.got("eve", "EXP_SHARED")) == 1
    for u in users:
        for m in b.got(u, "EXP_STATE"):
            assert m["payload"]["private"]["attempt_id"] == b.rec(u)["attempt_id"]


@pytest.mark.parametrize("n", [1, 2, 3, 4])
@pytest.mark.parametrize("owner", [0, 1, 2, 3])
def test_ac_lab_29_m8_privacy_canary_per_member(n, owner):
    """M8：每位組員（逐一當金絲雀擁有者）揭曉前送出的選項，其他 N−1 人與組外者的訊息都不含。"""
    if owner >= n:
        pytest.skip("owner outside group")
    b, users, lab_id = _lab(n, extra=("eve",))
    me = users[owner]
    canary = f"CANARY-{me}-7f3"
    b.lab(me, "predict", choice_id="outside", level=3, action_id=canary)
    for u in users:
        if u != me:
            b.lab(u, "predict", choice_id="inside", level=1)
    holder = b.g.labs[lab_id].holder
    b.move(holder, "a45")
    for u in [x for x in users if x != me] + ["eve"]:
        dumped = json.dumps(b.got(u))
        assert canary not in dumped and '"choice_id": "outside"' not in dumped.replace(
            '{"choice_id": "outside", "text"', "")
