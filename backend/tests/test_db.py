"""interfaces §2.4：Database（async）。"""
import sqlite3

import pytest

from backend.store.db import Database


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "t.db"))
    await d.init()
    return d


async def test_init_creates_tables(tmp_path, db):
    con = sqlite3.connect(str(tmp_path / "t.db"))
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert {"users", "sessions", "session_members", "events", "xp_ledger"} <= names


async def test_init_is_idempotent(db):
    await db.init()


async def test_users(db):
    assert await db.create_user("alice", "HASH1") is True
    assert await db.create_user("alice", "HASH2") is False
    assert await db.get_password_hash("alice") == "HASH1"
    assert await db.get_password_hash("nobody") is None


async def test_sessions_and_events(db):
    await db.create_user("a1", "h")
    await db.create_user("b1", "h")
    sid = await db.create_session("ROOM1", "test-pack", {"team_size": 1}, [("a1", "A"), ("b1", "B")])
    assert isinstance(sid, int)
    sid2 = await db.create_session("ROOM2", "test-pack", {}, [("a1", "A")])
    assert sid2 != sid
    await db.log_event(sid, "a1", "BET", {"x": 1})
    await db.log_event(sid, None, "STEP", {"step": "EXPLAIN"})
    await db.log_event(sid, "b1", "BET", {"x": 2})
    await db.log_event(sid2, "a1", "OTHER", {})
    evs = await db.events(sid)
    assert [e["type"] for e in evs] == ["BET", "STEP", "BET"]
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) and len(set(seqs)) == 3
    assert evs[0]["username"] == "a1" and evs[1]["username"] is None
    assert evs[0]["payload"] == {"x": 1} and evs[2]["payload"] == {"x": 2}
    assert len(await db.events(sid2)) == 1
    await db.end_session(sid, "NORMAL")


async def test_xp(db):
    await db.create_user("a1", "h")
    sid = await db.create_session("R", "test-pack", {}, [("a1", "A")])
    assert await db.total_xp("a1") == 0
    await db.add_xp("a1", sid, 3, "POINT")
    await db.add_xp("a1", sid, 2, "CHAIN")
    assert await db.total_xp("a1") == 5


async def test_no_plaintext_in_db_file(tmp_path):
    """FR-ACC-1：資料庫中只存雜湊。"""
    from backend.auth.passwords import hash_password

    path = tmp_path / "p.db"
    d = Database(str(path))
    await d.init()
    await d.create_user("alice", hash_password("plaintext-secret"))
    assert b"plaintext-secret" not in path.read_bytes()
