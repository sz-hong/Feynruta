"""G01 W5r：離島之後 Hub 放掉這位玩家的摺疊前綴（LearningHistory.release），留在島上的人不受影響。"""
from __future__ import annotations

import pytest

from backend.tests.test_core_lab_wiring import group_to_predict, island, real_lab  # noqa: F401

main = pytest.importorskip("backend.main")


async def test_leaving_the_island_releases_only_that_players_prefix(real_lab):
    h = await real_lab()
    room, g, enc_id = await island(h)
    await group_to_predict(h, enc_id)
    live = h.hub.learning_history._live
    bob, alice = live["bob"], live["alice"]
    marker = object()
    bob._prefix = alice._prefix = marker
    r = await h.send("bob", "LEAVE_ROOM", {})
    assert r["type"] == "RESULT", r
    await h.hub.flush_reports()
    assert bob._prefix is None
    assert alice._prefix is marker
    alice._prefix = None


async def test_a_written_visit_report_releases_the_prefix(real_lab, monkeypatch):
    """寬限期滿、完成島嶼等不經過 leave() 的路徑：報告寫完就放掉；一般房（visit_id 為 None）的報告不用。"""
    h = await real_lab()
    released = []
    monkeypatch.setattr(h.hub.learning_history, "release", lambda user, **kw: released.append(user))

    async def write(job):
        return None
    monkeypatch.setattr(h.hub, "_write_report", write)

    class Job:
        tries, session_id = 0, 1

        def __init__(self, user, visit_id):
            self.user, self.visit_id = user, visit_id
    h.hub._reports = [Job("bob", "v1"), Job("carol", None)]
    await h.hub._drain_reports()
    assert released == ["bob"] and h.hub._reports == []
