"""每位玩家的報告彙總（獎章用的 stats；QA W5 延遲漂移，docs/security/eai-p0-load.md §W5）。

record_report 原本每次都讀出並解壓本人全部 session_results 再加總（_stats_from），成本隨歷史線性成長。
這裡把同一份加總存成一列 user_report_agg，與 session_results 的插入在同一筆交易更新，record_report 只讀這一列。

等價性：``ReportAgg.fold(reports)`` 的 ``stats()`` 對獎章（badges.evaluate／progress）與每個加總數字，
都與 ``service._stats_from(reports 依 (ended_at, session_id, rowid) 排序)`` 相同。獎章只看 calibration 最近
``CAL_KEEP`` 個值與 flags 最近 ``FLAG_KEEP`` 個值（以及各自的總數），所以只保留這兩段尾巴與總數。

版本：``AGG_VERSION`` 加上獎章規則的雜湊；任一改變時舊列視為過期，第一次需要時重建（分批、在執行緒解壓）。"""
from __future__ import annotations

import hashlib
import json
from bisect import insort
from typing import Iterable, Mapping

from . import badges as badge_rules

AGG_VERSION = 1


def _windows(kind: str) -> list[int]:
    return [w for b in badge_rules.BADGES.values() if b["kind"] == kind for w in (b["tiers"] or [])]


CAL_KEEP = max(_windows("recent_avg") + [10])                 # recent_avg 的最大窗口與「最近 10 筆」的目前值
FLAG_KEEP = badge_rules.FLAG_WINDOW
RULES_KEY = hashlib.sha256(json.dumps(
    {"v": AGG_VERSION, "badges": badge_rules.BADGES, "cal": CAL_KEEP, "flag": FLAG_KEEP,
     "target": badge_rules.CALIBRATION_TARGET}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
VERSION = f"{AGG_VERSION}:{RULES_KEY}"


class ReportAgg:
    """可序列化的增量加總。尾巴的元素是 [ended_at, session_id, ord, value]；ord 是本人報告的插入序（同 rowid 序）。"""

    __slots__ = ("n", "cal_n", "cal", "flag_n", "flags", "three_star", "daily_days", "counts")

    def __init__(self) -> None:
        self.n = 0
        self.cal_n = 0
        self.cal: list[list] = []
        self.flag_n = 0
        self.flags: list[list] = []
        self.three_star = 0
        self.daily_days: list[str] = []
        self.counts: dict[str, int] = {}

    # ---- 加總
    def add(self, report: Mapping) -> "ReportAgg":
        """加入一份報告（report 需帶 ended_at、session_id）。回傳 self。與 _stats_from 的逐份規則相同。"""
        key = (str(report.get("ended_at") or ""), int(report.get("session_id") or 0), self.n)
        self.n += 1
        for i, v in enumerate(report.get("calibration", []) or []):
            self.cal_n += 1
            insort(self.cal, [*key, i, v])
        del self.cal[:-CAL_KEEP]
        for i, v in enumerate(report.get("flags", []) or []):
            self.flag_n += 1
            insort(self.flags, [*key, i, v])
        del self.flags[:-FLAG_KEEP]
        self.three_star += int(report.get("stars") == 3 and report.get("mode") in ("bridge", "solo", "expedition"))
        if report.get("mode") == "daily" and report.get("ended_at"):
            day = str(report["ended_at"])[:10]
            if day not in self.daily_days:
                insort(self.daily_days, day)
        for k, v in (report.get("counts") or {}).items():
            self.counts[k] = self.counts.get(k, 0) + v
        return self

    @classmethod
    def fold(cls, reports: Iterable[Mapping]) -> "ReportAgg":
        agg = cls()
        for r in reports:
            agg.add(r)
        return agg

    def copy(self) -> "ReportAgg":
        return ReportAgg.loads(self.dumps())

    # ---- 輸出：與 _stats_from 相同的 stats（calibration／flags 只含尾巴）
    def report_stats(self) -> dict:
        """_stats_from 中只依報告的那一半（long_intervals、flips 由呼叫端補）。"""
        # 尾巴長度 = min(總數, KEEP)：badges._tier 的 len(seq) ≥ 窗口（窗口 ≤ KEEP）、seq[-k:]、總數不足窗口時
        # 的 sum／len 都與完整序列相同，所以不必保留更早的值。
        stats: dict = {"calibration": [x[-1] for x in self.cal], "flags": [x[-1] for x in self.flags],
                       "three_star_sessions": self.three_star}
        stats.update(self.counts)
        stats["daily_days"] = len(self.daily_days)
        return stats

    # ---- 序列化
    def dumps(self) -> str:
        return json.dumps({"n": self.n, "cal_n": self.cal_n, "cal": self.cal, "flag_n": self.flag_n,
                           "flags": self.flags, "three_star": self.three_star, "daily_days": self.daily_days,
                           "counts": self.counts}, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def loads(cls, text: str) -> "ReportAgg":
        d = json.loads(text)
        agg = cls()
        agg.n, agg.cal_n, agg.cal = int(d["n"]), int(d["cal_n"]), [list(x) for x in d["cal"]]
        agg.flag_n, agg.flags = int(d["flag_n"]), [list(x) for x in d["flags"]]
        agg.three_star, agg.daily_days, agg.counts = int(d["three_star"]), list(d["daily_days"]), dict(d["counts"])
        return agg


def rebuild_chunk(agg: ReportAgg, rows: list[Mapping]) -> ReportAgg:
    """重建時的一批（已依 (ended_at, session_id, rowid) 排序、已解壓的報告）。純計算，可在執行緒跑。"""
    for r in rows:
        agg.add(r)
    return agg
