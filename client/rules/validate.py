"""送出前的合法性檢查（課程 Client 4；specs/interfaces.md §3.1、§6.9）。純函式，不依賴 Qt。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from shared.protocol import MAX_CHAT_CHARS, MAX_CODE_CHARS, MAX_STONE_CHARS, MIN_QUESTION_CHARS, ErrorCode

STEP_ACTIONS: dict[str, set[str]] = {
    "BET": {"BET"},
    "EXPLAIN": {"SUBMIT_STONES", "USE_HINT"},
    "CHALLENGE": {"CHALLENGE", "ANSWER", "CHAT"},
    "MARK": {"SELF_MARK", "DISPUTE", "CHAT"},
    "REPAIR": {"REPAIR"},
    "HUNT": {"HUNT"},
    "DAILY": {"RECALL", "RECALL_MARK"},
    "FIB_WRITE": {"FIB_WRITE"},
    "FIB_VOTE": {"FIB_VOTE"},
    "SUMMARY": set(),
    "AI_PENDING": set(),
}


@dataclass
class ValidationContext:
    me: str
    my_team: str
    step: Optional[str]
    actors: list[str]
    paused: bool = False
    connected: bool = True
    assigned_points: list[str] = field(default_factory=list)
    point_count: int = 0
    submitted_steps: set[str] = field(default_factory=set)
    hints_left: int = 2
    hinted_points: set[str] = field(default_factory=set)
    stone_teams: dict[str, str] = field(default_factory=dict)
    challenged: bool = False           # 本概念已送出挑戰（v8）
    single_bet: bool = False           # 熟練的單一押注（point_id "*"）


def _code(c: ErrorCode) -> str:
    return c.value


def validate(action: str, payload: dict, ctx: ValidationContext) -> Optional[str]:
    if not ctx.connected or ctx.paused:
        return _code(ErrorCode.SESSION_PAUSED)
    if ctx.step is None or action not in STEP_ACTIONS.get(ctx.step, set()):
        return _code(ErrorCode.WRONG_STEP)
    if ctx.me not in ctx.actors:
        return _code(ErrorCode.NOT_YOUR_TURN)
    fn = _CHECKS.get(action)
    return fn(payload, ctx) if fn else None


def _bet(p: dict, ctx: ValidationContext) -> Optional[str]:
    bets = p.get("bets") or []
    if ctx.single_bet:
        if len(bets) != 1 or bets[0].get("point_id") != "*" or bets[0].get("level") not in (1, 2, 3):
            return _code(ErrorCode.INVALID_MESSAGE)
        return None
    points = {b.get("point_id") for b in bets}
    if points != set(ctx.assigned_points) or len(points) != len(bets):
        return _code(ErrorCode.INVALID_MESSAGE)
    if any(b.get("level") not in (1, 2, 3) for b in bets):
        return _code(ErrorCode.INVALID_MESSAGE)
    return None


def _submit(p: dict, ctx: ValidationContext) -> Optional[str]:
    if "EXPLAIN" in ctx.submitted_steps:
        return _code(ErrorCode.ALREADY_SUBMITTED)
    stones = p.get("stones") or []
    if not (2 <= len(stones) <= max(5, ctx.point_count + 1)):
        return _code(ErrorCode.TOO_MANY_STONES)
    for s in stones:
        cap = MAX_STONE_CHARS if s.get("kind", "text") == "text" else MAX_CODE_CHARS
        if len(s.get("text", "")) > cap:
            return _code(ErrorCode.STONE_TOO_LONG)
        if not s.get("text", "").strip():
            return _code(ErrorCode.INVALID_MESSAGE)
    if not (p.get("chain") or "").strip():
        return _code(ErrorCode.INVALID_MESSAGE)
    if len(p.get("chain", "")) > MAX_STONE_CHARS:
        return _code(ErrorCode.STONE_TOO_LONG)
    return None


def _hint(p: dict, ctx: ValidationContext) -> Optional[str]:
    pid = p.get("point_id")
    if ctx.hints_left <= 0 or pid in ctx.hinted_points:
        return _code(ErrorCode.HINT_LIMIT)
    if pid not in ctx.assigned_points:
        return _code(ErrorCode.INVALID_MESSAGE)
    return None


def _challenge(p: dict, ctx: ValidationContext) -> Optional[str]:
    if ctx.challenged:
        return _code(ErrorCode.ALREADY_SUBMITTED)
    team = ctx.stone_teams.get(p.get("target_stone_id"))
    if team is None or team == ctx.my_team:
        return _code(ErrorCode.NOT_YOUR_TURN)
    if len((p.get("text") or "").strip()) < MIN_QUESTION_CHARS:
        return _code(ErrorCode.INVALID_MESSAGE)
    flag = p.get("flag_stone_id")
    if flag is not None:
        flag_team = ctx.stone_teams.get(flag)
        if flag_team is None or flag_team == ctx.my_team:
            return _code(ErrorCode.INVALID_MESSAGE)
    return None


def _chat(p: dict, ctx: ValidationContext) -> Optional[str]:
    text = p.get("text") or ""
    if not text.strip() or len(text) > MAX_CHAT_CHARS:
        return _code(ErrorCode.INVALID_MESSAGE)
    return None


_CHECKS = {
    "BET": _bet,
    "SUBMIT_STONES": _submit,
    "USE_HINT": _hint,
    "CHALLENGE": _challenge,
    "CHAT": _chat,
}


# ---------------------------------------------------------------------- 島嶼探險（specs/expedition.md §11）

EXP_ITEMS = {"hint", "map", "honey"}


def validate_expedition(action: str, payload: dict, on_island: bool) -> Optional[str]:
    """探險訊息的合法性檢查；回傳白話的錯誤說明或 None。"""
    if not on_island:
        return "你不在探險島上。"
    if action in ("EXP_INTERACT", "EXP_ANSWER", "EXP_SELF_MARK"):
        if not isinstance(payload.get("encounter_id"), str) or not payload["encounter_id"]:
            return "沒有指定遭遇。"
    if action == "EXP_ANSWER":
        if payload.get("level") not in (1, 2, 3):
            return "請先選信心（1–3 個木箱）。"
        ans = payload.get("answer")
        if isinstance(ans, str) and not (1 <= len(ans.strip()) <= 160):
            return "回答要 1–160 個字。"
        if ans is None or ans == [] or (isinstance(ans, dict) and not ans.get("sentence_id")):
            return "還沒有作答。"
        if isinstance(ans, list) and len(ans) > 8:
            return "卡片太多。"
    if action == "EXP_SELF_MARK" and payload.get("verdict") not in ("ok", "partial", "wrong"):
        return "請選一個自評結果。"
    if action == "EXP_USE_ITEM" and payload.get("item") not in EXP_ITEMS:
        return "沒有這個道具。"
    return None
