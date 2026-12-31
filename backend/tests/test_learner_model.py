"""開放式學習者模型（specs/expedition.md §9.2；Bull & Kay, 2007、2013）。

GET /me/profile 的 learner_model：每個概念的掌握度（答過幾題、答對率、間隔複習級數、錯題數、四級標籤），
以及六種題型的答對率（雷達圖）。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.game.expedition import ExpeditionGame
from backend.learning.service import SKILLS, learner_model, mastery_level
from backend.tests.test_api_m3 import (VILLAGER, client, clock, enter, hdr, leave, players,  # noqa: F401
                                       settings, talk)
from backend.tests.test_api_m3 import token_for

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("answered,rate,lvl,want", [
    (0, 0.0, 0, "new"),
    (2, 0.2, 0, "sprout"),
    (2, 0.5, 0, "growing"),
    (2, 1.0, 1, "growing"),          # 才答兩題：不算掌握
    (3, 0.9, 0, "growing"),          # 還沒通過任何一次間隔複習
    (3, 0.8, 1, "mastered"),
])
def test_mastery_level(answered, rate, lvl, want):
    assert mastery_level(answered, rate, lvl) == want


class FakeDB:
    def __init__(self, reports, mastery=(), lessons=(), history=()):
        self._r, self._m, self._l, self._h = list(reports), list(mastery), list(lessons), list(history)

    async def reports(self, user): return self._r
    async def mastery_list(self, user): return self._m
    async def lessons(self, user): return self._l
    async def history(self, user): return self._h


async def test_model_counts_log_and_points():
    reports = [
        {"session_id": 1, "mode": "expedition", "expedition": {"pack_id": "P"}, "log": [
            {"qtype": "talk", "concept_id": "c1", "verdict": "ok"},
            {"qtype": "fog", "concept_id": "c1", "verdict": "partial"},
            {"qtype": "fog", "concept_id": "c2", "verdict": "wrong"},
            {"qtype": "peer", "concept_id": "c2", "verdict": "ok"},
        ]},
        {"session_id": 2, "mode": "hunt", "concepts": [
            {"concept_id": "c1", "points": [{"success": True}, {"success": False}]}]},
    ]
    db = FakeDB(reports, mastery=[{"pack_id": "P", "concept_id": "c1", "interval_level": 2, "next_due": NOW}],
                lessons=[{"pack_id": "P", "concept_id": "c2", "resolved_at": None},
                         {"pack_id": "P", "concept_id": "c2", "resolved_at": NOW}],
                history=[{"session_id": 1, "pack_id": "P"}, {"session_id": 2, "pack_id": "P"}])
    m = await learner_model(db, "u", NOW)
    by = {c["concept_id"]: c for c in m["concepts"]}
    assert by["c1"]["answered"] == 4 and by["c1"]["rate"] == round(2.5 / 4, 2)
    assert by["c1"]["interval_level"] == 2 and by["c1"]["due"] is True and by["c1"]["level"] == "growing"
    assert by["c2"]["answered"] == 2 and by["c2"]["open_lessons"] == 1 and by["c2"]["next_due"] is None
    sk = {s["qtype"]: s for s in m["skills"]}
    assert [s["qtype"] for s in m["skills"]] == list(SKILLS)
    assert sk["fog"] == {"qtype": "fog", "answered": 2, "rate": 0.25}
    assert sk["talk"]["rate"] == 1.0 and sk["peer"]["rate"] == 1.0
    assert sk["chain"] == {"qtype": "chain", "answered": 0, "rate": None}


@pytest.mark.parametrize("n,first,score", [(250, "wrong", 249), (100, "partial", 99.5)])
async def test_model_counts_full_visit_even_when_log_is_truncated(pack, n, first, score):
    game = ExpeditionGame(pack, "alice")
    game.add_player("alice")
    player = game.players["alice"]
    for i in range(n):
        player.visit.append({"concept_id": "c1", "qtype": "quiz", "level": 1,
                             "verdict": first if i == 0 else "ok", "calibration": 0})
    if n == 100:  # 再講與反問也會把前面的正式作答擠出日誌
        player.talks = [{"after": n, "qtype": q, "concept_id": "c1", "verdict": "wrong"}
                        for _ in range(60) for q in ("retell", "followup")]
    game.remove_player("alice")
    [(_, report)] = game.take_reports()
    assert len(report["log"]) == 200
    assert report["expedition"]["answers"] == n
    model = await learner_model(FakeDB([report]), "alice", NOW)
    [concept] = model["concepts"]
    assert (concept["answered"], concept["rate"]) == (n, round(score / n, 2))
    quiz = next(s for s in model["skills"] if s["qtype"] == "quiz")
    assert (quiz["answered"], quiz["rate"]) == (n, round(score / n, 2))


async def test_model_empty():
    m = await learner_model(FakeDB([]), "u", NOW)
    assert m["concepts"] == [] and all(s["answered"] == 0 for s in m["skills"])


def test_profile_has_learner_model(client, players):  # noqa: F811
    tok = token_for(client, "carol")
    lm = client.get("/me/profile", headers=hdr(tok)).json()["learner_model"]
    assert lm["concepts"] == [] and len(lm["skills"]) == 6
    alice = players("alice")
    w = enter(alice)
    talk(alice, w, VILLAGER, 3, "ok")
    leave(alice)
    lm = client.get("/me/profile", headers=hdr(alice.token)).json()["learner_model"]
    c1 = next(c for c in lm["concepts"] if c["concept_id"] == "c1")
    assert c1["pack_id"] == "test-pack" and c1["answered"] == 1 and c1["rate"] == 1.0
    assert c1["next_due"] is not None
    assert next(s for s in lm["skills"] if s["qtype"] == "talk")["answered"] == 1


async def test_model_reads_answer_summary_written_before_the_versioned_stats():
    """#80 期間的報告沒有 summary_version，但帶整趟的 answer_summary：不可退回截斷的 log。"""
    rep = {"session_id": 1, "ended_at": "2026-12-20T00:00:00+00:00", "mode": "expedition", "expedition": {"pack_id": "p"},
           "log": [{"qtype": "quiz", "concept_id": "c1", "verdict": "ok"}] * 200,
           "answer_summary": {"concepts": {"c1": {"answered": 250, "correct": 225.0}},
                              "skills": {"quiz": {"answered": 250, "correct": 225.0}}}}
    m = await learner_model(FakeDB([rep]), "u", NOW)
    assert (m["concepts"][0]["answered"], m["concepts"][0]["rate"]) == (250, 0.9)
    assert next(x for x in m["skills"] if x["qtype"] == "quiz")["answered"] == 250
    assert not m["legacy_log_capped"]
