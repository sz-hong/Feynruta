"""W5h：開新的一局只留本人的已見歷程（eai_v1）時，大廳不把它列成可以「繼續上次進度」的存檔（specs/expedition.md §10）。"""
import asyncio
from datetime import datetime, timezone

from backend.learning import service
from backend.store.db import Database

NOW = datetime(2026, 3, 1, tzinfo=timezone.utc)


def test_history_only_save_is_not_offered_as_continue(tmp_path):
    async def go():
        db = Database(str(tmp_path / "s.db"))
        await db.init()
        try:
            await db.reset_expedition_save("amy", "fresh-pack", {"eai_v1": {"v": 1, "port": {"seen_v": 1, "seen_ids": ["x"]}}})
            await db.save_expedition("amy", "played-pack", {"lights": 3, "peak": 4, "bosses": [], "eai_v1": {"v": 1}})
            return await service.profile(db, "amy", NOW)
        finally:
            r = db.close()
            if asyncio.iscoroutine(r):
                await r
    out = asyncio.run(go())
    assert [s["pack_id"] for s in out["expedition_saves"]] == ["played-pack"]
