"""依文獻補上的設計（docs/literature-review.md）：
信心計分照實回報才划算（Gardner-Medwin, 2006）、互問的比較與如果卡（King, 1992；Graesser & Person, 1994）、
全島共同燈火（Slavin, 1996）、說明性回饋（Hattie & Timperley, 2007）。"""
from __future__ import annotations

import pytest

from backend.game.expedition.game import (
    LIGHTS_OK, LIGHTS_PARTIAL, LIGHTS_WRONG, SHARED_GOALS, Player, level_for, lights_delta,
)
from backend.tests.test_expedition import new_game, play, seasons, send  # noqa: F401  (fixture)
from backend.tests.test_expedition_peer import ask_both, pair, start


def shared_msgs(out):
    return [o.message["payload"] for o in out if o.message["type"] == "EXP_SHARED"]


# ---------------------------------------------------------------------- 信心計分（§5）

def expected(level: int, p: float) -> float:
    return p * LIGHTS_OK[level] - (1 - p) * LIGHTS_WRONG[level]


@pytest.mark.parametrize("p,best", [(0.3, 1), (0.45, 1), (0.6, 2), (0.75, 3), (0.95, 3)])
def test_honest_confidence_has_the_highest_expected_lights(p, best):
    assert max((1, 2, 3), key=lambda lv: expected(lv, p)) == best      # 門檻 50% 與 67%


def test_always_three_no_longer_dominates():
    assert expected(3, 0.4) < expected(1, 0.4)                          # 沒把握還選 3，期望燈火是負的
    assert lights_delta(3, "wrong") == -3 and lights_delta(1, "wrong") == 0 and lights_delta(2, "partial") == LIGHTS_PARTIAL[2]


def test_lights_never_go_below_zero_and_level_never_drops(seasons):  # noqa: F811
    g = new_game(seasons)
    p = g.players["alice"]
    p.lights = p.peak = 11                       # Lv2
    assert p.level == 2
    res = play(g, "alice", "z0-monster-0", level=3, correct=False)
    assert res["lights"] == -3 and p.lights == 8 and p.level == 2      # 不會降級
    p.lights = 1
    res = play(g, "alice", "z0-monster-0", level=3, correct=False)
    assert res["lights"] == -1 and p.lights == 0                        # 最低到 0
    assert g._visit_report(p)["xp"] == 0                                # 學習紀錄的分數也最低為 0
    assert p.save()["peak"] == 11 and Player.load("alice", p.save()).level == 2


def test_level_needs_a_new_peak(seasons):  # noqa: F811
    g = new_game(seasons)
    p = g.players["alice"]
    p.lights, p.peak = 7, 9
    res = play(g, "alice", "z0-flower-0", level=2)
    assert p.lights == 9 and "level_up" not in res                      # 回到 9，還沒超過最高的 9
    res = play(g, "alice", "z0-flower-1", level=1)
    assert p.lights == 10 and res["level_up"] == level_for(10)


def test_charm_cancels_both_hp_and_lights_loss(seasons):  # noqa: F811
    g = new_game(seasons)
    p = g.players["alice"]
    p.lights, p.items["charm"] = 10, 1
    from backend.tests.test_expedition import goto, wrong_answer
    goto(g, "alice", "z0-monster-0")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-monster-0"})
    data, _ = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-monster-0", "level": 3,
                                              "answer": wrong_answer(p.current), "use_charm": True})
    r = data["result"]
    assert r["charm_used"] and r["lights"] == 0 and r["hp_loss"] == 0 and p.lights == 10


def test_old_save_without_peak_keeps_its_level():
    p = Player.load("alice", {"lights": 30})
    assert p.peak == 30 and p.level == level_for(30)


# ---------------------------------------------------------------------- 互問的問題卡（§7）

def run_peer(g, card_a, card_b, verdict="ok"):
    pid = start(g)
    ask_both(g, pid, card_a, card_b)
    send(g, "alice", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "因為地軸傾斜。"})
    send(g, "bob", "EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "因為地軸傾斜。"})
    send(g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": verdict})
    send(g, "bob", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": verdict})
    return g.peers[pid]


@pytest.mark.parametrize("card,bonus", [("whatif", 2), ("why", 2), ("compare", 1), ("example", 1), ("explain", 1)])
def test_deep_cards_get_the_extra_light(seasons, card, bonus):  # noqa: F811
    g = pair(seasons)
    s = run_peer(g, card, "explain")
    assert s["bonus"]["alice"] == bonus
    assert g.players["alice"].counts.get("deep_questions", 0) == (1 if bonus == 2 else 0)


def test_wrong_peer_answer_also_costs_lights(seasons):  # noqa: F811
    g = pair(seasons)
    g.players["alice"].lights = g.players["bob"].lights = 10
    s = run_peer(g, "explain", "explain", verdict="wrong")
    assert s["res"]["alice"]["lights"] == -1 and s["res"]["bob"]["lights"] == -1


# ---------------------------------------------------------------------- 全島共同燈火（§7.1）

def test_world_carries_the_shared_goal(seasons):  # noqa: F811
    g = new_game(seasons)
    w = g._welcome("alice")[0].message["payload"]
    assert w["shared"] == {"total": 0, "goals": list(SHARED_GOALS), "reached": 0, "next": SHARED_GOALS[0]}


def test_everyones_lights_add_up_and_milestones_reward_everyone_online(seasons):  # noqa: F811
    g = new_game(seasons, users=("alice", "bob", "carol"))
    g.disconnected.add("carol")
    g.shared_total = SHARED_GOALS[0] - 2
    goto_out = play(g, "bob", "z0-flower-0", level=1)              # +1：還沒到
    assert g.shared_total == SHARED_GOALS[0] - 1 and goto_out["lights"] == 1
    from backend.tests.test_expedition import goto, right_answer
    goto(g, "alice", "z0-flower-1")
    send(g, "alice", "EXP_INTERACT", {"encounter_id": "z0-flower-1"})
    _, out = send(g, "alice", "EXP_ANSWER", {"encounter_id": "z0-flower-1", "level": 3,
                                             "answer": right_answer(g.players["alice"].current)})
    m = shared_msgs(out)[-1]
    assert m["milestone"] == SHARED_GOALS[0] and m["reached"] == 1 and m["next"] == SHARED_GOALS[1]
    assert m["reward"] == {"item": "hint"}
    assert g.players["alice"].items["hint"] == 1 and g.players["bob"].items["hint"] == 1
    assert g.players["carol"].items["hint"] == 0                     # 離線的人沒有


def test_losing_lights_does_not_lower_the_shared_total(seasons):  # noqa: F811
    g = new_game(seasons)
    g.players["alice"].lights = 10
    g.shared_total = 5
    play(g, "alice", "z0-monster-0", level=3, correct=False)
    assert g.shared_total == 5


def test_peer_lights_count_for_the_shared_goal(seasons):  # noqa: F811
    g = pair(seasons)
    run_peer(g, "why", "explain")
    # 答題者各 +2（信心 2 答對），出題者 alice +2、bob +1
    assert g.shared_total == 2 + 2 + 2 + 1


# ---------------------------------------------------------------------- 說明性回饋（§9）

def test_feedback_explains_confidence_per_concept(seasons):  # noqa: F811
    g = new_game(seasons)
    title = seasons.concepts[0].title
    play(g, "alice", "z0-monster-0", level=3, correct=False)
    fb = g.feedback(g.players["alice"])
    assert fb[0].startswith(title) and "信心 3 卻答錯" in fb[0]
    assert any("校準平均" in s for s in fb)
    assert any("老學者" in s for s in fb)                               # 押 3 答錯進了錯題本
    data, _ = send(g, "alice", "EXP_LOG", {})
    assert data["feedback"] == fb
    assert g._visit_report(g.players["alice"])["expedition"]["feedback"] == fb


def test_feedback_praises_well_calibrated_and_encourages_underconfident(seasons):  # noqa: F811
    g = new_game(seasons)
    play(g, "alice", "z0-flower-0", level=3)
    play(g, "alice", "z0-flower-1", level=3)
    assert "全部答對" in g.feedback(g.players["alice"])[0]
    g2 = new_game(seasons)
    play(g2, "alice", "z0-flower-0", level=1)
    play(g2, "alice", "z0-flower-1", level=1)
    assert "懂的比自己以為的多" in g2.feedback(g2.players["alice"])[0]
    assert all("你很聰明" not in s for s in g2.feedback(g2.players["alice"]))
