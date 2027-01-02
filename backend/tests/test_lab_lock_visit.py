"""延後結算的 visit_id（SPEC-EXP-SYNC §7.3 第 4 步、AC-SYNC-31c；技術負責人裁定 W3）。

結算證據（L15 關組、P09 離組者、noon_any 後的揭曉）帶**鎖定首答當趟**的 visit_id，
與結算當下本人是否已回島、在哪一趟無關。鎖定時記在 pending（`locked_visit`）；
舊存檔的 pending 沒有這個欄位時沿用目前行為（結算當下的 visit_id）。"""
from __future__ import annotations

from backend.tests.test_lab_kit import Box


def _locked_group():
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    b.clock.advance(1)
    b.lab("ben", "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.lab("ben", "predict", choice_id="inside", level=2)
    b.lab("amy", "predict", choice_id="outside", level=3)
    b.tick(1)
    assert b.g.labs[lab_id].phase == "operate"
    return b, lab_id


def _last_save(b: Box, user: str):
    for tx in reversed(b.txs):
        for u, st in reversed(tx.saves):
            if u == user:
                return st
    raise AssertionError(f"no save for {user}")


def _leave_and_rejoin(b: Box, user: str):
    v1 = b.p(user).visit_id
    b.deliver(b.g.remove_player(user))
    b.tick(1)
    b.clock.advance(5)
    b.add(user, _last_save(b, user))
    v2 = b.p(user).visit_id
    assert v2 != v1
    return v1, v2


def _predicted(b: Box, user: str) -> list[dict]:
    return [r for r in b.events("predicted") if r["username"] == user]


def test_ac_sync_31c_rejoined_same_island_settlement_keeps_the_lock_visit_id():
    """AC-SYNC-31c：乙鎖定後離島、在組關閉前回到同一座島（新 visit_id）；甲離開 → L15 關組。
    乙的 predicted 帶舊 visit_id；新一趟的 analysis 不計這筆首答；乙恰好 1 筆結算；event_id 去重仍成立。"""
    b, lab_id = _locked_group()
    v1, v2 = _leave_and_rejoin(b, "ben")
    assert "ben" in b.g.labs[lab_id].departed
    b.deliver(b.g.remove_player("amy"))
    b.tick(1)
    assert lab_id not in b.g.labs
    rows = _predicted(b, "ben")
    assert [r["visit_id"] for r in rows] == [v1]
    assert rows[0]["event_id"].endswith(":predicted:1")
    assert all(e["visit_id"] == v2 for e in b.p("ben").events_mem)
    a = b.g.analysis_for(b.p("ben"))
    assert a["overall"]["first"]["den"] == 0
    b.tick(60)                                                 # 再觸發：不多寫
    assert len(_predicted(b, "ben")) == 1
    ids = [(r["username"], r["event_id"]) for r in b.events()]
    assert len(ids) == len(set(ids))


def test_ac_sync_31c_reveal_after_rejoin_also_uses_the_lock_visit_id():
    """SYNC §7.3 第 4 步：留在組內的人揭曉（不是關組）時，回島的離組者的 predicted 同樣帶鎖定當趟的 visit_id。"""
    b, lab_id = _locked_group()
    v1, _ = _leave_and_rejoin(b, "ben")
    if b.g.labs[lab_id].holder != "amy":
        b.lab("amy", "take", control_id="sun", rev=b.rev("amy"))
    b.noon("amy")
    assert [r["visit_id"] for r in _predicted(b, "ben")] == [v1]
    assert [r["visit_id"] for r in _predicted(b, "amy")] == [b.p("amy").visit_id]


def test_sync_7_3_lock_records_the_visit_in_pending():
    """鎖定時把當趟 visit_id 記進 pending（存檔帶著走）。"""
    b, _ = _locked_group()
    r = b.rec("ben")
    assert r["locked_visit"] == b.p("ben").visit_id
    assert _last_save(b, "ben")  # 已寫存檔


def test_sync_7_3_old_pending_without_locked_visit_falls_back_to_the_current_visit():
    """相容：舊存檔的 pending 沒有 locked_visit → 沿用目前行為（結算當下的 visit_id），仍恰好 1 筆。"""
    b, lab_id = _locked_group()
    v1 = b.p("ben").visit_id
    b.deliver(b.g.remove_player("ben"))
    b.tick(1)
    b.clock.advance(5)
    save = _last_save(b, "ben")
    for items in save["eai_v1"]["pending"].values():
        for r in items.values():
            r.pop("locked_visit", None)
    b.add("ben", save)
    v2 = b.p("ben").visit_id
    b.deliver(b.g.remove_player("amy"))
    b.tick(1)
    assert lab_id not in b.g.labs
    assert [r["visit_id"] for r in _predicted(b, "ben")] == [v2] and v2 != v1


def _restart_island(st):
    """另一座島（不同 island_seed → pending 鍵不同，SYNC §3.2），自己的 id 序列（避開舊趟的 visit_id）。"""
    c = Box(("bob",), seed=3)
    ids = iter(range(10_000, 10**6))
    c.g.id_factory = lambda prefix: f"{prefix}_{next(ids):032x}"
    c.add("amy", st)
    c.tick()
    return c


def test_sync_7_3_restart_closed_skipped_carries_the_lock_visit_id():
    """SYNC §7.3 第 4 步（技術負責人裁定 W3）：結算屬於這次作答，不屬於關閉它的場次——
    換島登入時寫的 skipped{restart_closed} 帶 pending.locked_visit；不進新一趟的 events_mem；恰好 1 筆。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=1)
    v1 = b.p("amy").visit_id
    c = _restart_island(b.p("amy").save())
    v2 = c.p("amy").visit_id
    assert v2 != v1
    sk = [e for e in c.events("skipped") if e["username"] == "amy"]
    assert [(e["skip_reason"], e["visit_id"]) for e in sk] == [("restart_closed", v1)]
    assert all(e["visit_id"] == v2 for e in c.p("amy").events_mem)


def test_sync_7_3_restart_closed_without_locked_visit_falls_back_to_the_current_visit():
    """相容：舊存檔的 pending 沒有 locked_visit → restart_closed 沿用登島當下的 visit_id（原行為）。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=1)
    st = b.p("amy").save()
    for items in st["eai_v1"]["pending"].values():
        for r in items.values():
            r.pop("locked_visit", None)
    c = _restart_island(st)
    sk = [e for e in c.events("skipped") if e["username"] == "amy"]
    assert [(e["skip_reason"], e["visit_id"]) for e in sk] == [("restart_closed", c.p("amy").visit_id)]
