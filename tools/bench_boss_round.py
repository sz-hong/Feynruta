"""W6-P1 micro-benchmark: engine CPU per boss round (4 players) spent on the restart snapshot.

Runs one exp_ai boss battle the way the Hub drives it: every dispatch (each answer and each EXP_MOVE from players
around the boss) is followed by the Hub's boss check. Per dispatch, `boss_active` is read when the game has it, then
`boss_dirty` once; every dirty battle is snapshotted and serialised the way the store would write it (v1: the whole
snapshot as JSON; v2: `state` as JSON, plus the `static` string only when `static_rev` changed). Finally the Hub
clears the dirty set.

Reported per round: microseconds of boss work (check + snapshot + serialisation) and of the whole dispatch loop.
Pure CPU, FakeAI-free (quiz rounds), fixed seeds. Works on the code before and after W6-P1.

    python tools/bench_boss_round.py [--rounds 400] [--moves 20] [--qtype quiz]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backend.game.expedition.coop as coop_mod
from backend.tests.test_lab_kit import Box
from shared.protocol import ExpAnswerPayload, ExpMovePayload

BOSS = "z2-boss"
NAMES = ("amy", "ben", "cal", "dee")


def _battle(seed: int):
    b = Box(NAMES, seed=seed)
    b.g.exp_ai = 1
    for u in NAMES:
        b.p(u).current = None
    b.g.opened |= {"z0-boss", "z1-boss"}
    b.deliver(b.g._battle_start(b.g.world.encounters[BOSS], list(NAMES), None))
    bt = b.g.battles[BOSS]
    bt["hp"] = bt["hp_max"] = 10 ** 6                    # never won: every round is a plain settled round
    coop_mod.BOSS_MAX_ROUNDS = 10 ** 6
    return b, bt


class Store:
    """What the Hub would write: bytes per transition and static writes."""

    def __init__(self):
        self.bytes = 0
        self.writes = 0
        self.static_writes = 0
        self.static_rev = {}

    def put(self, snap: dict) -> None:
        self.writes += 1
        if snap.get("v") == 2 and not snap.get("over"):
            self.bytes += len(json.dumps(snap["state"], ensure_ascii=False))
            if self.static_rev.get(snap["encounter_id"]) != snap["static_rev"]:
                self.static_rev[snap["encounter_id"]] = snap["static_rev"]
                self.static_writes += 1
                self.bytes += len(snap["static"])
        else:
            self.bytes += len(json.dumps(snap, ensure_ascii=False))


def _hub_check(g, store: Store) -> float:
    t = time.perf_counter()
    if getattr(g, "boss_active", True):
        dirty = sorted(g.boss_dirty)
        for eid in dirty:
            store.put(g.boss_snapshot(eid))
        g.boss_dirty.difference_update(dirty)
    return time.perf_counter() - t


def run(rounds: int, moves: int, qtype: str, seed: int = 3) -> dict:
    coop_mod.boss_round_type = lambda pack, cids, r, last, rng, exclude=None: (cids[0], qtype)
    b, bt = _battle(seed)
    g = b.g
    store = Store()
    _hub_check(g, store)
    boss_us, total_us = [], []
    for _ in range(rounds):
        boss = 0.0
        t0 = time.perf_counter()
        for i in range(moves):                           # players walking around (not in the battle: nobody is)
            u = NAMES[i % len(NAMES)]
            g.handle(u, "EXP_MOVE", ExpMovePayload(x=0.0, z=0.0, heading=0.0))
            boss += _hub_check(g, store)
        for u in NAMES:
            cur = g.players[u].current
            res = g.handle(u, "EXP_ANSWER", ExpAnswerPayload(encounter_id=BOSS, level=1, answer=cur["key"]["answer"]))
            if not isinstance(res, tuple):
                b.run(res)
            boss += _hub_check(g, store)
        total_us.append((time.perf_counter() - t0) * 1e6)
        boss_us.append(boss * 1e6)
    assert not bt["over"]
    return {"rounds": rounds, "boss_us_p50": statistics.median(boss_us), "boss_us_mean": statistics.fmean(boss_us),
            "dispatch_us_p50": statistics.median(total_us), "bytes_per_round": store.bytes / rounds,
            "writes_per_round": store.writes / rounds, "static_writes_per_round": store.static_writes / rounds}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=400)
    ap.add_argument("--moves", type=int, default=20)
    ap.add_argument("--qtype", default="quiz")
    a = ap.parse_args()
    run(20, a.moves, a.qtype)                            # warm-up
    r = run(a.rounds, a.moves, a.qtype)
    print(json.dumps({k: round(v, 1) if isinstance(v, float) else v for k, v in r.items()}))


if __name__ == "__main__":
    main()
