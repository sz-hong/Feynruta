"""個人分析畫面的測試資料：直接用 Server 的 build_analysis（backend/learning/analysis.py）產生，形狀與實際一致。

SPEC-EXP-LEARN §3.2（五項指標 {num, den, rate}）、§3.5（next）、§6（16 KB 截斷：truncated: true）。
Client 測試只讀用、不改後端。"""
from __future__ import annotations

from backend.learning.analysis import build_analysis
from backend.tests.learning_builders import Visit

VAR = {"var1": {"variant_kind": ["reverse"]}}
XSS = "<img src=x onerror=window.__pwned=1>"


def rich() -> dict:
    """c1：獨立首答答對＋一次用提示的講解；c2：很有把握卻答錯 → 變式修正成功。"""
    v = Visit("jia", 1)
    v.predicted(5, 1, "ok", 2, item_id="sunA", concept_id="c1", point_id="p1")
    v.answered(20, 4, "ok", 2, assistance=["hint"], item_id="t1", concept_id="c1", point_id="p2")
    v.predicted(30, 2, "wrong", 3, item_id="sunB", concept_id="c2", point_id="p3", stage_after="variant")
    v.revised(50, 3, 2, "ok", item_id="var1", concept_id="c2", point_id="p3", context_id="ctx2")
    return build_analysis(v.events, items=VAR, point_order={"c1": ["p1", "p2"], "c2": ["p3"]}, visit_id=v.visit_id)


def empty() -> dict:
    v = Visit("jia", 1)
    return build_analysis(v.events, visit_id=v.visit_id)


def truncated() -> dict:
    evs = []
    for n in range(40):
        v = Visit("jia", n + 1, start=n * 1000)
        v.predicted(n * 1000 + 5, n + 1, "ok" if n % 3 else "wrong", 1 + n % 3, item_id=f"i{n}",
                    concept_id=f"c{n % 8}", point_id=f"p{n}", assistance=["hint"] if n % 5 == 0 else [])
        evs += v.events
    return build_analysis(evs, max_bytes=1)


def xss() -> dict:
    v = Visit("jia", 1)
    v.predicted(5, 1, "ok", 2, item_id="sunA", concept_id=XSS, point_id="p1")
    return build_analysis(v.events, visit_id=v.visit_id)


def all_fixtures() -> dict:
    return {"rich": rich(), "empty": empty(), "truncated": truncated(), "xss": xss()}
