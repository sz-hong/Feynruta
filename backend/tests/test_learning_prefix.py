"""本趟已提交前綴的快取（W5 效能，backend/learning/aggregate.py `_Prefix`）。

性質測試：隨機事件序列——亂序提交、重送與重複鍵、改判舊的根、別趟交錯與遲到、曝光之後的揭曉、
工作副本裡之後丟棄的事件、回滾、重新啟動與 invalidate——每一次 analysis（報告用的 max_bytes=None 與一般）、
director_view 都等於
  (a) 關掉前綴快取的同一個 UserHistory（全量路徑 `_fold_all_full`），以及
  (b) 從資料庫全量重算 build_analysis／build_director_view。
另外證明：
  1. 交出去的 derived／events 是新清單、dict 與前綴共用：每次讀取前後前綴的內容逐位元相同，
     呼叫端亂改回傳的 analysis／DirectorView 也不影響之後的結果；
  2. 兩次讀取之間世代改變（封存、重載、視窗移動、invalidate）時，前綴一定丟掉重建；
  3. 前綴只含已提交的列（工作副本的事件永遠不進去）；
  4. 前綴真的被沿用（不是每次都重建），記憶體只有一份、隨 handle 釋放。"""
from __future__ import annotations

import copy
import gc
import random
import weakref

import pytest

from backend.learning import aggregate as agg
from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import build_analysis, load_history, pack_items, point_order
from backend.learning.director import build_director_view
from backend.learning.events import event_to_row
from backend.store.db import Conflict, Database, Duplicate
from backend.tests.test_learning_aggregate import ITEMS, PACK, Gen


class FirstN:
    """Gen.visit 的第一個 randint（本趟動作數）改成 n。"""

    def __init__(self, rng, n):
        self.rng, self.n = rng, n

    def randint(self, a, b):
        if self.n is not None:
            n, self.n = self.n, None
            return n
        return self.rng.randint(a, b)

    def __getattr__(self, k):
        return getattr(self.rng, k)


def visit_of(gen: Gen, start: float, n: int):
    rng = gen.rng
    gen.rng = FirstN(rng, n)
    try:
        return gen.visit(start)
    finally:
        gen.rng = rng


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "prefix.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi"):
        await d.create_user(u, "h")
    return d


async def commit(db, cache, events, fail=False) -> bool:
    """一筆交易寫入 events；fail＝回滾（Conflict）。重複鍵（Duplicate）也回滾。回傳是否提交。"""
    try:
        async with db.transaction() as tx:
            rec = cache.recorder(tx)
            for e in events:
                rec.add_evidence(event_to_row(e))
            if fail:
                tx.require("SELECT 1 WHERE 0")
    except (Conflict, Duplicate):
        return False
    cache.committed(rec)
    return True


def scramble(obj) -> None:
    """呼叫端亂改回傳值（就地）。"""
    if isinstance(obj, dict):
        for k in list(obj):
            v = obj[k]
            scramble(v)
            obj[k] = "x" if not isinstance(v, (dict, list)) else v
        obj["junk"] = 1
    elif isinstance(obj, list):
        for v in obj:
            scramble(v)
        obj.append("junk")


def snapshot(h):
    pc = h._prefix
    return None if pc is None else copy.deepcopy((pc.derived, pc.events, pc.n, pc.last, sorted(map(str, pc.seen))))


COVER = {"hit": 0, "gen_rebuild": 0, "fallback": 0, "working_copy": 0}


class Watch:
    """每次讀取：前綴內容沒被外人改動；世代變了就一定換新前綴；前綴只含已提交列。"""

    def __init__(self, h):
        self.h, self.gen, self.pc, self.snap = h, None, None, None
        self.hits = self.views = 0

    def before(self):
        h = self.h
        if h._prefix is not None and h._prefix is self.pc:
            assert snapshot(h) == self.snap                     # 上次讀取之後，沒人改到前綴（1）
        self.gen_before = h._gen

    def after(self, committed_ids: set):
        h = self.h
        pc = h._prefix
        self.views += 1
        if pc is not None:
            assert pc.gen == h._gen
            if self.pc is not None and self.gen != self.gen_before:
                assert pc is not self.pc                        # 世代變了：前綴丟掉重建（2）
                COVER["gen_rebuild"] += 1
            if pc is self.pc:
                self.hits += 1
                COVER["hit"] += 1
            assert {e["event_id"] for e in pc.events} <= committed_ids          # 只有已提交的列（3）
            assert [e["event_id"] for e in pc.events] == [d["event_id"] for d in
                                                          sorted(pc.derived, key=agg._db_order)]
        self.gen, self.pc, self.snap = h._gen, pc, snapshot(h)


async def views(db, h, w: Watch, visit_id, mem, due, committed_ids, rng):
    w.before()
    hist = await load_history(db, "jia")
    for max_bytes in ((None,) if rng.random() < 0.5 else (None, 2000)):
        got = h.analysis(PACK, mem, visit_id=visit_id, due_points=due, max_bytes=max_bytes)
        want = build_analysis(hist + list(mem), items=pack_items(PACK), point_order=point_order(PACK),
                              due_points=due, pack_id="pk", visit_id=visit_id, max_bytes=max_bytes)
        assert got == want
        h._prefix_enabled = False
        try:
            assert h.analysis(PACK, mem, visit_id=visit_id, due_points=due, max_bytes=max_bytes) == want
        finally:
            del h._prefix_enabled
        scramble(got)
    for cid in ("c1", "c2", "c9"):
        pts = {p for c, p in due if c == cid}
        dv = h.director_view(PACK, mem, visit_id=visit_id, concept_id=cid, due_points=pts)
        assert dv == build_director_view(hist + list(mem), pack_id="pk", concept_id=cid, due_points=pts,
                                         items=pack_items(PACK), point_order=point_order(PACK).get(cid, [])), cid
        if dv.next is not None:
            scramble(dv.next)
    w.after(committed_ids)


def variant(rng, e: dict, mem: list) -> dict:
    """重送（同 event_id、內容不同）或同一 attempt 的第二筆唯一結算（不同 event_id）。"""
    d = dict(e)
    if rng.random() < 0.5:
        d["verdict"] = "ok" if e.get("verdict") != "ok" else "wrong"
    else:
        d["event_id"] = e["event_id"] + ":dup"
    return d


@pytest.mark.parametrize("seed", range(30))
async def test_prefix_equals_full_path_and_full_recompute(db, seed):
    rng = random.Random(seed)
    gen, other = Gen(rng, w4=rng.random() < 0.6), Gen(rng, "yi")
    resident = rng.choice((1, 2, 3))

    def new_cache():
        return LearningHistory({"pk": PACK}, resident_visits=resident)
    cache = new_cache()
    h = await cache.handle(db, "jia")
    w = Watch(h)
    committed_ids: set = set()
    t, late = 0.0, []
    total_hits = 0
    for _ in range(rng.randint(2, 4)):
        v = visit_of(gen, t, rng.randint(5, 30))
        held = [e for e in v.events[1:] if e["verb"] == "predicted" and rng.random() < 0.2]
        evs = [e for e in v.events if e not in held]
        for i in range(len(evs) - 1):                     # 偶爾相鄰兩筆亂序到達
            if rng.random() < 0.08:
                evs[i], evs[i + 1] = evs[i + 1], evs[i]
        mem: list = []                                    # 遊戲的 events_mem（已套用）
        pending: list = []                                # 已套用、還沒寫入（event_buf）
        while evs or pending:
            r = rng.random()
            if evs and r < 0.45:                          # 新事件：先在記憶體
                e = evs.pop(0)
                mem.append(e)
                pending.append(e)
            elif pending and r < 0.7:                     # 寫入一批（可能回滾）
                k = rng.randint(1, len(pending))
                chunk, fail = pending[:k], rng.random() < 0.1
                if await commit(db, cache, chunk, fail=fail):
                    committed_ids |= {e["event_id"] for e in chunk}
                    pending = pending[k:]
            elif r < 0.78 and mem:                        # 工作副本：多幾筆之後丟棄的事件（含重送、重複鍵）
                extra = [variant(rng, rng.choice(mem), mem) for _ in range(rng.randint(1, 2))]
                COVER["working_copy"] += 1
                if evs and rng.random() < 0.5:
                    extra.append(dict(evs[0], event_id=evs[0]["event_id"] + ":plan"))
                await views(db, h, w, v.visit_id, mem + extra, set(), committed_ids, rng)
                continue
            elif r < 0.83 and late:                       # 舊趟遲到的結算（別趟交錯）
                e = late.pop(0)
                if await commit(db, cache, [e]):
                    committed_ids.add(e["event_id"])
            elif r < 0.86:
                await commit(db, cache, other.visit(t).events)    # 別人的證據
            elif r < 0.88:
                cache.invalidate("jia")                   # purge 之後
            elif r < 0.90:                                # 重新啟動：新的 handle
                cache = new_cache()
                h = await cache.handle(db, "jia")
                total_hits += w.hits
                w = Watch(h)
            due = {(c, p) for c in ("c1", "c2") for p in ("p1", "p2") if rng.random() < 0.2}
            await views(db, h, w, v.visit_id, list(mem), due, committed_ids, rng)
        late += held                                      # 這趟沒寫的結算：之後的趟裡才到（遲到、別趟交錯）
        t = v.end + rng.choice((-30, 5, 100))             # -30：下一趟和這一趟時間交錯
    total_hits += w.hits
    nxt = visit_of(gen, t + 10, 3)
    await views(db, h, w, nxt.visit_id, list(nxt.events[:2]), set(), committed_ids, rng)
    assert total_hits > 0                                 # 前綴真的被沿用（4）
    COVER["fallback"] += h.stats["full_recomputes"] + h.stats["rebuilds"]
    _ = ITEMS


async def test_prefix_is_reused_and_only_extends(db):
    """一趟逐筆提交、每筆之後讀一次：前綴只建一次，之後每次只摺新的那一筆與工作副本。"""
    cache = LearningHistory({"pk": PACK})
    h = await cache.handle(db, "jia")
    v = visit_of(Gen(random.Random(3)), 0.0, 60)
    mem = []
    folded = []
    for e in v.events:
        mem.append(e)
        await commit(db, cache, [e])
        before = h.stats["folded"]
        h.director_view(PACK, mem, visit_id=v.visit_id, concept_id="c1")
        folded.append(h.stats["folded"] - before)
    assert h.stats["prefix_builds"] == 1
    assert max(folded) == 1                                  # 只摺新提交的那一筆（原本是整趟）
    plan = mem + [dict(v.events[-1], event_id="plan-only", occurred_at="2027-01-01T00:00:00.000Z")]
    before = h.stats["folded"]
    h.analysis(PACK, plan, visit_id=v.visit_id)
    assert h.stats["folded"] - before == 1                   # 工作副本那筆在臨時覆蓋層
    assert "plan-only" not in {e["event_id"] for e in h._prefix.events}


async def test_late_or_out_of_order_committed_row_rebuilds_exactly(db):
    cache = LearningHistory({"pk": PACK})
    h = await cache.handle(db, "jia")
    v = visit_of(Gen(random.Random(4)), 0.0, 20)
    first, last = v.events[:-3], v.events[-3:]
    await commit(db, cache, first)
    h.analysis(PACK, first, visit_id=v.visit_id)
    await commit(db, cache, [last[2]])
    await commit(db, cache, [last[0], last[1]])               # 早於前綴末端：重建
    got = h.analysis(PACK, v.events, visit_id=v.visit_id)
    want = build_analysis(await load_history(db, "jia"), items=pack_items(PACK), point_order=point_order(PACK),
                          due_points=(), pack_id="pk", visit_id=v.visit_id)
    assert got == want


async def test_prefix_memory_is_one_per_user_and_goes_with_the_handle(db):
    cache = LearningHistory({"pk": PACK}, max_users=1)
    h = await cache.handle(db, "jia")
    g = Gen(random.Random(5))
    a, b = visit_of(g, 0.0, 10), visit_of(g, 1000.0, 10)
    await commit(db, cache, a.events)
    h.analysis(PACK, a.events, visit_id=a.visit_id)
    pa = h._prefix
    await commit(db, cache, b.events)
    h.analysis(PACK, b.events, visit_id=b.visit_id)
    assert h._prefix is not pa and h._prefix.visit_id == b.visit_id     # 一份；換趟就換
    ref = weakref.ref(h._prefix)
    await cache.handle(db, "yi")                              # LRU 擠掉 jia
    del h
    gc.collect()
    assert ref() is None


def test_property_run_covered_every_branch():
    """上面 30 個 seed 合起來：沿用、世代改變後重建、工作副本、退回全量路徑都走過。"""
    assert all(v > 0 for v in COVER.values()), COVER
