"""Claude 結構化輸出的 pydantic 模型（specs/ai.md §1）。"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

VerdictValue = Literal["ok", "partial", "wrong", "irrelevant"]


class RepairItemVerdict(BaseModel):
    key: str
    verdict: VerdictValue
    why_ok: bool
    too_similar: bool


class RepairVerdict(BaseModel):
    items: list[RepairItemVerdict]


class FogSentenceOut(BaseModel):
    text: str
    is_error: bool
    misconception: Optional[str]


class FogOut(BaseModel):
    sentences: list[FogSentenceOut]
    reason_choices: list[str]
    correct_choice: int


class BluffOut(BaseModel):
    bluffs: list[str]


SCHEMAS: dict[str, type[BaseModel]] = {
    "verify_repair": RepairVerdict,
    "generate_fog": FogOut,
    "fib_bluff": BluffOut,
}
