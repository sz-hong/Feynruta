"""G08 §B、§G.3：關主選題階段（旗標 `boss_phases`；docs/plans/w5-g08-contract.md、docs/plans/w5-g08-lab.md §2）。

quiz/talk → fog → scenario/chain 循環；同回合全隊同階段同題型；缺題跳階段；不連續同型；
沒有合法輪替 → 停止抽題、記 boss_material_shortage、以撤退結束（不無限重抽）。旗標關照舊。
"""
from __future__ import annotations

import random

import pytest

import backend.game.expedition.boss_phases as bp
from backend.game.expedition.coop import BOSS_MAX_ROUNDS
from backend.tests.test_lab_kit import Box

BOSS = "z2-boss"
PHASE = {"quiz": 0, "talk": 0, "fog": 1, "scenario": 2, "chain": 2}


def _box(users=("amy", "ben"), flag=True, seed=3):
    b = Box(users, seed=seed)
    b.g.flags["boss_phases"] = flag
    return b


def _start(b, boss=BOSS):
    enc = b.g.world.encounters[boss]
    users = list(b.g.players)
    for u in users:
        b.p(u).current = None
    b.deliver(b.g._battle_start(enc, users, None))
    return b.g.battles.get(boss)


def _types(b, battle, rounds):
    """每回合全隊的題型；以「全員未作答」結算推進（不扣血），直到結束或 rounds 回合。"""
    seq = []
    for _ in range(rounds):
        if battle["over"]:
            break
        qt = {b.p(u).current["qtype"] for u in battle["alive"]}
        assert len(qt) == 1, f"team split across types: {qt}"
        seq.append(qt.pop())
        b.deliver(b.g._battle_resolve(battle))
    return seq


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_g3_phases_cycle_recall_contradiction_application_same_type_for_whole_team(n):
    """G.3：1–4 人；回合依提取 → 矛盾 → 應用循環，全隊同題型，不連續同型。"""
    users = ("amy", "ben", "cat", "dan")[:n]
    b = _box(users)
    battle = _start(b)
    seq = _types(b, battle, BOSS_MAX_ROUNDS)
    assert len(seq) == BOSS_MAX_ROUNDS
    assert [PHASE[t] for t in seq] == [i % 3 for i in range(len(seq))]
    assert all(a != c for a, c in zip(seq, seq[1:]))


def _only(monkeypatch, *types):
    """概念只剩這些題型（不改共用的主題包物件）。"""
    real = bp.boss_types_available
    monkeypatch.setattr(bp, "boss_types_available",
                        lambda *a, **k: [t for t in real(*a, **k) if t in types])


def test_g3_missing_phase_is_skipped(monkeypatch):
    """沒有迷霧段落的概念：提取 → 應用 → 提取……（跳過矛盾），仍不連續同型。"""
    b = _box()
    _only(monkeypatch, "quiz", "talk", "scenario", "chain")
    seq = _types(b, _start(b), 6)
    assert "fog" not in seq and [PHASE[t] for t in seq] == [0, 2, 0, 2, 0, 2]


def test_g3_no_legal_rotation_stops_records_shortage_and_ends_as_retreat(monkeypatch):
    """只有一種題型可用：第 2 回合沒有合法輪替 → 不重抽、記 shortage、撤退；不拋例外。"""
    b = _box()
    _only(monkeypatch, "quiz")
    battle = _start(b)
    assert b.p("amy").current["qtype"] == "quiz"
    b.clear_sent()
    b.deliver(b.g._battle_resolve(battle))
    assert battle["over"] and BOSS not in b.g.battles and battle.get("shortage")
    assert b.g.material_shortages == [{"encounter_id": BOSS, "round": 1, "concept_id": battle["concept_ids"][0],
                                       "last_type": "quiz"}]
    for u in ("amy", "ben"):
        assert b.p(u).current is None
        last = [m["payload"] for m in b.got(u, "EXP_BATTLE")][-1]
        assert last["battle"].get("retreat") is True and "next_question" not in last
    assert BOSS not in b.g.opened


def test_g3_shortage_on_the_first_round_ends_at_once(monkeypatch):
    b = _box()
    _only(monkeypatch)
    battle = _start(b)
    assert battle is None and BOSS not in b.g.busy
    assert all(b.p(u).current is None for u in ("amy", "ben"))
    assert b.g.material_shortages[0]["round"] == 0


def test_g3_flag_off_keeps_the_original_rotation_and_rng():
    """旗標關：完全走 boss_round_type（題型與亂數序列都和改版前相同）。"""
    a, c = _box(flag=False), _box(flag=False)
    c.g.flags.pop("boss_phases")
    sa, sc = _types(a, _start(a), 8), _types(c, _start(c), 8)
    assert sa == sc and a.g.rng.random() == c.g.rng.random()
    assert not getattr(a.g, "material_shortages", [])


def test_g3_pick_phase_type_unit():
    rng = random.Random(0)
    assert bp.pick_phase_type(["quiz", "fog", "chain"], last_type=None, last_phase=None, rng=rng) == ("quiz", 0)
    assert bp.pick_phase_type(["quiz", "fog", "chain"], last_type="quiz", last_phase=0, rng=rng) == ("fog", 1)
    assert bp.pick_phase_type(["quiz", "chain"], last_type="quiz", last_phase=0, rng=rng) == ("chain", 2)
    assert bp.pick_phase_type(["quiz", "talk"], last_type="quiz", last_phase=0, rng=rng) == ("talk", 0)
    assert bp.pick_phase_type(["quiz"], last_type="quiz", last_phase=0, rng=rng) is None
    assert bp.pick_phase_type([], last_type=None, last_phase=None, rng=rng) is None
