"""測試用假 AI（specs/interfaces.md §4.2、§4.4）。"""
from __future__ import annotations

import asyncio
from typing import Callable, Optional, Union

from shared.protocol import DEEP_CARDS, Card

from .client import FatalAIError, RetryableAIError

Response = Union[dict, Callable[[dict], dict]]


def _overlap(a: str, b: str) -> int:
    return len(set(a) & set(b) - set(" ，。、的是在有和與"))


def default_output(kind: str, data: dict) -> dict:
    if kind == "verify_bridge":
        points = data["answer_card"]["points"]
        out = []
        for s in data["stones"]:
            if s.get("chain"):
                out.append({"stone_id": s["stone_id"], "verdict": "ok", "point_id": None,
                            "note": "", "correction": None, "confidence": 0.9})
                continue
            best = max(points, key=lambda p: _overlap(s["text"], p["content"]), default=None)
            score = _overlap(s["text"], best["content"]) if best else 0
            if best is None or score < 2:
                out.append({"stone_id": s["stone_id"], "verdict": "irrelevant", "point_id": None,
                            "note": "", "correction": None, "confidence": 0.9})
            else:
                out.append({"stone_id": s["stone_id"], "verdict": "ok", "point_id": best["point_id"],
                            "note": "", "correction": None, "confidence": 0.9})
        return {"stones": out}
    if kind == "verify_repair":
        return {"items": [{"key": it["key"], "verdict": "ok", "why_ok": True, "too_similar": False}
                          for it in data["items"]]}
    if kind == "judge_question":
        card = Card(data["card"])
        return {"targeted": True, "deep": card in DEEP_CARDS}
    if kind == "generate_fog":
        m = data["misconceptions"][0]
        points = data["answer_card"]["points"]
        other = points[2]["content"] if len(points) > 2 else points[-1]["content"]
        sentences = [{"text": p["content"], "is_error": False, "misconception": None} for p in points[:2]]
        sentences.append({"text": m["wrong"], "is_error": True, "misconception": m["id"]})
        return {"sentences": sentences, "reason_choices": [m["correct"], other, "其實沒有錯"], "correct_choice": 0}
    raise FatalAIError(f"unknown kind {kind}")


class FakeAI:
    def __init__(self, responses: Optional[dict[str, Response]] = None, fail_times: int = 0,
                 fatal: bool = False, delay: float = 0.0) -> None:
        self.responses = dict(responses or {})
        self.fail_times = fail_times
        self.fatal = fatal
        self.delay = delay
        self.calls: list[tuple[str, dict]] = []

    async def call(self, kind: str, data: dict, timeout: float = 0) -> dict:
        self.calls.append((kind, data))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise (FatalAIError if self.fatal else RetryableAIError)("fake failure")
        resp = self.responses.get(kind)
        if resp is None:
            return default_output(kind, data)
        return resp(data) if callable(resp) else resp
