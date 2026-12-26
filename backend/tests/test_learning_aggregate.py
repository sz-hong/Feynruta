"""增量學習彙總（SPEC-EXP-LEARN §6「增量彙總」，QA DEFECT-6；ADR-0001 §10）。

- 性質測試：隨機的多趟事件、分批提交、遲到的舊趟結算、注入 Conflict（回滾）與重新啟動之後，
  ``UserHistory.analysis`` 每一步都等於全量重算 ``build_analysis(load_history(db) + 本趟事件)``。
- 成本測試：快取熱了之後，登島不讀證據；analysis 處理的事件數只看本趟與上一趟，不隨歷史長度成長
  （以呼叫次數與處理筆數斷言，不量時間）。"""
from __future__ import annotations

import random
from datetime import timedelta
from types import SimpleNamespace

import pytest

from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import build_analysis, load_history, pack_items, point_order
from backend.learning.director import build_director_view
from backend.learning.events import event_to_row
from backend.store.db import Conflict, Database
from backend.tests.learning_builders import T0, Visit

PACK = SimpleNamespace(
    pack_id="pk",
    variants=[SimpleNamespace(variant_id="var1", variant_kind=["reverse"], probe=False),
              SimpleNamespace(variant_id="var2", variant_kind=["control"], probe=True)],
    concepts=[SimpleNamespace(concept_id="c1", points=[SimpleNamespace(point_id="p1"), SimpleNamespace(point_id="p2")]),
              SimpleNamespace(concept_id="c2", points=[SimpleNamespace(point_id="p1")])])
ITEMS = ("i1", "i2", "var1", "var2")


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "agg.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in ("jia", "yi"):
        await d.create_user(u, "h")
    return d


async def commit(db, cache, events):
    async with db.transaction() as tx:
        rec = cache.recorder(tx)
        for e in events:
            rec.add_evidence(event_to_row(e))
    cache.committed(rec)


async def conflict(db, cache, events):
    """同一筆交易裡有 require 不成立 → Conflict，整筆回滾，快取不動。"""
    with pytest.raises(Conflict):
        async with db.transaction() as tx:
            rec = cache.recorder(tx)
            for e in events:
                rec.add_evidence(event_to_row(e))
            tx.require("SELECT 1 WHERE 0")
    # 呼叫端不呼叫 committed()


class Gen:
    def __init__(self, rng: random.Random, user="jia", w4=False):
        self.rng, self.user, self.att, self.n, self.w4 = rng, user, 0, 0, w4

    def visit(self, start: float) -> Visit:
        r = self.rng
        self.n += 1
        v = Visit(self.user, self.n + (0 if self.user == "jia" else 1000), start=start, pack_id="pk")
        t, roots = start, []
        for _ in range(r.randint(1, 9)):
            t += r.choice((1, 2, 3))
            item = dict(item_id=r.choice(ITEMS), concept_id=r.choice(("c1", "c2")), point_id=r.choice(("p1", "p2")),
                        context_id=r.choice(("ctx1", "ctx2", "ctx3")), origin="ai" if r.random() < 0.1 else "pack")
            k = r.random()
            assist = ["hint"] if r.random() < 0.25 else []
            self.att += 1
            if k < 0.3:
                v.predicted(t, self.att, r.choice(("ok", "wrong", "partial")), r.choice((1, 2, 3)),
                                assistance=assist, stage_after=r.choice(("evidence", "variant", "done")), **item)
                roots.append(self.att)
            elif k < 0.5:
                v.answered(t, self.att, r.choice(("ok", "wrong", "partial")), r.choice((1, 2, 3)),
                               assistance=assist, repair_offered=r.random() < 0.3, **item)
                roots.append(self.att)
            elif k < 0.62 and roots:
                v.revised(t, self.att, r.choice(roots), r.choice(("ok", "wrong")), assistance=assist, **item)
            elif k < 0.72 and roots:
                v.evidence(t, self.att, r.choice(roots), r.choice(("ok", "wrong")),
                               r.choice(("variant", "done")), **item)
            elif self.w4 and k < 0.8:                       # W4 不評量的動詞（X-7）與學徒曝光（X-5）
                c, p = item["concept_id"], item["point_id"]
                kind = r.choice(("suggested", "followup_offered", "taught", "demo", "apprentice_hint",
                                 "monster", "unanswered", "shortage"))          # 後三者：W5 G08
                if kind == "suggested":
                    v.add("suggested", t, concept_id=r.choice((c, "c9")), point_id=p, source="director",
                          reason_key="director.fallback", trigger="free_explore", basis=[])
                elif kind == "followup_offered":
                    v.add(kind, t, encounter_id="e2", concept_id=c, point_id=p, asker="villager",
                          followup_kind="original", followup_outcome=r.choice(("answered", "skipped", "left")))
                elif kind == "monster":                     # 迷霧段落屬於概念：point_id 為空字串
                    v.add("followup_offered", t, encounter_id="m1", concept_id=c, point_id="", asker="monster",
                          followup_kind="counterexample", followup_outcome=r.choice(("answered", "skipped", "left")))
                elif kind == "unanswered":
                    v.add(kind, t, encounter_id="boss1", concept_id=c, point_id=p, round=r.randint(0, 7),
                          unanswered_reason=r.choice(("skipped", "timeout", "disconnected")),
                          mode_open_ms=r.randint(0, 30000))
                elif kind == "shortage":
                    v.add("boss_material_shortage", t, encounter_id="boss1", round=r.randint(0, 7))
                elif kind == "taught":
                    v.add(kind, t, concept_id=c, point_id=p, state_from="unlearned", state_to="practicing")
                elif kind == "demo":
                    v.add("answer_seen", t, encounter_id="e1", covers_item_ids=[r.choice(ITEMS)],
                          answer_kind="apprentice_demo", concept_id=c, point_id=p)
                else:
                    v.add("hint_used", t, encounter_id="e1", covers_item_ids=[r.choice(ITEMS)],
                          hint_source="apprentice", concept_id=c, point_id=p)
                continue
            elif k < 0.85:
                kw = {"answer_kind": "correction"} if r.random() < 0.5 else {}
                v.add("answer_seen" if kw else "hint_used", t, encounter_id="e1", covers_item_ids=[r.choice(ITEMS)],
                      concept_id=item["concept_id"], point_id=item["point_id"], **kw)
                continue
            else:
                v.add("encounter_entered", t, encounter_id="e1", path="solo_lab", resume=False,
                          concept_id=item["concept_id"], point_id=item["point_id"])
        v.end = t
        return v


_HELD: dict = {}


async def check(db, cache, user, visit_id, visit_events, due, reuse=False):
    h = _HELD.get(id(cache)) if reuse else None
    if h is None:
        h = _HELD[id(cache)] = await cache.handle(db, user)
    got = h.analysis(PACK, visit_events, visit_id=visit_id, due_points=due)
    want = build_analysis(await load_history(db, user) + list(visit_events), items=pack_items(PACK),
                          point_order=point_order(PACK), due_points=due, pack_id="pk", visit_id=visit_id)
    assert got == want
    full = await load_history(db, user) + list(visit_events)
    for cid in ("c1", "c2", "c9"):                                   # W4：導演摘要也等於全量重算
        pts = {p for c, p in due if c == cid}
        dv = h.director_view(PACK, visit_events, visit_id=visit_id, concept_id=cid, due_points=pts)
        assert dv == build_director_view(full, pack_id="pk", concept_id=cid, due_points=pts, items=pack_items(PACK),
                                         point_order=point_order(PACK).get(cid, [])), cid
    return h


@pytest.mark.parametrize("w4", [False, True])
@pytest.mark.parametrize("resident", [1, 2, 3])
@pytest.mark.parametrize("seed", range(40))
async def test_incremental_equals_full_recompute(db, seed, resident, w4):
    """resident：常駐的最近趟數（R-1）。1、2 會讓上一趟遲到的結算落在視窗外，必須回資料庫重建。
    w4：混入 W4 的不評量動詞與學徒曝光（SPEC-EVENT §3，X-5、X-7）。"""
    rng = random.Random(seed)
    gen, other = Gen(rng, w4=w4), Gen(rng, "yi")

    def new_cache():
        return LearningHistory({"pk": PACK}, resident_visits=resident)
    cache = new_cache()
    t, held = 0.0, []                                                # held：[(還要等幾趟, 遲到的列)]
    for _ in range(rng.randint(3, 7)):
        v = gen.visit(t)
        await commit(db, cache, other.visit(t).events)                # 別人的證據不影響本人
        evs = list(v.events)
        late = [e for e in evs[1:] if e["verb"] == "predicted" and rng.random() < 0.35][:1]
        rest = [e for e in evs if e not in late]
        while rest:
            k = rng.randint(1, 3)
            chunk, rest = rest[:k], rest[k:]
            r = rng.random()
            if r < 0.15:
                await conflict(db, cache, chunk)                      # 回滾：快取不能變
            elif r < 0.25:
                cache = new_cache()                                    # 重新啟動：空快取
            await commit(db, cache, chunk)
            due = {(c, p) for c in ("c1", "c2") for p in ("p1", "p2") if rng.random() < 0.2}
            # 遊戲手上的物件（不經 handle）或重新 handle：兩條路都要等於全量重算
            await check(db, cache, "jia", v.visit_id, evs, due, reuse=rng.random() < 0.5)
            for item in held:                                         # 舊趟離組者遲到的結算（可能已在視窗外）
                item[0] -= 1
            for _, rows in [x for x in held if x[0] <= 0]:
                await commit(db, cache, rows)
                await check(db, cache, "jia", v.visit_id, evs, due, reuse=True)
            held = [x for x in held if x[0] > 0]
        if late:
            held.append([rng.randint(1, 8), late])
        await check(db, cache, "jia", v.visit_id, evs, set())
        t = v.end + rng.choice((5, 100, 3600))
    nxt = Visit("jia", 999, start=t + 10)
    await check(db, cache, "jia", nxt.visit_id, nxt.events, {("c1", "p2")})
    for _, rows in held:
        await commit(db, cache, rows)
        await check(db, cache, "jia", nxt.visit_id, nxt.events, set(), reuse=True)
    cache = new_cache()
    await check(db, cache, "jia", nxt.visit_id, nxt.events, set())


async def test_reload_after_conflict_needs_no_evidence_read(db):
    cache = LearningHistory({"pk": PACK})
    gen = Gen(random.Random(7))
    v1 = gen.visit(0)
    await commit(db, cache, v1.events)
    h = await cache.handle(db, "jia")
    v2 = gen.visit(v1.end + 50)
    await conflict(db, cache, v2.events[:2])
    calls = []
    real = db.evidence

    async def counting(user):
        calls.append(user)
        return await real(user)
    db.evidence = counting
    assert await cache.handle(db, "jia") is h                         # Conflict 後重讀：同一個物件、不讀證據
    assert calls == []
    db.evidence = real
    await check(db, cache, "jia", v2.visit_id, v2.events, set())


async def test_invalidate_reloads_in_place(db):
    cache = LearningHistory({"pk": PACK})
    gen = Gen(random.Random(3))
    v1 = gen.visit(0)
    await commit(db, cache, v1.events)
    h = await cache.handle(db, "jia")
    async with db.transaction() as tx:                                # 例如 purge 刪掉舊證據
        tx.execute("DELETE FROM expedition_evidence WHERE username=? AND verb<>'visit_started'", ("jia",))
    cache.invalidate()
    assert await cache.handle(db, "jia") is h
    v2 = gen.visit(v1.end + 50)
    await check(db, cache, "jia", v2.visit_id, v2.events, set())


# ---------------------------------------------------------------- 成本：不隨歷史成長

async def _cost(tmp_path, n_visits: int):
    db = Database(str(tmp_path / f"cost{n_visits}.db"), clock=lambda: 1_700_000_000.0)
    await db.init()
    await db.create_user("jia", "h")
    cache = LearningHistory({"pk": PACK})
    t = 0.0
    for i in range(n_visits):                                         # 每趟形狀相同
        v = Visit("jia", i + 1, start=t)
        v.predicted(t + 1, 2 * i + 1, "wrong", 3, item_id=f"i{i}", point_id="p1")
        v.answered(t + 2, 2 * i + 2, "ok", 2, item_id=f"j{i}", point_id="p2")
        await commit(db, cache, v.events)
        await cache.handle(db, "jia")
        t += 100
    calls = []
    real = db.evidence

    async def counting(user):
        calls.append(user)
        return await real(user)
    db.evidence = counting
    h = await cache.handle(db, "jia")                                 # 登島
    before = h.stats["folded"]
    h = await cache.handle(db, "jia")                                 # 再登島一次（例如重連）
    join = h.stats["folded"] - before
    new = Visit("jia", 10_000, start=t)
    new.predicted(t + 1, 99_999, "ok", 2, item_id="i0", point_id="p1")
    await commit(db, cache, new.events)
    before = h.stats["folded"]
    h.analysis(PACK, new.events, visit_id=new.visit_id)               # EXP_CLEAR／離島
    folded = h.stats["folded"] - before
    await db.close()
    return calls, (join, folded), h.stats


async def test_join_and_leave_cost_is_flat_in_history(tmp_path):
    calls_s, folded_s, st_s = await _cost(tmp_path, 3)
    calls_l, folded_l, st_l = await _cost(tmp_path, 60)
    assert calls_s == calls_l == []                                   # 熱快取：登島不讀證據
    assert folded_s == folded_l                                       # 只處理上一趟與本趟
    assert folded_l[0] == 0 and folded_l[1] <= 3 * 3 + 2               # 再登島 0 筆；離島：視窗內各趟 + 本趟
    assert st_l["full_recomputes"] == st_s["full_recomputes"] == 0
    assert st_l["loaded_rows"] == 3                                   # 只有第一次登島讀了一趟的列


async def test_first_load_reads_evidence_once(db):
    cache = LearningHistory({"pk": PACK})
    v = Visit("jia", 1)
    v.predicted(1, 1, "ok", 2)
    await commit(db, cache, v.events)                                 # 還沒有快取：不需要
    calls = []
    real = db.evidence

    async def counting(user):
        calls.append(user)
        return await real(user)
    db.evidence = counting
    h1 = await cache.handle(db, "jia")
    h2 = await cache.handle(db, "jia")
    assert h1 is h2 and calls == ["jia"]


@pytest.mark.parametrize("shape", ["tie", "interleaved", "late_old"])
async def test_non_contiguous_visits_stay_exact(db, shape):
    """趟次起點相同、兩趟交錯、舊趟遲到：不能增量時重建或全量計算，結果仍與全量重算相同。"""
    cache = LearningHistory({"pk": PACK})
    t0 = 5 if shape == "tie" else 0                                  # tie：兩趟起點同一時刻
    a = Visit("jia", 1, start=t0)
    a.add("answer_seen", 5, encounter_id="e1", covers_item_ids=["i1"], answer_kind="correction")
    b = Visit("jia", 2, start=5 if shape == "tie" else (3 if shape == "interleaved" else 50))
    b.predicted(b.start + (0 if shape == "tie" else 1), 2, "wrong", 3, item_id="i1")
    late = a.predicted(5 if shape == "tie" else 6, 1, "ok", 2, item_id="i1")
    first = a.events if shape != "late_old" else [e for e in a.events if e is not late]
    await commit(db, cache, first)
    await cache.handle(db, "jia")
    await commit(db, cache, b.events)
    if shape == "late_old":
        await check(db, cache, "jia", b.visit_id, b.events, set())
        await commit(db, cache, [late])
    c = Visit("jia", 3, start=200)
    c.predicted(201, 3, "ok", 3, item_id="i1")
    for vis in (a, b, c):
        await check(db, cache, "jia", vis.visit_id, vis.events, set())


async def test_record_report_with_history_matches_full_path(tmp_path):
    from backend.learning import service
    from backend.learning.stats import SUMMARY_VERSION, build_stats

    async def run(name, use_cache):
        db = Database(str(tmp_path / f"{name}.db"), clock=lambda: 1_700_000_000.0)
        await db.init()
        await db.create_user("jia", "h")
        cache = LearningHistory({"pk": PACK})
        gen = Gen(random.Random(11))
        t, out, calls = 0.0, [], []
        real = db.evidence

        async def counting(user):
            calls.append(user)
            return await real(user)
        db.evidence = counting
        for i in range(4):
            v = gen.visit(t)
            await commit(db, cache, v.events)
            sid = await db.create_session(f"S{i}", "pk", {"mode": "expedition"}, [("jia", "A")])
            rep = {"mode": "expedition", "stars": 0, "xp": 0, "concepts": [], "visit_id": v.visit_id,
                   "summary_version": SUMMARY_VERSION, "stats": build_stats([]), "log": []}
            now = T0 + timedelta(seconds=v.end + 1)
            await service.record_report(db, PACK, "jia", rep, sid, now, evidence=v.events, expansion=True,
                                        history=cache if use_cache else None)
            out.append((await service.replay(db, sid, "jia"))["visits"][0]["expedition"]["analysis"])
            t = v.end + 100
        await db.close()
        return out, len(calls)

    cached, n_cached = await run("c", True)
    full, n_full = await run("f", False)
    assert cached == full
    assert n_cached == 1 and n_full == 4                              # 增量：只在第一次讀證據


@pytest.mark.parametrize("seed", range(15))
async def test_lesson_cache_fold_equals_reread(db, seed):
    """錯題快取（D1／D7）：結算交易成功後以 fold_lesson_ops 併回，等於重讀資料庫；Conflict 回滾時不併。"""
    from datetime import timedelta as td

    from backend.learning.analysis import apply_lesson_ops, fold_lesson_ops, settlement_lesson_ops
    from backend.tests.learning_builders import T0 as t0

    rng = random.Random(seed)
    for p in ("p1", "p2"):
        await db.add_lesson("jia", "pk", "c1", p, "q", "c", 3, t0, t0 + td(days=1), t0 + td(days=7))

    async def reread():
        ls = [e for e in await db.lessons("jia") if e["resolved_at"] is None]
        return ls, {e["id"]: await db.lesson_attempts(e["id"]) for e in ls}
    lessons, attempts = await reread()
    day = 86400
    n = 0
    for step in range(rng.randint(3, 8)):
        t = rng.choice((1, 2, 8, 9, 15, 16, 30)) * day + step * 60
        v = Visit("jia", 100 + step, start=t)
        evs = []
        for _ in range(rng.randint(1, 3)):
            n += 1
            evs.append(v.predicted(t + n, n, rng.choice(("ok", "wrong")), 2, item_id=f"i{n}",
                                   point_id=rng.choice(("p1", "p2"))))
        ops = settlement_lesson_ops(lessons, attempts, evs)
        if rng.random() < 0.25:
            with pytest.raises(Conflict):
                async with db.transaction() as tx:
                    apply_lesson_ops(tx, "jia", 1, ops, recorded_at=t0)
                    tx.require("SELECT 1 WHERE 0")
        else:
            async with db.transaction() as tx:
                apply_lesson_ops(tx, "jia", 1, ops, recorded_at=t0)
            fold_lesson_ops(lessons, attempts, ops)
        fresh_l, fresh_a = await reread()
        probe = Visit("jia", 900 + step, start=t + 500)
        nxt = [probe.predicted(t + 501, 10_000 + step, "ok", 2, item_id="z", point_id=p) for p in ("p1", "p2")]
        strip = lambda ops: [(o["lesson_id"], o["attempt"], o["fields"]) for o in ops]   # noqa: E731
        assert strip(settlement_lesson_ops(lessons, attempts, nxt)) == strip(
            settlement_lesson_ops(fresh_l, fresh_a, nxt))


# ---------------------------------------------------------------- R-1：常駐量有上限

async def test_resident_rows_bounded_and_db_read_only_on_rebuild(db):
    """30 趟 × 19 列（約負載工具 30 分鐘的 570 列）：常駐列數 ≤ 最近 3 趟；資料庫只在第一次載入與
    視窗外的遲到結算（重建）時讀；結果仍等於全量重算。"""
    cache = LearningHistory({"pk": PACK})
    calls = []
    real = db.evidence

    async def counting(user):
        calls.append(user)
        return await real(user)
    db.evidence = counting
    h = await cache.handle(db, "jia")
    t, peak, att = 0.0, 0, 0
    late = None
    for n in range(30):
        v = Visit("jia", n + 1, start=t)
        for i in range(18):
            att += 1
            if i % 3 == 0:
                v.add("hint_used", t + i + 1, encounter_id="e1", covers_item_ids=[f"i{i % 5}"])
            else:
                v.predicted(t + i + 1, att, "ok" if i % 2 else "wrong", 3, item_id=f"i{(n + i) % 7}",
                            point_id=f"p{1 + i % 2}", context_id=f"ctx{n % 3}")
        if n == 5:
            late = v.events.pop()                                     # 這一趟的一筆結算延後
        for k in range(0, len(v.events), 4):
            await commit(db, cache, v.events[k:k + 4])
            peak = max(peak, len(h.rows))
        h.analysis(PACK, v.events, visit_id=v.visit_id)               # 遊戲每趟都會算
        t += 100
    assert len(v.events) == 19
    assert peak <= 3 * 19                                             # O(最近幾趟)，不隨 570 列成長
    assert calls == ["jia"] and h.stats["db_reads"] == 1              # 沒有重建：只有第一次載入
    await commit(db, cache, [late])                                   # 第 6 趟（早已不在視窗）的遲到結算
    assert await cache.handle(db, "jia") is h
    assert calls == ["jia", "jia"] and h.stats["rebuilds"] == 1       # 重建時回資料庫讀（db.evidence）
    db.evidence = real
    nxt = Visit("jia", 999, start=t)
    await check(db, cache, "jia", nxt.visit_id, nxt.events, set(), reuse=False)
    assert len(h.rows) <= 3 * 19


def test_next_step_basis_keeps_only_most_recent_events():
    """§3.5（R-1）：下一步的依據只列最近 BASIS_MAX 筆，常駐的逐重點狀態因此有上限。"""
    from backend.learning.metrics import BASIS_MAX, next_step

    v = Visit("jia", 1)
    ids = [v.answered(10 + i, i + 1, "ok", 2, item_id=f"i{i}", assistance=["hint"])["event_id"] for i in range(15)]
    got = next_step(["p1"], v.events, due_points=set())
    assert got["template_id"] == "next.supported" and got["basis"] == ids[-BASIS_MAX:]
