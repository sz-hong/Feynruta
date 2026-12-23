"""W5（G10）回港與再登島：回港卡、登島目標、檢查學徒的做法、回顧（docs/plans/w5-g10.md、
protocol「EAI W5（G10）」、w4-rulings W5-1..W5-13、SPEC-JOURNEY §3）。

訊息名稱（G01 g01-w5 af16cdc 定案）：Python 端只在這裡改，網頁端只在 web/js/explore/port.js 的 NAMES 改。

白名單分兩步（縱深防禦）：先用這裡的「寬鬆鏡像」把協定沒宣告的欄位（任何層級）丟掉，再用 shared/protocol.py 的
嚴格模型驗證；不合格回 None，不轉、不快取。
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, ValidationError

from shared import protocol as SP

# ---------------------------------------------------------------------- 訊息名稱（集中在這裡）
PORT_CARD = "EXP_PORT_CARD"          # S→C：回港卡（只送本人，PRIVATE_ONLY_TYPES）
PORT_CHOICE = "EXP_PORT_CHOICE"      # C→S：{card_id, action: accept|decline}，只在港口
TEACH_CHECK = "EXP_PORT_CHECK"       # C→S：{action?, choice_id?}，房內；登島目標是學徒檢查時的一步

PORT_ACTIONS = ("accept", "decline")
TEACH_ACTIONS = SP.TEACH_CHECK_ACTIONS


class _Loose(BaseModel):
    """只用來剝掉多餘欄位（型別不在這裡檢查，交給 shared 的嚴格模型）。"""
    model_config = ConfigDict(extra="ignore")


class _Target(_Loose):
    concept_id: Any = None
    point_id: Any = None
    zone: Any = None
    context_id: Any = None
    variant_id: Any = None


class _PortCard(_Loose):
    pack_id: Any = None
    card_id: Any = None
    kind: Any = None
    template_id: Any = None
    text: Any = None
    target: Optional[_Target] = None
    reason_key: Any = None


class _Card(_Loose):
    card_id: Any = None
    text: Any = None


class _Rule(_Loose):
    name: Any = None
    content: Any = None
    source: Any = None


class _Scene(_Loose):
    variant_id: Any = None
    prompt: Any = None


class _Claim(_Loose):
    choice_id: Any = None
    text: Any = None


class _TcResult(_Loose):
    verdict: Any = None
    picked: Any = None
    missing: Optional[_Card] = None
    correction: Any = None
    source: Any = None


class _TeachCheck(_Loose):
    concept_id: Any = None
    point_id: Any = None
    speaker: Any = None
    rule: Optional[_Rule] = None
    scene: Optional[_Scene] = None
    claim: Optional[_Claim] = None
    shown: Optional[list[_Card]] = None
    evidence_choices: Optional[list[_Card]] = None
    actions: Any = None
    result: Optional[_TcResult] = None
    no_more_conditions: Any = None
    done: Any = None


class _Goal(_Loose):
    state: Any = None
    goal_id: Any = None
    kind: Any = None
    encounter_id: Any = None
    zone: Any = None
    template_id: Any = None
    text: Any = None
    from_card: Any = None


class _Fact(_Loose):
    fact_id: Any = None
    kind: Any = None
    text: Any = None


class _Recap(_Loose):
    facts: Optional[list[_Fact]] = None
    source: Any = None


def _clean(loose, strict, payload: Any) -> dict | None:
    """剝掉沒宣告的欄位（只留 Server 真的送來的鍵），再以 shared 的嚴格模型驗證。"""
    if not isinstance(payload, dict):
        return None
    try:
        stripped = loose.model_validate(payload).model_dump(exclude_unset=True)
        return strict.model_validate(stripped).model_dump(exclude_unset=True)
    except (ValidationError, ValueError, TypeError):
        return None


def sanitize_port_card(payload: Any) -> dict | None:
    """回港卡：只留 PortCard 欄位（basis、visit_id、state、分數……都丟掉）。"""
    return _clean(_PortCard, SP.PortCard, payload)


LANDING_STATES = ("landed", "swapped", "free")          # W5-17：Server 依重查結果填，Client 只讀不推
_GOAL_FIELDS = ("goal_id", "kind", "encounter_id", "zone", "template_id", "text", "from_card")


def sanitize_landing_goal(goal: Any) -> dict | None:
    """W5-17：`state` 必填。`free` 時目標欄位一律 null，轉成 {"state": "free"}；landed／swapped 的其餘欄位照 LandingGoal 驗證。
    shared 的 LandingGoal 還沒有 state 時，state 在這裡檢查、驗證後補回；有了就一起交給嚴格模型。"""
    if not isinstance(goal, dict) or goal.get("state") not in LANDING_STATES:
        return None
    state = goal["state"]
    if state == "free":
        return {"state": "free"} if all(goal.get(k) is None for k in _GOAL_FIELDS) else None
    if "state" in SP.LandingGoal.model_fields:
        return _clean(_Goal, SP.LandingGoal, goal)
    out = _clean(_Goal, SP.LandingGoal, {k: v for k, v in goal.items() if k != "state"})
    return None if out is None else {**out, "state": state}


def sanitize_recap(recap: Any) -> dict | None:
    return _clean(_Recap, SP.Recap, recap)


def sanitize_teach_check(view: Any) -> dict | None:
    """TeachCheck.public()：companion 的 state、分數、掌握、獎勵一律不轉（W5-4）。"""
    return _clean(_TeachCheck, SP.TeachCheckView, view)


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


def validate_teach_check(payload: Any, view: Optional[dict]) -> Optional[str]:
    """EXP_PORT_CHECK（房內）：空 payload＝開始或重送同一畫面；其他動作要是目前畫面提供的，
    指出缺少的證據要帶畫面列出的一張卡，其他動作不帶。"""
    if not isinstance(payload, dict) or not set(payload) <= {"action", "choice_id"}:
        return "沒有這個動作。"
    if not payload:
        return None
    action = payload.get("action")
    if action not in TEACH_ACTIONS:
        return "沒有這個動作。"
    if view is not None and action not in view.get("actions", ()):
        return "現在不能這樣做。"
    if action == "missing_evidence":
        cards = {c["card_id"] for c in (view or {}).get("evidence_choices", ())}
        if not isinstance(payload.get("choice_id"), str) or (view is not None and payload["choice_id"] not in cards):
            return "請先選一張證據卡。"
    elif "choice_id" in payload:
        return "沒有這個動作。"
    try:
        SP.ExpPortCheckPayload.model_validate(payload)
    except ValidationError:
        return "沒有這個動作。"
    return None
