"""送出前的合法性檢查（課程 Client 4；specs/interfaces.md §3.1、client-ui §3）。純函式，不依賴 Qt。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from shared.protocol import MAX_CHAT_CHARS, MAX_CODE_CHARS, MAX_STONE_CHARS, MIN_QUESTION_CHARS, ErrorCode

STEP_ACTIONS: dict[str, set[str]] = {
    "BET": {"BET"},
    "REBET": {"BET"},
    "EXPLAIN": {"SUBMIT_STONES", "USE_HINT"},
    "QA": {"ASK", "ANSWER", "USE_HINT"},
    "FLAG": {"PLACE_FLAGS"},
    "DISCUSS": {"PLACE_FLAGS", "CHAT"},
    "MARK": {"SELF_MARK", "DISPUTE"},
    "INTERLEAVE": {"INTERLEAVE_ANSWER"},
    "REPAIR": {"REPAIR"},
    "SUMMARY": {"COMPARE"},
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
    asked_own: bool = False
    must_asked_on_opponent: bool = False
    flags_moved: bool = False
    single_bet: bool = False           # M3：熟練或速橋的單一押注（point_id "*"）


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
    if pid not in ctx.assigned_points or not (p.get("predicted_keyword") or "").strip():
        return _code(ErrorCode.INVALID_MESSAGE)
    return None


def _ask(p: dict, ctx: ValidationContext) -> Optional[str]:
    team = ctx.stone_teams.get(p.get("target_stone_id"))
    if team is None or team == ctx.my_team:
        return _code(ErrorCode.NOT_YOUR_TURN)
    if len((p.get("text") or "").strip()) < MIN_QUESTION_CHARS:
        return _code(ErrorCode.INVALID_MESSAGE)
    if p.get("card") == "must":
        if ctx.must_asked_on_opponent:
            return _code(ErrorCode.ALREADY_SUBMITTED)
    elif ctx.asked_own:
        return _code(ErrorCode.ALREADY_SUBMITTED)
    return None


def _flags(p: dict, ctx: ValidationContext) -> Optional[str]:
    sid = p.get("opponent_stone_id")
    if sid is not None:
        team = ctx.stone_teams.get(sid)
        if team is None or team == ctx.my_team:
            return _code(ErrorCode.INVALID_MESSAGE)
    if p.get("final") and ctx.flags_moved:
        return _code(ErrorCode.ALREADY_MOVED)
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
    "ASK": _ask,
    "PLACE_FLAGS": _flags,
    "CHAT": _chat,
}
