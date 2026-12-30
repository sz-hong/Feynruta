"""關主第二級選題用的 ``SureWrong.items``（W4-SEC-8，W5v）：本人在這個重點已結算過的 item_id。

全量（build_director_view）與增量（UserHistory.director_view）相同：含本趟工作副本、折進 _base 之後仍在、
沒有 item_id 的舊列不影響；集合的大小以主題包的題數為上限。性質測試用隨機歷程比對兩條路徑。"""
from __future__ import annotations

import random

import pytest

from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import load_history, pack_items, point_order
from backend.learning.director import SureWrong, build_director_view
from backend.tests.learning_builders import Visit
from backend.learning.events import event_to_row
from backend.tests.test_learning_aggregate import ITEMS, PACK, Gen, db  # noqa: F401  (db 是 fixture)


def to_row(e):
    """沒有 item_id 的舊列：寫入端現在會擋，所以先照一般列轉換、再拿掉 item_id（模擬舊資料）。"""
    if "item_id" in e or e["verb"] not in ("predicted", "answered", "revised", "provided_evidence"):
        return event_to_row(e)
    row = event_to_row(dict(e, item_id="tmp"))
    row.pop("item_id")
    return row


async def commit(db, cache, events):
    async with db.transaction() as tx:
        rec = cache.recorder(tx)
        for e in events:
            rec.add_evidence(to_row(e))
    cache.committed(rec)


COVER = {"items": 0}


def full(events, cid="c1"):
    return build_director_view(events, pack_id="pk", concept_id=cid, items=pack_items(PACK),
                               point_order=point_order(PACK).get(cid, []))


def history():
    a = Visit("jia", 1, start=0.0)
    a.predicted(5, 1, "wrong", 3, item_id="i1", point_id="p1", context_id="ctx1")       # 信心 3 答錯
    a.answered(8, 2, "ok", 2, assistance=["hint"], item_id="i2", point_id="p1", context_id="ctx1")
    a.answered(9, 3, "wrong", 1, item_id="var1", point_id="p2", context_id="ctx2")       # 別的重點
    a.predicted(10, 4, "wrong", 2, item_id="var2", point_id="p1", context_id="ctx3", origin="ai")   # AI 段落不算
    old = a.answered(11, 5, "partial", 1, point_id="p1", context_id="ctx9")
    old.pop("item_id")                                                                     # 舊列：沒有 item_id
    a.add("visit_ended", 20, end_reason="leave")
    return a


def test_full_path_lists_settled_items_on_the_point():
    (sw,) = full(history().events).sure_wrong
    assert sw.point_id == "p1" and sw.items == frozenset({"i1", "i2"})
    assert SureWrong("p1", ("x",), frozenset()).items == frozenset()   # 舊的建構方式仍可用（lab-engine 測試）


async def test_incremental_items_survive_the_fold_into_base_and_include_the_working_copy(db):
    cache = LearningHistory({"pk": PACK}, resident_visits=1)
    h = await cache.handle(db, "jia")
    a = history()
    await commit(db, cache, a.events)
    b = Visit("jia", 2, start=100.0)
    b.add("visit_ended", 101, end_reason="leave")
    await commit(db, cache, b.events)                       # a 折進 _base
    assert a.visit_id not in h._win
    c = Visit("jia", 3, start=200.0)
    mem = [c.events[0], c.answered(205, 9, "wrong", 2, item_id="var1", point_id="p1", context_id="ctx2")]
    await commit(db, cache, mem[:1])
    got = h.director_view(PACK, mem, visit_id=c.visit_id, concept_id="c1")
    assert got.sure_wrong[0].items == frozenset({"i1", "i2", "var1"})     # 工作副本那題也算
    assert got == full(await load_history(db, "jia") + mem[1:])


@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("resident", [1, 3])
async def test_items_incremental_equals_full_recompute(db, seed, resident):
    rng = random.Random(seed)
    cache = LearningHistory({"pk": PACK}, resident_visits=resident)
    h = await cache.handle(db, "jia")
    g = Gen(rng, w4=True)
    t = 0.0
    for _ in range(6):
        v = g.visit(t)
        t = v.end + 100
        cut = rng.randint(0, len(v.events))
        for e in v.events[:cut]:
            if rng.random() < 0.15:
                e.pop("item_id", None)                      # 舊列沒有 item_id
        await commit(db, cache, v.events[:cut])
        mem = v.events
        hist = await load_history(db, "jia")
        for cid in ("c1", "c2"):
            dv = h.director_view(PACK, mem, visit_id=v.visit_id, concept_id=cid)
            assert dv == full(hist + mem[cut:], cid)
            for sw in dv.sure_wrong:
                assert sw.items <= set(ITEMS)                # 上限：主題包的題數
                COVER["items"] += bool(sw.items)
        await commit(db, cache, v.events[cut:])


def test_property_run_saw_non_empty_items():
    assert COVER["items"] > 0
