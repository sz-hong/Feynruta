"""W3 DEFECT-6 接線（lab-engine）：analysis_for 用增量學習彙總（ADR-0001 §10「增量學習彙總」、SPEC-EXP-LEARN §6）。

- 等價：learning_ctx 帶 history_view（LearningHistory.handle 的 UserHistory）時，analysis_for 的結果與舊的
  history（load_history 全量）相同；多趟、含遲到的舊趟結算（L15 關組時才寫的離島者首答）。
- 成本：有 history_view 時，analysis_for 不重讀證據（db.evidence 只在第一次 handle 時讀一次）。
- 錯題快取：_apply_lesson_cache 改用 analysis.fold_lesson_ops（同一個 ctx 就地更新）。"""
from __future__ import annotations

from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import load_history
from backend.store.db import Database
from backend.tests.test_lab_kit import EV_OK, PACK, Box
from shared.protocol import EmptyPayload


class CountingDb:
    """包住真的 Database，記下 evidence() 的呼叫次數。"""

    def __init__(self, db) -> None:
        self._db, self.evidence_calls = db, 0

    async def evidence(self, user):
        self.evidence_calls += 1
        return await self._db.evidence(user)

    def __getattr__(self, name):
        return getattr(self._db, name)


async def _db(tmp_path, users=("amy", "ben")):
    d = Database(str(tmp_path / "hv.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    for u in users:
        await d.create_user(u, "h")
    return d


async def _commit_new(db, cache, b: Box, done: list) -> None:
    """把 Box 裡還沒提交的每筆假交易，各自當成一筆真交易寫進資料庫（commit 後才 committed）。"""
    for tx in b.txs[len(done):]:
        async with db.transaction() as real:
            rec = cache.recorder(real)
            for row in tx.evidence:
                rec.add_evidence(row)
        cache.committed(rec)
        done.append(tx)


async def _both(b: Box, db, cache, user: str):
    """同一個 Player 分別用舊的 history 與 history_view 算 analysis_for。"""
    p = b.g.players[user]
    legacy = {"history": await load_history(db, user), "due_points": set()}
    view = {"history_view": await cache.handle(db, user), "due_points": set()}
    b.g.learning_ctx[user] = legacy
    a_legacy = b.g.analysis_for(p)
    b.g.learning_ctx[user] = view
    a_view = b.g.analysis_for(p)
    return a_legacy, a_view


def _solo(b: Box, user: str, choice="outside"):
    b.near(user)
    b.interact(user, "solo_lab")
    b.lab(user, "predict", choice_id=choice, level=2)
    b.noon(user)
    b.lab(user, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)


def _last_save(b: Box, user: str):
    for tx in reversed(b.txs):
        for u, st in reversed(tx.saves):
            if u == user:
                return st
    return None


async def test_adr0001_s10_history_view_analysis_equals_legacy_history_over_visits_with_late_settlement(tmp_path):
    """ADR-0001 §10、SPEC-EXP-LEARN §6：每次提交之後，history_view 與 history 兩條路徑的 analysis_for 相同。
    情境：島 A 上 amy、ben 一組，ben 鎖定首答後離島（P09 departed）；ben 到島 B 開第二趟並做單人實驗；
    amy 才離開島 A → L15 關組，ben 第一趟的首答此時才寫入（遲到的舊趟結算，時間晚於第二趟的起點）。
    amy 之後也到島 B 開第二趟。"""
    raw = await _db(tmp_path)
    db, cache = CountingDb(raw), LearningHistory({PACK.pack_id: PACK})
    done_a: list = []
    done_b: list = []
    a = Box(("amy", "ben"))
    a.interact("amy", "group_lab")
    lab_id = a.lab_id("amy")
    a.clock.advance(1)
    a.lab("ben", "join", lab_id=lab_id)
    a.lab("amy", "start")
    a.lab("ben", "predict", choice_id="inside", level=2)
    a.lab("amy", "predict", choice_id="outside", level=3)
    a.tick(1)
    ben_v1 = a.p("ben").visit_id
    a.deliver(a.g.remove_player("ben"))
    a.tick(1)
    await _commit_new(db, cache, a, done_a)
    assert "ben" in a.g.labs[lab_id].departed

    b = Box(("cal",))                                         # 島 B：另一個房間（自己的 id 序列）
    b.clock.t = a.clock.t + 5
    ids = iter(range(10_000, 10**6))
    b.g.id_factory = lambda prefix: f"{prefix}_{next(ids):032x}"
    b.add("ben")                                              # 新存檔：島 B 上可再做一次首答（只看事件）
    _solo(b, "ben", choice="inside")
    b.tick(1)
    await _commit_new(db, cache, b, done_b)
    a_legacy, a_view = await _both(b, db, cache, "ben")
    assert a_view == a_legacy and a_view["concepts"]

    a.clock.t = b.clock.t + 3
    a.deliver(a.g.remove_player("amy"))                       # L15：ben 第一趟的首答現在才結算
    a.tick(1)
    await _commit_new(db, cache, a, done_a)
    late = [r for tx in done_a for r in tx.evidence if r["username"] == "ben" and r["verb"] == "predicted"]
    assert [r["visit_id"] for r in late] == [ben_v1]
    assert lab_id not in a.g.labs
    a_legacy, a_view = await _both(b, db, cache, "ben")
    assert a_view == a_legacy

    b.clock.advance(5)
    b.add("amy", _last_save(a, "amy"))
    b.near("amy", 2.0)
    b.tick(1)
    await _commit_new(db, cache, b, done_b)
    for u in ("amy", "ben"):
        a_legacy, a_view = await _both(b, db, cache, u)
        assert a_view == a_legacy, u
    assert (await cache.handle(db, "ben")).stats["rebuilds"] >= 1   # 遲到的舊趟結算確實走到重建路徑


async def test_adr0001_s10_history_view_means_no_evidence_reread(tmp_path):
    """ADR-0001 §10：有 history_view 時 analysis_for（EXP_LOG）不讀證據、也不需要 history 鍵；
    db.evidence 只在第一次 handle() 讀一次，之後的提交由 committed() 併入，結果仍反映新提交的列。"""
    raw = await _db(tmp_path, ("amy",))
    db, cache = CountingDb(raw), LearningHistory({PACK.pack_id: PACK})
    b = Box(("amy",))
    view = await cache.handle(db, "amy")
    assert db.evidence_calls == 1
    b.g.learning_ctx["amy"] = {"history_view": view, "due_points": set()}
    _solo(b, "amy")
    b.tick(1)
    await _commit_new(db, cache, b, [])
    for _ in range(3):
        reply, _ = b.g.handle("amy", "EXP_LOG", EmptyPayload())
        assert reply["analysis"]["concepts"]
    assert db.evidence_calls == 1
    assert view.stats["loaded_rows"] == 0 and view.stats["full_recomputes"] == 0
    assert view.stats["folded"] > 0                           # 真的走了 history_view（不是空歷史）
    assert reply["analysis"] == (await _both(b, db, cache, "amy"))[0]


def test_adr0001_s10_lesson_cache_uses_fold_lesson_ops(monkeypatch):
    """ADR-0001 §10：結算交易成功後的錯題快取併回走 learning.analysis.fold_lesson_ops（就地更新 ctx）。"""
    import backend.learning.analysis as analysis

    calls = []
    real = analysis.fold_lesson_ops

    def spy(lessons, attempts, ops):
        calls.append((id(lessons), id(attempts), len(ops)))
        return real(lessons, attempts, ops)

    monkeypatch.setattr(analysis, "fold_lesson_ops", spy)
    b = Box(("amy",))
    ctx = {"lessons": [{"id": 5, "d1_done": False}], "attempts_by_lesson": {}}
    b.g.learning_ctx["amy"] = ctx
    op = {"lesson_id": 5, "attempt": {"verdict": "ok"}, "occurred_at": "t", "source": "s", "source_key": "k",
          "fields": {"d1_done": 1}}
    b.g._apply_lesson_cache({"amy": [op]})
    assert calls == [(id(ctx["lessons"]), id(ctx["attempts_by_lesson"]), 1)]
    assert ctx["lessons"][0]["d1_done"] is True and ctx["attempts_by_lesson"][5][0]["source_key"] == "k"
    b.g._apply_lesson_cache({"ben": [op]})                    # 沒有 ctx 的玩家：建立空的快取再併入（行為不變）
    assert b.g.learning_ctx["ben"]["attempts_by_lesson"][5]
