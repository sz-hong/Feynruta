"""島嶼探險的收尾（specs/expedition.md §9、§13；E5）：航海日誌、錯題不重複、獎章對應、完整打一座島。"""
from __future__ import annotations

from backend.learning.badges import evaluate
from backend.learning.review import lesson_candidates
from backend.tests.test_expedition import new_game, play, right_answer, seasons, send, goto  # noqa: F401  (fixture)
from backend.tests.test_expedition_peer import ask_both, pair, start


# ---------------------------------------------------------------------- 航海日誌（EXP_LOG）


def test_log_request_returns_questions_mistakes_and_progress(seasons):  # noqa: F811
    g = new_game(seasons)
    play(g, "alice", "z0-flower-0", level=1)
    play(g, "alice", "z0-villager-0", level=3, correct=False)
    data, out = send(g, "alice", "EXP_LOG", {})
    assert out == []
    assert [e["encounter_id"] for e in data["log"]] == ["z0-flower-0", "z0-villager-0"]
    e = data["log"][-1]
    assert e["verdict"] == "wrong" and e["level"] == 3 and e["answer"] and e["correction"] and "source" in e
    assert [m["point_id"] for m in data["mistakes"]] == [e["point_id"]]
    assert data["exploration"]["done"] == 1 and data["level"] == 1 and data["cleared"] is False and data["stars"] is None
    assert data["visit"] == {"answers": 2, "lights": data["lights"]}


# ---------------------------------------------------------------------- 錯題不重複


def test_same_point_wrong_twice_is_one_mistake(seasons):  # noqa: F811
    g = new_game(seasons)
    play(g, "alice", "z0-villager-0", level=2, correct=False)
    play(g, "alice", "z0-villager-0", level=3, correct=False)
    p = g.players["alice"]
    open_m = [m for m in p.mistakes if not m["repaired"]]
    assert len(open_m) == 1 and open_m[0]["level"] == 3                  # 保留最新的一次


def test_lesson_candidates_dedupe_per_point():
    report = {"concepts": [{"concept_id": "c1", "points": [
        {"point_id": "p1", "bet": 2, "success": False, "wrong_text": "第一次"},
        {"point_id": "p1", "bet": 3, "success": False, "wrong_text": "第二次"},
        {"point_id": "p2", "bet": 1, "success": False, "wrong_text": "押 1 不進錯題本"},
    ]}]}
    assert [(c["point_id"], c["quote"]) for c in lesson_candidates(report)] == [("p1", "第二次")]


# ---------------------------------------------------------------------- 獎章對應（§13）


def test_deep_question_counts_for_the_asker(seasons):  # noqa: F811
    g = pair(seasons)
    pid = start(g)
    ask_both(g, pid, card_a="why", card_b="explain")
    for u in ("alice", "bob"):
        send(g, u, "EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": "答案"})
    send(g, "alice", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})      # alice 問「為什麼」，bob 答對
    send(g, "bob", "EXP_PEER_GRADE", {"peer_id": pid, "verdict": "ok"})        # bob 問「說明」：不算深掘
    assert g.players["alice"].counts.get("deep_questions") == 1
    assert "deep_questions" not in g.players["bob"].counts


def fight(g, user, boss):
    goto(g, user, boss)
    send(g, user, "EXP_INTERACT", {"encounter_id": boss})
    p = g.players[user]
    while p.current is not None:
        cur = p.current
        data, _ = send(g, user, "EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": right_answer(cur)})
        if "check" in data:
            send(g, user, "EXP_SELF_MARK", {"encounter_id": boss, "verdict": "ok"})


def test_full_island_playthrough_clears_with_three_stars_and_badges(seasons):  # noqa: F811
    """完整打一座島（E5 驗收）：每一區把事件做完、打倒關主，最後打倒守塔者；押得準就三星通關。"""
    g = new_game(seasons)
    p = g.players["alice"]
    answers = 0
    for z in g.world.zones:
        for e in g.world.zone_encounters(z.index):
            if e.kind != "scholar":
                play(g, "alice", e.encounter_id, level=3)
                answers += 1
        fight(g, "alice", f"z{z.index}-boss")
        assert f"z{z.index}-boss" in p.bosses
    fight(g, "alice", "summit-boss")
    assert p.cleared and p.counts["stars"] == 3
    ex = g.exploration(p)
    assert ex["done"] == ex["total"] and answers == ex["total"]
    assert p.level >= 4 and not [m for m in p.mistakes if not m["repaired"]]
    g.remove_player("alice")
    (user, report), = g.take_reports()
    assert report["stars"] == 3 and report["expedition"]["cleared"]
    assert len(report["log"]) == len(report["calibration"]) and report["log"][0]["prompt"]
    # 學習紀錄的計數 → 獎章（同 learning.service.user_stats 的加總方式）
    stats = {"calibration": report["calibration"], "flags": report["flags"],
             "three_star_sessions": int(report["stars"] == 3), **report["counts"]}
    got = evaluate(stats)
    assert got.get("all_lit") == "single"                                 # 全島通明：三星通關一座島
    assert report["counts"]["points_first_ok"] >= 1                     # 閉卷建築師：村民一次答對
    assert report["counts"]["flag_hits"] >= 1                           # 鷹眼：一次就驅散怪物
    assert report["counts"]["chain_ok"] >= 1                             # 因果大師：遺跡一次就修好
    assert all(report["flags"])                                         # 插旗準確：關主戰押 3 全對


def test_log_shows_readable_answers_for_closed_questions(seasons):  # noqa: F811
    g = new_game(seasons)
    for eid in ("z0-flower-0", "z0-monster-0", "z0-cliff-0"):
        play(g, "alice", eid, level=1)
    log = {e["encounter_id"]: e for e in send(g, "alice", "EXP_LOG", {})[0]["log"]}
    assert log["z0-flower-0"]["answer"] in ("對", "錯")                  # 選項文字，不是索引
    assert "原因" in log["z0-monster-0"]["answer"] and "sentence_id" not in log["z0-monster-0"]["answer"]
    assert " → " in log["z0-cliff-0"]["answer"] and "c0" not in log["z0-cliff-0"]["answer"].split(" → ")


# ---------------------------------------------------------------------- 遺跡（內部代號 cliff）


def test_repairing_a_ruin_raises_max_hp(seasons):  # noqa: F811
    """修好遺跡（因果鏈排對）：體力上限 +1，新的一格直接補滿；排錯不給（§4）。"""
    g = new_game(seasons)
    p = g.players["alice"]
    p.hp = 6
    res = play(g, "alice", "z0-cliff-0", level=1, correct=False)
    assert res["reward"] is None and p.hp_max == 10
    res = play(g, "alice", "z0-cliff-0", level=1)
    assert res["completed"] and res["reward"] == {"hp_max": 1}
    assert p.hp_max == 11 and p.hp == 7
    assert g._state(p)["hp_max"] == 11


def test_ruin_bonus_survives_save_and_load(seasons):  # noqa: F811
    from backend.game.expedition.game import Player
    g = new_game(seasons)
    play(g, "alice", "z0-cliff-0", level=1)
    loaded = Player.load("alice", g.players["alice"].save())
    assert loaded.hp_max == 11
