"""送出前的合法性檢查（課程 Client 4；specs/interfaces.md §3.1、§6.9）。純函式，不依賴 Qt。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from shared.protocol import LAB_CONTROL_IDS, ErrorCode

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
# SPEC-UI §7.1：EXP_LAB 的 P0 動作清單（同 shared/protocol.LAB_ACTIONS）
LAB_ACTIONS_P0 = ("join", "start", "predict", "observe", "leave", "move", "yield", "take", "evidence", "transfer")
# W4 P1-A（protocol「EAI P1-A（W4）」）：一人續做、讓出角色；只在 Server 的實驗畫面提供時才會送
LAB_ACTIONS_P1A = ("continue_solo", "role_yield", "draft", "draft_view")   # draft／draft_view：protocol §3 EAI P1-A（aa5a347）
LAB_ACTIONS_ALL = LAB_ACTIONS_P0 + LAB_ACTIONS_P1A
GUIDE_ACTIONS = ("follow", "hidden", "muted", "help")      # EXP_GUIDE（學徒）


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
    if action == "EXP_LAB":
        return _lab(payload)
    if action == "EXP_GUIDE":                        # W4：學徒的跟隨／隱藏／靜音／求助
        if set(payload) != {"action"} or payload["action"] not in GUIDE_ACTIONS:
            return "沒有這個學徒動作。"
        return None
    if action == "EXP_IDLE":                         # W4：閒置指路，payload 一律空
        return None if payload == {} else "內容格式不正確。"
    if action in ("EXP_INTERACT", "EXP_ANSWER", "EXP_RALLY_START", "EXP_RALLY_SKIP", "EXP_JIGSAW_PLACE", "EXP_JIGSAW_AGREE"):
        if not isinstance(payload.get("encounter_id"), str) or not payload["encounter_id"]:
            return "沒有指定遭遇。"
    if action == "EXP_INTERACT" and "path" in payload and payload["path"] not in LAB_PATHS:
        return "沒有這種實驗方式。"           # SPEC-UI §7.1：path ∈ {solo_lab, group_lab}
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
        if not payload.get("skip"):
            has_text, has_choice = payload.get("text") is not None, payload.get("choice_id") is not None
            if has_choice:                           # I-12：追問選擇題以 choice_id 取代 text，兩者擇一
                if payload["stage"] != "followup" or has_text:
                    return "請只選一個答案。"
                if not isinstance(payload["choice_id"], str) or not 1 <= len(payload["choice_id"]) <= 40:
                    return "請先選一個答案。"
            elif not (1 <= len((payload.get("text") or "").strip()) <= 160):
                return "回答要 1–160 個字。"
    if action == "EXP_USE_ITEM" and payload.get("item") not in EXP_ITEMS:
        return "沒有這個道具。"
    if action.startswith("EXP_PEER_"):
        return _peer(action, payload)
    return None


LAB_PATHS = ("solo_lab", "group_lab")
_LAB_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# action -> (必填, 選填)；同 shared/protocol._LAB_FIELDS（SPEC-PROTO EAI「EXP_LAB 的 action」表）
_LAB_FIELDS: dict[str, tuple[frozenset, frozenset]] = {
    "join": (frozenset(), frozenset()), "start": (frozenset(), frozenset()), "observe": (frozenset(), frozenset()),
    "leave": (frozenset(), frozenset()), "yield": (frozenset(), frozenset()),
    "predict": (frozenset({"choice_id", "level"}), frozenset({"use_charm"})),
    "move": (frozenset({"control_id", "value_id", "rev"}), frozenset()),
    "take": (frozenset({"control_id", "rev"}), frozenset()),
    "evidence": (frozenset({"item_id", "choice_ids"}), frozenset()),
    "transfer": (frozenset({"item_id", "choice_ids"}), frozenset()),
    "continue_solo": (frozenset(), frozenset()), "role_yield": (frozenset(), frozenset()),
    "draft": (frozenset({"text"}), frozenset()), "draft_view": (frozenset({"user"}), frozenset()),
}
DRAFT_MAX = 200                                   # protocol §3：去頭尾空白後 1–200 字


def _short_id(v, n: int = 40) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= n


def _lab(p: dict) -> Optional[str]:
    """EXP_LAB（SPEC-UI §7.1 validate 列；SPEC-EXP-SYNC §4.1 格式）：不合法就不送。"""
    if not isinstance(p.get("lab_id"), str) or not _LAB_ID.match(p["lab_id"]):
        return "沒有進行中的實驗。"
    if not isinstance(p.get("action_id"), str) or not _LAB_ID.match(p["action_id"]):
        return "動作編號不正確。"
    action = p.get("action")
    if action not in LAB_ACTIONS_ALL:
        return "沒有這個實驗動作。"
    required, optional = _LAB_FIELDS[action]
    present = set(p) - {"lab_id", "action_id", "action"}       # 寫成 null 也算帶了（SPEC-EXP-SYNC §4.2）
    if present - required - optional or any(p.get(k) is None for k in required):
        return "這個動作的內容不正確。"           # 例如 join 帶 rev（AC-SYNC-14）
    if action == "predict":
        if not _short_id(p["choice_id"]):
            return "請先放旗。"
        if isinstance(p["level"], bool) or p["level"] not in (1, 2, 3):
            return "請先選信心（1–3）。"
        if p.get("use_charm") is not None and not isinstance(p["use_charm"], bool):   # null 視為 false
            return "護符要選用或不用。"
    if action in ("move", "take"):
        if not isinstance(p["control_id"], str) or p["control_id"] not in LAB_CONTROL_IDS:   # 登錄表的控制項（W4）
            return "沒有這個控制項。"
        rev = p["rev"]
        if not isinstance(rev, int) or isinstance(rev, bool) or not 0 <= rev <= 2 ** 31 - 1:
            return "版次不正確。"
        if action == "move" and not _short_id(p["value_id"]):
            return "沒有這個角度。"
    if action == "draft":
        if not isinstance(p["text"], str) or not 1 <= len(p["text"].strip()) <= DRAFT_MAX:
            return f"草稿要寫 1–{DRAFT_MAX} 字。"
    if action == "draft_view" and not _short_id(p["user"]):
        return "沒有這位組員。"
    if action in ("evidence", "transfer"):
        ids = p["choice_ids"]
        if not _short_id(p["item_id"]):
            return "沒有指定題目。"
        if not isinstance(ids, list) or not 1 <= len(ids) <= 8 or not all(_short_id(c) for c in ids) \
                or len(set(ids)) != len(ids):
            return "請選 1–8 個不重複的卡片。"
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
