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


# ---------------------------------------------------------------- Hub：登島前放進 learning_ctx["travel_sources"]

from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

PACKS = Path(__file__).resolve().parents[2] / "content" / "packs"
SRC = "jh-science-seasons"                    # 來源包：活動 sa-p2-flagpole 的 effect_id 是 builder-awning
DST = "harbor-history"


def link(story="shipwright-journey", partner_pack=SRC, partner_npc="shipwright"):
    return SimpleNamespace(story_id=story, npc_id="shipwright", partner_pack_id=partner_pack,
                           partner_npc_id=partner_npc, achievement_ids=["harbor-sail"])


def src_save(facts, npc="shipwright"):
    return {"eai_v1": {"v": 1, "npc": {SRC: {npc: {"facts": facts}},
                                       "other": {npc: {"facts": ["sa-p2-flagpole"]}}}}}


@pytest.fixture
async def hub_for(tmp_path):
    made = []

    async def make(**kw):
        clock = FakeClock()
        hub = main.Hub(settings(tmp_path, PACKS, exp_ai_enabled=True, **kw),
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
    hub.travel_links = {(DST, "shipwright"): link()}

    async def boom(*a):
        raise AssertionError("must not read source saves while the flag is off")
    hub.db.get_expedition_save = boom
    hub.db.npc_memory = boom
    ctx = await hub._load_learning_ctx("alice", DST)
    assert "travel_sources" not in ctx and "recall" not in ctx


async def test_flag_on_maps_source_facts_to_achievement_ids(hub_for):
    hub = await hub_for(cross_pack_recall=True)
    await hub.db.save_expedition("alice", SRC, src_save(["sa-p2-flagpole", "sa-p2-flagpole", "gone-item"]))
    await hub.db.save_expedition("bob", SRC, src_save(["sa-p2-flagpole"]))
    hub.travel_links = {(DST, "shipwright"): link(), ("third", "shipwright"): link("other-story")}
    ctx = await hub._load_learning_ctx("alice", DST)
    assert ctx["travel_sources"] == {"shipwright-journey": ["builder-awning"]}
    assert "recall" not in ctx


@pytest.mark.parametrize("state", [None, {}, {"eai_v1": {"npc": {SRC: {"farmer": {"facts": ["sa-p2-flagpole"]}}}}},
                                   src_save([]), src_save(["gone-item"])])
async def test_no_entry_without_a_valid_source(hub_for, state):
    """來源存檔不存在（fresh 清除）、沒有這位夥伴村民的事實、事實已不在來源包 → 沒有這個 story_id。"""
    hub = await hub_for(cross_pack_recall=True)
    if state is not None:
        await hub.db.save_expedition("alice", SRC, state)
    hub.travel_links = {(DST, "shipwright"): link()}
    assert (await hub._load_learning_ctx("alice", DST))["travel_sources"] == {}


async def test_fresh_wipe_of_the_source_removes_the_entry(hub_for):
    hub = await hub_for(cross_pack_recall=True)
    hub.travel_links = {(DST, "shipwright"): link()}
    await hub.db.save_expedition("alice", SRC, src_save(["sa-p2-flagpole"]))
    assert (await hub._load_learning_ctx("alice", DST))["travel_sources"]
    await hub.db.delete_expedition_save("alice", SRC)
    assert (await hub._load_learning_ctx("alice", DST))["travel_sources"] == {}


async def test_unknown_source_pack_is_skipped(hub_for):
    hub = await hub_for(cross_pack_recall=True)
    await hub.db.save_expedition("alice", "not-loaded", {"eai_v1": {"npc": {"not-loaded": {"shipwright": {"facts": ["x"]}}}}})
    hub.travel_links = {(DST, "shipwright"): link(partner_pack="not-loaded")}
    assert (await hub._load_learning_ctx("alice", DST))["travel_sources"] == {}


async def test_links_come_from_packs_travels_and_follow_the_flag(hub_for, monkeypatch):
    """backend/packs/travels.active_travels(packs, settings)：旗標關回空表；Hub 啟動時呼叫一次。"""
    from backend.packs import travels
    calls = []

    def fake(packs, settings):
        calls.append(settings.cross_pack_recall)
        return {(DST, "shipwright"): link()} if settings.cross_pack_recall else {}
    monkeypatch.setattr(travels, "active_travels", fake)
    assert (await hub_for()).travel_links == {}
    assert (await hub_for(cross_pack_recall=True)).travel_links == {(DST, "shipwright"): link()}
    assert calls == [False, True]


async def test_real_active_travels_is_off_by_default(hub_for):
    hub = await hub_for()
    assert hub.travel_links == {}


# ---------------------------------------------------------------- game.flags（§12）

FLAG_KEYS = ("cross_pack_recall", "lab_roles", "lab_continue_solo", "strategy_registry_enabled", "port_cards",
             "boss_explain_modes", "boss_phases", "fog_followups")   # W5：port_cards；G08


@pytest.mark.parametrize("on", [False, True])
async def test_expedition_game_gets_flags_from_settings(hub_for, on):
    from backend.tests.core_hub import Harness
    hub = await hub_for(**{k: on for k in FLAG_KEYS})
    h = Harness(hub, hub.mono_clock)
    await h.connect("alice")
    r = await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": SRC, "team_size": 4, "exp_ai_v1": True})
    assert r["type"] == "RESULT", r
    assert h.room("alice").game.flags == {k: on for k in FLAG_KEYS}


async def test_expedition_game_gets_the_boss_mode_timing(hub_for):
    """G08（SYNC §12）：boss_mode_timeout_s、boss_mode_ready_grace_s 放進 game.lab_cfg。"""
    from backend.tests.core_hub import Harness
    hub = await hub_for(boss_mode_timeout_s=12.0, boss_mode_ready_grace_s=2.0)
    h = Harness(hub, hub.mono_clock)
    await h.connect("alice")
    r = await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": SRC, "team_size": 4, "exp_ai_v1": True})
    assert r["type"] == "RESULT", r
    cfg = h.room("alice").game.lab_cfg
    assert (cfg["boss_mode_timeout_s"], cfg["boss_mode_ready_grace_s"]) == (12.0, 2.0)
