"""W5v (W4-SEC-8): a local stand-in for learning's tier 2 of ``pick_boss_items`` until G03's branch lands.

Contract (coordinator, W5v): signature and return type unchanged; candidates may outnumber players, the slots past
``len(players)`` are used only for personalised picks. Tier 1 as today (same unresolved confidence-3 point, a new
``context_id``, ``BOSS_REASON``). Tier 2 when tier 1 finds nothing: same point, an ``item_id`` the player has not
settled before (``SureWrong.items``), reason ``BOSS_REASON_ITEM``. Players without a pick take the smallest free
slot below ``len(players)``.

``install(monkeypatch)`` patches the stub in only while ``backend.learning.director`` has no ``BOSS_REASON_ITEM``
(i.e. before the G03 merge); afterwards it is a no-op and the tests run against the real code.
"""
from __future__ import annotations

from typing import Optional

from backend.learning import director as D

BOSS_REASON_ITEM = getattr(D, "BOSS_REASON_ITEM", "boss.sure_wrong_new_item")
REAL = hasattr(D, "BOSS_REASON_ITEM")


def stub_pick_boss_items(views, *, players, concept_id, candidates) -> dict[str, tuple[int, Optional[str]]]:
    if len(candidates) < len(players):
        raise ValueError("boss round needs one candidate per player")
    by_slot = sorted(candidates, key=lambda c: c.slot)
    taken: set[int] = set()
    out: dict[str, tuple[int, Optional[str]]] = {}
    for u in players:
        v = views.get(u)
        if v is None or v.concept_id != concept_id:
            continue
        for sw in v.sure_wrong:
            c = next((c for c in by_slot if c.slot not in taken and c.point_id == sw.point_id
                      and c.context_id is not None and c.context_id not in sw.contexts), None)
            reason = D.BOSS_REASON
            if c is None:
                seen = getattr(sw, "items", frozenset())
                c = next((c for c in by_slot if c.slot not in taken and c.point_id == sw.point_id
                          and c.item_id not in seen), None)
                reason = BOSS_REASON_ITEM
            if c is not None:
                out[u] = (c.slot, reason)
                taken.add(c.slot)
                break
    for u in players:
        if u not in out:
            c = next(c for c in by_slot if c.slot not in taken and c.slot < len(players))
            out[u] = (c.slot, None)
            taken.add(c.slot)
    return {u: out[u] for u in players}


def install(monkeypatch) -> bool:
    """Returns True when the stub is in use."""
    if REAL:
        return False
    monkeypatch.setattr(D, "pick_boss_items", stub_pick_boss_items)
    return True
