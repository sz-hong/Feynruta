"""W5h G10：開新的一局（`fresh: true`）清掉遊戲進度，但保留本人的已見歷程（docs/plans/w5-g10.md §9；
specs/expedition-sync.md fresh 列）。換存檔是單一語句：中途當掉不會遺失歷程，也不會變成「已知且空白」。"""
from __future__ import annotations

import asyncio

import pytest

from backend.game.expedition import port
from backend.store.db import Database

SEEN = {"seen_ids": ["sa-p2-bamboo"], "seen_variants": ["sa-p2-bamboo"], "exposed_items": ["sa-p2-flagpole"],
        "seen_v": 1, "seen_unknown": False, "seen_trimmed": True, "last_context": {"solar-altitude:p2": "flagpole-box"}}


def _save(port_extra=None, **eai):
    return {"lights": 7, "bosses": ["z0-boss"], "done": ["z0-npc-0"], "island": 5, "extra_top": 1,
            "eai_v1": {"v": 1, "port": {"card": {"card_id": "c1", "state": "offered"}, "declined": [["a", "b", "c"]],
                                        "recap_used": ["r1"], **(port_extra or {})},
                       "pending": {"s:5:r": {"stage": "locked"}}, "companion": {"x": 1}, **eai}}


def test_w5h_a5_carry_keeps_only_the_personal_seen_history():
    out = port.fresh_carry(_save(SEEN, solutions_seen=["d1"], probes_seen=["pr1"]))
    # W6-R12：played (lights, bosses) with no items_shown → the shown history is unknown, and the marker is carried
    assert out == {"eai_v1": {"v": 1, "port": dict(SEEN), "solutions_seen": ["d1"], "probes_seen": ["pr1"],
                              "items_shown_unknown": True}}


def test_w5h_a5_no_history_means_no_carry():
    assert port.fresh_carry(None) is None
    assert port.fresh_carry({"lights": 0}) is None
    # W6-R12：a played save with no items_shown is unknown history, not "no history"
    assert port.fresh_carry({"lights": 3}) == {"eai_v1": {"v": 1, "items_shown_unknown": True}}
    assert port.fresh_carry({"lights": 3, "eai_v1": {"v": 1, "items_shown": []}}) is None


def test_w5h_a5_old_save_without_seen_version_stays_unknown():
    out = port.fresh_carry(_save({"last_context": {"k": "v"}}))
    st = out["eai_v1"]["port"]
    assert st["seen_unknown"] is True and st["seen_v"] == 1
    st2 = port.fresh_carry(_save())["eai_v1"]["port"]           # 只有舊島的鎖、舊卡 → 也是玩過、不明
    assert st2["seen_unknown"] is True


def _run(tmp_path, body):
    async def go():
        db = Database(str(tmp_path / "f.db"))
        await db.init()
        try:
            return await body(db)
        finally:
            await db.close()
    return asyncio.run(go())


def test_w5h_a5_reset_replaces_the_save_in_one_statement(tmp_path):
    async def go(db):
        await db.save_expedition("amy", "pk", _save(SEEN))
        await db.reset_expedition_save("amy", "pk", port.fresh_carry(await db.get_expedition_save("amy", "pk")))
        return await db.get_expedition_save("amy", "pk")
    got = _run(tmp_path, go)
    assert got == {"eai_v1": {"v": 1, "port": dict(SEEN), "items_shown_unknown": True}}   # W6-R12


def test_w5h_a5_reset_without_carry_deletes_as_before(tmp_path):
    async def go(db):
        await db.save_expedition("amy", "pk", {"lights": 2})
        await db.reset_expedition_save("amy", "pk", None)
        return await db.get_expedition_save("amy", "pk")
    assert _run(tmp_path, go) is None


def test_w5h_a5_failed_reset_leaves_the_old_save(tmp_path, monkeypatch):
    old = _save(SEEN)

    async def go(db):
        await db.save_expedition("amy", "pk", old)
        import backend.store.db as dbm
        monkeypatch.setattr(dbm.json, "dumps", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
        with pytest.raises(RuntimeError):
            await db.reset_expedition_save("amy", "pk", {"eai_v1": {"v": 1}})
        monkeypatch.undo()
        return await db.get_expedition_save("amy", "pk")
    assert _run(tmp_path, go) == old
