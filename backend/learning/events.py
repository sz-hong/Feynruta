"""跨活動的學習事件：動詞、欄位驗證、event_id、衍生旗標（純函式）。

規格：specs/learning-events.md（SPEC-EVENT §2 共用欄位、§3 動詞、§4 衍生旗標、§5 讀取優先序）、
specs/expedition-sync.md §1（鍵與 event_id 組成）。

事件在這裡是「邏輯紀錄」：一個扁平 dict，動詞專屬欄位（SPEC-EVENT §3「專屬欄位」）與共用欄位並列。
寫入端（W2）在存進 expedition_evidence 前一律經過 validate_event()；讀取端用 readable() 略過
未知動詞與不支援的主版本，再用 derive_flags() 算 seen_before／independent／is_first／is_transfer／ai_item。
時間一律由事件的 occurred_at 提供，本模組不讀時鐘。"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SCHEMA_VERSION = 1
EVENT_ID_MAX = 64
SEQ_MAX = 999_999                      # seq ≤ 6 位（SPEC-EXP-SYNC §1）

# ---------------------------------------------------------------- 動詞（SPEC-EVENT §3）
VISIT_VERBS = ("visit_started", "visit_ended", "first_action")
ZONE_VERBS = ("gate_reached", "first_zone_submit")
LAB_ONCE_VERBS = ("revealed", "skipped")
MULTI_VERBS = ("encounter_entered", "encounter_left", "hint_used", "answer_seen", "peer_result_seen",
               "manipulated", "observed", "probe_offered")      # probe_offered：SYNC §1 {visit_id}:{verb}:{seq}
NON_ASSESSED_VERBS = ("suggested", "followup_offered", "taught",   # W4（X-7）：讀取端認得，但不評量
                      "unanswered", "boss_material_shortage",       # W5 G08（contract §G.1、§G.3）
                      "boss_waited")                                # W6-2／W6-5 b：隊友等離線者的額外時間
SETTLE_UNIQUE = ("predicted", "answered", "revised")
SETTLE_VERBS = SETTLE_UNIQUE + ("provided_evidence",)
VERBS = frozenset(VISIT_VERBS + ZONE_VERBS + LAB_ONCE_VERBS + MULTI_VERBS + SETTLE_VERBS + NON_ASSESSED_VERBS)
ACTION_KINDS = ("villager", "monster", "cliff", "flower", "chest", "boss", "lab_control", "lab_submit")
P1_VERBS = frozenset({"identified_error", "assisted_peer"})      # taught 自 W4 起可寫（X-6）
FIRST_VERBS = ("predicted", "answered")          # 可成為首答的動詞
TRANSFER_VERBS = ("predicted", "answered", "revised")

# 曝光動詞 → 對應的 assistance 標籤（SPEC-EVENT §2 列舉說明）
COVER_TAG = {"hint_used": "hint", "answer_seen": "answer", "peer_result_seen": "peer", "revealed": "reveal"}



def _cover_tag(e: Mapping) -> str:
    """曝光事件 → assistance 標籤；向學徒求提示（hint_source = apprentice）記 apprentice（X-5）。"""
    if e["verb"] == "hint_used" and e.get("hint_source") == "apprentice":
        return "apprentice"
    return COVER_TAG[e["verb"]]


# ---------------------------------------------------------------- 列舉（SPEC-EVENT §2）
ASSISTANCE = ("answer", "apprentice", "hint", "peer", "reveal")   # apprentice：W4 裁定 X-5
PATHS = ("solo_lab", "group_lab", "talk", "boss")                  # boss：W5 G08 關主「講」回合
QTYPES = ("predict", "evidence", "variant", "talk", "retell", "followup")   # 其他題型 P0 不寫事件
AID_QTYPES = ("predict", "evidence", "variant")
STAGES = ("idle", "predicting", "locked", "observing", "evidence", "variant", "done", "retry_later")
VERDICTS = ("ok", "partial", "wrong")
JUDGES = ("rule", "auto", "ai")
ORIGINS = ("pack", "ai")
MODALITIES = ("operate", "text")                            # 語音輸入仍是 text，另記 input_mode（G11）
ANSWER_KINDS = ("explain", "compose")                        # W5 G08 contract §A.3：answered 的作答方式
INPUT_MODES = ("text", "voice")                              # W5 G11 ADR-0002 §7：只在 modality = text
UNANSWERED_REASONS = ("skipped", "timeout", "disconnected")  # W5 G08 contract §G.1
FEATURES = ("cross_pack_recall", "lab_continue_solo", "lab_roles", "strategy_registry_enabled")   # PM-2 旗標分列
TRIGGERS = ("zone_entered", "encounter_done", "peer_ended", "free_explore", "boss_round")   # suggested（W4）
INTENTS = ("counterexample", "scaffold", "no_typing", "vary_context")                       # SPEC-EXP-AI §3.4
APPRENTICE_STATES = ("unlearned", "practicing", "can_demo")                                  # SPEC-EXP-AI §3.1
BASIS_EVENTS_MAX = 10                                                                        # 依據最多 10 筆

Verb = Literal[tuple(sorted(VERBS))]  # type: ignore[valid-type]

# 動詞專屬欄位：{欄位: 是否必填}。不在表內的動詞不得帶這些欄位。
VERB_FIELDS: dict[str, dict[str, bool]] = {
    "visit_started": {"entry_source": True, "arm": False, "team_size": False, "team_key": False, "mixed": False,
                      "features": False},
    "visit_ended": {"end_reason": True},
    "first_action": {"action_kind": False},
    "first_zone_submit": {"zone": True},
    "gate_reached": {"zone": True},
    "encounter_entered": {"resume": True},
    "encounter_left": {"left_reason": True},
    "hint_used": {"hint_source": False},
    "answer_seen": {"answer_kind": True},
    "revealed": {"revealed_as": True, "ready_at": False},
    "skipped": {"skip_reason": True},
    "probe_offered": {"probe_outcome": False},
    "answered": {"repair_offered": True, "answer_kind": False, "input_mode": False,
                 "compose_excluded_distractors": False, "compose_order_ok": False},   # W5h：組句的兩個試玩指標
    "revised": {"input_mode": False},
    "manipulated": {"control_id": True, "value_id": True},
    "observed": {"value_id": True},
    # W4（SPEC-EVENT §3）：不評量的動詞
    "suggested": {"source": True, "reason_key": True, "trigger": False, "intent": False, "template_id": False,
                  "basis": False},
    "followup_offered": {"asker": True, "followup_kind": True, "followup_outcome": True,
                         "followed_explanation": False},      # W6-3（W6-R9）：看過說明後答對 → 練習，非獨立掌握
    "taught": {"state_from": True, "state_to": True, "basis": False},
    # W5 G08
    "unanswered": {"round": False, "unanswered_reason": True, "mode_open_ms": False},
    "boss_material_shortage": {"round": False},
    # W6-2（lab-engine）／W6-5 b：每位在線、正在等的隊友每回合一筆
    "boss_waited": {"round": True, "offline_wait_ms": True},
}
_VERB_ONLY = {f for spec in VERB_FIELDS.values() for f in spec}

_ISO_MS = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"
_ID_RE = {"visit_id": re.compile(r"^v_[0-9a-f]{32}$"), "lab_id": re.compile(r"^lab_[0-9a-f]{32}$"),
          "attempt_id": re.compile(r"^att_[0-9a-f]{32}$"), "root_id": re.compile(r"^att_[0-9a-f]{32}$")}
_Short = Field(default=None, min_length=1, max_length=64)


class EventError(ValueError):
    """事件不符合 SPEC-EVENT。"""


class _Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    username: str = Field(min_length=1, max_length=64)
    event_id: str = Field(min_length=1, max_length=EVENT_ID_MAX)
    session_id: int = Field(ge=1)
    visit_id: str = Field(min_length=1, max_length=40)
    verb: Verb
    occurred_at: str = Field(pattern=_ISO_MS)
    t_ms: int = Field(ge=0)
    settled_at: Optional[str] = Field(default=None, pattern=_ISO_MS)
    pack_id: str = Field(min_length=1, max_length=64)
    pack_revision: str = Field(min_length=1, max_length=64)
    encounter_id: Optional[str] = _Short
    lab_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    group_size: Optional[int] = Field(default=None, ge=1, le=4)
    path: Optional[Literal[PATHS]] = None  # type: ignore[valid-type]
    concept_id: Optional[str] = _Short
    point_id: Optional[str] = _Short
    item_id: Optional[str] = _Short
    context_id: Optional[str] = _Short
    origin: Optional[Literal[ORIGINS]] = None  # type: ignore[valid-type]
    attempt_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    root_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    qtype: Optional[Literal[QTYPES]] = None  # type: ignore[valid-type]
    modality: Optional[Literal[MODALITIES]] = None  # type: ignore[valid-type]
    stage: Optional[Literal[STAGES]] = None  # type: ignore[valid-type]
    stage_after: Optional[Literal[STAGES]] = None  # type: ignore[valid-type]
    choice_ids: Optional[list[str]] = Field(default=None, max_length=8)
    confidence: Optional[Literal[1, 2, 3]] = None
    assistance: Optional[list[str]] = Field(default=None, max_length=8)
    verdict: Optional[Literal[VERDICTS]] = None  # type: ignore[valid-type]
    judge: Optional[Literal[JUDGES]] = None  # type: ignore[valid-type]
    covers_item_ids: Optional[list[str]] = Field(default=None, min_length=1, max_length=16)
    model: Optional[str] = _Short
    model_version: Optional[str] = _Short
    rubric_id: Optional[str] = _Short
    strategy_id: Optional[str] = _Short                          # P1：W4 只在 suggested；其他動詞一律為空
    # 動詞專屬欄位
    entry_source: Optional[Literal["self", "assigned", "unknown"]] = None
    arm: Optional[Literal["lab", "text"]] = None
    team_size: Optional[int] = Field(default=None, ge=1, le=4)
    team_key: Optional[str] = _Short
    mixed: Optional[bool] = None
    features: Optional[list[Literal[FEATURES]]] = Field(default=None, max_length=len(FEATURES))  # type: ignore[valid-type]
    end_reason: Optional[Literal["leave", "grace_expired", "room_closed"]] = None
    action_kind: Optional[Literal[ACTION_KINDS]] = None  # type: ignore[valid-type]
    zone: Optional[int] = Field(default=None, ge=0, le=99)
    resume: Optional[bool] = None
    left_reason: Optional[Literal["close", "leave", "disconnect", "knocked_out", "visit_ended"]] = None
    answer_kind: Optional[Literal["correction", "answer_card", "apprentice_demo", "explain", "compose"]] = None
    input_mode: Optional[Literal[INPUT_MODES]] = None  # type: ignore[valid-type]
    compose_excluded_distractors: Optional[bool] = None
    compose_order_ok: Optional[bool] = None
    unanswered_reason: Optional[Literal[UNANSWERED_REASONS]] = None  # type: ignore[valid-type]
    mode_open_ms: Optional[int] = Field(default=None, ge=0, le=86_400_000)
    offline_wait_ms: Optional[int] = Field(default=None, ge=1, le=600_000)
    round: Optional[int] = Field(default=None, ge=0, le=99)
    hint_source: Optional[Literal["card", "apprentice"]] = None
    revealed_as: Optional[Literal["locked", "observing"]] = None
    ready_at: Optional[str] = Field(default=None, pattern=_ISO_MS)
    skip_reason: Optional[Literal["chose_observe", "predict_timeout", "restart_closed"]] = None
    probe_outcome: Optional[Literal["answered", "skipped"]] = None
    repair_offered: Optional[bool] = None
    control_id: Optional[str] = _Short
    value_id: Optional[str] = _Short
    source: Optional[Literal["director", "boss"]] = None
    reason_key: Optional[str] = _Short
    trigger: Optional[Literal[TRIGGERS]] = None  # type: ignore[valid-type]
    intent: Optional[Literal[INTENTS]] = None  # type: ignore[valid-type]
    template_id: Optional[str] = _Short
    basis: Optional[list[str]] = Field(default=None, max_length=BASIS_EVENTS_MAX)
    asker: Optional[Literal["apprentice", "villager", "monster"]] = None
    followup_kind: Optional[Literal["original", "counterexample", "causal_link", "new_condition", "observe"]] = None
    followup_outcome: Optional[Literal["answered", "skipped", "left"]] = None
    followed_explanation: Optional[bool] = None
    state_from: Optional[Literal[APPRENTICE_STATES]] = None  # type: ignore[valid-type]
    state_to: Optional[Literal[APPRENTICE_STATES]] = None  # type: ignore[valid-type]


# ---------------------------------------------------------------- 時間

def iso_ms(dt: datetime) -> str:
    """ISO 8601 UTC、毫秒（SPEC-EVENT §2 occurred_at）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


_VERB_RANK = {"predicted": 0, "answered": 1, "revised": 2, "provided_evidence": 3}


def order_key(e: Mapping) -> tuple:
    """事件的全序（SPEC-EVENT §4 is_first，R-1）：occurred_at；同一時刻依 settled_at（先結算者在前，
    沒有的視為與 occurred_at 相同）、t_ms、動詞順序（predicted → answered → revised → provided_evidence
    → 其他），最後才依 event_id 字典序（attempt_id 是隨機 uuid，只在以上全部相同時才用到）。"""
    occurred = parse_time(e["occurred_at"])
    settled = e.get("settled_at")
    return (occurred, parse_time(settled) if settled else occurred, int(e.get("t_ms") or 0),
            _VERB_RANK.get(e.get("verb"), 9), e["event_id"])


# ---------------------------------------------------------------- event_id（SPEC-EXP-SYNC §1）

def make_event_id(verb: str, *, attempt_id: str | None = None, visit_id: str | None = None,
                  lab_id: str | None = None, zone: int | None = None, seq: int | None = None) -> str:
    def need(value, name):
        if value is None or value == "":
            raise EventError(f"{verb}: event_id needs {name}")
        return value

    def need_seq():
        if seq is None or not 1 <= seq <= SEQ_MAX:
            raise EventError(f"{verb}: seq must be 1..{SEQ_MAX}")
        return seq

    if verb in SETTLE_UNIQUE:
        out = f"{need(attempt_id, 'attempt_id')}:{verb}:1"
    elif verb == "provided_evidence":
        out = f"{need(attempt_id, 'attempt_id')}:{verb}:{need_seq()}"
    elif verb in VISIT_VERBS:
        out = f"{need(visit_id, 'visit_id')}:{verb}"
    elif verb in ZONE_VERBS:
        out = f"{need(visit_id, 'visit_id')}:{verb}:{need(zone, 'zone')}"
    elif verb in LAB_ONCE_VERBS:
        out = f"{need(lab_id, 'lab_id')}:{verb}"
    elif verb in MULTI_VERBS or verb in NON_ASSESSED_VERBS:
        out = f"{need(visit_id, 'visit_id')}:{verb}:{need_seq()}"
    else:
        raise EventError(f"no event_id rule for verb {verb!r}")
    if len(out) > EVENT_ID_MAX:
        raise EventError("event_id longer than 64")
    return out


def _expected_event_id(e: dict) -> str | None:
    verb = e["verb"]
    if verb in ("provided_evidence",) or verb in MULTI_VERBS or verb in NON_ASSESSED_VERBS:
        tail = e["event_id"].rsplit(":", 1)[-1]
        if not tail.isdigit():
            raise EventError("event_id seq must be digits")
        seq = int(tail)
    else:
        seq = None
    return make_event_id(verb, attempt_id=e.get("attempt_id"), visit_id=e.get("visit_id"),
                         lab_id=e.get("lab_id"), zone=e.get("zone"), seq=seq)


# ---------------------------------------------------------------- 欄位驗證

def normalize_assistance(tags: Iterable[str]) -> list[str]:
    """去重後排序（SPEC-EVENT §2 assistance）。未知標籤一律拒收（apprentice 自 W4 起接受，X-5）。"""
    out = sorted(set(tags))
    bad = [t for t in out if t not in ASSISTANCE]
    if bad:
        raise EventError(f"unknown assistance {bad}")
    return out


def _require(e: dict, fields: Iterable[str]) -> None:
    missing = [f for f in fields if e.get(f) is None]
    if missing:
        raise EventError(f"{e['verb']}: missing {missing}")


def validate_event(raw: Mapping, *, strict_ids: bool = True) -> dict:
    """驗證一筆要寫入的 P0 事件，回傳正規化後的 dict（assistance 去重排序）。不合格丟 EventError。

    strict_ids=False 只放寬 visit_id／lab_id／attempt_id 的「前綴 + 32 hex」格式（測試注入 id_factory）。"""
    if raw.get("verb") in P1_VERBS:
        raise EventError(f"{raw.get('verb')} is P1")
    raw = dict(raw)
    # 迷霧怪追問（協調者裁定，W5 G08 §C）：迷霧段落屬於概念，point_id 一律為空字串，不得對應到編出來的重點；
    # 其他提問者與其他動詞照舊要真正的 point_id（空字串由欄位長度擋下）
    monster = raw.get("verb") == "followup_offered" and raw.get("asker") == "monster"
    if monster:
        if raw.get("point_id") != "":
            raise EventError("followup_offered: asker monster needs point_id \"\" (fog belongs to a concept)")
        raw.pop("point_id")
    try:
        e = _Event.model_validate(raw).model_dump()
    except ValidationError as exc:
        raise EventError(str(exc)) from None
    verb = e["verb"]
    # 動詞專屬欄位的範圍與必填
    own = VERB_FIELDS.get(verb, {})
    stray = [f for f in _VERB_ONLY if f not in own and e.get(f) is not None]
    if stray:
        raise EventError(f"{verb}: fields not allowed {stray}")
    _require(e, [f for f, req in own.items() if req])
    if strict_ids:
        for k, rx in _ID_RE.items():
            if e.get(k) is not None and not rx.match(e[k]):
                raise EventError(f"bad {k} format")
    if verb in SETTLE_VERBS:
        _require(e, ("settled_at", "attempt_id", "root_id", "path", "modality", "choice_ids", "verdict", "judge",
                     "assistance", "qtype", "origin", "concept_id", "point_id", "item_id", "context_id",
                     "encounter_id"))
        e["assistance"] = normalize_assistance(e["assistance"])
        if verb in FIRST_VERBS:
            _require(e, ("confidence",))
            if e["root_id"] != e["attempt_id"]:
                raise EventError("first answer root_id must equal attempt_id")
        if verb == "predicted":
            if e["judge"] != "rule" or len(e["choice_ids"]) != 1:
                raise EventError("predicted: judge=rule and exactly one choice")
        if verb == "answered" and e["judge"] not in ("auto", "ai"):
            raise EventError("answered: judge must be auto or ai")
        if e["qtype"] in AID_QTYPES:
            _require(e, ("model", "model_version", "rubric_id", "lab_id"))
    else:
        for f in ("verdict", "judge", "confidence", "assistance", "choice_ids", "settled_at", "attempt_id",
                  "root_id"):
            if e.get(f) is not None:
                raise EventError(f"{verb}: {f} only on settlement events")
    if verb in COVER_TAG:
        _require(e, ("covers_item_ids", "encounter_id"))
    elif e.get("covers_item_ids") is not None:
        raise EventError(f"{verb}: covers_item_ids not allowed")
    if verb in ("encounter_entered",):
        _require(e, ("encounter_id", "path"))
    if verb in ("encounter_left", "probe_offered", "followup_offered", "unanswered", "boss_material_shortage",
                "boss_waited"):
        _require(e, ("encounter_id",))
    if verb in ("suggested",):
        _require(e, ("concept_id",))
    elif verb == "followup_offered" and monster:
        _require(e, ("concept_id",))
    elif verb in ("followup_offered", "taught"):
        _require(e, ("concept_id", "point_id"))
    if verb == "answer_seen" and e["answer_kind"] not in ("correction", "answer_card", "apprentice_demo"):
        raise EventError("answer_seen: bad answer_kind")
    if verb == "answered" and e.get("answer_kind") != "compose" and (
            e.get("compose_excluded_distractors") is not None or e.get("compose_order_ok") is not None):
        raise EventError("answered: compose_* flags only with answer_kind compose")
    if verb == "answered" and e.get("answer_kind") is not None:            # SPEC-EVENT §3「作答方式」
        if e["answer_kind"] not in ANSWER_KINDS:
            raise EventError("answered: answer_kind must be explain or compose")
        if e["answer_kind"] == "compose" and (e["modality"] != "operate" or e["qtype"] != "talk"):
            raise EventError("answered: compose needs modality=operate and qtype=talk")
        if e["answer_kind"] == "explain" and e["modality"] != "text":
            raise EventError("answered: explain needs modality=text")
    if e.get("input_mode") is not None and e.get("modality") != "text":
        raise EventError(f"{verb}: input_mode only with modality=text")
    if e.get("strategy_id") is not None and verb != "suggested":
        raise EventError(f"{verb}: strategy_id only on suggested until strategy_registry_enabled")
    if verb == "probe_offered":
        _require(e, ("item_id",))
    if verb in LAB_ONCE_VERBS + ("manipulated", "observed"):
        _require(e, ("lab_id", "encounter_id"))
    if e.get("features") is not None:
        e["features"] = sorted(set(e["features"]))
    expected = _expected_event_id(e)
    if expected is not None and e["event_id"] != expected:
        raise EventError(f"event_id {e['event_id']!r} does not match keys ({expected!r})")
    out = {k: v for k, v in e.items() if v is not None}
    if monster:
        out["point_id"] = ""
    return out


# ---------------------------------------------------------------- 讀取端（SPEC-EVENT §1 版本、§2 去重）

def readable(events: Iterable[Mapping]) -> tuple[list[dict], int]:
    """回傳 (可評量的事件, 未納入筆數)。

    - 未知動詞或 schema_version 不是 1：保留原紀錄（由呼叫端），這裡略過並計入「未納入」。
    - (username, event_id) 重複：只留第一筆（重送沿用原 event_id）；不計入未納入。
    - 同一 (username, attempt_id, verb) 的唯一結算事件只留第一筆。"""
    kept: list[dict] = []
    seen: set[tuple] = set()
    skipped = 0
    for e in events:
        if e.get("schema_version") != SCHEMA_VERSION or e.get("verb") not in VERBS:
            skipped += 1
            continue
        keys = [("pk", e.get("username"), e.get("event_id"))]
        if e["verb"] in SETTLE_UNIQUE:
            keys.append(("u", e.get("username"), e.get("attempt_id"), e["verb"]))
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        kept.append(dict(e))
    return kept, skipped


# ---------------------------------------------------------------- assistance 的計算（寫入端，SPEC-EVENT §2）

def assistance_at(visit_events: Iterable[Mapping], item_id: str, locked_at: str) -> list[str]:
    """本趟中、鎖定或送出時刻（含同一時刻）以前，covers_item_ids 含本題的曝光事件 → assistance。

    寫入端（W2）在鎖定時依記憶體與 pending 的協助狀態計算；本函式是同一規則的純函式版本，
    給 pending 狀態與測試共用。鎖定之後的曝光不回頭改寫。"""
    t = parse_time(locked_at)
    tags = {_cover_tag(e) for e in visit_events
            if e.get("verb") in COVER_TAG and item_id in (e.get("covers_item_ids") or ())
            and parse_time(e["occurred_at"]) <= t}
    return normalize_assistance(tags)


# ---------------------------------------------------------------- 衍生旗標（SPEC-EVENT §4）

def _visit_starts(events: list[dict]) -> dict[str, datetime]:
    """每趟的起點：visit_started 的 occurred_at；缺漏時以該趟最早的事件代替。"""
    starts = {e["visit_id"]: parse_time(e["occurred_at"]) for e in events if e["verb"] == "visit_started"}
    for e in events:
        if e["visit_id"] not in starts:
            starts[e["visit_id"]] = parse_time(e["occurred_at"])      # events 已依時間排序
    return starts


def first_key(item_id, items: Mapping[str, Mapping] | None) -> str:
    """首答鍵（SPEC-EVENT §4 is_first）：預設 item_id；同一村民的各情境活動共用 ``npc:{npc_id}``（G02 待決 3）。"""
    return ((items or {}).get(item_id) or {}).get("first_key") or item_id


def derive_flags(events: Iterable[Mapping], items: Mapping[str, Mapping] | None = None) -> list[dict]:
    """依本人的全部事件（可跨場次）算出衍生旗標，回傳加上 ``flags`` 的事件副本，依全序排列。

    items：主題包題目中繼資料 {item_id: {"variant_kind": [...], "probe": bool}}（PM Q3 需要 variant_kind）。
    旗標：seen_before、independent、is_first、is_transfer、transfer_assisted（換情境但受助，只供另列）、ai_item。
    非結算事件的旗標皆為 False（ai_item 依 origin）。輸入應已經過 readable()，且只含同一位玩家。"""
    items = items or {}
    evs = sorted((dict(e) for e in events), key=order_key)
    users = {e["username"] for e in evs}
    if len(users) > 1:
        raise ValueError("derive_flags expects events of one user")
    starts = _visit_starts(evs)
    first_seen: set[str] = set()
    pc_seen: set[tuple] = set()
    point_contexts: dict[str, set] = {}
    out = []
    for e in evs:
        verb = e["verb"]
        ai = e.get("origin") == "ai"
        f = {"seen_before": False, "independent": False, "is_first": False, "is_transfer": False,
             "transfer_assisted": False, "ai_item": ai}
        if verb in SETTLE_VERBS:
            item = e.get("item_id")
            vstart = starts[e["visit_id"]]
            earlier = [x for x in evs if x["visit_id"] != e["visit_id"] and starts[x["visit_id"]] < vstart]
            f["seen_before"] = any(
                (x["verb"] in SETTLE_VERBS and x.get("item_id") == item)
                or item in (x.get("covers_item_ids") or ()) for x in earlier)
            f["independent"] = not e.get("assistance") and not f["seen_before"]
            key = first_key(item, items)
            if verb in FIRST_VERBS and key not in first_seen:
                f["is_first"] = True
                first_seen.add(key)
            if verb in TRANSFER_VERBS and not ai:
                pc = (e.get("point_id"), e.get("context_id"))
                kinds = set((items.get(item) or {}).get("variant_kind") or ())
                others = point_contexts.get(e.get("point_id"), set()) - {e.get("context_id")}
                cand = pc not in pc_seen and bool(others) and bool(kinds & {"reverse", "control"})
                f["is_transfer"] = cand and f["independent"]
                f["transfer_assisted"] = cand and not f["independent"]
            if not ai:
                pc_seen.add((e.get("point_id"), e.get("context_id")))
                point_contexts.setdefault(e.get("point_id"), set()).add(e.get("context_id"))
        e["flags"] = f
        out.append(e)
    return out


# ---------------------------------------------------------------- 事件 ↔ expedition_evidence 列（SPEC-EXP-SYNC §2.2）

_ROW_JSON = ("choice_ids", "assistance", "covers_item_ids")
_ROW_OWN_COLUMNS = ("repair_offered",)          # 動詞專屬但表上有獨立欄位


def event_to_row(event: Mapping, *, strict_ids: bool = True) -> dict:
    """先 validate_event，再把動詞專屬欄位收進 detail（JSON 物件），其餘對應表上同名欄位。
    交給 ``tx.add_evidence(row)``；陣列與 detail 由 db 層轉成 JSON 文字。"""
    e = validate_event(event, strict_ids=strict_ids)
    detail = {k: e.pop(k) for k in sorted(_VERB_ONLY) if k in e and k not in _ROW_OWN_COLUMNS}
    row = dict(e)
    if detail:
        row["detail"] = detail
    return row


def row_to_event(row: Mapping) -> dict:
    """expedition_evidence 的一列 → 事件 dict（略過 NULL 欄位；JSON 欄位解開；detail 攤平）。
    不驗證：讀取端用 readable() 處理未知動詞與新主版本。"""
    import json

    e: dict = {}
    for k, v in dict(row).items():
        if v is None or k == "effect_id":
            continue
        if k in _ROW_JSON and isinstance(v, str):
            v = json.loads(v)
        if k == "detail":
            e.update(json.loads(v) if isinstance(v, str) else v)
            continue
        if k == "repair_offered":
            v = bool(v)
        if k == "model_version":
            v = str(v)                  # 表上為 INTEGER，SPEC-EVENT 為 text
        e[k] = v
    return e
