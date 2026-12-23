"""Claude 結構化輸出的 pydantic 模型（specs/ai.md §1）。"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict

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


# ---------------------------------------------------------------------- P1（旗標開啟時才由 backend-core 註冊）

class ExpRecapOut(BaseModel):
    """`exp_recap`（SPEC-AI §7 G10 產生端，W5-16）：只選事實代號、句框與詞句 ID，不寫字。"""
    model_config = ConfigDict(extra="forbid")
    fact_id: str
    template_id: str
    slots: dict[str, str]


# AC-AI-09：P0 的 SCHEMAS 不含 exp_*；P1 kind 另列，旗標開啟時合併。
P1_SCHEMAS: dict[str, type[BaseModel]] = {
    "exp_recap": ExpRecapOut,
}
