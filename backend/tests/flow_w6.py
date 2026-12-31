"""W6-10 (qa-security) shared helpers for the W6 flow tests."""
from __future__ import annotations


def pin_rounds(monkeypatch, first: str = "talk") -> None:
    """Round 1 is `first`, every later round a quiz (concept and phase keep the real draw). Deterministic: the boss
    round draw uses the room rng, so the question type is pinned on every path coop uses (as flow_g08.pin_talk_first:
    boss_round_type with the flags off, boss_phase_round with boss_phases on, boss_plain_round when talk is dropped)."""
    from backend.game.expedition import coop
    real_type, real_phase, real_plain = coop.boss_round_type, coop.boss_phase_round, coop.boss_plain_round

    def qt(round_no):
        return first if round_no == 0 else "quiz"

    def pinned(pack, concept_ids, round_no, last_type, rng, exclude=None, *a, **k):
        cid, _q = real_type(pack, concept_ids, round_no, last_type, rng, exclude, *a, **k)
        return cid, qt(round_no)

    def pinned_phase(pack, concept_ids, round_no, last_type, last_phase, rng, exclude=None, drop=()):
        cid, q, ph = real_phase(pack, concept_ids, round_no, last_type, last_phase, rng, exclude=exclude, drop=drop)
        return (cid, qt(round_no), ph) if q is not None else (cid, q, ph)

    def pinned_plain(pack, concept_ids, round_no, last_type, rng, exclude=None, drop=()):
        cid, q = real_plain(pack, concept_ids, round_no, last_type, rng, exclude=exclude, drop=drop)
        return (cid, qt(round_no)) if q is not None else (cid, q)
    monkeypatch.setattr(coop, "boss_round_type", pinned)
    monkeypatch.setattr(coop, "boss_phase_round", pinned_phase)
    monkeypatch.setattr(coop, "boss_plain_round", pinned_plain)
