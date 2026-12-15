"""G01 W3：每個場次的動作上限與轉動合併（SPEC-EXP-SYNC §4.3、AC-SYNC-44）。

每位玩家每場次一個 token bucket（每秒 20、最多 20）；超過回 RATE_LIMITED，不寫 exp_lab_actions、證據與 events。
同一位組員 100 ms 內的 move 推送只送最後一則。時間一律走注入的 FakeClock。"""
from __future__ import annotations

import pytest

from backend.tests.test_core_lab_wiring import group_to_predict, island, real_lab, rows  # noqa: F401

main = pytest.importorskip("backend.main")
OFF_NOON = ("a15", "a30", "a45")


async def operate(h):
    """擴充房、兩人預測完 → operate，甲握 sun。回傳 (room, lab_id, rev)。"""
    room, g, enc_id = await island(h)
    lab_id = await group_to_predict(h, enc_id)
    for u, choice in (("alice", "inside"), ("bob", "outside")):
        r = await h.send(u, "EXP_LAB", {"lab_id": lab_id, "action_id": f"p-{u}", "action": "predict",
                                        "choice_id": choice, "level": 2})
        assert r["type"] == "RESULT", r
    assert r["payload"]["lab"]["phase"] == "operate", r
    return room, lab_id, r["payload"]["lab"]["controls"]["sun"]["rev"]


def move(lab_id, aid, value, rev):
    return {"lab_id": lab_id, "action_id": aid, "action": "move", "control_id": "sun", "value_id": value, "rev": rev}


async def spam(h, lab_id, rev, n, prefix="m"):
    out = []
    for i in range(n):
        r = await h.send("alice", "EXP_LAB", move(lab_id, f"{prefix}{i}", OFF_NOON[i % 3], rev))
        if r["type"] == "RESULT":
            rev = r["payload"]["lab"]["controls"]["sun"]["rev"]
        out.append(r)
    return out, rev


def counts(replies):
    ok = sum(r["type"] == "RESULT" for r in replies)
    limited = sum(r["type"] == "ERROR" and r["payload"]["code"] == "RATE_LIMITED" for r in replies)
    return ok, limited


async def test_ac_sync_44_300_moves_in_one_second_write_at_most_20_ledger_rows(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    replies, rev = await spam(h, lab_id, rev, 300)
    ok, limited = counts(replies)
    assert ok <= 20 and ok >= 1
    assert ok + limited == 300
    sid = room.session_id
    ledger = await rows(h, "SELECT COUNT(*) FROM exp_lab_actions WHERE session_id=? AND username='alice' "
                           "AND action='move'", sid)
    assert ledger[0][0] == ok <= 20
    events = await rows(h, "SELECT COUNT(*) FROM events WHERE session_id=? AND username='alice' "
                           "AND type='EXP_LAB'", sid)
    assert events[0][0] <= 20 + 3                    # start、predict 加上被接受的 move
    await h.clock.advance(1.0)                             # 補回額度後轉到正午結算：證據也只有被接受的轉動
    r = await h.send("alice", "EXP_LAB", move(lab_id, "noon", "a60", rev))
    assert r["type"] == "RESULT", r
    manip = await rows(h, "SELECT COUNT(*) FROM expedition_evidence WHERE session_id=? AND username='alice' "
                          "AND verb='manipulated'", sid)
    assert manip[0][0] <= 21


async def test_rate_limited_action_writes_nothing_pushes_nothing_and_can_be_resent(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    _, rev = await spam(h, lab_id, rev, 40)
    sid = room.session_id
    before_ev = (await rows(h, "SELECT COUNT(*) FROM events WHERE session_id=?", sid))[0][0]
    before_bob = len(h.sent("bob"))
    r = await h.send("alice", "EXP_LAB", move(lab_id, "again", "a15", rev))
    assert r["type"] == "ERROR" and r["payload"]["code"] == "RATE_LIMITED", r
    assert (await rows(h, "SELECT COUNT(*) FROM events WHERE session_id=?", sid))[0][0] == before_ev
    assert (await rows(h, "SELECT COUNT(*) FROM exp_lab_actions WHERE action_id='again'"))[0][0] == 0
    await h.clock.advance(0.2)                             # 不含合併的延後推送：只看被拒的那則有沒有推送
    assert [m for m in h.sent("bob")[before_bob:] if m["type"] != "EXP_LAB"] == []
    await h.clock.advance(1.0)
    r = await h.send("alice", "EXP_LAB", move(lab_id, "again", "a15", rev))     # 同一 action_id 重送：沒處理過
    assert r["type"] == "RESULT" and not r["payload"].get("duplicate"), r


async def test_cap_is_per_member_and_refills_on_the_injected_clock(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    replies, rev = await spam(h, lab_id, rev, 40)
    assert counts(replies)[1] > 0
    r = await h.send("bob", "EXP_LAB", {"lab_id": lab_id, "action_id": "bob-take", "action": "take", "control_id": "sun", "rev": rev})
    assert not (r["type"] == "ERROR" and r["payload"]["code"] == "RATE_LIMITED"), r    # 乙的額度不受甲影響
    await h.clock.advance(0.5)                             # 半秒補 10 個
    replies, _ = await spam(h, lab_id, rev, 15, prefix="later")
    assert counts(replies)[1] >= 5


async def test_walking_is_not_counted_against_the_session_cap(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    p = room.game.players["alice"]
    for i in range(50):
        await h.hub.handle(h.conns["alice"], {"type": "EXP_MOVE", "payload": {"x": p.x, "z": p.z, "facing": 0.0}})
    r = await h.send("alice", "EXP_LAB", move(lab_id, "after-walk", "a15", rev))
    assert r["type"] == "RESULT", r


async def test_zero_disables_the_session_cap(real_lab):
    h = await real_lab(session_actions_per_sec=0)
    room, lab_id, rev = await operate(h)
    replies, _ = await spam(h, lab_id, rev, 60)
    assert counts(replies) == (60, 0)


async def test_moves_within_100ms_are_coalesced_for_peers_and_the_latest_is_sent(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    base = len(h.sent("bob"))
    replies, rev = await spam(h, lab_id, rev, 5)
    assert counts(replies) == (5, 0)                 # 請求者的 RESULT 不合併
    pushed = [m for m in h.sent("bob")[base:] if m["type"] == "EXP_LAB"]
    assert len(pushed) == 1                          # 第一則立即送，其餘暫存
    await h.clock.advance(0.1)
    pushed = [m for m in h.sent("bob")[base:] if m["type"] == "EXP_LAB"]
    assert len(pushed) == 2
    assert pushed[-1]["payload"]["lab"]["controls"]["sun"]["rev"] == rev
    await h.clock.advance(1.0)
    assert len([m for m in h.sent("bob")[base:] if m["type"] == "EXP_LAB"]) == 2     # 沒有多送


async def test_any_other_push_flushes_the_held_move_first(real_lab):
    h = await real_lab()
    room, lab_id, rev = await operate(h)
    _, rev = await spam(h, lab_id, rev, 3)           # 第 1 則已送，第 3 則暫存
    base = len(h.sent("bob"))
    r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "y", "action": "yield"})
    assert r["type"] == "RESULT", r
    pushed = [m["payload"]["lab"]["controls"]["sun"]["rev"] for m in h.sent("bob")[base:] if m["type"] == "EXP_LAB"]
    assert pushed == [rev, r["payload"]["lab"]["controls"]["sun"]["rev"]]   # 暫存的轉動先送，順序不變
    await h.clock.advance(1.0)
    assert len([m for m in h.sent("bob")[base:] if m["type"] == "EXP_LAB"]) == 2


async def test_settings_defaults():
    from backend.config import Settings
    s = Settings()
    assert s.session_actions_per_sec == 20 and s.lab_move_coalesce_ms == 100
