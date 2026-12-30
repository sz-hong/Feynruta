"""G01（QA W5 延遲漂移）：登島讀學習資料時只讀未結案的錯題（db.unresolved_lessons），結果與讀全部再篩相同。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.tests.core_hub import settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
PACKS = "content/packs"
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
async def hub(tmp_path):
    clock = FakeClock()
    h = main.Hub(settings(tmp_path, PACKS), mono_clock=clock, sleep_until=clock.sleep_until)
    await h.db.init()
    yield h
    await h.shutdown()


async def _seed(db):
    ids = []
    for pack, point, created in (("jh-science-seasons", "p1", T0), ("jh-science-seasons", "p2", T0 + timedelta(days=3)),
                                 ("other-pack", "p1", T0), ("jh-science-seasons", "p3", T0)):
        ids.append(await db.add_lesson("alice", pack, "solar-altitude", point, "q", "c", 3, created,
                                       created + timedelta(days=1), created + timedelta(days=7)))
    await db.update_lesson(ids[3], {"resolved_at": T0 + timedelta(days=2)})        # 已結案：不進 ctx
    await db.add_lesson("bob", "jh-science-seasons", "solar-altitude", "p1", "q", "c", 3, T0,
                        T0 + timedelta(days=1), T0 + timedelta(days=7))
    return ids


async def _old_ctx(hub, user, pack_id):
    """改之前的算法：讀本人全部錯題，再依主題包與未結案篩。"""
    from backend.learning.review import lesson_due
    now = hub.clock()
    lessons = [e for e in await hub.db.lessons(user) if e["pack_id"] == pack_id and e.get("resolved_at") is None]
    return {"due_points": {(e["concept_id"], e["point_id"]) for e in lessons if lesson_due(e, now)},
            "lessons": lessons, "attempts_by_lesson": {e["id"]: await hub.db.lesson_attempts(e["id"]) for e in lessons}}


async def test_ctx_reads_only_unresolved_lessons_and_is_unchanged(hub, monkeypatch):
    ids = await _seed(hub.db)
    monkeypatch.setattr(hub, "clock", lambda: T0 + timedelta(days=1, hours=1))
    want = await _old_ctx(hub, "alice", "jh-science-seasons")

    async def all_lessons(user):
        raise AssertionError("must not read resolved lessons at landing")
    monkeypatch.setattr(hub.db, "lessons", all_lessons)
    ctx = await hub._load_learning_ctx("alice", "jh-science-seasons")
    for k in ("due_points", "lessons", "attempts_by_lesson"):
        assert ctx[k] == want[k], k
    assert [e["id"] for e in ctx["lessons"]] == [ids[0], ids[1]]
    assert ctx["due_points"] == {("solar-altitude", "p1")}
