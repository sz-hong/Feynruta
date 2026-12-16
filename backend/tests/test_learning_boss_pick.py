"""關主個人化選題（SPEC-EXP-AI §3.4 第一段；AC-EAI-07 的 P1 部分；W4 裁定 5–7、X-8）：純函式。

全隊題型不變，只在相容回合把本人的題換成「命中過去高信心錯誤的新情境」；其他人照原出題順序、題目不重複；
不碰遊戲亂數；原因只綁在本人的鍵下（隊友看不到的整合斷言屬 lab-engine 的 test_lab_boss_cycle.py）。"""
from __future__ import annotations

import random

import pytest

from backend.learning.director import (BOSS_REASON, BossCandidate, DirectorView, SureWrong, boss_suggested_fields,
                                       build_director_view, pick_boss_items)
from backend.learning.events import validate_event
from backend.tests.learning_builders import Visit

PLAYERS = ["jia", "yi", "bing", "ding"]
CANDS = [BossCandidate(0, "p2", "q0", "ctxA"), BossCandidate(1, "p1", "q1", "ctx1"),
         BossCandidate(2, "p2", "q2", "ctxB"), BossCandidate(3, "p1", "q3", "ctx9")]


def jia_view():
    v = Visit("jia", 1)
    v.predicted(5, 1, "wrong", 3, item_id="i1", point_id="p1", context_id="ctx1")
    return build_director_view(v.events, pack_id="pk", concept_id="c1", point_order=["p1", "p2"])


def empty(user):
    return DirectorView("pk", "c1")


def views(**over):
    out = {u: empty(u) for u in PLAYERS}
    out.update(over)
    return out


def test_ac_eai_07_only_jia_gets_a_new_context_and_a_reason():
    got = pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=CANDS)
    assert got["jia"] == (3, BOSS_REASON)               # p1、ctx9（ctx1 已結算過，不是新情境）
    assert {u: got[u] for u in ("yi", "bing", "ding")} == {"yi": (0, None), "bing": (1, None), "ding": (2, None)}
    assert len({s for s, _ in got.values()}) == 4        # 同回合不同題目
    assert [u for u, (_, r) in got.items() if r] == ["jia"]


def test_incompatible_round_keeps_original_order():
    orig = {u: (i, None) for i, u in enumerate(PLAYERS)}
    assert pick_boss_items(views(), players=PLAYERS, concept_id="c1", candidates=CANDS) == orig
    other = pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c2",       # 不同概念的回合
                            candidates=CANDS)
    assert other == orig
    seen_only = [c if c.slot != 3 else BossCandidate(3, "p1", "q3", "ctx1") for c in CANDS]  # 只剩看過的情境
    assert pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=seen_only) == orig
    no_ctx = [c if c.slot != 3 else BossCandidate(3, "p1", "q3", None) for c in CANDS]       # 沒有情境 ID：不判新
    assert pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=no_ctx) == orig


def test_two_compatible_one_candidate_first_player_wins():
    jv = jia_view()
    yv = DirectorView("pk", "c1", sure_wrong=(SureWrong("p1", ("x",), frozenset()),))
    got = pick_boss_items({"jia": empty("jia"), "yi": yv, "bing": jv}, players=["jia", "yi", "bing"],
                          concept_id="c1", candidates=CANDS[:3] + [CANDS[3]])
    # yi（在 bing 之前）先取 p1 的第一個新情境 slot 1；bing 的新情境 slot 3 仍可用
    assert got == {"yi": (1, BOSS_REASON), "bing": (3, BOSS_REASON), "jia": (0, None)}
    only_one = pick_boss_items({"yi": yv, "bing": DirectorView("pk", "c1", sure_wrong=(
        SureWrong("p1", ("y",), frozenset()),))}, players=["yi", "bing"], concept_id="c1",
        candidates=[BossCandidate(0, "p2", "q0", "a"), BossCandidate(1, "p1", "q1", "b")])
    assert only_one == {"yi": (1, BOSS_REASON), "bing": (0, None)}


def test_deterministic_and_rng_untouched():
    rng = random.Random(5)
    st = rng.getstate()
    a = pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=CANDS)
    b = pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=list(reversed(CANDS)))
    assert a == b and rng.getstate() == st


def test_needs_a_candidate_per_player():
    with pytest.raises(ValueError):
        pick_boss_items(views(), players=PLAYERS, concept_id="c1", candidates=CANDS[:3])


def test_boss_suggested_event_fields_are_private_and_valid():
    v = Visit("jia", 1)
    f = boss_suggested_fields(jia_view(), CANDS[3])
    assert f["source"] == "boss" and f["trigger"] == "boss_round" and f["reason_key"] == BOSS_REASON
    assert f["item_id"] == "q3" and f["point_id"] == "p1" and len(f["basis"]) == 1
    validate_event(v.add("suggested", 9, **f))
