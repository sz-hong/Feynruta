"""W5（G10）回港與再登島：回港卡、登島目標、檢查學徒的做法、回顧（docs/plans/w5-g10.md、
protocol「EAI W5（G10）」、w4-rulings W5-1..W5-13、SPEC-JOURNEY §3）。

訊息名稱是暫定的（G01 在 g01-w5 定案中）：Python 端只在這裡改，網頁端只在 web/js/explore/port.js 的 NAMES 改。

這裡的模型是 Client 自己的白名單（縱深防禦）：只留協定宣告的欄位、嚴格型別；不合格的回 None，不轉、不快取。
形狀對照 g01-w5 的 shared/protocol.py（PortCard、LandingGoal、Recap）與 companion 的 TeachCheck.public()。
"""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError, model_validator

# ---------------------------------------------------------------------- 訊息名稱（暫定，集中在這裡）
PORT_CARD = "EXP_PORT_CARD"          # S→C：回港卡（只送本人，PRIVATE_ONLY_TYPES）
PORT_CHOICE = "EXP_PORT_CHOICE"      # C→S：{card_id, action: accept|decline}，只在港口
TEACH_CHECK = "EXP_PORT_CHECK"       # C→S：學徒檢查卡上的一步 {card_id, action_id, action, choice_id?}，只在港口（g01-w5 25d0b49）

PORT_ACTIONS = ("accept", "decline")
TEACH_ACTIONS = ("change_condition", "missing_evidence", "finish")   # apprentice.TEACH_CHECK_ACTIONS
PORT_KINDS = ("try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due", "none")
_ID = r"^[A-Za-z0-9_-]{1,64}$"
_ID_RE = re.compile(_ID)

Kind = Literal["try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due", "none"]


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)   # 多送的欄位直接丟掉（basis、visit_id、state、分數……）


class PortTarget(_M):
    concept_id: str = Field(pattern=_ID)
    point_id: str = Field(pattern=_ID)
    zone: Optional[StrictInt] = Field(None, ge=0)


class LandingGoal(_M):
    goal_id: str = Field(pattern=_ID)
    kind: Kind
    encounter_id: Optional[str] = Field(pattern=_ID)
    zone: Optional[StrictInt] = Field(ge=0)          # 學徒檢查卡的概念不在本島時 Server 給 None（port.py _port_on_add）
    template_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)
    from_card: StrictBool


class RecapFact(_M):
    fact_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=120)


class Recap(_M):
    facts: list[RecapFact] = Field(min_length=1, max_length=3)
    source: Literal["rule", "ai"]


class _Card(_M):
    card_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class _Rule(_M):
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=600)
    source: str = Field(max_length=120)


class _Scene(_M):
    variant_id: str = Field(pattern=_ID)
    prompt: str = Field(min_length=1, max_length=300)


class _Claim(_M):
    choice_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class _TcResult(_M):
    verdict: Literal["ok", "wrong"]
    picked: str = Field(pattern=_ID)
    missing: _Card
    correction: str = Field(min_length=1, max_length=600)
    source: str = Field(max_length=120)


class TeachCheckView(_M):
    """companion apprentice.TeachCheck.public()（學徒示範、玩家檢查）。不帶分數、掌握、獎勵（W5-4）。"""
    concept_id: str = Field(pattern=_ID)
    point_id: str = Field(pattern=_ID)
    speaker: Literal["apprentice"]
    rule: _Rule
    scene: _Scene
    claim: _Claim
    shown: list[_Card] = Field(min_length=1, max_length=8)
    evidence_choices: list[_Card] = Field(min_length=2, max_length=8)
    actions: list[Literal["change_condition", "missing_evidence", "finish"]] = Field(max_length=3)
    result: Optional[_TcResult]
    no_more_conditions: StrictBool
    done: StrictBool

    @model_validator(mode="after")
    def _consistent(self):                       # 與 shared TeachCheckView 相同的一致性：畫面不會出現矛盾的按鈕
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("repeated action")
        if self.result is not None and ("missing_evidence" in self.actions
                                        or self.result.picked not in {c.card_id for c in self.evidence_choices}):
            raise ValueError("result before the pick")
        if self.done and self.actions:
            raise ValueError("a finished check offers no actions")
        if not self.done and "finish" not in self.actions:
            raise ValueError("an open check can always finish")
        if self.no_more_conditions and "change_condition" in self.actions:
            raise ValueError("no condition left")
        return self


class PortCard(_M):
    pack_id: str = Field(pattern=_ID)
    card_id: str = Field(pattern=_ID)
    kind: Kind
    template_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)
    target: Optional[PortTarget]
    reason_key: str = Field(pattern=_ID)
    teach_check: Optional[TeachCheckView] = None          # W5-4：只有 kind = teach_check 才有


def _whitelist(model, payload: Any) -> dict | None:
    if not isinstance(payload, dict):
        return None
    try:
        return model.model_validate(payload).model_dump()
    except ValidationError:
        return None


def sanitize_port_card(payload: Any) -> dict | None:
    """回港卡：只留 PortCard 欄位；`kind: none` 時 target 必為 null（反之亦然），不合就整張不轉。"""
    card = _whitelist(PortCard, payload)
    if card is None or (card["kind"] == "none") != (card["target"] is None):
        return None
    if card["teach_check"] is not None and card["kind"] != "teach_check":
        return None
    if card["teach_check"] is None:
        del card["teach_check"]
    return card


def sanitize_landing_goal(goal: Any) -> dict | None:
    return _whitelist(LandingGoal, goal)


def sanitize_recap(recap: Any) -> dict | None:
    return _whitelist(Recap, recap)


def sanitize_teach_check(view: Any) -> dict | None:
    return _whitelist(TeachCheckView, view)


# ---------------------------------------------------------------------- 送出前的合法性檢查

def validate_port_choice(payload: Any, on_island: bool, card: Optional[dict]) -> Optional[str]:
    """EXP_PORT_CHOICE 只在港口、只對眼前這張卡；只有明確的「接受／先不要」兩種（W5-2）。"""
    if on_island:
        return "回到港口才能選回港卡。"
    if not isinstance(payload, dict) or set(payload) != {"card_id", "action"} or payload["action"] not in PORT_ACTIONS:
        return "沒有這個選擇。"
    if not card or card.get("kind") == "none" or payload["card_id"] != card.get("card_id"):
        return "這張回港卡已經不在了。"
    return None


def validate_teach_check(payload: Any, on_island: bool, card: Optional[dict]) -> Optional[str]:
    """EXP_PORT_CHECK：只在港口、只對眼前這張學徒檢查卡；指出缺少的證據要帶一張列出的卡，其他動作不帶。
    action_id 由 app 補上（同一步重送用同一個）。"""
    if on_island:
        return "回到港口才能檢查學徒的做法。"
    if not isinstance(payload, dict) or not {"card_id", "action"} <= set(payload) <= {"card_id", "action", "choice_id"}:
        return "沒有這個動作。"
    view = (card or {}).get("teach_check")
    if not view or payload["card_id"] != card.get("card_id"):
        return "這張回港卡已經不在了。"
    action = payload["action"]
    if action not in TEACH_ACTIONS or action not in view.get("actions", ()):
        return "現在不能這樣做。"
    if action == "missing_evidence":
        if payload.get("choice_id") not in {c["card_id"] for c in view.get("evidence_choices", ())}:
            return "請先選一張證據卡。"
    elif "choice_id" in payload:
        return "沒有這個動作。"
    return None


# ---------------------------------------------------------------------- 本機送出用的模型（g01-w5 合併前 shared 沒有）

class PortChoicePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    card_id: str = Field(pattern=_ID)
    action: Literal["accept", "decline"]


class TeachCheckPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    card_id: str = Field(pattern=_ID)
    action_id: str = Field(pattern=_ID)
    action: Literal["change_condition", "missing_evidence", "finish"]
    choice_id: Optional[str] = Field(None, pattern=_ID)
