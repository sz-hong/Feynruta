"""W6-R12（W6-5 d）：歷程不明不得當成「未見」。關主第一級（新情境）與第二級（沒結算過的題）都是「新」的宣稱：
本人在這個重點有已結算、卻沒有 item_id 的舊列（不知道答過哪一題）→ SureWrong.known = False，兩級都不宣稱，
回到原出題。全量與增量相同（test_learning_boss_items 的性質測試已隨機拿掉 item_id 比對兩條路徑）。"""
from __future__ import annotations

from backend.learning.aggregate import LearningHistory
from backend.learning.analysis import load_history
from backend.learning.director import BossCandidate, DirectorView, SureWrong, pick_boss_items
from backend.tests.learning_builders import Visit
from backend.tests.test_learning_aggregate import PACK, db  # noqa: F401  (db 是 fixture)
from backend.tests.test_learning_boss_items import commit, full


def visit(legacy: bool):
    a = Visit("jia", 1, start=0.0)
    a.predicted(5, 1, "wrong", 3, item_id="i1", point_id="p1", context_id="ctx1")       # 信心 3 答錯
    old = a.answered(8, 2, "partial", 1, item_id="i2", point_id="p1", context_id="ctx1")
    if legacy:
        old.pop("item_id")                                                             # 舊列：不知道是哪一題
    a.add("visit_ended", 20, end_reason="leave")
    return a


CANDS = [BossCandidate(0, "p1", "i1", None), BossCandidate(1, "p1", "i2", "ctx7")]


def test_known_history_still_claims_new():
    (sw,) = full(visit(False).events).sure_wrong
    assert sw.known
    view = DirectorView("pk", "c1", (sw,), (), (), None)
    assert pick_boss_items({"jia": view}, players=["jia"], concept_id="c1", candidates=CANDS)["jia"][1] is not None


def test_settled_row_without_item_id_makes_the_point_unknown_and_nothing_is_new():
    (sw,) = full(visit(True).events).sure_wrong
    assert not sw.known and sw.items == frozenset({"i1"})
    view = DirectorView("pk", "c1", (sw,), (), (), None)
    picks = pick_boss_items({"jia": view}, players=["jia"], concept_id="c1", candidates=CANDS)
    assert picks == {"jia": (0, None)}                    # 原出題、不附原因
    assert SureWrong("p1", ("x",), frozenset()).known     # 舊的建構方式：預設已知


async def test_incremental_path_agrees(db):
    cache = LearningHistory({"pk": PACK}, resident_visits=1)
    h = await cache.handle(db, "jia")
    a = visit(True)
    await commit(db, cache, a.events)
    b = Visit("jia", 2, start=100.0)
    b.add("visit_ended", 101, end_reason="leave")
    await commit(db, cache, b.events)                     # 折進 _base 之後仍不明
    got = h.director_view(PACK, [], visit_id=None, concept_id="c1")
    assert not got.sure_wrong[0].known
    assert got == full(await load_history(db, "jia"))
