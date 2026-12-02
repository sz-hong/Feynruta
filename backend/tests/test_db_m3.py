"""interfaces §5.5：Database 的 M3 方法（async）；§6 沒有改資料庫介面，只把模式改為 bridge／solo／hunt／daily、階段改為 novice／expert。

§5.5 只列出方法名稱（「名稱即用途」），參數依資料表欄位順序傳入（不含自動編號的 id）。
時間以 tz-aware 的 UTC datetime 傳入；讀回時接受 datetime 或 ISO 8601 字串。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend.store.db import Database

T0 = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


def as_dt(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)




@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "m3.db"))
    await d.init()
    for u in ("alice", "bob", "carol"):
        await d.create_user(u, "h")
    return d


async def _session(db, members=(("alice", "A"), ("bob", "B")), code="R1"):
    return await db.create_session(code, "test-pack", {"mode": "bridge"}, list(members))


async def test_m3_tables_exist(tmp_path, db):
    con = sqlite3.connect(str(tmp_path / "m3.db"))
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert {"session_results", "session_replays", "concept_results", "concept_mastery", "chapter_stage",
            "lesson_book", "user_badges"} <= names


async def test_init_idempotent_with_m3(db):
    await db.init()


# ---------------- session_members ----------------

async def test_session_members(db):
    sid = await _session(db)
    assert await db.session_members(sid) == {"alice": "A", "bob": "B"}
    assert await db.session_members(sid + 999) == {}


# ---------------- stage ----------------

async def test_stage_default_and_set(db):
    assert tuple(await db.get_stage("alice", "test-pack", "ch1")) == ("novice", False)
    await db.set_stage("alice", "test-pack", "ch1", "expert", False)
    assert tuple(await db.get_stage("alice", "test-pack", "ch1")) == ("expert", False)
    # spec: §5.5 的 chapter_stage 仍有 probe_passed 欄位（§6 未移除）；v8 不再使用，但介面保留
    await db.set_stage("alice", "test-pack", "ch1", "expert", True)
    assert tuple(await db.get_stage("alice", "test-pack", "ch1")) == ("expert", True)
    # 其他章節、其他人不受影響
    assert tuple(await db.get_stage("alice", "test-pack", "ch2")) == ("novice", False)
    assert tuple(await db.get_stage("bob", "test-pack", "ch1")) == ("novice", False)
    probe = (await db.get_stage("alice", "test-pack", "ch1"))[1]
    assert probe is True


# ---------------- lessons ----------------

async def _add_lesson(db, user="alice", concept="c1", point="p1", created=T0, bet=3):
    return await db.add_lesson(user, "test-pack", concept, point, "錯的說法", "正確說法", bet, created,
                               created + timedelta(days=1), created + timedelta(days=7))


async def test_lessons_roundtrip(db):
    lid = await _add_lesson(db)
    await _add_lesson(db, point="p2", bet=2)
    await _add_lesson(db, concept="c2")
    await _add_lesson(db, user="bob")
    open_c1 = await db.open_lessons("alice", "test-pack", "c1")
    assert sorted(l["point_id"] for l in open_c1) == ["p1", "p2"]
    l1 = next(l for l in open_c1 if l["point_id"] == "p1")
    assert l1["id"] == lid
    assert l1["quote"] == "錯的說法" and l1["correction"] == "正確說法" and l1["bet_level"] == 3
    assert l1["concept_id"] == "c1"
    assert as_dt(l1["created_at"]) == T0
    assert as_dt(l1["due_d1"]) == T0 + timedelta(days=1)
    assert as_dt(l1["due_d7"]) == T0 + timedelta(days=7)
    assert not l1["d1_done"]
    assert l1["resolved_at"] is None
    assert len(await db.lessons("alice")) == 3
    assert len(await db.lessons("bob")) == 1
    assert await db.lessons("carol") == []


async def test_update_lesson_and_resolve(db):
    lid = await _add_lesson(db)
    await db.update_lesson(lid, {"d1_done": True})
    l = next(l for l in await db.lessons("alice") if l["id"] == lid)
    assert l["d1_done"]
    new_d7 = T0 + timedelta(days=20)
    await db.update_lesson(lid, {"due_d7": new_d7})
    l = next(l for l in await db.lessons("alice") if l["id"] == lid)
    assert as_dt(l["due_d7"]) == new_d7
    done = T0 + timedelta(days=8)
    await db.update_lesson(lid, {"resolved_at": done})
    # 已解決的錯題不在 open_lessons
    assert await db.open_lessons("alice", "test-pack", "c1") == []
    l = next(l for l in await db.lessons("alice") if l["id"] == lid)
    assert as_dt(l["resolved_at"]) == done


# ---------------- mastery ----------------

async def test_mastery_roundtrip(db):
    assert await db.get_mastery("alice", "test-pack", "c1") is None
    due = T0 + timedelta(days=3)
    await db.set_mastery("alice", "test-pack", "c1", 1, due)
    got = await db.get_mastery("alice", "test-pack", "c1")
    if isinstance(got, dict):
        level, nd = got["interval_level"], got["next_due"]
    else:
        level, nd = got
    assert level == 1 and as_dt(nd) == due
    # 覆寫
    due2 = T0 + timedelta(days=10)
    await db.set_mastery("alice", "test-pack", "c1", 2, due2)
    got = await db.get_mastery("alice", "test-pack", "c1")
    level, nd = (got["interval_level"], got["next_due"]) if isinstance(got, dict) else got
    assert level == 2 and as_dt(nd) == due2
    await db.set_mastery("alice", "test-pack", "c2", 0, T0)
    lst = await db.mastery_list("alice")
    assert len(lst) == 2
    assert {m["concept_id"] for m in lst} == {"c1", "c2"}
    for m in lst:
        assert m["pack_id"] == "test-pack"
        assert {"interval_level", "next_due"} <= set(m)
    assert await db.mastery_list("bob") == []


# ---------------- concept results ----------------

async def test_recent_concept_results(db):
    sid = await _session(db)
    for i, (assigned, ok) in enumerate([(3, 1), (3, 2), (4, 4), (3, 3)]):
        await db.add_concept_result("alice", sid, "test-pack", "ch1", f"c{i}", assigned, ok,
                                    T0 + timedelta(hours=i))
    await db.add_concept_result("alice", sid, "test-pack", "ch2", "x1", 5, 0, T0 + timedelta(hours=9))
    await db.add_concept_result("bob", sid, "test-pack", "ch1", "c1", 9, 9, T0 + timedelta(hours=9))
    got = await db.recent_concept_results("alice", "test-pack", "ch1")
    assert len(got) == 3

    def as_pair(r):
        if isinstance(r, dict):
            return (r["assigned"], r["first_ok"])
        return tuple(r)[:2]
    # 新到舊（next_stage 的 recent 格式）
    assert [as_pair(r) for r in got] == [(3, 3), (4, 4), (3, 2)]
    got2 = await db.recent_concept_results("alice", "test-pack", "ch1", n=2)
    assert [as_pair(r) for r in got2] == [(3, 3), (4, 4)]
    assert await db.recent_concept_results("carol", "test-pack", "ch1") == []


# ---------------- badges ----------------

async def test_badges(db):
    assert await db.badges("alice") == {}
    await db.set_badge("alice", "causal", "bronze", T0)
    await db.set_badge("alice", "all_lit", "single", T0)
    assert await db.badges("alice") == {"causal": "bronze", "all_lit": "single"}
    await db.set_badge("alice", "causal", "silver", T0 + timedelta(days=1))
    assert (await db.badges("alice"))["causal"] == "silver"
    assert await db.badges("bob") == {}


# ---------------- xp by reason ----------------

async def test_xp_by_reason(db):
    sid = await _session(db)
    assert await db.xp_by_reason("alice") == {}
    await db.add_xp("alice", sid, 3, "POINT")
    await db.add_xp("alice", sid, 4, "review")
    await db.add_xp("alice", sid, 4, "review")
    await db.add_xp("bob", sid, 9, "review")
    got = await db.xp_by_reason("alice")
    assert got == {"POINT": 3, "review": 8}


# ---------------- session results / history / reports ----------------

def _report(stars, xp, mode="bridge"):
    return {"mode": mode, "stars": stars, "xp": xp, "concepts": [], "calibration": [1, 2],
            "flags": [], "counts": {}}


async def test_session_results_history_and_reports(db):
    s1 = await _session(db, code="R1")
    s2 = await _session(db, members=(("alice", "A"), ("AI學徒B", "B")), code="R2")
    s3 = await _session(db, code="R3")
    await db.save_session_result(s1, "alice", "bridge", _report(1, 5), 1, 5, T0)
    await db.save_session_result(s2, "alice", "solo", _report(3, 9, "solo"), 3, 9, T0 + timedelta(days=1))
    await db.save_session_result(s3, "alice", "bridge", _report(2, 7), 2, 7, T0 + timedelta(days=2))
    await db.save_session_result(s1, "bob", "bridge", _report(1, 4), 1, 4, T0)
    hist = await db.history("alice")
    # spec（§5.6 service.history）：新到舊
    assert [h["session_id"] for h in hist] == [s3, s2, s1]
    h2 = next(h for h in hist if h["session_id"] == s2)
    assert h2["mode"] == "solo" and h2["stars"] == 3 and h2["xp"] == 9
    assert as_dt(h2["ended_at"]) == T0 + timedelta(days=1)
    reps = await db.reports("alice")
    assert len(reps) == 3
    # 舊到新；每筆為 learning_report 的內容（可能包在 report 欄位中）
    def unwrap(r):
        return r.get("report", r) if isinstance(r, dict) else r
    assert [unwrap(r)["xp"] for r in reps] == [5, 9, 7]
    assert unwrap(reps[1])["mode"] == "solo"
    assert [h["session_id"] for h in await db.history("bob")] == [s1]
    assert await db.history("carol") == []
    assert await db.reports("carol") == []


# ---------------- replay ----------------

async def test_replay_roundtrip(db):
    sid = await _session(db)
    assert await db.replay(sid) is None
    data = {"teams": {"A": ["alice"], "B": ["bob"]},
            "concepts": [{"concept_id": "c1", "title": "概念一",
                          "bridges": {"A": [{"stone_id": "s1", "kind": "text", "text": "地軸傾斜", "chain": False,
                                             "author": "alice"}], "B": []},
                          "verdicts": [{"stone_id": "s1", "verdict": "ok"}], "questions": []}],
            "score": {"brightness": 5, "max": 20, "stars": 0}}
    await db.save_replay(sid, data)
    assert await db.replay(sid) == data
    assert await db.replay(sid + 100) is None


async def test_hunt_and_daily_results_and_replays(db):
    s1 = await _session(db, members=(("alice", "A"),), code="H1")
    s2 = await _session(db, members=(("alice", "A"),), code="D1")
    hunt = {"mode": "hunt", "stars": 0, "xp": 6, "concepts": [], "calibration": [], "flags": [],
            "counts": {"fog_hits": 3}, "hunt": {"difficulty": "normal", "rounds": 2, "hits": 3}}
    daily = {"mode": "daily", "stars": 0, "xp": 3, "concepts": [], "calibration": [], "flags": [],
             "counts": {"recall_ok": 1},
             "daily": {"items": [], "grid": ["🟩", "🟨"]}}
    await db.save_session_result(s1, "alice", "hunt", hunt, 0, 6, T0)
    await db.save_session_result(s2, "alice", "daily", daily, 0, 3, T0 + timedelta(hours=1))
    hist = await db.history("alice")
    assert [(h["session_id"], h["mode"]) for h in hist] == [(s2, "daily"), (s1, "hunt")]
    await db.save_replay(s1, {"rounds": [{"round": 1, "concept_id": "c1", "sentences": [], "picked": [],
                                          "points": 1}]})
    assert (await db.replay(s1))["rounds"][0]["points"] == 1
