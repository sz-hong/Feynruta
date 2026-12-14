"""錯題本與間隔複習（game-rules §6；interfaces §5.4）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

INTERVALS = [1, 3, 7, 14, 30]   # 天
REVIEW_XP = 4


def next_mastery(level: Optional[int], success: bool, now: datetime) -> tuple[int, datetime]:
    if level is None or not success:
        new = 0
    else:
        new = min(level + 1, len(INTERVALS) - 1)
    return new, now + timedelta(days=INTERVALS[new])


def lesson_candidates(report: dict) -> list[dict]:
    """押 2–3 卻沒講對的重點。同一個重點在一份報告裡只算一次（保留最後一次的說法）。"""
    out: dict[tuple, dict] = {}
    for c in report.get("concepts", []):
        for p in c.get("points", []):
            if (p.get("bet") or 0) >= 2 and not p.get("success"):
                out[(c["concept_id"], p["point_id"])] = {"concept_id": c["concept_id"], "point_id": p["point_id"],
                            "quote": p.get("wrong_text"), "correction": p.get("correction"),
                            "bet_level": p["bet"]}
    return list(out.values())


D1_SPAN = timedelta(days=7)      # d1_end 缺漏時：created_at + 7 天（data-model §2.1）
D7_RETRY = timedelta(days=7)     # D7 失敗後，本輪到期 = 失敗的 occurred_at + 7 天
SOURCES = ("daily", "expedition", "naval", "bluff")


def d1_end_of(entry: dict) -> datetime:
    """D1 窗口的上界：建立後不變的 d1_end；NULL（退版期間舊版新增的列）讀作 created_at + 7 天。"""
    end = entry.get("d1_end")
    return end if end is not None else entry["created_at"] + D1_SPAN


def current_round(attempts: list[dict]) -> int:
    """k = 1 + 已有的 D7 失敗筆數（data-model §2.1）。"""
    return 1 + sum(1 for a in attempts if a["window"] == "d7" and not a["success"])


def lesson_due(entry: dict, now: datetime) -> bool:
    """到期判斷（data-model §2.1 讀取）：未結案，且（now ∈ [due_d1, d1_end) 且 d1_done = 0），或 now ≥ due_d7。"""
    if entry.get("resolved_at") is not None:
        return False
    in_d1 = entry["due_d1"] <= now < d1_end_of(entry) and not entry.get("d1_done")
    return in_d1 or now >= entry["due_d7"]


def challenge(entry: dict, *args) -> Optional[dict]:
    """錯題再挑戰（SPEC-IFACE §5.4 新契約，修正 #73）。

    新契約：``challenge(entry, attempts, success, occurred_at) -> dict | None``
      - entry：lesson_book 列（created_at、due_d1、due_d7、d1_end、d1_done、resolved_at）
      - attempts：該錯題已有的 lesson_attempts 列 [{round_no, window, success}]
      - 窗口一律以 occurred_at 判定。回 None＝不寫嘗試、不發 XP。
      - 否則 {"attempt": {round_no, window, success, xp}, "fields": {lesson_book 快取}, "flipped": bool}

    相容包裝（W1 過渡）：舊呼叫 ``challenge(entry, success, now)`` 以新規則計算（沒有 attempts，
    D1 是否已作答只看 d1_done 快取），並回舊格式 {要更新的欄位..., "xp", "flipped"}。"""
    if len(args) == 2:
        return _challenge_compat(entry, *args)
    if len(args) != 3:
        raise TypeError("challenge(entry, attempts, success, occurred_at)")
    attempts, success, t = args
    if entry.get("resolved_at") is not None or t < entry["due_d1"]:
        return None
    if t < d1_end_of(entry):
        done = entry.get("d1_done") or any(a["round_no"] == 1 and a["window"] == "d1" for a in attempts)
        if done or t >= entry["due_d7"]:
            # D1 已作答。due_d7 不會早於 d1_end（建立時兩者相等，之後只會延後），所以這裡不落入 D7。
            return None
        return {"attempt": {"round_no": 1, "window": "d1", "success": int(bool(success)),
                            "xp": REVIEW_XP if success else 0},
                "fields": {"d1_done": 1}, "flipped": False}
    if t < entry["due_d7"]:
        return None                       # d1_end ≤ t < due_d7：輪次之間的空檔
    k = current_round(attempts)
    if any(a["round_no"] == k and a["window"] == "d7" for a in attempts):
        return None
    if success:
        return {"attempt": {"round_no": k, "window": "d7", "success": 1, "xp": REVIEW_XP},
                "fields": {"resolved_at": t}, "flipped": True}
    return {"attempt": {"round_no": k, "window": "d7", "success": 0, "xp": 0},
            "fields": {"due_d7": t + D7_RETRY, "d1_done": 1}, "flipped": False}


def _challenge_compat(entry: dict, success: bool, now: datetime) -> dict:
    res = challenge(entry, [], success, now)
    if res is None:
        return {"xp": 0, "flipped": False}
    fields = {k: (bool(v) if k == "d1_done" else v) for k, v in res["fields"].items()}
    return {**fields, "xp": res["attempt"]["xp"], "flipped": res["flipped"]}


def apply_challenge(entry: dict, attempts: list[dict], success: bool, occurred_at: datetime,
                    source: str, source_key: str) -> tuple[dict, list[dict], Optional[dict]]:
    """在記憶體中套用一次合格作答，模擬 lesson_attempts 的寫入規則（data-model §2.1、SPEC-EXP-SYNC §2.6）。

    回傳 (新 entry, 新 attempts, challenge 的結果或 None)。不修改傳入的物件。
    - (source, source_key) 已存在：重送，不新增、不重發 XP（UNIQUE (source, source_key)）。
    - (round_no, window) 已存在：後到者只算一般練習（PRIMARY KEY）。
    W2 的資料庫實作應與本函式行為一致。"""
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}")
    if any(a.get("source") == source and a.get("source_key") == source_key for a in attempts):
        return entry, attempts, None
    res = challenge(entry, attempts, success, occurred_at)
    if res is None:
        return entry, attempts, None
    a = res["attempt"]
    if any(x["round_no"] == a["round_no"] and x["window"] == a["window"] for x in attempts):
        return entry, attempts, None
    row = {**a, "occurred_at": occurred_at, "source": source, "source_key": source_key}
    return {**entry, **res["fields"]}, [*attempts, row], res
