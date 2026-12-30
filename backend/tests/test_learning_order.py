"""事件全序不依隨機的 attempt uuid（SPEC-EVENT §4 is_first，技術主管裁定 R-1）。

同一時刻（occurred_at 相同）的兩筆首答：先比 settled_at，再比 t_ms，再比動詞順序
（predicted → answered → revised → provided_evidence → 其他），最後才比 event_id。
「first」指標（is_first、獨立首答）在任何 uuid 排列下都相同。"""
from __future__ import annotations

import random

import pytest

from backend.learning.analysis import build_analysis
from backend.learning.events import derive_flags, make_event_id
from backend.learning.metrics import personal_metrics
from backend.tests.learning_builders import Visit, at


def _uuid(rng) -> str:
    return "att_" + "".join(rng.choice("0123456789abcdef") for _ in range(32))


def _pair(rng, *, second_kind="predicted", settle=(10, 12), t_ms=(5000, 5000)):
    """同一個 item、同一個 occurred_at 的兩筆首答；第一筆答錯、第二筆答對。"""
    v = Visit("jia", 1, start=0)
    a, b = _uuid(rng), _uuid(rng)
    e1 = v.predicted(5, 1, "wrong", 2, settled=settle[0], item_id="X")
    e1.update(attempt_id=a, root_id=a, event_id=make_event_id("predicted", attempt_id=a), t_ms=t_ms[0])
    if second_kind == "predicted":
        e2 = v.predicted(5, 2, "ok", 2, settled=settle[1], item_id="X")
    else:
        e2 = v.answered(5, 2, "ok", 2, item_id="X")
        e2["settled_at"] = at(settle[1])
    e2.update(attempt_id=b, root_id=b, event_id=make_event_id(second_kind, attempt_id=b), t_ms=t_ms[1])
    return v.events, e1, e2


@pytest.mark.parametrize("seed", range(30))
def test_first_follows_settlement_not_uuid(seed):
    rng = random.Random(seed)
    evs, e1, e2 = _pair(rng)                        # 同一時刻，e1 先結算
    flags = {e["event_id"]: e["flags"] for e in derive_flags(evs)}
    assert flags[e1["event_id"]]["is_first"] and not flags[e2["event_id"]]["is_first"]
    m = personal_metrics(evs)
    assert (m["first"]["num"], m["first"]["den"]) == (0, 1)


@pytest.mark.parametrize("seed", range(30))
def test_first_follows_t_ms_then_verb_not_uuid(seed):
    rng = random.Random(seed)
    evs, e1, e2 = _pair(rng, settle=(10, 10), t_ms=(4000, 4999))
    flags = {e["event_id"]: e["flags"] for e in derive_flags(evs)}
    assert flags[e1["event_id"]]["is_first"]
    evs, e1, e2 = _pair(rng, second_kind="answered", settle=(10, 10))
    flags = {e["event_id"]: e["flags"] for e in derive_flags(evs)}
    assert flags[e1["event_id"]]["is_first"] and not flags[e2["event_id"]]["is_first"]   # predicted 排在 answered 前


def test_analysis_first_same_for_every_uuid_ordering():
    rng = random.Random(1)
    outs = set()
    for _ in range(40):
        evs, _, _ = _pair(rng)
        a = build_analysis(evs, visit_id=evs[0]["visit_id"])
        outs.add((a["overall"]["first"]["num"], a["overall"]["first"]["den"]))
    assert outs == {(0, 1)}
