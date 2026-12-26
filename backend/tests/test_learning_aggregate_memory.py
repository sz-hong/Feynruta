"""LearningHistory 的常駐記憶體（W5r；QA 依擁有者量測：本趟事件存了約三份、全量 GC 停頓隨追蹤物件數成長、
房間結束時沒有釋放任何東西）。backend/learning/aggregate.py。

證明：
  1. 每筆常駐事件只有一個 dict：_Prefix 參照 ``_win`` 裡的列，旗標是旁邊的不可變 tuple（共用、不被 GC 追蹤），
     合併形式（``{**e, "flags": {...}}``）只在需要它的讀取（analysis）當場建立，每次都是新的；
  2. 共用列的安全：讀取端拿到的事件與合併 dict 都不會出現在回傳值裡，呼叫端亂改回傳值、亂改合併 dict
     都不影響 ``_win`` 與之後的結果；
  3. 常駐列的鍵與重複的值是 intern 過的字串（不同交易的列共用同一個字串物件）；
  4. ``release``（離島、房間結束）與閒置一段時間後丟掉 _prefix；下次讀取重建，結果與全量重算相同；
  5. 前綴獨有的 GC 追蹤物件不隨本趟列數成長。
時間一律注入假時鐘，不量牆鐘。"""
from __future__ import annotations

import copy
import gc
import random
import types

import pytest

from backend.learning import aggregate as agg
from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import build_analysis, load_history, pack_items, point_order
from backend.learning.director import build_director_view
from backend.tests.test_learning_aggregate import PACK, Gen
from backend.tests.test_learning_prefix import commit, db, scramble, visit_of  # noqa: F401  (db 是 fixture)


def owned(root_objs, tracked_only: bool = True) -> dict:
    """從這些物件可達的 GC 追蹤物件（不走進類別、模組、函式）。id → 物件。
    tracked_only=False：也算 GC 不追蹤的 dict（只含原子值的 dict 會被 CPython 取消追蹤，但仍是一份記憶體）。"""
    gc.collect()
    out: dict = {}
    stack = list(root_objs)
    while stack:
        o = stack.pop()
        if id(o) in out or (tracked_only and not gc.is_tracked(o)) or isinstance(
                o, (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType)):
            continue
        out[id(o)] = o
        stack.extend(gc.get_referents(o))
    return out


def state_of(h) -> list:
    """UserHistory 自己的狀態（不含 owner、資料庫、統計）。"""
    return [v for k, v in vars(h).items() if k not in ("_owner", "_db", "stats")]


def resident(h) -> list:
    return [e for evs in h._win.values() for e in evs]


async def want_analysis(db, mem, visit_id, due=()):
    return build_analysis(await load_history(db, "jia") + list(mem), items=pack_items(PACK),
                          point_order=point_order(PACK), due_points=due, pack_id="pk", visit_id=visit_id)


async def two_visits(db, cache, n=60, seed=7):
    """一趟已結束（n 筆）、本趟逐筆提交（n 筆），每筆之後讀一次。回傳 (h, 本趟, 工作副本)。"""
    h = await cache.handle(db, "jia")
    g = Gen(random.Random(seed))
    a = visit_of(g, 0.0, n)
    await commit(db, cache, a.events)
    b = visit_of(g, a.end + 100, n)
    mem: list = []
    for e in b.events:
        mem.append(e)
        await commit(db, cache, [e])
        h.analysis(PACK, mem, visit_id=b.visit_id)
        h.director_view(PACK, mem, visit_id=b.visit_id, concept_id="c1")
    return h, b, mem


# ---------------------------------------------------------------- 1. 每筆事件一個 dict

async def test_each_resident_event_is_one_dict(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache)
    rows = resident(h)
    event_dicts = [o for o in owned(state_of(h), tracked_only=False).values()
                   if isinstance(o, dict) and "event_id" in o]
    assert len(event_dicts) == len(rows)                           # 原本本趟每筆三份
    pc = h._prefix
    win_ids = {id(e) for e in h._win[b.visit_id]}
    assert {id(e) for e in pc.events} <= win_ids                    # 參照 _win 的列，不是複本
    assert {id(e) for e in pc.rows} <= win_ids


async def test_flags_are_shared_immutable_tuples_beside_the_rows(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache)
    pc = h._prefix
    assert len(pc.flags) == len(pc.rows) == pc.n
    assert all(type(t) is tuple for t in pc.flags)
    assert len({id(t) for t in pc.flags}) == len(set(pc.flags))      # 相同的旗標組合是同一個物件
    gc.collect()
    assert not any(gc.is_tracked(t) for t in pc.flags)
    for e, t, d in zip(pc.rows, pc.flags, pc.derived):              # 合併形式＝列＋旗標
        assert d == {**e, "flags": dict(zip(("seen_before", "independent", "is_first", "is_transfer",
                                             "transfer_assisted", "ai_item"), t))}


async def test_views_build_no_merged_rows(db):
    """導演視角只用逐概念狀態；analysis 把列與旁邊的旗標分開交給 metrics：都不建合併 dict
    （w5p 省下的 CPU 不還回去）。合併形式只給需要它的人（``_Prefix.derived``）。"""
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=40)
    built = []
    orig = type(h._prefix).merged

    def spy(self, *a, **k):
        built.append(1)
        return orig(self, *a, **k)

    type(h._prefix).merged = spy
    try:
        h.director_view(PACK, mem, visit_id=b.visit_id, concept_id="c1")
        assert built == []
        h.analysis(PACK, mem, visit_id=b.visit_id)
        assert built == []
    finally:
        type(h._prefix).merged = orig


# ---------------------------------------------------------------- 2. 共用列的安全

async def test_shared_rows_never_leak_into_results_and_survive_scrambling(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=40)
    before = copy.deepcopy(resident(h))
    templates = copy.deepcopy(agg._FLAG_DICTS)
    row_ids = {id(e) for e in resident(h)}
    flag_ids = {id(d) for d in agg._FLAG_DICTS.values()}
    for _ in range(3):
        got = h.analysis(PACK, mem, visit_id=b.visit_id, max_bytes=None)
        leaked = set(owned([got], tracked_only=False))
        assert not row_ids & leaked and not flag_ids & leaked        # 回傳值裡沒有常駐列、旗標樣板
        scramble(got)
        dv = h.director_view(PACK, mem, visit_id=b.visit_id, concept_id="c1")
        assert not row_ids & set(owned([dv], tracked_only=False))
        for d in h._prefix.derived:                                   # 合併形式每次都是新的
            assert id(d) not in row_ids and id(d["flags"]) not in flag_ids
            d["flags"]["independent"] = "x"
            d["verb"] = "x"
    assert resident(h) == before                                      # metrics 只讀共用的列與旗標
    assert agg._FLAG_DICTS == templates
    assert h.analysis(PACK, mem, visit_id=b.visit_id) == await want_analysis(db, mem, b.visit_id)


# ---------------------------------------------------------------- 3. intern

async def test_resident_rows_share_interned_keys_and_repeated_values(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=20)
    rows = h._win[b.visit_id]
    x, y = rows[0], rows[-1]                                          # 不同交易提交的兩列
    kx = {k: k for k in x}
    assert all(kx[k] is k for k in y if k in kx)
    for k in ("username", "visit_id", "pack_id"):
        assert x[k] is y[k], k
    loaded = await LearningHistory({"pk": PACK}).handle(db, "jia")    # 整份載入的列也一樣
    r0, r1 = resident(loaded)[0], resident(loaded)[-1]
    assert r0["username"] is r1["username"] is x["username"]


# ---------------------------------------------------------------- 4. 釋放

async def test_release_drops_the_prefix_and_the_next_view_rebuilds_exactly(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=30)
    assert h._prefix is not None
    builds = h.stats["prefix_builds"]
    cache.release("jia")                                              # 離島
    assert h._prefix is None
    cache.release("nobody")                                           # 不認識的玩家：無事
    assert h.analysis(PACK, mem, visit_id=b.visit_id) == await want_analysis(db, mem, b.visit_id)
    assert h.stats["prefix_builds"] == builds + 1
    assert "jia" in cache._lru


async def test_release_with_evict_lets_the_handle_go(db):
    """房間結束：evict=True 也放掉 LRU 的強參照；遊戲還持有時照常收到提交，放掉之後下次登島重讀。"""
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=10)
    cache.release("jia", evict=True)
    assert "jia" not in cache._lru and h._prefix is None
    assert cache._live.get("jia") is h                               # 遊戲手上還有：仍是同一份
    reads = h.stats["db_reads"]
    del h
    gc.collect()
    assert cache._live.get("jia") is None
    h2 = await cache.handle(db, "jia")
    assert h2.stats["db_reads"] == 1 and reads >= 1
    assert h2.analysis(PACK, mem, visit_id=b.visit_id) == await want_analysis(db, mem, b.visit_id)


async def test_idle_prefix_is_dropped_on_the_next_sweep(db):
    now = [0.0]
    cache = LearningHistory({"pk": PACK}, clock=lambda: now[0], prefix_idle_s=60.0)
    h, b, mem = await two_visits(db, cache, n=10)
    now[0] = 50.0
    await cache.handle(db, "yi")
    assert h._prefix is not None                                      # 還沒閒置夠久
    h.director_view(PACK, mem, visit_id=b.visit_id, concept_id="c1")  # 讀取＝使用，重新計時
    now[0] = 100.0
    await cache.handle(db, "yi")
    assert h._prefix is not None
    now[0] = 111.0
    await commit(db, cache, [])                                       # 任何一次提交也會清掃
    assert h._prefix is None
    assert h.analysis(PACK, mem, visit_id=b.visit_id) == await want_analysis(db, mem, b.visit_id)
    now[0] = 500.0
    cache.sweep()                                                     # 明確清掃也可以
    assert h._prefix is None


# ---------------------------------------------------------------- 5. 上限

@pytest.mark.parametrize("n", [40, 200])
async def test_prefix_owned_objects_do_not_grow_with_the_visit(db, n):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=n)
    with_prefix = owned(state_of(h))
    pc, h._prefix = h._prefix, None
    without = owned(state_of(h))
    h._prefix = pc
    only = [o for k, o in with_prefix.items() if k not in without]
    # 前綴獨有：_Prefix、兩份參照清單、私有 _Fold 的逐題／逐重點狀態；不含任何列或逐列 dict。
    every = owned(state_of(h), tracked_only=False)
    rows = {id(e) for e in resident(h)}
    assert not [o for k, o in every.items() if isinstance(o, dict) and "event_id" in o and k not in rows]
    assert len(only) <= 0.25 * pc.n + 40, (len(only), pc.n)


async def test_director_and_analysis_still_match_full_recompute_after_compaction(db):
    cache = LearningHistory({"pk": PACK})
    h, b, mem = await two_visits(db, cache, n=50, seed=11)
    hist = await load_history(db, "jia")
    for cid in ("c1", "c2"):
        assert h.director_view(PACK, mem, visit_id=b.visit_id, concept_id=cid) == build_director_view(
            hist + list(mem), pack_id="pk", concept_id=cid, items=pack_items(PACK),
            point_order=point_order(PACK).get(cid, []))
    assert h.analysis(PACK, mem, visit_id=b.visit_id) == await want_analysis(db, mem, b.visit_id)
