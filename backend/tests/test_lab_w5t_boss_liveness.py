"""W5t：關主戰不會卡住（SPEC-EXP-SYNC §9.4；不變式見 backend/tests/boss_liveness.py）。

套件裡跑一小組固定 seed；開發時用 BOSS_FUZZ_SEEDS=起-迄 跑上千個（scratchpad 腳本）。"""
from __future__ import annotations

import os

import pytest

from backend.tests.boss_liveness import BOSS, BossFuzz, _answer, fuzz_one

_RANGE = os.environ.get("BOSS_FUZZ_SEEDS")
SEEDS = list(range(*map(int, _RANGE.split("-")))) if _RANGE else list(range(24))


@pytest.mark.parametrize("seed", SEEDS)
async def test_ac_w5t_a0_boss_battle_always_progresses(tmp_path, monkeypatch, seed):
    run = await fuzz_one(tmp_path, seed, monkeypatch)
    assert "ended" in run.covered


@pytest.mark.parametrize("seed", range(16))
async def test_ac_w5t_a2_server_waits_at_most_four_talk_rounds(tmp_path, monkeypatch, seed):
    """§9.4 上限：其他回合都立即作答、每個「講」回合都沒人選，Server 自己等的時間
    ≤ 4 ×（boss_mode_ready_grace_s + boss_mode_timeout_s）；「講」不連續、最多 4 回合。"""
    f = BossFuzz(tmp_path, seed, monkeypatch)
    f.run.n, f.ai, f.all_talk = 2 + seed % 3, "off", False
    f.flags["boss_phases"] = seed % 2 == 0
    await f.setup()
    try:
        t0 = f.clock()
        while f.active and f.clock() - t0 < 1000:
            f.check()
            for u in f.waiting():
                m = f.mode_of(u)
                cur = f.g.players[u].current
                if m is None or m["state"] in ("free", "compose"):
                    r = await f.send(u, "EXP_ANSWER", {"encounter_id": BOSS, "level": 1,
                                                       "answer": _answer(cur, correct=False)})
                    assert r["type"] == "RESULT", r
            if f.active and all((f.mode_of(u) or {}).get("state") == "offered" for u in f.waiting()):
                await f.clock.advance(0.5)
            else:
                await f.settle()
        assert not f.active
        per = f.cfg["boss_mode_ready_grace_s"] + f.cfg["boss_mode_timeout_s"]
        rounds = sorted(f.talk_rounds)
        assert len(rounds) <= 4 and all(b - a > 1 for a, b in zip(rounds, rounds[1:])), rounds
        assert f.clock() - t0 <= len(rounds) * (per + 0.5) + 1e-6, (f.clock() - t0, rounds, per)
    finally:
        await f.close()
