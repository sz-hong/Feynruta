"""G01 W4 跨包回想的讀取 API（SYNC §12「跨包回想的讀取」、rulings PM-1）。

只讀本人來源包自己的 eai_v1.npc[src]；來源存檔不存在（fresh 清除）→ None（來源已消失）；開關關閉不讀。"""
from __future__ import annotations

import pytest

from backend.store.db import Database
from backend.tests.core_hub import settings
from backend.tests.core_memory_db import MemoryDatabase
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")

SRC_SAVE = {"zone": 3, "eai_v1": {"v": 1, "pending": {"k": {"stage": "locked"}},
                                   "npc": {"src": {"shipwright": {"facts": ["att1:done"], "seen_lines": ["l1"]}},
                                           "other": {"farmer": {"facts": ["att9:done"]}}}}}


@pytest.fixture(params=["sqlite", "memory"])
async def db(request, tmp_path):
    d = Database(str(tmp_path / "r.db")) if request.param == "sqlite" else MemoryDatabase()
    await d.init()
    yield d
    await d.close()


async def test_reads_only_the_source_packs_own_partition(db):
    await db.save_expedition("alice", "src", SRC_SAVE)
    await db.save_expedition("bob", "src", {"eai_v1": {"npc": {"src": {"shipwright": {"facts": ["bob:done"]}}}}})
    got = await db.npc_memory("alice", "src")
    assert got == {"shipwright": {"facts": ["att1:done"], "seen_lines": ["l1"]}}
    assert "bob:done" not in str(got) and "farmer" not in str(got) and "pending" not in str(got)


async def test_missing_save_means_source_gone(db):
    assert await db.npc_memory("alice", "src") is None
    await db.save_expedition("alice", "src", SRC_SAVE)
    await db.delete_expedition_save("alice", "src")                 # fresh 清除
    assert await db.npc_memory("alice", "src") is None


@pytest.mark.parametrize("state", [{}, {"eai_v1": {"v": 1}}, {"eai_v1": {"npc": {"other": {"x": {}}}}},
                                   {"eai_v1": "broken"}, {"eai_v1": {"npc": {"src": "broken"}}}])
async def test_save_without_partition_is_empty(db, state):
    await db.save_expedition("alice", "src", state)
    assert await db.npc_memory("alice", "src") == {}


# ---------------------------------------------------------------- Hub：登島前放進 learning_ctx

@pytest.fixture
async def hub_for(tmp_path, packs_dir):
    made = []

    async def make(**kw):
        clock = FakeClock()
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, **kw),
                       mono_clock=clock, sleep_until=clock.sleep_until)
        await hub.db.init()
        made.append(hub)
        return hub
    yield make
    for h in made:
        await h.shutdown()


async def test_flag_off_reads_nothing(hub_for):
    hub = await hub_for()
    assert hub.settings.cross_pack_recall is False
    hub.recall_sources = lambda pack_id: ["src"]

    async def boom(*a):
        raise AssertionError("must not read source saves while the flag is off")
    hub.db.npc_memory = boom
    ctx = await hub._load_learning_ctx("alice", "test-pack")
    assert "recall" not in ctx


async def test_flag_on_loads_each_source(hub_for):
    hub = await hub_for(cross_pack_recall=True)
    await hub.db.save_expedition("alice", "src", SRC_SAVE)
    await hub.db.save_expedition("alice", "test-pack", {"eai_v1": {"npc": {"test-pack": {"me": {"facts": ["x"]}}}}})
    hub.recall_sources = lambda pack_id: ["src", "gone", "test-pack"] if pack_id == "test-pack" else []
    ctx = await hub._load_learning_ctx("alice", "test-pack")
    assert ctx["recall"] == {"src": {"shipwright": {"facts": ["att1:done"], "seen_lines": ["l1"]}}, "gone": None}


async def test_default_sources_are_empty_until_packs_declare_links(hub_for):
    hub = await hub_for(cross_pack_recall=True)
    await hub.db.save_expedition("alice", "src", SRC_SAVE)
    assert (await hub._load_learning_ctx("alice", "test-pack"))["recall"] == {}
