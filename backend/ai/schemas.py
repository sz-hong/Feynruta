"""Claude 結構化輸出的 pydantic 模型（specs/ai.md §1）。"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

VerdictValue = Literal["ok", "partial", "wrong", "irrelevant"]


class StoneVerdict(BaseModel):
    stone_id: str
    verdict: VerdictValue
    point_id: Optional[str]
    note: str
    correction: Optional[str]
    confidence: float


class BridgeVerdict(BaseModel):
    stones: list[StoneVerdict]


class RepairItemVerdict(BaseModel):
    key: str
    verdict: VerdictValue
    why_ok: bool
    too_similar: bool


class RepairVerdict(BaseModel):
    items: list[RepairItemVerdict]


class QuestionJudgement(BaseModel):
    targeted: bool
    deep: bool


class FogSentenceOut(BaseModel):
    text: str
    is_error: bool
    misconception: Optional[str]


class FogOut(BaseModel):
    sentences: list[FogSentenceOut]
    reason_choices: list[str]
    correct_choice: int


SCHEMAS: dict[str, type[BaseModel]] = {
    "verify_bridge": BridgeVerdict,
    "verify_repair": RepairVerdict,
    "judge_question": QuestionJudgement,
    "generate_fog": FogOut,
}
