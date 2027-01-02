"""G01 W6-1：關主戰跨重啟的儲存層（SPEC-EXP-SYNC §9.6、§2.5；AC-SYNC-46、47、48、51 的資料庫部分）。
所有時間都用注入的時鐘。"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from backend.store.db import Database

T0 = 1_800_000_000.0


class Clock:
    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def snap(battle_id="b1", rev=1, members=("amy", "bob"), over=False, pack_id="p1", revision="r1", **extra):
    return {"v": 1, "battle_id": battle_id, "encounter_id": "boss_1", "pack_id": pack_id, "pack_revision": revision,
            "members": list(members), "rev": rev, "over": over, "secret": "amy's private answer", **extra}


async def open_db(path, clock):
    d = Database(path, clock=clock)
    await d.init()
    return d


def rows(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return [dict(r) for r in c.execute("SELECT * FROM boss_battles ORDER BY battle_id")]


async def test_table_exists_without_version_bump(tmp_path):
    p = str(tmp_path / "a.db")
    d = await open_db(p, Clock())
    await d.close()
    c = sqlite3.connect(p)
    cols = [r[1] for r in c.execute("PRAGMA table_info(boss_battles)")]
    assert cols == ["battle_id", "pack_id", "pack_revision", "members_json", "rev", "static_rev", "state",
                    "owner_session", "started_at", "updated_at"]
    assert c.execute("PRAGMA user_version").fetchone()[0] == 1


async def test_put_in_transaction_with_saves_and_owner_guard(tmp_path):
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    async with d.transaction() as tx:
        tx.save_expedition("amy", "p1", {"lights": 3})
        tx.put_boss_battle(snap(rev=1), session_id=7)
    clk.t += 5
    async with d.transaction() as tx:
        tx.put_boss_battle(snap(rev=2), session_id=7)
    async with d.transaction() as tx:                       # 別的場次寫同一個 battle_id：不蓋掉
        tx.put_boss_battle(snap(rev=9), session_id=8)
    await d.close()
    (r,) = rows(p)
    assert (r["rev"], r["owner_session"], r["started_at"], r["updated_at"]) == (2, 7, T0, T0 + 5)
    assert json.loads(r["members_json"]) == ["amy", "bob"] and r["pack_revision"] == "r1"
    assert json.loads(r["state"])["rev"] == 2


async def test_over_deletes_only_own_row(tmp_path):
    p = str(tmp_path / "a.db")
    d = await open_db(p, Clock())
    async with d.transaction() as tx:
        tx.put_boss_battle(snap("b1"), session_id=7)
        tx.put_boss_battle(snap("b2"), session_id=8)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap("b1", over=True), session_id=7)
        tx.put_boss_battle(snap("b2", over=True), session_id=7)    # 不是本場次的：不刪
    await d.close()
    assert [r["battle_id"] for r in rows(p)] == ["b2"]


async def test_restart_releases_claims_and_find_claim_is_single_winner(tmp_path):
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap(), session_id=7)
    assert await d.find_boss_battle("amy", "p1") is None    # 仍由場次 7 擁有
    await d.close()
    d = await open_db(p, clk)                                # 重啟：全部變成可認領
    assert rows(p)[0]["owner_session"] is None
    assert await d.find_boss_battle("carl", "p1") is None   # 不是成員
    assert await d.find_boss_battle("amy", "p2") is None    # 不同主題包
    found = await d.find_boss_battle("amy", "p1")
    assert found["battle_id"] == "b1" and found["snapshot"]["secret"] == "amy's private answer"
    assert found["pack_revision"] == "r1" and found["started_at"] == T0
    wins = await asyncio.gather(d.claim_boss_battle("b1", 20), d.claim_boss_battle("b1", 21))
    assert sorted(wins) == [False, True]
    assert await d.find_boss_battle("bob", "p1") is None    # 已被認領
    winner = 20 if wins[0] else 21
    await d.release_boss_battle("b1", 99)                    # 不是擁有者：不放
    assert rows(p)[0]["owner_session"] == winner
    await d.release_boss_battle("b1", winner)
    assert rows(p)[0]["owner_session"] is None
    await d.drop_boss_battle("b1")
    assert rows(p) == []
    await d.close()


async def test_crash_between_claim_and_restore_is_claimable_again(tmp_path):
    """AC-SYNC-47 的資料庫部分：認領已提交、沒有還原就停 → 重啟後仍可認領。"""
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap(), session_id=7)
    await d.close()
    d = await open_db(p, clk)
    assert await d.claim_boss_battle("b1", 20)
    await d.close()                                          # 「當掉」
    d = await open_db(p, clk)
    assert (await d.find_boss_battle("amy", "p1"))["battle_id"] == "b1"
    await d.close()


async def test_purge_removes_unowned_rows_older_than_24h(tmp_path):
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap("old"), session_id=7)
        tx.put_boss_battle(snap("live"), session_id=8)
    await d.close()
    d = await open_db(p, clk)
    assert await d.claim_boss_battle("live", 30)
    clk.t = T0 + 24 * 3600 - 1
    st = await d.purge()
    assert st["boss_battles_deleted"] == 0
    clk.t = T0 + 24 * 3600 + 1
    st = await d.purge()
    assert st["boss_battles_deleted"] == 1
    assert [r["battle_id"] for r in rows(p)] == ["live"]     # 有擁有者（正在跑）的不刪
    await d.close()


async def test_snapshot_never_logged(tmp_path, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    p = str(tmp_path / "a.db")
    d = await open_db(p, Clock())
    async with d.transaction() as tx:
        tx.put_boss_battle(snap(), session_id=7)
    await d.close()
    d = await open_db(p, Clock())
    await d.find_boss_battle("amy", "p1")
    await d.claim_boss_battle("b1", 3)
    await d.close()
    assert not any("private answer" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------- W6-P1：兩段儲存（state 每次、static 只在 static_rev 變時）

def snap2(battle_id="b1", rev=1, static_rev=1, members=("amy", "bob"), over=False):
    if over:
        return {"v": 2, "battle_id": battle_id, "encounter_id": "boss_1", "rev": rev, "over": True}
    return {"v": 2, "battle_id": battle_id, "encounter_id": "boss_1", "pack_id": "p1", "pack_revision": "r1",
            "members": list(members), "rev": rev, "over": False, "static_rev": static_rev,
            "static": json.dumps({"static_rev": static_rev, "rng": "x" * 7000}), "state": {"answered": ["amy"]}}


def static_rows(path):
    c = sqlite3.connect(path)
    return c.execute("SELECT battle_id, static_rev, length(static) FROM boss_battle_static ORDER BY battle_id").fetchall()


async def test_v2_state_every_time_static_only_when_asked(tmp_path):
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap2(rev=1), session_id=7, write_static=True)
    async with d.transaction() as tx:
        tx.put_boss_battle(snap2(rev=2), session_id=7, write_static=False)
    (r,) = rows(p)
    assert r["rev"] == 2 and r["static_rev"] == 1
    assert "rng" not in r["state"] and len(r["state"]) < 600              # 小的那一段
    assert static_rows(p) == [("b1", 1, len(snap2()["static"]))]
    async with d.transaction() as tx:                                    # 別的場次：兩段都不動
        tx.put_boss_battle(snap2(rev=9, static_rev=2), session_id=8, write_static=True)
    assert static_rows(p)[0][1] == 1 and rows(p)[0]["rev"] == 2
    await d.close()
    d = await open_db(p, clk)
    found = await d.find_boss_battle("amy", "p1")
    s = found["snapshot"]
    assert s["static_rev"] == 1 and s["static"] == snap2()["static"] and s["state"] == {"answered": ["amy"]}
    assert s["battle_id"] == "b1" and s["members"] == ["amy", "bob"] and s["v"] == 2
    await d.close()


@pytest.mark.parametrize("how", ["over", "drop", "purge", "ended"])
async def test_v2_both_parts_deleted_together(tmp_path, how):
    p, clk = str(tmp_path / "a.db"), Clock()
    d = await open_db(p, clk)
    sid = await d.create_session("R1", "p1", {}, [("amy", "A")]) if how == "ended" else 7
    async with d.transaction() as tx:
        tx.put_boss_battle(snap2(), session_id=sid, write_static=True)
    if how == "over":
        async with d.transaction() as tx:
            tx.put_boss_battle(snap2(over=True), session_id=sid)
    elif how == "drop":
        await d.drop_boss_battle("b1")
    elif how == "purge":
        await d.close()
        d = await open_db(p, clk)
        clk.t += 24 * 3600 + 1
        await d.purge()
    else:
        await d.end_session(sid, "NORMAL")
        await d.close()
        d = await open_db(p, clk)
    await d.close()
    assert rows(p) == [] and static_rows(p) == []


async def test_init_replaces_the_unreleased_single_part_table(tmp_path):
    """今天分支建立的資料庫（boss_battles 有 snapshot 欄）：init() 照常，換成兩段的表。"""
    p = str(tmp_path / "a.db")
    c = sqlite3.connect(p)
    c.executescript(dbmod_schema_v0())
    c.execute("""CREATE TABLE boss_battles (battle_id TEXT PRIMARY KEY, pack_id TEXT NOT NULL,
        pack_revision TEXT NOT NULL, members_json TEXT NOT NULL, rev INTEGER NOT NULL, snapshot TEXT NOT NULL,
        owner_session INTEGER, started_at REAL NOT NULL, updated_at REAL NOT NULL) WITHOUT ROWID""")
    c.execute("INSERT INTO boss_battles VALUES ('old','p1','r1','[\"amy\"]',1,'{}',NULL,1,1)")
    c.execute("PRAGMA user_version = 1")
    c.commit()
    c.close()
    d = await open_db(p, Clock())
    async with d.transaction() as tx:
        tx.put_boss_battle(snap2(), session_id=7, write_static=True)
    await d.close()
    assert [r["battle_id"] for r in rows(p)] == ["b1"]


def dbmod_schema_v0():
    from backend.store import db as dbmod
    return dbmod._SCHEMA.split("CREATE TABLE IF NOT EXISTS boss_battles")[0]
