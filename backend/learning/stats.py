"""報告的不截斷統計摘要與讀取優先序（修正 sz-hong/Feynruta#74）。

規格：specs/expedition-learning.md §5.1、specs/learning-events.md §5。
- 新版報告（有 summary_version）帶 stats：{by_concept, by_qtype, ai_practice}，只彙總原六種題型，
  排除 retell、followup、教具題型與 origin = ai；log 只供顯示（仍截成 200 筆）。
- 讀取以「一趟」為單位只走一條路徑：有版本（或該趟有 evidence）讀 stats + evidence；無版本才讀 log，
  沒有 log 時讀 concepts[].points。不得把 evidence、摘要和 log 加總。"""
from __future__ import annotations

from typing import Iterable, Mapping

SUMMARY_VERSION = 1
SKILLS = ("talk", "fog", "chain", "quiz", "scenario", "peer")     # 題型雷達的原六軸
VERDICT_SCORE = {"ok": 1.0, "partial": 0.5}
LEGACY_LOG_CAP = 200                                               # 舊報告 log 的截斷上限（game.py LOG_MAX）


def _blank() -> dict:
    return {"answered": 0, "ok": 0, "partial": 0, "wrong": 0}


def build_stats(visit_entries: Iterable[Mapping]) -> dict:
    """由一趟的完整作答列（ExpeditionGame 的 Player.visit，未截斷）產生 stats 摘要。

    每列需要 qtype、concept_id、verdict；origin = "ai" 的列只計入 ai_practice。W5 G08：帶 unanswered_reason
    的列整列不計；answer_kind = compose 的列只進 by_concept。
    W2 接入點：ExpeditionGame._visit_report 對所有探險房的新報告加上
    ``"summary_version": SUMMARY_VERSION, "stats": build_stats(p.visit)``。"""
    by_concept: dict[str, dict] = {}
    by_qtype = {q: _blank() for q in SKILLS}
    ai_practice = 0
    for v in visit_entries:
        if v.get("origin") == "ai":
            ai_practice += 1
            continue
        q = v.get("qtype")
        if q not in SKILLS or v.get("unanswered_reason") is not None:     # 未作答不是答錯（W5 G08 §G.1）
            continue
        verdict = v.get("verdict") if v.get("verdict") in ("ok", "partial") else "wrong"
        # 組句（answer_kind = compose）只算操作推理：進概念，不進雷達「講」（G08 §A.3）
        targets = [] if v.get("answer_kind") == "compose" else [by_qtype[q]]
        if v.get("concept_id"):
            targets.append(by_concept.setdefault(v["concept_id"], _blank()))
        for t in targets:
            t["answered"] += 1
            t[verdict] += 1
    return {"by_concept": by_concept, "by_qtype": by_qtype, "ai_practice": ai_practice}


def _score(row: Mapping) -> float:
    return row.get("ok", 0) + 0.5 * row.get("partial", 0)


def is_versioned(report: Mapping, evidence: Iterable[Mapping] | None = None) -> bool:
    return report.get("summary_version") is not None or bool(evidence)


def report_tallies(report: Mapping, evidence: Iterable[Mapping] | None = None,
                   first_ids: set | None = None) -> dict:
    """一份報告（一趟）對概念地圖與題型雷達的貢獻：{"concepts": {cid: (n, score)}, "skills": {q: (n, score)},
    "legacy": bool, "capped": bool}。

    - 有版本：概念與雷達讀 stats；evidence 中的教具首答（獨立首答，§3.4）只進概念，不灌入雷達六軸
      （AC-EAI-13g P0）。文字入口目前由 stats 的 talk 計入（evidence 的 answered 不重複計，見交付報告）。
    - 無版本但有 answer_summary（#80 期間的報告）：讀它，標 legacy，不標 capped。
    - 其他無版本：讀 log（排除 retell、followup），沒有 log 時讀 concepts[].points；標 legacy，
      log 達到 200 筆時標 capped（無法回補）。"""
    concepts: dict[str, list] = {}
    skills: dict[str, list] = {}

    def add(table, key, n, sc):
        row = table.setdefault(key, [0, 0.0])
        row[0] += n
        row[1] += sc

    evidence = list(evidence or ())
    if is_versioned(report, evidence):
        stats = report.get("stats") or {}
        for cid, row in (stats.get("by_concept") or {}).items():
            add(concepts, cid, row.get("answered", 0), _score(row))
        for q, row in (stats.get("by_qtype") or {}).items():
            if q in SKILLS and row.get("answered"):
                add(skills, q, row["answered"], _score(row))
        if evidence:
            from .metrics import metric_membership      # 延遲匯入：metrics 依賴 events，避免循環
            if first_ids is None:            # 只有本趟可用時以本趟計算；呼叫端有完整歷史時傳 first_ids
                member = metric_membership(evidence)
                first_ids = {k for k, v in member.items() if "first" in v}
            for e in evidence:
                if e.get("event_id") in first_ids and e.get("qtype") == "predict":
                    add(concepts, e["concept_id"], 1, VERDICT_SCORE.get(e["verdict"], 0.0))
        return {"concepts": {k: tuple(v) for k, v in concepts.items()},
                "skills": {k: tuple(v) for k, v in skills.items()}, "legacy": False, "capped": False}
    # main（#80）期間寫的探險報告：沒有 summary_version，但帶不截斷的 answer_summary → 讀它，不讀截斷的 log
    old = report.get("answer_summary")
    if old is not None:
        for table, rows in ((concepts, old.get("concepts") or {}), (skills, old.get("skills") or {})):
            for key, row in rows.items():
                if table is concepts or key in SKILLS:
                    add(table, key, row.get("answered", 0), row.get("correct", 0.0))
        return {"concepts": {k: tuple(v) for k, v in concepts.items()},
                "skills": {k: tuple(v) for k, v in skills.items()}, "legacy": True, "capped": False}
    log = report.get("log")
    capped = False
    if log is not None:
        capped = len(log) >= LEGACY_LOG_CAP
        for v in log:
            if v.get("qtype") in ("retell", "followup") or v.get("origin") == "ai":
                continue
            sc = VERDICT_SCORE.get(v.get("verdict"), 0.0)
            if v.get("qtype") in SKILLS:
                add(skills, v["qtype"], 1, sc)
            if v.get("concept_id"):
                add(concepts, v["concept_id"], 1, sc)
    else:
        for c in report.get("concepts", []):
            for pt in c.get("points", []):
                if pt.get("origin") == "ai":             # SPEC-AI §1.1 第 2 條
                    continue
                add(concepts, c["concept_id"], 1, 1.0 if pt.get("success") else 0.0)
    legacy = report.get("mode") == "expedition"
    return {"concepts": {k: tuple(v) for k, v in concepts.items()},
            "skills": {k: tuple(v) for k, v in skills.items()}, "legacy": legacy, "capped": capped}
