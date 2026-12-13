"""Server 與 Client 共用的通訊協定（specs/protocol.md 的實作）。

外層格式固定為 {"type": str, "req_id": int | None, "payload": dict}。
Client 送出的訊息以 parse_client_message() 驗證；Server 推送的訊息以 server_message() 建立。
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MAX_FRAME_BYTES = 64 * 1024


class ErrorCode(str, Enum):
    INVALID_MESSAGE = "INVALID_MESSAGE"
    UNAUTHORIZED = "UNAUTHORIZED"
    USERNAME_TAKEN = "USERNAME_TAKEN"
    BAD_CREDENTIALS = "BAD_CREDENTIALS"
    ROOM_NOT_FOUND = "ROOM_NOT_FOUND"
    ALREADY_IN_ROOM = "ALREADY_IN_ROOM"
    TEAM_FULL = "TEAM_FULL"
    SETTINGS_LOCKED = "SETTINGS_LOCKED"
    NOT_READY = "NOT_READY"
    NOT_CREATOR = "NOT_CREATOR"
    WRONG_STEP = "WRONG_STEP"
    NOT_YOUR_TURN = "NOT_YOUR_TURN"
    ALREADY_SUBMITTED = "ALREADY_SUBMITTED"
    SESSION_PAUSED = "SESSION_PAUSED"
    AI_UNAVAILABLE = "AI_UNAVAILABLE"
    TOO_CLOSE = "TOO_CLOSE"
    TOO_FAR = "TOO_FAR"          # 探險：離遭遇點太遠
    LOCKED = "LOCKED"            # 探險：區域或關主還沒解鎖
    BUSY = "BUSY"                # 探險：遭遇正被其他玩家使用，或自己正在別的遭遇中
    RATE_LIMITED = "RATE_LIMITED"  # 防濫用：登入、註冊或訊息太頻繁


class ProtocolError(Exception):
    """狀態機或大廳拒絕一個動作時拋出；傳輸層轉成 ERROR 訊息。"""

    def __init__(self, code: ErrorCode, message: str = ""):
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.message = message or code.value


class Step(str, Enum):
    # 築橋對戰／速橋的 BET、EXPLAIN、CHALLENGE、MARK、REPAIR 已移除（v9，specs/expedition.md §15）
    AI_PENDING = "AI_PENDING"
    SUMMARY = "SUMMARY"
    DAILY = "DAILY"
    FIB_WRITE = "FIB_WRITE"
    FIB_VOTE = "FIB_VOTE"
    EXPLORE = "EXPLORE"          # 島嶼探險（specs/expedition.md）
    NAVAL = "NAVAL"              # 海上砲戰（specs/naval.md）


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- Client → Server payloads ----------


class AuthPayload(_Strict):
    token: str


class EmptyPayload(_Strict):
    pass


class CreateRoomPayload(_Strict):
    mode: Literal["expedition", "daily", "fib", "naval"]          # 抓冒牌句（hunt）已移除（v10）
    pack_id: str
    concept_ids: list[str] = Field(default_factory=list, max_length=3)
    team_size: int = Field(default=1, ge=1, le=4)       # fib、naval 每隊 1–3（由大廳檢查）；expedition 1–4
    fresh: bool = False          # expedition：清除這個主題包的存檔，開新的一局
    ai_fill: bool = True         # fib：開始時空位由 AI 船長補上（1 人就能開始）；false 時要 2 人以上


class JoinRoomPayload(_Strict):
    code: str
    team: Literal["A", "B"]
    fresh: bool = False          # 登上探險島時開新的一局


class RecallPayload(_Strict):
    item_id: str
    text: str = Field(min_length=1, max_length=160)


class FibWritePayload(_Strict):
    round: int = Field(ge=1)
    text: str = Field(min_length=4, max_length=80)


class FibVotePayload(_Strict):
    round: int = Field(ge=1)
    option_id: str


class BoatMovePayload(_Strict):
    """港口（大廳）裡自己船的位置與船頭方向（弧度）；Server 會把座標限制在海面範圍內。"""
    x: float = Field(ge=-1000, le=1000)
    z: float = Field(ge=-1000, le=1000)
    heading: float = Field(ge=-1000, le=1000)


class ExpMovePayload(_Strict):
    x: float = Field(ge=-1000, le=1000)
    z: float = Field(ge=-1000, le=1000)
    heading: float = Field(ge=-1000, le=1000)


class ExpInteractPayload(_Strict):
    encounter_id: str = Field(min_length=1, max_length=40)


class ExpFogAnswer(_Strict):
    sentence_id: Optional[str] = None
    choice: Optional[int] = None


class ExpAnswerPayload(_Strict):
    """答案依題型：talk＝文字；fog＝{sentence_id, choice}；chain＝卡片 id 的順序；quiz／scenario＝選項索引。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    level: int = Field(ge=1, le=3)
    answer: ExpFogAnswer | list[str] | int | str
    use_charm: bool = False

    @model_validator(mode="after")
    def _check(self):
        if isinstance(self.answer, str) and not (1 <= len(self.answer.strip()) <= 160):
            raise ValueError("answer text must be 1-160 characters")
        if isinstance(self.answer, list) and len(self.answer) > 8:
            raise ValueError("too many cards")
        return self


class ExpTalkPayload(_Strict):
    """村民的再講一次與反問（expedition §4.2，v12）：text 是 1–2 句回應；skip＝先不回答。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    stage: Literal["retell", "followup"]
    text: Optional[str] = None
    skip: bool = False

    @model_validator(mode="after")
    def _check(self):
        if not self.skip and not (self.text and 1 <= len(self.text.strip()) <= 160):
            raise ValueError("text must be 1-160 characters")
        return self


class ExpUseItemPayload(_Strict):
    item: Literal["hint", "map", "honey"]


# 互問（expedition §7）：兩位玩家各出一題、各答一題、各評一次
class ExpPeerInvitePayload(_Strict):
    user: str = Field(min_length=1, max_length=40)


class ExpChatPayload(_Strict):
    text: str = Field(min_length=1, max_length=100)


class ExpPeerReplyPayload(_Strict):
    peer_id: str = Field(min_length=1, max_length=40)
    accept: bool


class ExpPeerAskPayload(_Strict):
    peer_id: str = Field(min_length=1, max_length=40)
    point_id: str = Field(min_length=1, max_length=40)
    card: Literal["explain", "why", "example", "compare", "whatif"]
    text: str = Field(min_length=8, max_length=120)


class ExpPeerAnswerPayload(_Strict):
    peer_id: str = Field(min_length=1, max_length=40)
    level: int = Field(ge=1, le=3)
    text: str = Field(min_length=1, max_length=160)


class ExpPeerGradePayload(_Strict):
    peer_id: str = Field(min_length=1, max_length=40)
    verdict: Literal["ok", "partial", "wrong"]


class ExpPeerIdPayload(_Strict):
    peer_id: str = Field(min_length=1, max_length=40)


# 合作（expedition §4.1、§6.1）：集合、拼圖遺跡
class ExpEncounterPayload(_Strict):
    encounter_id: str = Field(min_length=1, max_length=40)


class ExpJigsawPlacePayload(_Strict):
    """把自己的一塊石塊放進第 slot 格（−1＝拿回手上）。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    card_id: str = Field(min_length=1, max_length=16)
    slot: int = Field(ge=-1, le=11)


class ExpJigsawAgreePayload(_Strict):
    encounter_id: str = Field(min_length=1, max_length=40)
    level: int = Field(ge=1, le=3)


# 海上砲戰（specs/naval.md）
class SeaSteerPayload(_Strict):
    x: float = Field(ge=-1000, le=1000)
    z: float = Field(ge=-1000, le=1000)
    heading: float = Field(ge=-1000, le=1000)


class SeaHelmPayload(_Strict):
    take: bool


class SeaDrawPayload(_Strict):
    action: Literal["fire", "repair"]


class SeaQidPayload(_Strict):
    qid: str = Field(min_length=1, max_length=40)


class SeaAnswerPayload(_Strict):
    """答案依題型：fog＝{sentence_id, choice}；chain＝卡片 id 的順序；quiz／scenario＝選項索引。"""
    qid: str = Field(min_length=1, max_length=40)
    level: int = Field(ge=1, le=3)
    answer: ExpFogAnswer | list[str] | int

    @model_validator(mode="after")
    def _check(self):
        if isinstance(self.answer, list) and len(self.answer) > 8:
            raise ValueError("too many cards")
        return self


CLIENT_PAYLOADS: dict[str, type[BaseModel]] = {
    "AUTH": AuthPayload,
    "LIST_ROOMS": EmptyPayload,
    "CREATE_ROOM": CreateRoomPayload,
    "JOIN_ROOM": JoinRoomPayload,
    "LEAVE_ROOM": EmptyPayload,
    "START_GAME": EmptyPayload,
    "ADVANCE": EmptyPayload,
    "RECALL": RecallPayload,
    "FIB_WRITE": FibWritePayload,
    "FIB_VOTE": FibVotePayload,
    "EXP_MOVE": ExpMovePayload,
    "EXP_INTERACT": ExpInteractPayload,
    "EXP_ANSWER": ExpAnswerPayload,
    "EXP_LEAVE_ENCOUNTER": EmptyPayload,
    "EXP_TALK": ExpTalkPayload,
    "EXP_USE_ITEM": ExpUseItemPayload,
    "EXP_PEER_INVITE": ExpPeerInvitePayload,
    "EXP_PEER_REPLY": ExpPeerReplyPayload,
    "EXP_PEER_ASK": ExpPeerAskPayload,
    "EXP_PEER_ANSWER": ExpPeerAnswerPayload,
    "EXP_PEER_GRADE": ExpPeerGradePayload,
    "EXP_PEER_CANCEL": ExpPeerIdPayload,
    "EXP_LOG": EmptyPayload,
    "EXP_CHAT": ExpChatPayload,
    "EXP_RALLY_START": ExpEncounterPayload,
    "EXP_JIGSAW_PLACE": ExpJigsawPlacePayload,
    "EXP_JIGSAW_AGREE": ExpJigsawAgreePayload,
    "SEA_STEER": SeaSteerPayload,
    "SEA_HELM": SeaHelmPayload,
    "SEA_DRAW": SeaDrawPayload,
    "SEA_ANSWER": SeaAnswerPayload,
    "SEA_CANCEL": SeaQidPayload,
    "HARBOR_ENTER": EmptyPayload,
    "HARBOR_LEAVE": EmptyPayload,
    "BOAT_MOVE": BoatMovePayload,
}

LOBBY_TYPES = {"LIST_ROOMS", "CREATE_ROOM", "JOIN_ROOM", "LEAVE_ROOM", "START_GAME"}
HARBOR_TYPES = {"HARBOR_ENTER", "HARBOR_LEAVE", "BOAT_MOVE"}   # 港口（大廳）裡的船，不需要在場次中

SERVER_TYPES = {
    "RESULT", "ERROR", "LOBBY_STATUS", "GAME_START", "STEP", "AI_STATUS", "LEARNING_UPDATE", "SCORE_REPORT",
    "DAILY_ITEMS", "RECALL_RESULT",
    "FIB_ROUND", "FIB_OPTIONS", "FIB_RESULT", "BOAT_UPDATE", "BOAT_BATCH", "BOAT_LEFT",
    "EXP_WORLD", "EXP_STATE", "EXP_PLAYERS", "EXP_PLAYER_LEFT", "EXP_ENCOUNTER_UPDATE", "EXP_RESULT", "EXP_CLEAR", "EXP_PEER", "EXP_CHAT", "EXP_SHARED", "EXP_TALK",
    "EXP_RALLY", "EXP_BATTLE", "EXP_JIGSAW",
    "SEA_START", "SEA_SHIP", "SEA_CREW", "SEA_EVENT", "SEA_RESULT", "SEA_END",
    "SESSION_PAUSED", "SESSION_RESUMED", "PEER_DISCONNECTED",
    "PEER_RECONNECTED", "SESSION_SYNC", "SESSION_END", "KICKED",
}


class ClientMessage(BaseModel):
    """已驗證的 Client 訊息。"""

    type: str
    req_id: Optional[int] = None
    payload: Any


def parse_client_message(raw: Any) -> ClientMessage:
    """驗證外層格式與 payload；失敗時拋出 ProtocolError(INVALID_MESSAGE)。"""
    if not isinstance(raw, dict):
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, "message must be an object")
    msg_type = raw.get("type")
    if msg_type not in CLIENT_PAYLOADS:
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, f"unknown type: {msg_type!r}")
    req_id = raw.get("req_id")
    if req_id is not None and not isinstance(req_id, int):
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, "req_id must be an integer")
    try:
        payload = CLIENT_PAYLOADS[msg_type].model_validate(raw.get("payload") or {})
    except ValidationError as exc:
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc.errors()[0].get("msg", "invalid"))) from exc
    return ClientMessage(type=msg_type, req_id=req_id, payload=payload)


def client_message(msg_type: str, payload: Optional[dict] = None, req_id: Optional[int] = None) -> dict:
    """建立 Client 送出的訊息（同時驗證 payload）。"""
    if msg_type not in CLIENT_PAYLOADS:
        raise ValueError(f"unknown client message type: {msg_type}")
    model = CLIENT_PAYLOADS[msg_type].model_validate(payload or {})
    return {"type": msg_type, "req_id": req_id, "payload": model.model_dump(mode="json")}


def server_message(msg_type: str, payload: Optional[dict] = None, req_id: Optional[int] = None) -> dict:
    if msg_type not in SERVER_TYPES:
        raise ValueError(f"unknown server message type: {msg_type}")
    return {"type": msg_type, "req_id": req_id, "payload": payload or {}}


def result(req_id: Optional[int], payload: Optional[dict] = None) -> dict:
    return server_message("RESULT", payload, req_id)


def error(req_id: Optional[int], code: ErrorCode, message: str = "") -> dict:
    return server_message("ERROR", {"code": code.value, "message": message or code.value}, req_id)
