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

class ExpRecapSlots(BaseModel):
    """句框槽位逐一明列：結構化輸出不支援任意鍵的物件（dict 會被轉成只能是空物件）。加新槽位時這裡也要加。"""
    model_config = ConfigDict(extra="forbid")
    point: str


class ExpRecapOut(BaseModel):
    """`exp_recap`（SPEC-AI §7 G10 產生端，W5-16）：只選事實代號、句框與詞句 ID，不寫字。"""
    model_config = ConfigDict(extra="forbid")
    fact_id: str
    template_id: str
    slots: ExpRecapSlots


# AC-AI-09：P0 的 SCHEMAS 不含 exp_*；P1 kind 另列，旗標開啟時合併。
P1_SCHEMAS: dict[str, type[BaseModel]] = {
    "exp_recap": ExpRecapOut,
}
