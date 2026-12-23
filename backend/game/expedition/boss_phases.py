"""G08 §B、§G.3：關主選題階段（旗標 `boss_phases`；docs/plans/w5-g08-lab.md §2）。

階段 quiz/talk（基礎提取）→ fog（找出矛盾）→ scenario/chain（應用），循環。每回合從上一回合的下一階段起找，
階段沒有可用題型、或只剩上一回合的題型就跳過；三階段都沒有 → None（教材不足，呼叫端停止抽題）。
可用性與洩答排除同 questions.boss_round_type。旗標關時呼叫端不進這裡（亂數用量不變）。
"""
from __future__ import annotations

import random
from typing import Iterable, Optional, Sequence

from .questions import _excluded_ids, chain_steps, pack_fog_ids

PHASES: tuple[tuple[str, ...], ...] = (("quiz", "talk"), ("fog",), ("scenario", "chain"))


def boss_types_available(pack, cid: str, exclude: Optional[dict] = None, drop: Iterable[str] = ()) -> list[str]:
    """這個概念此刻可出的關主題型（不看上一回合）。drop：呼叫端另外排除的題型（例如沒有核可組句的 talk）。"""
    c = pack.concept(cid)
    out = []
    for t in ("quiz", "talk", "fog", "scenario", "chain"):
        if t in drop:
            continue
        if t == "talk" and not c.points:
            continue
        if t == "quiz" and not (c.quiz or c.points or c.misconceptions):
            continue
        if t == "fog" and not pack_fog_ids(c):
            continue
        if t == "scenario" and not c.scenarios:
            continue
        if t == "chain" and not chain_steps(c):
            continue
        if _excluded_ids(pack, cid, t, exclude) == []:
            continue
        out.append(t)
    return out


def pick_phase_type(avail: Sequence[str], last_type: Optional[str], last_phase: Optional[int],
                    rng: random.Random) -> Optional[tuple[str, int]]:
    """(題型, 階段)；沒有合法輪替 → None。階段內兩種可用時以 rng 挑，只有一種不耗亂數。"""
    start = 0 if last_phase is None else (last_phase + 1) % len(PHASES)
    for k in range(len(PHASES)):
        ph = (start + k) % len(PHASES)
        cands = [t for t in PHASES[ph] if t in avail and t != last_type]
        if cands:
            return (cands[rng.randrange(len(cands))] if len(cands) > 1 else cands[0]), ph
    return None


def boss_phase_round(pack, concept_ids: list[str], round_no: int, last_type: Optional[str],
                     last_phase: Optional[int], rng: random.Random, exclude: Optional[dict] = None,
                     drop: Iterable[str] = ()) -> tuple[str, Optional[str], Optional[int]]:
    """(概念, 題型, 階段)；概念照舊依 concept_ids 輪替。沒有合法輪替 → (概念, None, None)。"""
    cid = concept_ids[round_no % len(concept_ids)]
    hit = pick_phase_type(boss_types_available(pack, cid, exclude, drop), last_type, last_phase, rng)
    return (cid, *hit) if hit else (cid, None, None)


BOSS_ORDER = ("talk", "fog", "quiz", "chain", "scenario")       # = questions.BOSS_TYPES


def boss_plain_round(pack, concept_ids: list[str], round_no: int, last_type: Optional[str], rng: random.Random,
                     exclude: Optional[dict] = None, drop: Iterable[str] = ()) -> tuple[str, Optional[str]]:
    """沒有階段時、但要排除某些題型（G08 A.1：talk 沒有核可組句 → 全隊改抽）：同 boss_round_type 的輪替法。
    沒有合法題型 → (概念, None)。"""
    cid = concept_ids[round_no % len(concept_ids)]
    avail = boss_types_available(pack, cid, exclude, drop)
    types = [t for t in BOSS_ORDER if t in avail and t != last_type]
    if not types:
        return cid, None
    return cid, types[(round_no + rng.randrange(len(types))) % len(types)]
