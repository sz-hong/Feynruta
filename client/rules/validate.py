"""送出前的合法性檢查（課程 Client 4；specs/interfaces.md §3.1、§6.9）。純函式，不依賴 Qt。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from shared.protocol import ErrorCode

# 各步驟可以送出的動作（築橋對戰與速橋的 BET、SUBMIT_STONES、CHALLENGE 等已在 v9 移除）
STEP_ACTIONS: dict[str, set[str]] = {
    "DAILY": {"RECALL"},
    "FIB_WRITE": {"FIB_WRITE"},
    "FIB_VOTE": {"FIB_VOTE"},
    "SUMMARY": set(),
    "AI_PENDING": set(),
}


@dataclass
class ValidationContext:
    me: str
    step: Optional[str]
    actors: list[str]
    paused: bool = False
    connected: bool = True


def validate(action: str, payload: dict, ctx: ValidationContext) -> Optional[str]:
    """每日一橋、真假大考驗的步驟檢查；回傳 ErrorCode 的值或 None。內容格式由協定驗證。"""
    if not ctx.connected or ctx.paused:
        return ErrorCode.SESSION_PAUSED.value
    if ctx.step is None or action not in STEP_ACTIONS.get(ctx.step, set()):
        return ErrorCode.WRONG_STEP.value
    if ctx.me not in ctx.actors:
        return ErrorCode.NOT_YOUR_TURN.value
    return None


# ---------------------------------------------------------------------- 島嶼探險（specs/expedition.md §11）

EXP_ITEMS = {"hint", "map", "honey"}


def validate_expedition(action: str, payload: dict, on_island: bool) -> Optional[str]:
    """探險訊息的合法性檢查；回傳白話的錯誤說明或 None。"""
    if not on_island:
        return "你不在探險島上。"
    if action == "EXP_CHAT":
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            return "請先輸入訊息。"
        if len(text) > 100:
            return "訊息最多 100 個字。"
        return None
    if action in ("EXP_INTERACT", "EXP_ANSWER", "EXP_RALLY_START", "EXP_JIGSAW_PLACE", "EXP_JIGSAW_AGREE"):
        if not isinstance(payload.get("encounter_id"), str) or not payload["encounter_id"]:
            return "沒有指定遭遇。"
    if action == "EXP_ANSWER":
        if payload.get("level") not in (1, 2, 3):
            return "請先選信心（1–3）。"
        ans = payload.get("answer")
        if isinstance(ans, str) and not (1 <= len(ans.strip()) <= 160):
            return "回答要 1–160 個字。"
        if ans is None or ans == [] or (isinstance(ans, dict) and not ans.get("sentence_id")):
            return "還沒有作答。"
        if isinstance(ans, list) and len(ans) > 8:
            return "卡片太多。"
    if action == "EXP_JIGSAW_PLACE":
        if not isinstance(payload.get("card_id"), str) or not payload["card_id"]:
            return "沒有指定石塊。"
        slot = payload.get("slot")
        if not isinstance(slot, int) or isinstance(slot, bool) or not -1 <= slot <= 11:
            return "沒有這個空位。"
    if action == "EXP_JIGSAW_AGREE" and payload.get("level") not in (1, 2, 3):
        return "請先選信心（1–3）。"
    if action == "EXP_TALK":                         # 村民的再講一次與反問（expedition §4.2）
        if not isinstance(payload.get("encounter_id"), str) or not payload["encounter_id"]:
            return "沒有指定村民。"
        if payload.get("stage") not in ("retell", "followup"):
            return "現在不是回答村民的時候。"
        if not payload.get("skip") and not (1 <= len((payload.get("text") or "").strip()) <= 160):
            return "回答要 1–160 個字。"
    if action == "EXP_USE_ITEM" and payload.get("item") not in EXP_ITEMS:
        return "沒有這個道具。"
    if action.startswith("EXP_PEER_"):
        return _peer(action, payload)
    return None


PEER_CARDS = {"explain", "why", "example", "compare", "whatif"}   # 同 shared/protocol.py 的 ExpPeerAskPayload.card


def _peer(action: str, p: dict) -> Optional[str]:
    """互問（expedition §7）。"""
    if action == "EXP_PEER_INVITE":
        return None if isinstance(p.get("user"), str) and p["user"] else "要邀請誰？"
    if not isinstance(p.get("peer_id"), str) or not p["peer_id"]:
        return "沒有進行中的互問。"
    if action == "EXP_PEER_REPLY" and not isinstance(p.get("accept"), bool):
        return "請選接受或拒絕。"
    if action == "EXP_PEER_ASK":
        if not p.get("point_id"):
            return "請選一個重點出題。"
        if p.get("card") not in PEER_CARDS:
            return "請選一張問題卡（說明、為什麼、舉例、比較、如果）。"
        if not (8 <= len((p.get("text") or "").strip()) <= 120):
            return "問題要 8–120 個字。"
    if action == "EXP_PEER_ANSWER":
        if p.get("level") not in (1, 2, 3):
            return "請先選信心（1–3）。"
        if not (1 <= len((p.get("text") or "").strip()) <= 160):
            return "回答要 1–160 個字。"
    if action == "EXP_PEER_GRADE" and p.get("verdict") not in ("ok", "partial", "wrong"):
        return "請選一個評分。"
    return None


# ---------------------------------------------------------------------- 海上砲戰（specs/naval.md §7）

def validate_naval(action: str, payload: dict, sailing: bool) -> Optional[str]:
    """海上砲戰訊息的合法性檢查；回傳白話的錯誤說明或 None。"""
    if not sailing:
        return "砲戰沒有在進行。"
    if action == "SEA_HELM":
        return None if isinstance(payload.get("take"), bool) else "要接手還是放開舵？"
    if action == "SEA_DRAW":
        return None if payload.get("action") in ("fire", "repair") else "請選開砲或修船。"
    if not isinstance(payload.get("qid"), str) or not payload["qid"]:
        return "沒有指定題目。"
    if action == "SEA_ANSWER":
        if payload.get("level") not in (1, 2, 3) or isinstance(payload.get("level"), bool):
            return "請先選信心（1–3）。"
        ans = payload.get("answer")
        if isinstance(ans, bool) or ans is None or ans == [] or isinstance(ans, str):
            return "還沒有作答。"
        if isinstance(ans, dict) and not ans.get("sentence_id"):
            return "請先點出錯的那一句。"
        if isinstance(ans, list) and (len(ans) > 8 or not all(isinstance(a, str) and a for a in ans)):
            return "請把每一張步驟卡都排上去。"
    return None
