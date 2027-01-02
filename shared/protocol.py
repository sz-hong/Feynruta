"""Server 與 Client 共用的通訊協定（specs/protocol.md 的實作）。

外層格式固定為 {"type": str, "req_id": int | None, "payload": dict}。
Client 送出的訊息以 parse_client_message() 驗證；Server 推送的訊息以 server_message() 建立。
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator, model_serializer, model_validator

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
    # EAI（specs/protocol.md §7、specs/expedition-sync.md §4、§5、ADR-0001 §5.4）
    STALE_REVISION = "STALE_REVISION"    # 控制項版次 rev 已過期；detail 帶 {control_id, rev: 目前值}
    CLIENT_OUTDATED = "CLIENT_OUTDATED"  # 未宣告 exp_ai_v1 卻要加入擴充房
    STORAGE_RETRY = "STORAGE_RETRY"      # 資料庫交易沒有寫入、狀態未改；detail 帶 {action_id}，可用同一 action_id 重送


class ProtocolError(Exception):
    """狀態機或大廳拒絕一個動作時拋出；傳輸層轉成 ERROR 訊息。"""

    def __init__(self, code: ErrorCode, message: str = "", detail: Optional[dict] = None):
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.message = message or code.value
        self.detail: dict = dict(detail or {})   # 併入 ERROR payload 的額外欄位（SPEC-EXP-SYNC §4.2）


class Step(str, Enum):
    # 築橋對戰／速橋的 BET、EXPLAIN、CHALLENGE、MARK、REPAIR 已移除（v9，specs/expedition.md §15）
    AI_PENDING = "AI_PENDING"
    SUMMARY = "SUMMARY"
    DAILY = "DAILY"
    FIB_WRITE = "FIB_WRITE"
    FIB_VOTE = "FIB_VOTE"
    EXPLORE = "EXPLORE"          # 島嶼探險（specs/expedition.md）
    NAVAL = "NAVAL"              # 海上砲戰（specs/naval.md）


_UNSAFE = frozenset([*range(0x202A, 0x202F), *range(0x2066, 0x206A), *range(0x00, 0x20), *range(0x7F, 0xA0),
                     *range(0x200B, 0x2010), 0x2060, 0xFEFF, 0x061C])   # W4-SEC-5：零寬與方向標記也算控制字元


def strip_unsafe(text: str, keep_newline: bool = True) -> str:
    """刪除雙向文字控制字元（U+202A–202E、U+2066–2069）、零寬與方向標記（U+200B–200F、U+2060、U+FEFF、U+061C，
    W4-SEC-5）與 C0／C1 控制字元（deployment.md 登入與註冊）。
    keep_newline：聊天文字保留 \n；帳號不保留。"""
    return "".join(ch for ch in text if ord(ch) not in _UNSAFE or (keep_newline and ch == "\n"))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Exact(_Strict):
    """EAI 訊息：只接受確切的 JSON 型別（"1"、true、2.0 不會轉成整數；"yes"、1 不會轉成布林）。"""
    model_config = ConfigDict(extra="forbid", strict=True)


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
    exp_ai_v1: bool = False      # Client 能力宣告（SPEC-EXP-SYNC §5）；只在 AUTH 回覆有 features 時才送
    pos_batch_v1: StrictBool = False   # W5m：收 EXP_PLAYERS_BATCH（AUTH features 有 pos_batch_v1 時才送）


class JoinRoomPayload(_Strict):
    code: str
    team: Literal["A", "B"]
    fresh: bool = False          # 登上探險島時開新的一局
    exp_ai_v1: bool = False      # Client 能力宣告（SPEC-EXP-SYNC §5）
    pos_batch_v1: StrictBool = False   # W5m：收 EXP_PLAYERS_BATCH（SPEC-PROTO 啟用與版本協商）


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


class ExpInteractPayload(_Exact):
    encounter_id: str = Field(min_length=1, max_length=40)
    path: Optional[Literal["solo_lab", "group_lab"]] = None   # EAI：擴充房建立實驗；省略走原講解


# ---------- EAI：同島實驗（specs/protocol.md「EAI 草案」、specs/expedition-sync.md §4） ----------

LAB_ACTIONS = ("join", "start", "predict", "observe", "leave", "move", "yield", "take", "evidence", "transfer")  # P0
LAB_ACTIONS_P1A = ("continue_solo", "role_yield", "draft", "draft_view")   # W4 P1-A：一人續做、讓出角色、草稿
LAB_ACTIONS_ALL = LAB_ACTIONS + LAB_ACTIONS_P1A                     # 伺服器接受的全部 action
_ID = r"^[A-Za-z0-9_-]{1,64}$"
_ID_RE = re.compile(_ID)
_ROLE = r"^[A-Za-z0-9_+-]{1,64}$"          # 角色（可組合，如 operator+observer）

# move/take 的 control_id 只接受登錄過的控制項（protocol「EAI P1-A」）。
# 預設是 P0 日影的 sun 加上 W4 證據卡實驗的四個；內容包登錄器在啟動時用 register_lab_control_ids 擴充。
LAB_CONTROL_IDS: set[str] = {"sun", "page", "mark", "compare", "reason_draft"}
# 草稿內容的鍵（protocol line 439）：推播與快照裡任何層級都不得出現。has_draft、draft_peer、reason_draft 之類不是。
DRAFT_CONTENT_KEYS = frozenset({"draft", "drafts", "draft_text"})


def register_lab_control_ids(ids) -> None:
    """登錄實驗控制項（啟動時由內容包登錄器呼叫）；id 不合 _ID 格式就拋 ValueError，整批不登錄。"""
    ids = list(ids)
    bad = [i for i in ids if not isinstance(i, str) or not _ID_RE.match(i) or i in DRAFT_CONTENT_KEYS]
    if bad:
        raise ValueError(f"invalid control ids: {bad!r}")
    LAB_CONTROL_IDS.update(ids)

_LAB_FIELDS: dict[str, tuple[frozenset, frozenset]] = {      # action -> (必填, 選填)
    "join": (frozenset(), frozenset()),
    "start": (frozenset(), frozenset()),
    "observe": (frozenset(), frozenset()),
    "leave": (frozenset(), frozenset()),
    "yield": (frozenset(), frozenset()),
    "predict": (frozenset({"choice_id", "level"}), frozenset({"use_charm"})),
    "move": (frozenset({"control_id", "value_id", "rev"}), frozenset()),
    "take": (frozenset({"control_id", "rev"}), frozenset()),
    "evidence": (frozenset({"item_id", "choice_ids"}), frozenset()),
    "transfer": (frozenset({"item_id", "choice_ids"}), frozenset()),
    "continue_solo": (frozenset(), frozenset()),
    "role_yield": (frozenset(), frozenset()),
    "draft": (frozenset({"text"}), frozenset()),
    "draft_view": (frozenset({"user"}), frozenset()),
}
_LAB_COMMON = frozenset({"lab_id", "action_id", "action"})
DRAFT_MAX = 200
_MARKUP = re.compile(r"<[/!?A-Za-z][^<>]*>")      # 只認標記；「上午<中午」「3 < 5」是玩家的比較，不刪


def clean_draft(text: str) -> str:
    """草稿文字（protocol「EAI P1-A」draft）：strip_unsafe 刪控制字元；<…> 標記重複刪到不再變化，
    再把殘留的 <、> 換成全形（W4-SEC-2，沒關上的標記失效，比較大小的意思留著）；去頭尾空白；保留換行。"""
    out = strip_unsafe(text)
    while True:
        nxt = _MARKUP.sub("", out)
        if nxt == out:
            break
        out = nxt
    return out.replace("<", "＜").replace(">", "＞").strip()


class ExpLabPayload(_Exact):
    """EXP_LAB：每個 action 只接受自己的欄位（多餘欄位、缺欄位一律 INVALID_MESSAGE）。

    不得附帶玩家身分、傷害、正解、判定；predict 的 use_charm 省略時補成 false，
    讓「補齊預設值後的 payload」在去重雜湊中一致（SPEC-EXP-SYNC §4.1、AC-SYNC-15）。"""
    lab_id: str = Field(pattern=_ID)
    action_id: str = Field(pattern=_ID)
    action: Literal["join", "start", "predict", "observe", "leave", "move", "yield", "take", "evidence", "transfer",
                    "continue_solo", "role_yield", "draft", "draft_view"]
    choice_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    level: Optional[int] = Field(default=None, ge=1, le=3)
    use_charm: Optional[bool] = None
    control_id: Optional[str] = Field(default=None, pattern=_ID)   # 必須在 LAB_CONTROL_IDS 裡（見 _check）
    value_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    rev: Optional[int] = Field(default=None, ge=0, le=2**31 - 1)
    item_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    choice_ids: Optional[list[str]] = Field(default=None, min_length=1, max_length=8)
    text: Optional[str] = Field(default=None, min_length=1, max_length=DRAFT_MAX)   # draft：清理後 1–200 字
    user: Optional[str] = Field(default=None, min_length=1, max_length=40)          # draft_view：草稿作者

    @field_validator("text", mode="before")
    @classmethod
    def _clean_text(cls, v):
        return clean_draft(v) if isinstance(v, str) else v       # 先清理再檢查長度（清完變空 → INVALID_MESSAGE）

    @model_validator(mode="after")
    def _check(self):
        required, optional = _LAB_FIELDS[self.action]
        present = set(self.model_fields_set) - _LAB_COMMON          # 寫成 null 也算帶了這個欄位（§4.2）
        extra = present - required - optional
        if extra:
            raise ValueError(f"fields not allowed for {self.action}: {sorted(extra)}")
        missing = {k for k in required if getattr(self, k) is None}
        if missing:
            raise ValueError(f"missing fields for {self.action}: {sorted(missing)}")
        if self.control_id is not None and self.control_id not in LAB_CONTROL_IDS:
            raise ValueError(f"unknown control_id: {self.control_id}")
        if self.choice_ids is not None:
            if len(set(self.choice_ids)) != len(self.choice_ids) or any(not (1 <= len(c) <= 40) for c in self.choice_ids):
                raise ValueError("choice_ids must be 1-8 distinct ids")
        if self.action == "predict" and self.use_charm is None:
            self.use_charm = False
        return self


class ExpFogAnswer(_Strict):
    sentence_id: Optional[str] = None
    choice: Optional[int] = None


class ExpAnswerPayload(_Strict):
    """答案依題型：talk＝文字；fog＝{sentence_id, choice}；chain＝卡片 id 的順序；quiz／scenario＝選項索引。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    level: int = Field(ge=1, le=3)
    answer: ExpFogAnswer | list[str] | int | str
    use_charm: bool = False
    input_mode: Literal["text", "voice"] = "text"      # G11 預留：只記錄，不影響判定（protocol「EAI W5（G08）」）

    @model_validator(mode="after")
    def _check(self):
        if isinstance(self.answer, str) and not (1 <= len(self.answer.strip()) <= 160):
            raise ValueError("answer text must be 1-160 characters")
        if isinstance(self.answer, list) and len(self.answer) > 8:
            raise ValueError("too many cards")
        if self.input_mode == "voice" and not isinstance(self.answer, str):
            raise ValueError("input_mode voice goes with a text answer only")
        return self


class ExpTalkPayload(_Strict):
    """村民的再講一次與反問（expedition §4.2，v12）：text 是 1–2 句回應；skip＝先不回答。
    I-12：追問 modality = "choice" 時以 choice_id 取代 text（只在 followup；兩者擇一）。選項是否屬於本題由狀態機查。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    stage: Literal["retell", "followup"]
    text: Optional[str] = None
    choice_id: Optional[str] = Field(None, pattern=_ID)
    skip: bool = False
    input_mode: Literal["text", "voice"] = "text"      # G11 預留：只記錄，不影響判定

    @model_validator(mode="after")
    def _check(self):
        if self.input_mode == "voice" and (self.skip or self.text is None):
            raise ValueError("input_mode voice goes with text only")
        if self.skip:
            return self
        if self.choice_id is not None:
            if self.text is not None:
                raise ValueError("send either text or choice_id, not both")
            if self.stage != "followup":
                raise ValueError("choice_id is only for a followup")
            return self
        if not (self.text and 1 <= len(self.text.strip()) <= 160):
            raise ValueError("text must be 1-160 characters")
        return self


class ExpUseItemPayload(_Strict):
    item: Literal["hint", "map", "honey"]


# 互問（expedition §7）：兩位玩家各出一題、各答一題、各評一次
class ExpPeerInvitePayload(_Strict):
    user: str = Field(min_length=1, max_length=40)


class ExpChatPayload(_Strict):
    text: str = Field(min_length=1, max_length=100)

    @field_validator("text", mode="before")
    @classmethod
    def _clean(cls, v):
        return strip_unsafe(v) if isinstance(v, str) else v          # 先刪再檢查長度（刪完變空 → INVALID_MESSAGE）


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
class ExpEncounterPayload(_Exact):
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


# ---------- EAI P1-A（W4）：導演、學徒、閒置指路、證據卡視圖（protocol「EAI P1-A（W4）」） ----------

class ExpGuidePayload(_Exact):
    """C→S EXP_GUIDE：學徒的跟隨／隱藏／靜音／求助。"""
    action: Literal["follow", "hidden", "muted", "help"]


class ExpDirectorMsg(_Exact):
    """S→C EXP_DIRECTOR：只送本人；不帶任何人的身分、分數或判定。"""
    suggestion_id: str = Field(pattern=_ID)
    intent: str = Field(pattern=_ID)
    reason_key: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=200)
    option_id: Optional[str] = Field(pattern=_ID)
    point_id: Optional[str] = Field(pattern=_ID)


class GuideMemory(_Exact):
    concept_id: str = Field(min_length=1, max_length=64)
    point_id: str = Field(min_length=1, max_length=64)
    state: str = Field(min_length=1, max_length=32)


class GuideLine(_Exact):
    intent_id: str = Field(pattern=_ID)
    template_id: str = Field(pattern=_ID)
    text: str = Field(max_length=200)
    source: Literal["template", "ai"]
    cite: Optional[str] = Field(None, max_length=120)      # I-13：示範（intent_id = "demo"）的出處，str 或 null

    @model_serializer(mode="wrap")
    def _omit_null_cite(self, handler):
        out = handler(self)
        if out.get("cite") is None:
            out.pop("cite", None)                          # 未帶與 null 同義：輸出時省略，舊的訊息原樣不變
        return out


class ExpGuideMsg(_Exact):
    """S→C EXP_GUIDE（也是 C→S EXP_GUIDE 的 RESULT.guide）。"""
    turn_id: int = Field(ge=0)
    mode: Literal["follow", "hidden", "muted"]
    memory: list[GuideMemory] = Field(max_length=16)
    line: Optional[GuideLine]


class ExpGuideResult(_Exact):
    guide: ExpGuideMsg


class IdleLandmark(_Exact):
    landmark_id: str = Field(pattern=_ID)
    zone: int = Field(ge=0)


class ExpIdleResult(_Exact):
    """C→S EXP_IDLE 的 RESULT：每次造訪每區最多一個地標，之後是 null。"""
    landmark: Optional[IdleLandmark]


class PickReason(_Exact):
    reason_key: str = Field(min_length=1, max_length=80)
    point_id: Optional[str] = Field(pattern=_ID)


class LabCard(_Exact):
    card_id: str = Field(pattern=_ID)
    title: str = Field(max_length=80)
    seen: bool
    text: Optional[str] = Field(default=None, max_length=600)
    date: Optional[str] = Field(default=None, max_length=40)
    source: Optional[str] = Field(default=None, max_length=80)


class PracticeNoticeView(_Exact):
    """PM-3 虛構練習標示（view.notice，I-16：只有 {label, text}）。"""
    label: str = Field(min_length=1, max_length=20)
    text: str = Field(min_length=1, max_length=80)


class LabView(_Exact):
    """EXP_LAB.lab.view 白名單：不可帶正解、排序答案、排除判定等欄位。"""
    model: str = Field(pattern=_ID)
    cards: Optional[list[LabCard]] = Field(default=None, max_length=32)
    seen: Optional[list[str]] = Field(default=None, max_length=32)
    notice: Optional[PracticeNoticeView] = None


class LabMember(_Exact):
    """EXP_LAB.lab.members[] 白名單：has_draft 只表示已送出草稿，永遠不帶內容。"""
    user: str = Field(min_length=1, max_length=40)
    status: str = Field(pattern=_ID)
    online: bool
    role: Optional[str] = Field(default=None, pattern=_ROLE)
    has_draft: Optional[bool] = None


class ExpLabDraft(_Exact):
    """RESULT.private.draft（draft／draft_view 的回覆，只給單一請求者）。"""
    author: str = Field(min_length=1, max_length=40)
    role: str = Field(pattern=_ROLE)
    text: str = Field(min_length=1, max_length=DRAFT_MAX)


# ---------------------------------------------------------------- W5 G08：關主作答方式（protocol「EAI W5（G08）」）

BOSS_MODE_OPTIONS = ("free", "compose")
BOSS_ROUND_MAX = 64
UNANSWERED_REASONS = ("skipped", "timeout", "disconnected")
# 只在本人的 EXP_BATTLE 副本（頂層）；公開 battle 與推播類型任何層級都不得出現
BOSS_OWNER_KEYS = frozenset({"mode_offer", "my_mode", "next_question", "unanswered"})
_BOSS_OWNER_FREE_TYPES = frozenset({"EXP_RALLY", "EXP_ENCOUNTER_UPDATE", "EXP_WORLD", "EXP_PLAYERS", "EXP_SHARED",
                                    "EXP_SCENE", "EXP_LAB", "EXP_PLAYERS_BATCH"})


class ExpBossModePayload(_Exact):
    """C→S：ready＝選擇畫面已可操作（起算倒數）；free／compose＝作答方式；skip＝這回合先跳過。"""
    encounter_id: str = Field(min_length=1, max_length=40)
    round: int = Field(ge=1, le=BOSS_ROUND_MAX)
    mode: Literal["ready", "free", "compose", "skip"]


class ModeOffer(_Exact):
    """EXP_BATTLE.mode_offer（本人）：不含題目、重點、概念或證據。left_s = null：不限時或尚未起算。"""
    round: int = Field(ge=1, le=BOSS_ROUND_MAX)
    options: list[Literal["free", "compose"]] = Field(min_length=1, max_length=2)
    can_skip: bool
    left_s: Optional[int] = Field(ge=0, le=3600)

    @model_validator(mode="after")
    def _distinct(self):
        if len(set(self.options)) != len(self.options):
            raise ValueError("mode_offer.options must be distinct")
        return self


class ComposeEvidence(_Exact):
    evidence_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class ComposeRevealCard(_Exact):
    """揭曉時顯示的一張證據卡（出處可展開）。"""
    evidence_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=120)


class ComposeDifference(_Exact):
    """規則找出的一個關鍵差異：由左到右第一個和顯示順序不同的位置。玩家放的是干擾卡 → distractor（reason 是主題包
    審核過的干擾理由，沒有就 null）；否則 misplaced。不含生成文字。"""
    kind: Literal["distractor", "misplaced"]
    slot: int = Field(ge=0, le=7)
    evidence_id: str = Field(pattern=_ID)          # 玩家在這一格放的卡
    expected_id: str = Field(pattern=_ID)          # 顯示的合法順序在這一格的卡
    reason: Optional[str] = Field(None, min_length=1, max_length=80)


class ComposeReveal(_Exact):
    """EXP_ANSWER 組句作答的 RESULT.result.compose_reveal（只送本人，作答之後才有）。
    order：玩家排出的那一種合法順序（matched）；沒排對就是最接近的一種（同位置相同最多，平手取主題包順序第一個）。
    one_of_several：判準有多種合法順序（Client 標「其中一種排法」）。difference：沒排對時恰好一個；排對時 null。"""
    order: list[ComposeRevealCard] = Field(min_length=1, max_length=8)
    matched: bool
    one_of_several: bool
    difference: Optional[ComposeDifference]

    @model_validator(mode="after")
    def _check(self):
        if self.matched != (self.difference is None):
            raise ValueError("difference is present exactly when the order was not matched")
        if self.difference is not None:
            if self.difference.slot >= len(self.order):
                raise ValueError("difference.slot is outside the order")
            if self.order[self.difference.slot].evidence_id != self.difference.expected_id:
                raise ValueError("difference.expected_id must be the shown card at that slot")
            if self.difference.reason is not None and self.difference.kind != "distractor":
                raise ValueError("only a distractor carries a reason")
            shown = {c.evidence_id for c in self.order}
            if (self.difference.kind == "distractor") == (self.difference.evidence_id in shown):
                raise ValueError("a distractor is a card outside the shown order; a misplaced card is in it")
        return self


def check_compose_reveal(payload: Mapping) -> None:
    """lab-engine 送出前自驗；不合格拋 ValueError。"""
    try:
        ComposeReveal.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid compose_reveal: {exc.errors()[0].get('msg', 'invalid')}") from exc


class ComposeQuestion(_Exact):
    """組句題（next_question，mode = compose）：不得含正確順序、干擾說明、範例、審核狀態或出處。"""
    qtype: Literal["talk"]
    mode: Literal["compose"]
    point_id: str = Field(pattern=_ID)
    point_name: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=300)
    evidence: list[ComposeEvidence] = Field(min_length=2, max_length=12)
    slots: int = Field(ge=1, le=8)

    @model_validator(mode="after")
    def _check(self):
        ids = [e.evidence_id for e in self.evidence]
        if len(set(ids)) != len(ids):
            raise ValueError("evidence ids must be distinct")
        if self.slots > len(ids):
            raise ValueError("slots must not exceed the evidence cards")
        return self


class BossUnanswered(_Exact):
    round: int = Field(ge=1, le=BOSS_ROUND_MAX)
    reason: Literal["skipped", "timeout", "disconnected"]


class ExpBossModeResult(_Exact):
    """EXP_BOSS_MODE 的 RESULT：mode_offer 與 my_mode 恰好一個；next_question 只跟 free／compose。"""
    mode_offer: Optional[ModeOffer] = None
    my_mode: Optional[Literal["free", "compose", "skip"]] = None
    next_question: Optional[dict] = None
    unanswered: Optional[BossUnanswered] = None

    @model_validator(mode="after")
    def _check(self):
        if (self.mode_offer is None) == (self.my_mode is None):
            raise ValueError("send exactly one of mode_offer and my_mode")
        if (self.next_question is not None) != (self.my_mode in BOSS_MODE_OPTIONS):
            raise ValueError("next_question goes with my_mode free or compose only")
        if self.unanswered is not None and self.my_mode != "skip":
            raise ValueError("unanswered goes with my_mode skip only")
        return self


def _check_boss_owner(payload: dict) -> None:
    """本人的 EXP_BATTLE 副本或 EXP_BOSS_MODE 的 RESULT：欄位彼此一致；組句題以 ComposeQuestion 驗證。"""
    offer, mode, q = payload.get("mode_offer"), payload.get("my_mode"), payload.get("next_question")
    if offer is not None:
        ModeOffer.model_validate(offer)
        if q is not None or mode is not None:
            raise ValueError("mode_offer comes before the question and before a mode is chosen")
        if payload.get("pick_reason") is not None:        # pick_reason 帶 point_id：選方式前不洩題目重點
            raise ValueError("pick_reason must not come with mode_offer (it names the point before the choice)")
    if mode is not None and mode not in ("free", "compose", "skip"):
        raise ValueError("my_mode must be free, compose or skip")
    if isinstance(q, dict):
        if q.get("mode") == "compose" or mode == "compose":
            if mode not in (None, "compose"):
                raise ValueError("next_question does not match my_mode")
            ComposeQuestion.model_validate(q)
    elif q is not None and mode is not None:
        raise ValueError("next_question must be an object")
    if mode == "skip" and q is not None:
        raise ValueError("a skipped round has no question")
    if payload.get("unanswered") is not None:
        BossUnanswered.model_validate(payload["unanswered"])


def check_boss_entry_result(payload: dict) -> None:
    """EXP_INTERACT／EXP_RALLY_START 的 RESULT（本人進關主戰的樣子）：帶本人欄位時同 EXP_BATTLE 本人副本的規則；
    不合格拋 ValueError。"""
    if not isinstance(payload, dict):
        return
    if any(k in payload for k in BOSS_OWNER_KEYS):
        try:
            _check_boss_owner(payload)
        except ValidationError as exc:
            raise ValueError(f"invalid boss entry result: {exc.errors()[0].get('msg', 'invalid')}") from exc


def check_boss_mode_result(payload: dict) -> None:
    """EXP_BOSS_MODE 的 RESULT（lab-engine 回傳、Hub 送出前）；不合格拋 ValueError。"""
    try:
        ExpBossModeResult.model_validate(payload)
        _check_boss_owner(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid EXP_BOSS_MODE result: {exc.errors()[0].get('msg', 'invalid')}") from exc


def check_compose_answer(answer, question: Mapping) -> list[str]:
    """組句題的 EXP_ANSWER.answer：證據 ID 不重複、長度等於 slots、都在本題 evidence 裡；否則 INVALID_MESSAGE。"""
    ids = {e["evidence_id"] for e in question.get("evidence") or ()}
    if (not isinstance(answer, list) or len(answer) != question.get("slots")
            or len(set(answer)) != len(answer) or any(not isinstance(a, str) or a not in ids for a in answer)):
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, "compose answer must order distinct evidence ids, one per slot")
    return list(answer)


class FollowupChoice(_Exact):
    choice_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class FollowupView(_Exact):
    """I-12：companion Followup.public()（EXP_STATE.talk.followup、實驗 result.followup）。不含答案卡、正解、更正、迷思 ID。"""
    intent: str = Field(pattern=_ID)
    asker: Literal["apprentice", "villager", "monster"]          # monster：W5 G08 迷霧怪證據追問
    card: str = Field(pattern=_ID)
    prompt: str = Field(min_length=1, max_length=300)
    modality: Literal["text", "choice"]
    point_name: str = Field(max_length=80)
    bonus_eligible: bool
    choices: Optional[list[FollowupChoice]] = Field(None, min_length=2, max_length=8)
    allow_text: bool = False                     # W5 G08：選項之外也可文字回應（迷霧追問）

    @model_validator(mode="after")
    def _choices_iff_choice(self):
        if (self.modality == "choice") != (self.choices is not None):
            raise ValueError("choices go with modality 'choice' only")
        return self


class TalkCorrection(_Exact):
    """I-12：talk_result.correction（略過、離開或答錯時；只送本人）。"""
    correction: str = Field(min_length=1, max_length=600)
    source: str = Field(max_length=120)


def check_talk_result(payload: dict) -> None:
    """EXP_TALK 的 RESULT（talk_result）或 S→C EXP_TALK：correction 是物件時以 TalkCorrection 驗證。
    舊的字串形式（correction: str＋source: str）在狀態機改完之前仍接受。"""
    res = payload.get("talk_result", payload) if isinstance(payload, dict) else None
    if isinstance(res, dict) and isinstance(res.get("correction"), dict):
        TalkCorrection.model_validate(res["correction"])


def _check_lab_private(private) -> None:
    if isinstance(private, dict) and "can_continue_solo" in private and type(private["can_continue_solo"]) is not bool:
        raise ValueError("private.can_continue_solo must be a bool")       # I-14


def check_lab_members(lab) -> None:
    """lab.members[] 白名單（LabMember）；不合格拋 ValueError。Hub 在送出 EXP_LAB 推播與 RESULT 前呼叫。"""
    if isinstance(lab, dict):
        for m in lab.get("members") or ():
            LabMember.model_validate(m)


DRAFT_ACTIONS = frozenset({"draft", "draft_view"})


def check_lab_result(payload: dict, action: Optional[str] = None) -> None:
    """EXP_LAB 的 RESULT：members 白名單；private.draft 的形狀；I-14 can_continue_solo 是 bool；
    I-15 draft／draft_view 的 private 只有 {draft}；追問（followup）以 FollowupView 驗證。錯了拋 ValueError。"""
    check_lab_members(payload.get("lab"))
    private = payload.get("private")
    if action in DRAFT_ACTIONS and not (isinstance(private, dict) and set(private) == {"draft"}):
        raise ValueError(f"{action} RESULT.private must hold only the draft")
    if isinstance(private, dict) and "draft" in private:
        ExpLabDraft.model_validate(private["draft"])
    _check_lab_private(private)
    _check_followups(payload)


_DRAFT_FREE_TYPES = frozenset({"EXP_LAB", "EXP_STATE", "EXP_WORLD", "EXP_SCENE"})   # 推播與重連快照


def _draft_key(obj, depth: int = 0, controls: bool = False) -> Optional[str]:
    """payload 裡的草稿內容鍵（DRAFT_CONTENT_KEYS，精確比對；has_draft 等只是名稱相近的鍵不算）；沒有回 None。
    controls 對照表的鍵若是登錄過的控制項 id 一律放行（值照樣檢查）。"""
    if depth > 12:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in DRAFT_CONTENT_KEYS and not (controls and k in LAB_CONTROL_IDS):
                return k
            hit = _draft_key(v, depth + 1, controls=(k == "controls" and isinstance(v, dict)))
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _draft_key(v, depth + 1)
            if hit:
                return hit
    return None


# ---------- EAI W5（G10）：回港卡、登島目標、回顧（protocol「EAI W5（G10）」） ----------

PORT_KINDS = ("try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due", "sure_wrong", "none")
PortKind = Literal["try_yourself", "supported_retry", "transfer", "teach_check", "lesson_due", "sure_wrong", "none"]
_KEY = r"^[A-Za-z0-9_.-]{1,64}$"          # 句框／理由鍵（lab-engine 用 next.try_yourself、port.none 這種帶點的鍵）
_FACT_ID = r"^[A-Za-z0-9_.:-]{1,128}$"    # 回顧事實＝本人本趟的事件 ID（帶冒號）


class PortTarget(_Exact):
    """卡片目標只帶概念／重點與區域提示；不帶 encounter_id（再登島是新島）。"""
    concept_id: str = Field(pattern=_ID)
    point_id: str = Field(pattern=_ID)
    zone: Optional[int] = Field(None, ge=0)
    context_id: Optional[str] = Field(None, pattern=_ID)     # 遷移卡（W5-11）：所選的反推情境
    variant_id: Optional[str] = Field(None, pattern=_ID)


TEACH_CHECK_ACTIONS = ("change_condition", "missing_evidence", "finish")


class TeachCheckRule(_Exact):
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=600)
    source: str = Field(max_length=120)


class TeachCheckScene(_Exact):
    variant_id: str = Field(pattern=_ID)
    prompt: str = Field(min_length=1, max_length=300)


class TeachCheckChoice(_Exact):
    choice_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class TeachCheckCard(_Exact):
    card_id: str = Field(pattern=_ID)
    text: str = Field(min_length=1, max_length=200)


class TeachCheckResult(_Exact):
    verdict: Literal["ok", "wrong"]
    picked: str = Field(pattern=_ID)
    missing: TeachCheckCard
    correction: str = Field(min_length=1, max_length=600)
    source: str = Field(max_length=120)


class TeachCheckView(_Exact):
    """W5-4：companion apprentice.TeachCheck.public()（學徒示範、玩家檢查）。result 只在玩家指出證據之後才有。"""
    concept_id: str = Field(pattern=_ID)
    point_id: str = Field(pattern=_ID)
    speaker: Literal["apprentice"]
    rule: TeachCheckRule
    scene: TeachCheckScene
    claim: TeachCheckChoice
    shown: list[TeachCheckCard] = Field(min_length=1, max_length=8)
    evidence_choices: list[TeachCheckCard] = Field(min_length=2, max_length=8)
    actions: list[Literal["change_condition", "missing_evidence", "finish"]] = Field(max_length=3)
    result: Optional[TeachCheckResult]
    no_more_conditions: bool
    done: bool

    @model_validator(mode="after")
    def _consistent(self):
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("actions must not repeat")
        if self.result is not None and "missing_evidence" in self.actions:
            raise ValueError("result appears only after the player has picked the evidence")
        if self.result is not None and self.result.picked not in {c.card_id for c in self.evidence_choices}:
            raise ValueError("result.picked must be one of evidence_choices")
        if self.done and self.actions:
            raise ValueError("a finished check offers no actions")
        if not self.done and "finish" not in self.actions:
            raise ValueError("an open check can always finish")
        if self.no_more_conditions and "change_condition" in self.actions:
            raise ValueError("no condition left to change")
        return self


class PortCard(_Exact):
    """S→C EXP_PORT_CARD（只送本人）。"""
    pack_id: str = Field(pattern=_ID)
    card_id: str = Field(pattern=_ID)
    kind: PortKind
    template_id: str = Field(pattern=_KEY)
    text: str = Field(max_length=200)
    target: Optional[PortTarget]
    reason_key: str = Field(pattern=_KEY)

    @model_validator(mode="after")
    def _target_iff_kind(self):
        if (self.kind == "none") != (self.target is None):
            raise ValueError("target is null exactly when kind is 'none'")
        if self.kind != "none" and not self.text:
            raise ValueError("only a 'none' card may have no text")
        return self


class ExpPortChoicePayload(_Exact):
    """C→S EXP_PORT_CHOICE：只在港口有效。"""
    card_id: str = Field(pattern=_ID)
    action: Literal["accept", "decline"]


class ExpPortCheckPayload(_Exact):
    """C→S EXP_PORT_CHECK（房內，W5-4）：登島目標是學徒檢查時的一步。action 省略＝開始（已開始就重送同一畫面）；
    choice_id 只有 missing_evidence 帶、而且必帶。"""
    action: Optional[Literal["change_condition", "missing_evidence", "finish"]] = None
    choice_id: Optional[str] = Field(None, pattern=_ID)

    @model_validator(mode="after")
    def _choice_iff_evidence(self):
        if (self.action == "missing_evidence") != (self.choice_id is not None):
            raise ValueError("choice_id goes with missing_evidence only")
        return self


class LandingGoal(_Exact):
    """EXP_STATE.private.landing_goal：每趟算一次後凍結。"""
    goal_id: str = Field(pattern=_ID)
    kind: PortKind
    state: Literal["landed", "swapped", "free"]       # W5-17：lab-engine 填，Client 不推斷
    encounter_id: Optional[str] = Field(pattern=_ID)
    zone: Optional[int] = Field(ge=0)
    template_id: str = Field(pattern=_KEY)
    text: str = Field(min_length=1, max_length=200)
    from_card: bool

    @model_validator(mode="after")
    def _zone_with_encounter(self):
        if self.state == "free":
            if self.encounter_id is not None or self.zone is not None:
                raise ValueError("a free-explore goal has no encounter and no zone")
        elif self.encounter_id is not None and self.zone is None:
            raise ValueError("a goal tied to an encounter has a zone")
        return self


class RecapFact(_Exact):
    fact_id: str = Field(pattern=_FACT_ID)
    kind: Optional[Literal["success", "repair", "next"]] = None
    text: str = Field(min_length=1, max_length=200)


class Recap(_Exact):
    """EXP_CLEAR 與 EXP_LOG RESULT 的 recap（只本人）。本趟沒有可說的事實時 facts 為空（不創造沒做過的事）。"""
    facts: list[RecapFact] = Field(max_length=3)
    source: Literal["rule", "ai"]


class ExpRecapPayload(_Exact):
    """S→C EXP_RECAP（W5-16，只送本人）：lab-engine 採用的 AI 回顧，取代同一趟畫面上的規則回顧。"""
    visit_id: str = Field(pattern=_ID)
    recap: Recap

    @model_validator(mode="after")
    def _ai_only(self):
        if self.recap.source != "ai":
            raise ValueError("EXP_RECAP carries only an adopted AI recap")
        return self


class PortCheckResult(_Exact):
    teach_check: Optional[TeachCheckView]


def check_port_check_result(payload: dict) -> None:
    """EXP_PORT_CHECK 的 RESULT：恰好 {teach_check: TeachCheckView | null}（不帶 companion 的 state）。"""
    PortCheckResult.model_validate(payload)


def check_log_result(payload: dict) -> None:
    """EXP_LOG 的 RESULT：帶 recap（非 null）時以 Recap 驗證。"""
    if isinstance(payload, dict) and payload.get("recap") is not None:
        Recap.model_validate(payload["recap"])


# W5：只屬本人的回港欄位。房間共用的推播（EXP_LAB、EXP_WORLD、EXP_SCENE）任何層級都不得出現。
PORT_PRIVATE_KEYS = frozenset({"port", "port_card", "landing_goal", "recap", "declined", "last_context", "recap_used",
                               "seen_variants", "teach_check"})
_PORT_FREE_TYPES = frozenset({"EXP_LAB", "EXP_WORLD", "EXP_SCENE"})


def _key_in(obj, keys, depth: int = 0) -> Optional[str]:
    if depth > 12:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys:
                return k
            hit = _key_in(v, keys, depth + 1)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _key_in(v, keys, depth + 1)
            if hit:
                return hit
    return None


# I-12：追問的答案欄位。推播與快照（_DRAFT_FREE_TYPES）任何層級都不得出現。
FOLLOWUP_SECRET_KEYS = frozenset({"answer_card", "answer_choice", "wrongs", "misconception_id", "misconception_ids",
                                  "misconception_candidates"})


def _secret_key(obj, depth: int = 0) -> Optional[str]:
    if depth > 12:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FOLLOWUP_SECRET_KEYS:
                return k
            hit = _secret_key(v, depth + 1)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = _secret_key(v, depth + 1)
            if hit:
                return hit
    return None


def _check_followups(obj, depth: int = 0) -> None:
    """任何層級名為 followup 的物件都是 Followup.public()（FollowupView）。"""
    if depth > 12:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "followup" and isinstance(v, dict):
                FollowupView.model_validate(v)
            else:
                _check_followups(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _check_followups(v, depth + 1)


def _check_talk_state(talk) -> None:
    """EXP_STATE.talk 在追問這一步：更正與出處在作答（或略過）之前不得出現（SPEC-EXP-AI §3.1、I-12）。"""
    if isinstance(talk, dict) and talk.get("stage") == "followup":
        for k in ("correction", "source"):
            if k in talk:
                raise ValueError(f"EXP_STATE.talk must not carry {k} before the followup is answered")


POS_BATCH_FEATURE = "pos_batch_v1"
POS_BATCH_MAX = 16


class PlayerPos(_Exact):
    """EXP_PLAYERS_BATCH 的一筆：某人的最新位置（同 EXP_PLAYERS，沒有 joined）。"""
    user: str = Field(min_length=1, max_length=64)
    x: float
    z: float
    heading: float
    age_ms: int = Field(ge=0, le=1000)          # Server 收到這次移動到送出這則的毫秒數（Client 依時間內插）


class ExpPlayersBatchMsg(_Exact):
    """S→C EXP_PLAYERS_BATCH（W5m）：每人最多一筆。"""
    players: list[PlayerPos] = Field(min_length=1, max_length=POS_BATCH_MAX)

    @model_validator(mode="after")
    def _one_each(self):
        if len({p.user for p in self.players}) != len(self.players):
            raise ValueError("EXP_PLAYERS_BATCH: one entry per player")
        return self


PRIVATE_ONLY_TYPES = frozenset({"EXP_DIRECTOR", "EXP_GUIDE", "EXP_PORT_CARD", "EXP_RECAP"})


def is_private_only(message: dict) -> bool:
    """這則 S→C 訊息只能送給單一玩家（to_user）嗎？EXP_BATTLE 帶 pick_reason 或 G08 本人欄位的副本也算。"""
    t = message.get("type")
    if t in PRIVATE_ONLY_TYPES:
        return True
    payload = message.get("payload") or {}
    return t == "EXP_BATTLE" and ("pick_reason" in payload or any(k in payload for k in BOSS_OWNER_KEYS))


def _check_server_payload(msg_type: str, payload: dict) -> None:
    """新增的 S→C 訊息在送出前驗證（錯了拋 ValueError，是伺服器程式錯誤）。"""
    if msg_type in _PORT_FREE_TYPES:
        hit = _key_in(payload, PORT_PRIVATE_KEYS)
        if hit:
            raise ValueError(f"{msg_type} must not carry the player's port fields (key {hit!r})")
    if msg_type == "EXP_PORT_CARD":
        PortCard.model_validate(payload)
    elif msg_type == "EXP_RECAP":
        ExpRecapPayload.model_validate(payload)
    elif msg_type == "EXP_STATE":
        private = payload.get("private")
        if isinstance(private, dict) and private.get("landing_goal") is not None:
            LandingGoal.model_validate(private["landing_goal"])
    elif msg_type == "EXP_CLEAR":
        if payload.get("recap") is not None:
            Recap.model_validate(payload["recap"])
    if msg_type == "EXP_PLAYERS_BATCH":
        ExpPlayersBatchMsg.model_validate(payload)
    if msg_type == "EXP_DIRECTOR":
        ExpDirectorMsg.model_validate(payload)
    elif msg_type == "EXP_GUIDE":
        ExpGuideMsg.model_validate(payload)
    elif msg_type == "EXP_BATTLE":
        if payload.get("pick_reason") is not None:
            PickReason.model_validate(payload["pick_reason"])
        hit = _key_in(payload.get("battle"), BOSS_OWNER_KEYS)
        if hit:
            raise ValueError(f"the public battle must not carry {hit!r} (owner copy only)")
        _check_boss_owner(payload)
    if msg_type in _BOSS_OWNER_FREE_TYPES:
        hit = _key_in(payload, BOSS_OWNER_KEYS)
        if hit:
            raise ValueError(f"{msg_type} must not carry the boss owner field {hit!r}")
    if msg_type in _DRAFT_FREE_TYPES:
        hit = _draft_key(payload)
        if hit:
            raise ValueError(f"{msg_type} must not carry draft content (key {hit!r}); drafts go only in RESULT")
        hit = _secret_key(payload)
        if hit:
            raise ValueError(f"{msg_type} must not carry followup answer fields (key {hit!r})")
        _check_followups(payload)
        _check_talk_state(payload.get("talk"))
    if msg_type == "EXP_TALK":
        check_talk_result(payload)
    if msg_type == "EXP_LAB":
        _check_lab_private(payload.get("private"))
        lab = payload.get("lab")
        if isinstance(lab, dict):
            if "view" in lab:
                LabView.model_validate(lab["view"])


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
    "EXP_BOSS_MODE": ExpBossModePayload,          # W5 G08：關主「講」回合的作答方式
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
    "EXP_RALLY_SKIP": ExpEncounterPayload,        # EAI：先不參戰（SPEC-EXP-SYNC §9.3）
    "EXP_LAB": ExpLabPayload,                     # EAI：同島實驗
    "EXP_GUIDE": ExpGuidePayload,                 # W4：學徒
    "EXP_IDLE": EmptyPayload,                     # W4：閒置指路
    "EXP_JIGSAW_PLACE": ExpJigsawPlacePayload,
    "EXP_JIGSAW_AGREE": ExpJigsawAgreePayload,
    "SEA_STEER": SeaSteerPayload,
    "SEA_HELM": SeaHelmPayload,
    "SEA_DRAW": SeaDrawPayload,
    "SEA_ANSWER": SeaAnswerPayload,
    "SEA_CANCEL": SeaQidPayload,
    "HARBOR_ENTER": EmptyPayload,
    "EXP_PORT_CHOICE": ExpPortChoicePayload,      # W5：回港卡的選擇（只在港口）
    "EXP_PORT_CHECK": ExpPortCheckPayload,        # W5-4：學徒檢查卡的一步（只在港口）
    "HARBOR_LEAVE": EmptyPayload,
    "BOAT_MOVE": BoatMovePayload,
}

LOBBY_TYPES = {"LIST_ROOMS", "CREATE_ROOM", "JOIN_ROOM", "LEAVE_ROOM", "START_GAME"}
HARBOR_TYPES = {"HARBOR_ENTER", "HARBOR_LEAVE", "BOAT_MOVE"}   # 港口（大廳）裡的船，不需要在場次中

SERVER_TYPES = {
    "RESULT", "ERROR", "LOBBY_STATUS", "GAME_START", "STEP", "AI_STATUS", "LEARNING_UPDATE", "SCORE_REPORT",
    "DAILY_ITEMS", "RECALL_RESULT",
    "FIB_ROUND", "FIB_OPTIONS", "FIB_RESULT", "BOAT_UPDATE", "BOAT_BATCH", "BOAT_LEFT",
    "EXP_WORLD", "EXP_STATE", "EXP_PLAYERS", "EXP_PLAYERS_BATCH", "EXP_PLAYER_LEFT", "EXP_ENCOUNTER_UPDATE", "EXP_RESULT", "EXP_CLEAR", "EXP_PEER", "EXP_CHAT", "EXP_SHARED", "EXP_TALK",
    "EXP_RALLY", "EXP_BATTLE", "EXP_JIGSAW", "EXP_LAB", "EXP_SCENE",
    "EXP_DIRECTOR", "EXP_GUIDE", "EXP_PORT_CARD", "EXP_RECAP",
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
    if req_id is not None and (not isinstance(req_id, int) or isinstance(req_id, bool)):
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, "req_id must be an integer")
    try:
        payload = CLIENT_PAYLOADS[msg_type].model_validate(raw.get("payload") or {})
    except ValidationError as exc:
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc.errors()[0].get("msg", "invalid"))) from exc
    return ClientMessage(type=msg_type, req_id=req_id, payload=payload)


def client_message(msg_type: str, payload: Optional[dict] = None, req_id: Optional[int] = None) -> dict:
    """建立 Client 送出的訊息（同時驗證 payload）。只送有填的欄位：寫成 null 也算帶了該欄位（SPEC-EXP-SYNC §4.2），
    EXP_LAB 會被 Server 拒絕。"""
    if msg_type not in CLIENT_PAYLOADS:
        raise ValueError(f"unknown client message type: {msg_type}")
    model = CLIENT_PAYLOADS[msg_type].model_validate(payload or {})
    return {"type": msg_type, "req_id": req_id, "payload": model.model_dump(mode="json", exclude_unset=True)}


def server_message(msg_type: str, payload: Optional[dict] = None, req_id: Optional[int] = None) -> dict:
    if msg_type not in SERVER_TYPES:
        raise ValueError(f"unknown server message type: {msg_type}")
    if payload:
        try:
            _check_server_payload(msg_type, payload)
        except ValidationError as exc:
            raise ValueError(f"invalid {msg_type} payload: {exc.errors()[0].get('msg', 'invalid')}") from exc
    return {"type": msg_type, "req_id": req_id, "payload": payload or {}}


def result(req_id: Optional[int], payload: Optional[dict] = None) -> dict:
    return server_message("RESULT", payload, req_id)


def error(req_id: Optional[int], code: ErrorCode, message: str = "", detail: Optional[dict] = None) -> dict:
    """ERROR 訊息；detail（例如 STALE_REVISION 的 control_id、rev）併入 payload，但不能蓋掉 code、message。"""
    payload = {"code": code.value, "message": message or code.value}
    payload.update({k: v for k, v in (detail or {}).items() if k not in ("code", "message")})
    return server_message("ERROR", payload, req_id)
