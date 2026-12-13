"""島嶼探險：開島時以 AI 產生迷霧講法（specs/expedition.md §12.1、specs/ai.md §1 generate_fog）。"""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from backend.ai.fake import default_output
from backend.game.expedition import ExpeditionGame
from backend.game.expedition.questions import _interleave, boss_round_question, make_question
from backend.packs.loader import load_packs

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def seasons():
    return load_packs(str(ROOT / "content" / "packs"))["jh-science-seasons"]


def new_game(pack, judge="ai"):
    g = ExpeditionGame(pack, "alice", judge=judge, rng=random.Random(7), clock=lambda: 0.0)
    g.add_player("alice")
    return g


def fog_requests(g):
    return [r for r in g.take_ai_requests() if r.kind == "generate_fog"]


def good_result(data):
    return default_output("generate_fog", data)


def test_one_request_per_zone_when_ai_is_on(seasons):
    g = new_game(seasons)
    reqs = fog_requests(g)
    assert [r.data["concept_id"] for r in reqs] == [z.concept_id for z in g.world.zones]
    d = reqs[0].data
    assert d["stage"] == "novice" and d["answer_card"]["points"] and d["misconceptions"]
    assert {"id", "wrong", "correct"} <= set(d["misconceptions"][0])
    assert "alice" not in str(d)                       # 不傳帳號名稱（ai.md §2 第 7 條）


def test_no_request_without_ai(seasons):
    assert not new_game(seasons, judge="manual").take_ai_requests()


def test_unused_misconceptions_are_listed_first(seasons):
    g = new_game(seasons)
    d = fog_requests(g)[0].data
    used = set(d["used"])
    ids = [m["id"] for m in d["misconceptions"]]
    assert ids == sorted(ids, key=lambda i: i in used)


def test_valid_result_is_kept_and_silent(seasons):
    g = new_game(seasons)
    req = fog_requests(g)[0]
    assert g.on_ai_result(req.request_id, good_result(req.data)) == []
    (seg,) = g.ai_fogs[req.data["concept_id"]]
    assert seg.fog_id.startswith("ai-") and sum(s.is_error for s in seg.sentences) == 1
    assert len(seg.reason_choices) == 3


@pytest.mark.parametrize("breaker", [
    lambda r: r["sentences"].append({"text": "第二個錯句", "is_error": True, "misconception": "m1"}),
    lambda r: r["sentences"][-1].update(misconception="m99"),
    lambda r: r["sentences"][0].update(text="很長" * 50),
    lambda r: r["sentences"][1].update(text=r["sentences"][0]["text"]),
    lambda r: r.update(reason_choices=["只有一個"], correct_choice=0),
    lambda r: r.update(correct_choice=5),
    lambda r: r.update(sentences=r["sentences"][:2]),
])
def test_bad_result_is_dropped_silently(seasons, breaker):
    g = new_game(seasons)
    req = fog_requests(g)[0]
    result = good_result(req.data)
    breaker(result)
    assert g.on_ai_result(req.request_id, result) == []           # 不廣播 AI_STATUS，也不讓玩家等
    assert not g.ai_fogs.get(req.data["concept_id"])
    assert req.request_id not in g._ai_open


def test_failure_and_retry_are_silent(seasons):
    g = new_game(seasons)
    req = fog_requests(g)[0]
    assert g.on_ai_retry(req.request_id, 2) == []
    assert g.on_ai_failed(req.request_id) == []
    assert not g.ai_fogs


def test_pack_segment_first_then_ai_segment_on_retry(seasons):
    g = new_game(seasons)
    req = fog_requests(g)[0]
    g.on_ai_result(req.request_id, good_result(req.data))
    cid = req.data["concept_id"]
    ai = g.ai_fogs[cid]
    monster = next(e for e in g.world.encounters.values() if e.kind == "monster" and e.concept_id == cid)
    first, _ = make_question(seasons, "fog", cid, monster.ref, 0, random.Random(1), ai_fogs=ai)
    retry, key = make_question(seasons, "fog", cid, monster.ref, 1, random.Random(1), ai_fogs=ai)
    ai_texts = [s.text for s in ai[0].sentences]
    assert [s["text"] for s in first["sentences"]] != ai_texts              # 第一次：主題包（作者審過）
    assert [s["text"] for s in retry["sentences"]] == ai_texts              # 重試：AI 的新段落
    assert key["wrong_text"] == next(s.text for s in ai[0].sentences if s.is_error)
    assert key["error_id"] == next(s.id for s in ai[0].sentences if s.is_error)


def test_boss_round_can_use_ai_segment(seasons):
    g = new_game(seasons)
    req = fog_requests(g)[0]
    g.on_ai_result(req.request_id, good_result(req.data))
    cid = req.data["concept_id"]
    ai_texts = [s.text for s in g.ai_fogs[cid][0].sentences]
    seen = set()
    for n in range(20):
        q, _ = boss_round_question(seasons, cid, "fog", n, random.Random(n), ai_fogs=g.ai_fogs[cid])
        seen.add(tuple(s["text"] for s in q["sentences"]))
    assert tuple(ai_texts) in seen


def test_interleave():
    assert _interleave(["a", "b", "c"], ["x"]) == ["a", "x", "b", "c"]
    assert _interleave([], ["x", "y"]) == ["x", "y"]
    assert _interleave(["a"], []) == ["a"]
