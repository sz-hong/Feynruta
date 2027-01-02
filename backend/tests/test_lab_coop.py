"""擴充房的關主邀請與合作戰隱私（SPEC-EXP-SYNC §9.2、§9.3；AC-LAB-15、AC-SYNC-32、33、34）與占用（§3.6）。"""
from __future__ import annotations

import json

from backend.tests.test_lab_kit import Box
from shared.protocol import ErrorCode, ExpEncounterPayload, ExpInteractPayload, ExpPeerInvitePayload


def _rally_box():
    """甲乙在 predict（乙已鎖定）；丙在 z2-boss 發起集合；丁在島上別處。"""
    b = Box(("amy", "ben", "cal", "dee"))
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.lab("ben", "predict", choice_id="inside", level=1)
    boss = b.g.world.encounters["z2-boss"]
    for u in ("cal", "dee"):
        q = b.p(u)
        q.x, q.z = boss.x, boss.z + 1
        q.zone_lights[2] = 6
    res = b.g.handle("cal", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss"))
    b.deliver(res[1])
    return b, lab_id, boss


def _need(b):
    return b.g._rally_public(b.g.rallies["z2-boss"])["need"]


def test_ac_sync_34_skip_is_immediate_timeout_excuses_and_ready_members_start():
    """AC-SYNC-34、AC-LAB-15、SYNC §9.3：t=1 甲先不參戰 → need 不含甲；t=29.9 仍含乙；t=30 不含乙；
    丙丁到齊即開戰。"""
    b, lab_id, boss = _rally_box()
    t0 = b.clock.t
    b.clock.advance(1)
    reply, outs = b.g.handle("amy", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z2-boss"))
    b.deliver(outs)
    assert "amy" not in reply["rally"]["need"] and "amy" not in _need(b)
    b.deliver(b.g.handle("dee", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss"))[1])
    b.clock.t = t0 + 29.9
    b.tick()
    assert "ben" in _need(b)
    b.tick(0.1)
    assert "z2-boss" not in b.g.rallies and "z2-boss" in b.g.battles
    assert set(b.g.battles["z2-boss"]["members"]) == {"cal", "dee"}
    assert b.g.labs[lab_id].phase == "operate"         # 同一刻預測窗口也到期（P06），甲轉觀摩、乙已鎖定


def test_ac_lab_15_walking_to_the_rally_leaves_the_lab_and_keeps_the_locked_answer():
    """AC-LAB-15、AC-SYNC-34：乙在 t=20 走到集合 → 乙離組（同一筆交易）、pending 仍 locked、need 再含乙；
    原組揭曉時乙結算一次。"""
    b, lab_id, boss = _rally_box()
    b.clock.advance(20)
    ben = b.p("ben")
    ben.x, ben.z = boss.x, boss.z + 1
    r = b.run(b.g.handle("ben", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss")))
    assert r["rally"]["encounter_id"] == "z2-boss"
    assert b.rec("ben")["stage"] == "locked" and "ben" in b.g.labs[lab_id].departed
    assert "ben" in b.g.rallies["z2-boss"]["ready"]
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.noon("amy")
    assert len([e for e in b.events("predicted") if e["username"] == "ben"]) == 1


def test_ac_sync_32_battle_shared_is_pushed_once_after_the_round_and_last_is_hidden():
    """AC-SYNC-32、SYNC §9.2：擴充房合作戰，甲先答對（信心 3）時沒有 EXP_SHARED、total 不變；乙答後恰一則，
    排在本回合 EXP_BATTLE 之後；battle.last 為 []、last_damage = 4。"""
    b = Box(("amy", "ben", "cal"))
    boss = b.g.world.encounters["z2-boss"]
    for u in ("amy", "ben"):
        q = b.p(u)
        q.x, q.z = boss.x, boss.z + 1
        q.zone_lights[2] = 6
    b.p("cal").x += 40
    b.g.handle("cal", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z2-boss")) if "z2-boss" in b.g.rallies else None
    b.deliver(b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss"))[1])
    b.deliver(b.g.handle("cal", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z2-boss"))[1])
    b.deliver(b.g.handle("ben", "EXP_INTERACT", ExpInteractPayload(encounter_id="z2-boss"))[1])
    assert "z2-boss" in b.g.battles
    total = b.g.shared_total
    b.clear_sent()
    amy = b.p("amy")
    amy.current["level"] = 3
    _, outs = b.g._apply(amy, amy.current, "ok", {})
    b.deliver(outs)
    assert not [m for _, m in b.sent if m["type"] == "EXP_SHARED"] and b.g.shared_total == total
    ben = b.p("ben")
    ben.current["level"] = 3
    res, outs = b.g._apply(ben, ben.current, "ok", {})
    b.deliver(outs)
    types = [m["type"] for u, m in b.sent if u == "amy"]
    assert types.count("EXP_SHARED") == 1 and types.index("EXP_SHARED") > types.index("EXP_BATTLE")
    battles = [m["payload"]["battle"] for _, m in b.sent if m["type"] == "EXP_BATTLE"] + [res["battle"]]
    assert all(x["last"] == [] for x in battles) and battles[-1]["last_damage"] == 4


def test_regression_general_room_battle_keeps_last_and_has_no_skip():
    """回歸：一般房 battle.last 照舊逐人列出、沒有 last_damage；EXP_RALLY_SKIP 回 WRONG_STEP。"""
    import random
    from backend.game.expedition.game import ExpeditionGame
    from backend.tests.test_lab_kit import PACK
    g = ExpeditionGame(PACK, "amy", rng=random.Random(0))
    g.add_player("amy")
    b = {"hp": 3, "hp_max": 3, "round": 0, "members": ["amy"], "alive": ["amy"], "answered": {},
         "last": [{"user": "amy", "verdict": "ok", "level": 3, "damage": 2}]}
    pub = g._battle_public(b)
    assert pub["last"] and "last_damage" not in pub
    from shared.protocol import ProtocolError
    try:
        g.handle("amy", "EXP_RALLY_SKIP", ExpEncounterPayload(encounter_id="z0-boss"))
        raise AssertionError("expected WRONG_STEP")
    except ProtocolError as e:
        assert e.code == ErrorCode.WRONG_STEP


def test_s3_6_lab_members_are_busy_for_peer_invites_and_other_encounters():
    """§3.6、P02：實驗中的人收到互問邀請 → BUSY；對別的村民 EXP_INTERACT → BUSY；活動村民不寫 busy。"""
    b = Box(("amy", "ben"))
    b.interact("amy", "solo_lab")
    b.p("ben").x, b.p("ben").z = b.p("amy").x + 1, b.p("amy").z
    e = b.err(lambda: b.g.handle("ben", "EXP_PEER_INVITE", ExpPeerInvitePayload(user="amy")))
    assert e.code == ErrorCode.BUSY
    other = next(x for x in b.g.world.encounters.values() if x.kind == "villager" and x.encounter_id != b.enc_id)
    e = b.err(lambda: b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=other.encounter_id)))
    assert e.code == ErrorCode.BUSY
    assert b.enc_id not in b.g.busy
    assert b.enc_id not in json.dumps(b.got("ben", "EXP_ENCOUNTER_UPDATE"))
