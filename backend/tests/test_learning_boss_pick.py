"""關主個人化選題（SPEC-EXP-AI §3.4 第一段；AC-EAI-07 的 P1 部分；W4 裁定 5–7、X-8）：純函式。

全隊題型不變，只在相容回合把本人的題換成「命中過去高信心錯誤的新情境」；其他人照原出題順序、題目不重複；
不碰遊戲亂數；原因只綁在本人的鍵下（隊友看不到的整合斷言屬 lab-engine 的 test_lab_boss_cycle.py）。"""
from __future__ import annotations

import random

import pytest

from backend.learning.director import (BOSS_REASON, BOSS_REASON_ITEM, REASON_TEMPLATES, BossCandidate, DirectorView,
                                       SureWrong, boss_suggested_fields, build_director_view, pick_boss_items)
from backend.learning.metrics import personal_metrics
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
    # W4-SEC-8：沒有新情境（看過的情境、或沒有情境 ID 不判新）時不再退回原順序，改走第二級「沒結算過的題」；
    # 連題都結算過才是原出題順序。
    seen_only = [c if c.slot != 3 else BossCandidate(3, "p1", "q3", "ctx1") for c in CANDS]  # 只剩看過的情境
    tier2 = pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=seen_only)
    assert tier2["jia"] == (1, BOSS_REASON_ITEM)
    no_ctx = [c if c.slot != 3 else BossCandidate(3, "p1", "q3", None) for c in CANDS]       # 沒有情境 ID：不判新
    assert pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=no_ctx) == tier2
    all_seen = [c if c.point_id != "p1" else BossCandidate(c.slot, "p1", "i1", c.context_id and "ctx1")
                for c in CANDS]                                                              # 情境與題都結算過
    assert pick_boss_items(views(jia=jia_view()), players=PLAYERS, concept_id="c1", candidates=all_seen) == orig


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


# ---------------------------------------------------------------- 第二級：同一重點、本人沒結算過的題（W4-SEC-8，W5v）

def sw_view(pid="p1", contexts=(), items=()):
    return DirectorView("pk", "c1", sure_wrong=(SureWrong(pid, ("x",), frozenset(contexts), frozenset(items)),))


NO_CTX = [BossCandidate(0, "p2", "q0", None), BossCandidate(1, "p1", "i1", None),
          BossCandidate(2, "p1", "q2", None), BossCandidate(3, "p2", "q3", None)]


def test_tier2_new_item_on_the_same_point_when_there_is_no_new_context():
    got = pick_boss_items(views(jia=sw_view(items={"i1"})), players=PLAYERS, concept_id="c1", candidates=NO_CTX)
    assert got["jia"] == (2, BOSS_REASON_ITEM)          # i1 已結算過；q2 是新題
    assert {u: got[u] for u in ("yi", "bing", "ding")} == {"yi": (0, None), "bing": (1, None), "ding": (3, None)}
    assert len({s for s, _ in got.values()}) == 4


def test_tier2_also_for_a_single_player_and_with_seen_context():
    solo = pick_boss_items({"jia": sw_view(contexts={"ctx1"}, items={"i1"})}, players=["jia"], concept_id="c1",
                           candidates=[BossCandidate(0, "p2", "q0", None), BossCandidate(1, "p1", "q1", "ctx1")])
    assert solo == {"jia": (1, BOSS_REASON_ITEM)}        # 情境看過、題沒看過 → 第二級，不稱新情境


def test_no_unseen_item_keeps_original_order():
    v = sw_view(items={"i1", "q2"})
    orig = {u: (i, None) for i, u in enumerate(PLAYERS)}
    assert pick_boss_items(views(jia=v), players=PLAYERS, concept_id="c1", candidates=NO_CTX) == orig


def test_tier1_is_preferred_for_the_same_player():
    cands = [BossCandidate(0, "p1", "q0", None), BossCandidate(1, "p1", "q1", "ctx7")]
    got = pick_boss_items({"jia": sw_view(contexts={"ctx1"})}, players=["jia", "yi"], concept_id="c1",
                          candidates=cands + [BossCandidate(2, "p2", "q2", None)])
    assert got == {"jia": (1, BOSS_REASON), "yi": (0, None)}


def test_fairness_all_tier1_picks_before_any_tier2():
    """甲排在前面但只有第二級可用；乙有第一級。唯一的 p1 候選先給乙的第一級。"""
    one = [BossCandidate(0, "p2", "q0", None), BossCandidate(1, "p1", "q1", "ctxN")]
    got = pick_boss_items({"jia": sw_view(contexts={"ctxN"}), "yi": sw_view()}, players=["jia", "yi"],
                          concept_id="c1", candidates=one)
    assert got == {"jia": (0, None), "yi": (1, BOSS_REASON)}
    two = one + [BossCandidate(2, "p1", "q2", None)]
    got = pick_boss_items({"jia": sw_view(contexts={"ctxN"}), "yi": sw_view()}, players=["jia", "yi"],
                          concept_id="c1", candidates=two)
    assert got == {"jia": (2, BOSS_REASON_ITEM), "yi": (1, BOSS_REASON)}
    tier2_pair = [BossCandidate(0, "p2", "q0", None), BossCandidate(1, "p2", "q1", None),
                  BossCandidate(2, "p1", "q2", None)]
    got = pick_boss_items({"jia": sw_view(), "yi": sw_view()}, players=["yi", "jia"], concept_id="c1",
                          candidates=tier2_pair)
    assert got == {"yi": (2, BOSS_REASON_ITEM), "jia": (0, None)}  # 同級依 players 順序


def test_extra_candidates_are_only_for_personalised_picks():
    base = [BossCandidate(0, "p2", "q0", None), BossCandidate(1, "p2", "q1", None)]
    extra = [BossCandidate(2, "p1", "q2", None), BossCandidate(3, "p2", "q3", None)]
    assert pick_boss_items({}, players=["jia", "yi"], concept_id="c1", candidates=base + extra) == \
        {"jia": (0, None), "yi": (1, None)}               # 沒人個人化：額外候選不用
    got = pick_boss_items({"yi": sw_view()}, players=["jia", "yi"], concept_id="c1", candidates=extra + base)
    assert got == {"jia": (0, None), "yi": (2, BOSS_REASON_ITEM)}
    got = pick_boss_items({"jia": sw_view(), "yi": sw_view()}, players=["jia", "yi"], concept_id="c1",
                          candidates=base + extra)
    assert got == {"jia": (2, BOSS_REASON_ITEM), "yi": (0, None)}   # 只有一題 p1：第二人照原 slot
    with pytest.raises(ValueError):                       # 原 slot 仍須每人一題
        pick_boss_items({}, players=["jia", "yi", "bing"], concept_id="c1", candidates=[base[0]] + extra)


def test_tier2_deterministic_order_independent():
    a = pick_boss_items(views(jia=sw_view(items={"i1"})), players=PLAYERS, concept_id="c1", candidates=NO_CTX)
    b = pick_boss_items(views(jia=sw_view(items={"i1"})), players=PLAYERS, concept_id="c1",
                        candidates=list(reversed(NO_CTX)))
    assert a == b


def test_suggested_fields_record_the_reason_actually_used():
    v = sw_view(contexts={"ctx1"}, items={"i1"})
    assert boss_suggested_fields(v, BossCandidate(2, "p1", "q2", None))["reason_key"] == BOSS_REASON_ITEM
    assert boss_suggested_fields(v, BossCandidate(2, "p1", "q2", "ctx1"))["reason_key"] == BOSS_REASON_ITEM
    assert boss_suggested_fields(v, BossCandidate(2, "p1", "q2", "ctx5"))["reason_key"] == BOSS_REASON
    f = boss_suggested_fields(v, BossCandidate(2, "p1", "q2", "ctx5"), reason=BOSS_REASON_ITEM)
    assert f["reason_key"] == BOSS_REASON_ITEM            # 呼叫端給的 pick 原因優先
    validate_event(Visit("jia", 1).add("suggested", 9, **f))


def test_tier2_template_text_does_not_claim_a_new_context():
    assert REASON_TEMPLATES[BOSS_REASON_ITEM] == "這一回合換一題新的，再檢查一次你上次很有把握的那個想法。"
    assert BOSS_REASON_ITEM == "boss.sure_wrong_new_item" and "情境" not in REASON_TEMPLATES[BOSS_REASON_ITEM]


def test_tier2_boss_answer_is_not_transfer_and_changes_no_denominator():
    """第二級換到的題照一般規則評量：關主題沒有情境（以題號代 context_id，boss_modes），也沒有變式種類，
    不是遷移；suggested 不評量，任何分母都不變。"""
    v = Visit("jia", 1)
    v.predicted(5, 1, "wrong", 3, item_id="i1", point_id="p1", context_id="ctx1")
    base = list(v.events)
    sug = v.add("suggested", 9, **boss_suggested_fields(build_director_view(base, pack_id="pk", concept_id="c1",
                                                                            point_order=["p1"]),
                                                        BossCandidate(0, "p1", "i2", None), reason=BOSS_REASON_ITEM))
    ans = v.answered(12, 2, "ok", 3, item_id="i2", point_id="p1", context_id="i2", qtype="talk")
    items = {"i1": {}, "i2": {}}
    with_sug = personal_metrics(base + [sug, ans], items)
    without = personal_metrics(base + [ans], items)
    assert with_sug == without
    assert with_sug["transfer"]["den"] == 0 and with_sug["transfer"]["assisted"] == 0
