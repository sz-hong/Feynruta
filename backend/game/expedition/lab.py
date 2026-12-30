"""同島合作實驗（日影委託 P0）的伺服器狀態機：個人階段 P01–P31、小組階段 L01–L20、延後結算（§2.3）、
離組續做的收尾與發布閘門（§2.5）、控制權（§3.3）、揭曉（§3.4）、揭曉前隔離（§3.5）、占用（§3.6）。

規格：specs/expedition-lab.md（SPEC-EXP-LAB）、specs/expedition-sync.md（SPEC-EXP-SYNC）、
specs/learning-events.md（SPEC-EVENT）、ADR-0001。

工作單元（ADR-0001 §4、§5.2）：每個會寫資料庫的轉移都回傳 `LabPlan`。plan 只在 `_Work` 的工作副本
（玩家、組、全島燈火計數）上計算，不碰正式狀態、不消耗 `self.rng`、不排 `_saves`／`_reports`／`_ai_queue`；
`apply()` 只把工作副本指派回正式物件；通知在 `apply()` 之後才由 `outbound()` 組裝。

由 ExpeditionGame 混入；需要 game.py 的 players、world、pack、chat、clock、Player、lights_delta 等。
"""
from __future__ import annotations

import copy
import dataclasses
import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from shared.protocol import ErrorCode, ProtocolError, server_message, strip_unsafe

from ..base import ALL, Outbound, to_user
from ..plan import LabPlan
from . import apprentice, roles as lab_roles, villagers
from .coop import RALLY_REACH
from .solar import InvalidChoice, probe_for, public_probe, grade_probe

log = logging.getLogger(__name__)

# SPEC-EXP-LAB §4、SPEC-EXP-SYNC §12 的預設值（與 backend/config.py Settings 相同；Hub 可覆寫 game.lab_cfg）
LAB_DEFAULTS = {
    "lab_predict_window_s": 30.0, "lab_control_idle_s": 15.0, "lab_start_open_s": 15.0,
    "lab_departed_hold_s": 120.0, "lab_noon_any_s": 45.0, "lab_group_max": 4, "lab_evidence_tries": 2,
    "lab_variant_max_per_island": 2, "boss_invite_timeout_s": 30.0,
}
P0_VIEW_KEYS = ("shadows", "observations")             # ActivityLab.view 的 P0 頂層欄位（日影）
LAB_VIEW_KEYS = ("cards", "notice")                      # 進 EXP_LAB.lab.view 的欄位（protocol LabView；current 由 controls 表示）


def followup_from(d: dict):
    """存檔裡的 Followup（dataclasses.asdict）→ apprentice.Followup。"""
    return apprentice.Followup(**{**d, "choices": tuple(d.get("choices") or ())})


def check_followup_answer(fu, text, choice_id) -> Optional[str]:
    """I-12（protocol 追問段）：choice 用 choice_id、text 用 text，兩者擇一；不合 → INVALID_MESSAGE。
    choice 回 grade_choice 的判定；text 回 None（呼叫端判定）。"""
    has_text = bool(text and text.strip())
    if fu.modality == "choice" and getattr(fu, "allow_text", False) and has_text and choice_id is None:
        return None                                   # G08 §C：迷霧追問的點選卡也可改用文字（呼叫端判定）
    if fu.modality == "choice":
        if choice_id is None or has_text:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "answer a choice follow-up with choice_id only")
        try:
            return apprentice.grade_choice(fu, choice_id)
        except ValueError:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "choice_id is not one of the choices") from None
    if choice_id is not None or not has_text:
        raise ProtocolError(ErrorCode.INVALID_MESSAGE, "answer a text follow-up with text only")
    return None


def event_log_payload(msg_type: str, payload: dict) -> dict:
    """W4-SEC-3：Hub 寫 `events` 表時用的 EXP_LAB 內容。草稿文字（`text`）不存，只留有送出與清理後字數
    `text_len`（與 draft 動作同一套清理）；其他訊息、沒有文字的動作原樣回傳。不改呼叫端的 dict。"""
    if msg_type != "EXP_LAB" or not isinstance(payload, dict) or payload.get("text") is None:
        return payload
    out = {k: v for k, v in payload.items() if k != "text"}
    out["text_len"] = len(strip_unsafe(str(payload["text"])).strip())
    return out


def _proto_has(model: str, field: str) -> bool:
    """橋接（W4 步驟 5）：protocol 的 S→C 嚴格模型已有這個欄位才帶，G01 的模型合併前不讓送出驗證失敗。"""
    from shared import protocol
    return field in getattr(protocol, model).model_fields
VISIT_FEATURES = ("cross_pack_recall", "lab_continue_solo", "lab_roles", "strategy_registry_enabled")
PERSIST_STAGES = ("locked", "observing", "evidence", "variant", "done", "retry_later")   # SYNC §3.1
ACTIVE_PHASES = ("forming", "predict", "operate")
PRE_REVEAL = ("predict", "operate")                                   # §3.5：揭曉前隔離的組階段
NOTICE_HOLD = "你的燈火已記下，隊友還能預測時，島上進度會稍後更新。"          # §2.5
NOTICE_KNOCK = "體力耗盡：離開這位村民時會回到區域入口並回滿體力。"            # §2.5
NOTICE_LEAVE = "離開後你的證據進度會保留，可以之後回到這位村民接著做；你的貢獻會在離開且隊友完成預測後公布。"
NOTICE_CONTINUE = "原組還沒揭曉，你可以自己轉到正午看結果。"                 # P24
NOTICE_RETRY = "換一座島再試"                                                # P22
_PLAYER_DEEP = ("items", "done", "bosses", "attempts", "zone_lights", "mistakes", "log", "visit", "counts",
                "peer_done", "talks", "talk_bonus", "ruin_zones", "eai", "extra", "event_buf", "events_mem")


_PLAYER_APPEND_ONLY = ("events_mem",)       # 只 append、元素建立後不再修改（validate_event 的新 dict）：清單淺複製


class _CowPlayer:
    """工作副本的寫入時複製（w5m B）：`_PLAYER_DEEP` 的欄位第一次被讀或寫時才從即時物件複製一份
    （append-only 的 events_mem 只複製清單本身），從沒碰過的欄位不複製、也拿不到即時物件的參照，
    所以 plan 失敗時即時狀態不會被動到。`save()` 只讀，直接讀即時物件的值，不複製。"""

    def __getattr__(self, name):
        src = self.__dict__.get("_cow_src")
        if src is None or name not in src:
            raise AttributeError(name)
        v = src.pop(name)
        v = list(v) if name in _PLAYER_APPEND_ONLY else copy.deepcopy(v)
        self.__dict__[name] = v
        return v

    def save(self) -> dict:
        view = object.__new__(self._cow_base)
        d = {k: v for k, v in self.__dict__.items() if k != "_cow_src"}
        view.__dict__.update(d)
        view.__dict__.update(self.__dict__.get("_cow_src") or {})
        return self._cow_base.save(view)


_COW_CLASSES: dict[type, type] = {}


def _cow_class(base: type) -> type:
    cls = _COW_CLASSES.get(base)
    if cls is None:
        cls = _COW_CLASSES[base] = type(f"_Cow{base.__name__}", (_CowPlayer, base), {"_cow_base": base})
    return cls


def _clone_player(p):
    """工作副本：可變欄位寫入時複製（見 _CowPlayer）；`current`、`talk` 只換參照（plan 不就地修改它們）。"""
    c = copy.copy(p)
    d = c.__dict__
    src = {f: d.pop(f) for f in _PLAYER_DEEP if f in d}
    d["_cow_src"] = src
    c.__class__ = _cow_class(type(p))
    return c


def _commit_player(live, c) -> None:
    """apply：把工作副本寫回即時物件。碰過的欄位換成副本的值；沒碰過的欄位本來就是即時物件的值（同一物件時不動，
    即時物件換過時照舊版語意給一份深複製）。之後副本變回一般 Player、與即時物件共用欄位（和舊版 update 後相同）。"""
    d = c.__dict__
    src = d.pop("_cow_src", None) or {}
    ld = live.__dict__
    ld.update(d)
    for f, v in src.items():
        if ld.get(f) is not v:
            ld[f] = copy.deepcopy(v)
        d[f] = ld[f]
    c.__class__ = c._cow_base if isinstance(c, _CowPlayer) else type(c)


@dataclass
class LabGroup:
    """SPEC-EXP-LAB §3.1 的 Server 內部結構。只在記憶體（SYNC §3.3：控制鎖不寫資料庫）。"""
    lab_id: str
    encounter_id: str
    item_id: str
    path: str                                   # solo_lab / group_lab
    phase: str                                  # forming / predict / operate / revealed / closed
    created_at: float
    members: list = field(default_factory=list)          # 目前在組內（加入順序）
    roster: list = field(default_factory=list)           # start 時凍結的名單
    status: dict = field(default_factory=dict)           # user → joined / predicting / locked / observing
    attempts: dict = field(default_factory=dict)         # user → attempt_id（start 時核發）
    lock_order: list = field(default_factory=list)
    holder: Optional[str] = None
    value_id: str = ""
    rev: int = 0
    idle_since: Optional[float] = None
    predict_deadline: Optional[float] = None
    operate_since: Optional[float] = None
    noon_any: bool = False
    departed: list = field(default_factory=list)         # 已離組、首答未結算（P09）
    departed_shared: list = field(default_factory=list)  # 個人提前揭曉的暫存全島貢獻（§2.5）
    frozen_pos: dict = field(default_factory=dict)       # 預測中離組者的凍結位置（§2.5 閘門）
    initiator: Optional[str] = None
    start_open_at: Optional[float] = None
    continues: Optional[str] = None                      # P24：個人續做實例續的 attempt_id
    origin_lab: Optional[str] = None
    group_size: int = 1
    settled: bool = False
    frozen: bool = False                                 # 伺服器端轉移放棄後凍結（ADR-0001 §5.4）
    ready_at: Optional[str] = None
    revealed_to: list = field(default_factory=list)      # 已寫 revealed 曝光的人
    p30_at: Optional[float] = None
    roles: dict = field(default_factory=dict)            # lab_roles：user → 角色標籤（w4-lab §2.1）
    role_set_id: Optional[str] = None
    role_rotate: int = 0
    start_roles: dict = field(default_factory=dict)      # 開始時的座位角色（草稿資格；私人副本沿用）
    drafts: dict = field(default_factory=dict)           # PM-4：user → {role, text}；只在記憶體
    joint: bool = False                                  # 原組共同揭曉過（L16；個人提前揭曉不算）
    seen: list = field(default_factory=list)             # 這一輪 operate 轉過的值（ActivityLab.reveals 的 seen；w4-content §1.3）


class _Work:
    """一個 plan 的工作副本（ADR-0001 §4）：玩家、組、全島燈火計數、要寫的事件與存檔。"""

    def __init__(self, g) -> None:
        self.g = g
        self.players: dict[str, Any] = {}
        self.labs: dict[str, LabGroup] = {}
        self.drop: set[str] = set()
        self.shared_total, self.shared_reached = g.shared_total, g.shared_reached
        self.shared_gain = 0
        self.milestone: Optional[int] = None
        self.events: list[dict] = []
        self.effect_items: list[str] = []
        self.saves: list[str] = []
        self.orphans_taken = False
        self.flush_done = False
        self.assign: list[Callable[[], None]] = []
        self.post: list[Callable[[], list]] = []

    def p(self, user: str):
        if user not in self.players:
            live = self.g.players.get(user) or self.g._gone.get(user)
            if live is None:
                return None
            c = _clone_player(live)
            if getattr(c, "event_buf", None):
                self.events.extend(c.event_buf)
                c.event_buf = []
            self.players[user] = c
        return self.players[user]

    def lab(self, lab_id: Optional[str]) -> Optional[LabGroup]:
        if lab_id is None or lab_id in self.drop:
            return None
        if lab_id not in self.labs:
            live = self.g.labs.get(lab_id)
            if live is None:
                return None
            self.labs[lab_id] = copy.deepcopy(live)
        return self.labs[lab_id]

    def add_lab(self, lab: LabGroup) -> None:
        self.labs[lab.lab_id] = lab

    def save(self, user: str) -> None:
        if user not in self.saves:
            self.saves.append(user)


class LabMixin:
    """擴充房（exp_ai = 1）的實驗。一般房完全不走這裡。"""

    # ------------------------------------------------------------------ 初始化與小工具

    def _lab_init(self) -> None:
        self.labs: dict[str, LabGroup] = {}
        self.lab_cfg = dict(LAB_DEFAULTS)
        self.session_id: Optional[int] = None              # 由 Hub 在建立場次後設定（見報告的請求）
        self.wall_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        self.id_factory: Optional[Callable[[str], str]] = None   # SYNC §1：測試注入
        self.strict_ids = True
        self._gone: dict[str, Any] = {}                    # 已離島、仍掛在組或暫存貢獻上的玩家
        self._orphan_events: list[dict] = []
        self._flush_due = False
        self._lab_queue: list[tuple] = []                  # 舊路徑（離島）觸發、要走交易的轉移
        self._pending_at: Optional[float] = None           # SYNC §8：flush／離島佇列第一次排入時的單調時間（W3 DEFECT-3）
        # W4 功能旗標（w4-rulings PM-1、PM-2）：預設關，PM 決定後由 Hub 設定
        self.flags: dict[str, bool] = {"cross_pack_recall": False, "lab_roles": False, "lab_continue_solo": False}
        self.registry = None                               # None → packs.registry.default_registry()；測試可注入
        self._model_cache: dict[str, Any] = {}
        self._role_rotate: dict[tuple, int] = {}            # lab_roles：同一組人下一次開組輪換首位
        self._pack_rev: Optional[str] = None
        self.effects: list[str] = []
        self.learning_ctx: dict[str, dict] = {}            # Hub 在登島前讀好：{user: {history, due_points}}（見報告的請求）
        self._leave_pairs: list[tuple[str, str]] = []      # SPEC-EXP-LEARN §7.2 離開回應延遲（收到離開, 解除）
        self._continuation_labs: set[str] = set()          # §7.2 continuation_stats 用的續做實例 lab_id

    def _new_id(self, prefix: str) -> str:
        if self.id_factory is not None:
            return self.id_factory(prefix)
        return f"{prefix}_{uuid.uuid4().hex}"

    def _cfg(self, key: str):
        return self.lab_cfg.get(key, LAB_DEFAULTS[key])

    def _model(self, item_id: str):
        """活動 → ActivityLab（registry.build；w4-content §1.3）。lab-engine 只經由它認識模型。"""
        lab = self._model_cache.get(item_id)
        if lab is None:
            from ...packs.registry import default_registry
            reg = self.registry if self.registry is not None else default_registry()
            lab = self._model_cache[item_id] = reg.build(self.pack, item_id)
        return lab

    _solar = _model                                        # 舊名（既有測試用）

    @staticmethod
    def _end_value(s) -> str:
        """揭曉後的控制值：模型的揭曉值；沒有單一揭曉值（例如證據卡）就停在起點。"""
        return s.reveal_value() or s.initial_value()

    def pack_revision(self) -> str:
        if self._pack_rev is None:
            from ...packs.loader import pack_revision
            self._pack_rev = pack_revision(self.pack)
        return self._pack_rev

    def _pkey(self) -> str:
        """SYNC §3.1：pending 的鍵 "{session_id}:{island_seed}:{pack_revision}"。"""
        return f"{self.session_id or 0}:{self.world.seed}:{self.pack_revision()}"

    def _iso(self, offset_s: float = 0.0) -> str:
        from ...learning.events import iso_ms
        return iso_ms(self.wall_clock() + timedelta(seconds=offset_s))

    def _t_ms(self, p) -> int:
        return max(0, int(round((self.clock() - getattr(p, "visit_t0", self.clock())) * 1000)))

    def activity_of(self, encounter_id: str) -> Optional[str]:
        return self.world.activities.get(encounter_id) if self.exp_ai else None

    # ------------------------------------------------------------------ G06：村民的第二情境（SPEC-EXP-AI §3.2）

    def _has_item(self, item_id: str) -> bool:
        try:
            self.pack.activity(item_id)
            return True
        except KeyError:
            return False

    def _frozen_ctx(self, p, encounter_id: str) -> Optional[str]:
        got = ((p.eai.get("ctx") or {}).get(self._pkey()) or {}).get(encounter_id)
        return got if got and self._has_item(got) else None          # SPEC-WORLD §1：引用失效就丟棄重選

    def activity_for(self, p, encounter_id: str) -> Optional[str]:
        """本人在這位村民要做的活動（純讀）：已凍結的情境 → 已開始的候選 → choose_context（G-2：第一次互動時選）。
        沒有 villagers 表時就是世界掛的原題（P0）。"""
        base = self.activity_of(encounter_id)
        if base is None:
            return None
        frozen = self._frozen_ctx(p, encounter_id)
        if frozen:
            return frozen
        vil = villagers.villager_of_item(self.pack, base)
        if vil is None:
            return base
        cands = villagers.candidates(self.pack, vil)
        key = self._pkey()
        for a in cands:                                               # 已開始的題（舊存檔沒有 ctx）：沿用
            if self._rec_ro(p, key, a.item_id).get("stage", "idle") != "idle":
                return a.item_id
        ctxs = villagers.memory(p.eai, self.pack.pack_id, vil.npc_id).get("contexts", [])
        act = villagers.choose_context(cands, base=self.pack.activity(base), unlocked_zone=self.frontier(p),
                                       seed=self.world.seed, user=p.user,
                                       last_context=ctxs[-1] if ctxs else None, history_len=len(ctxs),
                                       concept_of=lambda a: villagers.concept_of(self.pack, a))
        return act.item_id

    def _hosts(self, encounter_id: Optional[str], item: str) -> bool:
        """這位村民（遭遇）可出這個活動：世界掛的原題，或同一村民的第二情境。"""
        base = self.world.activities.get(encounter_id) if encounter_id else None
        if base is None:
            return False
        if base == item:
            return True
        vil = villagers.villager_of_item(self.pack, base)
        return vil is not None and item in {a.item_id for a in villagers.candidates(self.pack, vil)}

    def _freeze_ctx(self, c, encounter_id: str, item: str) -> bool:
        """在 c（工作副本或舊路徑的正式玩家）上凍結這次的情境，並記進本人歷程（之後排除上次用）。已凍結就不動。"""
        if self.activity_of(encounter_id) is None or self._frozen_ctx(c, encounter_id) == item:
            return False
        vil = villagers.villager_of_item(self.pack, item)
        if vil is None:
            return False
        c.eai.setdefault("v", 1)
        c.eai.setdefault("ctx", {}).setdefault(self._pkey(), {})[encounter_id] = item
        villagers.remember(c.eai, self.pack.pack_id, vil.npc_id, context=self.pack.activity(item).context_id)
        return True

    def _npc_line(self, p, item: str) -> Optional[dict]:
        """EAI §3.2：私人回憶（只給本人）。本人完成過 → recall_self；（旗標）跨包來源有效 → recall_travel；
        本島已有示範 → recall_village；否則沒有。"""
        vil = villagers.villager_of_item(self.pack, item)
        if vil is None:
            return None
        cands = villagers.candidates(self.pack, vil)
        items = {a.item_id for a in cands}
        facts = set(villagers.memory(p.eai, self.pack.pack_id, vil.npc_id).get("facts", []))
        key = self._pkey()
        done_here = any(self._rec_ro(p, key, i).get("stage") == "done" for i in items)
        line = villagers.memory_line(vil, self_done=bool(facts & items) or done_here, village_demo=False)
        if line is None and self.flags.get("cross_pack_recall"):
            ctx = self.learning_ctx.get(p.user) or {}
            line = villagers.travel_line(self.pack, vil.npc_id, ctx.get("travel_sources") or {})
        if line is None:
            demo = any(a.effect_id in self.effects for a in cands)
            line = villagers.memory_line(vil, self_done=False, village_demo=demo)
        if line is None:
            return None
        return {"npc_id": vil.npc_id, "template_id": line.template_id, "text": line.text}

    @staticmethod
    def _rec_ro(p, key: str, item_id: str) -> dict:
        return ((p.eai.get("pending") or {}).get(key) or {}).get(item_id) or {"stage": "idle"}

    def _rec(self, c, item_id: str) -> dict:
        """工作副本上的個人紀錄（不存在就建立 idle）。只能對 _Work 的副本呼叫。"""
        pend = c.eai.setdefault("v", 1) and c.eai.setdefault("pending", {})
        recs = pend.setdefault(self._pkey(), {})
        r = recs.get(item_id)
        if r is None:
            r = recs[item_id] = {"stage": "idle", "variant_left": self._cfg("lab_variant_max_per_island"),
                                 "assist": [], "seen_variants": [], "seq": 0}
        return r

    def _lab_of(self, user: str) -> Optional[LabGroup]:
        p = self.players.get(user)
        cur = p.current if p is not None else None
        if cur and cur.get("lab"):
            return self.labs.get(cur["lab"])
        return None

    def _gate_active(self, lab: Optional[LabGroup]) -> bool:
        """§2.5 發布閘門：原組在 predict，且至少一位組員仍是 predicting（含離線者）。"""
        return bool(lab) and lab.phase == "predict" and any(lab.status.get(m) == "predicting" for m in lab.members)

    def _online(self, user: str) -> bool:
        return user in self.players and user not in self.disconnected

    # ------------------------------------------------------------------ 事件（SPEC-EVENT、SYNC §1）

    def _event(self, w: _Work, c, verb: str, **f) -> None:
        """組一筆事件，經 validate_event 驗證後加進這筆交易。session 尚未知道時不寫（見報告的請求）。"""
        from ...learning.events import validate_event, make_event_id
        if self.session_id is None or not getattr(c, "visit_id", ""):
            return
        occurred = f.pop("occurred_at", None) or self._iso()
        t_ms = f.pop("t_ms", None)
        visit_id = f.pop("visit_id", None) or c.visit_id                   # 延後結算：鎖定當趟（SYNC §7.3）
        row = {"schema_version": 1, "username": c.user, "session_id": self.session_id, "visit_id": visit_id,
               "verb": verb, "occurred_at": occurred, "t_ms": self._t_ms(c) if t_ms is None else int(t_ms),
               "pack_id": self.pack.pack_id, "pack_revision": self.pack_revision(), **{k: v for k, v in f.items() if v is not None}}
        if verb == "provided_evidence":
            eid = make_event_id(verb, attempt_id=row["attempt_id"], seq=f["_seq"])
        elif verb in ("encounter_entered", "encounter_left", "hint_used", "answer_seen", "peer_result_seen",
                      "manipulated", "observed", "probe_offered", "taught", "followup_offered",
                      "suggested", "unanswered", "boss_material_shortage", "boss_waited"):   # W5 G08、W6-2：每趟序號
            c.event_seq += 1
            eid = make_event_id(verb, visit_id=c.visit_id, seq=c.event_seq)
        else:
            eid = make_event_id(verb, attempt_id=row.get("attempt_id"), visit_id=c.visit_id,
                                lab_id=row.get("lab_id"), zone=row.get("zone"))
        row.pop("_seq", None)
        row["event_id"] = eid
        valid = validate_event(row, strict_ids=self.strict_ids)
        w.events.append(valid)
        if hasattr(c, "events_mem") and visit_id == c.visit_id:          # 本趟的事件才進本趟的 analysis／報告
            c.events_mem.append(valid)
        return valid

    def _buffer_event(self, p, verb: str, **f) -> None:
        """舊路徑（不在 plan 內）的曝光與趟次事件：先放 Player.event_buf，併入下一筆交易（SYNC §1 寫入時機）。"""
        if not self.exp_ai or self.session_id is None:
            return
        tmp = _Work(self)
        try:
            self._event(tmp, p, verb, **f)
        except Exception:                                   # 事件不合格只記錄，不影響遊戲（不記原始答案）
            log.exception("lab: dropped invalid %s event", verb)
            return
        p.event_buf.extend(tmp.events)
        self._flush_due = True
        self._mark_pending()

    def _mark_pending(self) -> None:
        """SYNC §8（W3 DEFECT-3）：有東西要在下一次觸發寫入時，記下「排入時」的單調時間一次；
        next_deadline 回傳這個固定值（<= Hub 之後讀到的 now），不在 next_deadline 裡讀時鐘。"""
        if self._pending_at is None:
            self._pending_at = self.clock()

    def _has_pending(self) -> bool:
        return bool(self._flush_due or self._lab_queue or self._orphan_events)

    def _to_row(self, e: dict) -> dict:
        """事件 → expedition_evidence 的列（learning 的 event_to_row：再驗證一次、動詞專屬欄位併入 detail）。"""
        from ...learning.events import event_to_row
        return event_to_row(e, strict_ids=self.strict_ids)

    def _item_fields(self, item_id: str) -> dict:
        s = self._model(item_id)
        a = s.activity
        return {"concept_id": next(c.concept_id for c, x in self.pack.activities() if x is a), "point_id": a.point_id,
                "model": a.model, "model_version": str(a.model_version), "rubric_id": a.rubric_id}

    def _assistance(self, c, rec: dict) -> list[str]:
        """SPEC-EXP-LAB §2.1 的 assist → SPEC-EVENT assistance：hint→hint、peer→peer、本趟揭曉→reveal。"""
        tags = set()
        for a in rec.get("assist", []):
            if a == "hint":
                tags.add("hint")
            elif a == "peer":
                tags.add("peer")
            elif a == "seen_solution" and rec.get("seen_visit") == getattr(c, "visit_id", None):
                tags.add("reveal")
        return sorted(tags)

    # ------------------------------------------------------------------ 公開投影（§3.1、§3.6）

    def _lab_public(self, lab: LabGroup, chat: bool = False, players: Optional[dict] = None) -> dict:
        now = self.clock()
        post = lab.phase in ("revealed", "closed")
        h = lab.holder
        s = self._model(lab.item_id)
        pub: dict = {
            "lab_id": lab.lab_id, "encounter_id": lab.encounter_id, "path": lab.path, "phase": lab.phase,
            "members": [{"user": u, "status": "working" if post else lab.status.get(u, "joined"),
                         "online": self._online(u)} for u in lab.members],
            "controls": {s.control.control_id: {"holder": h, "value_id": lab.value_id or s.initial_value(),
                                 "rev": lab.rev,
                                 "idle_limit_ms": int(round(self._cfg("lab_control_idle_s") * 1000)),   # §3.1
                                 "idle_ms": int((now - lab.idle_since) * 1000) if h and lab.idle_since is not None else None,
                                 "noon_any": lab.noon_any}},
        }
        view = s.view(lab.phase, lab.value_id or s.initial_value(), frozenset(lab.seen))
        for k in P0_VIEW_KEYS:                               # 日影 P0：shadows（＋revealed 的 observations）照舊在頂層
            if k in view:
                pub[k] = view[k]
        lv = {k: view[k] for k in LAB_VIEW_KEYS if k in view and _proto_has("LabView", k)}
        if lv:                                               # 其他模型：LabView 白名單 {model, cards?, seen?}
            pub["view"] = {"model": s.activity.model, **lv, "seen": list(lab.seen)}
        if lab.phase == "predict" and lab.group_size >= 2 and lab.predict_deadline is not None:
            pub["predict_left_s"] = max(0, math.ceil(lab.predict_deadline - now))
        if lab.phase == "forming":
            n = len(lab.members)
            open_ms = None if n < 2 or lab.start_open_at is None else max(0, int(round((lab.start_open_at - now) * 1000)))
            pub["start"] = {"initiator": lab.initiator, "open_in_ms": open_ms}
        if lab.continues:
            pub["continues"] = lab.continues
        if self._roles_on(lab):                              # protocol EAI P1-A：role_set_id、members[].role、holder_role
            pub["role_set_id"] = lab.role_set_id
            for m in pub["members"]:
                m["role"] = lab.roles.get(m["user"])
                m["has_draft"] = m["user"] in lab.drafts            # PM-4：只表示存在，不含內容
            pub["controls"][s.control.control_id]["holder_role"] = lab.roles.get(h) if h else None
        if chat:
            pub["chat"] = list(self.chat)
        return pub

    def labs_public(self) -> list[dict]:
        """EXP_WORLD.labs、EXP_SCENE.labs：{lab_id, encounter_id, path, members: [user], joinable}（§3.6）。"""
        out = []
        for lab in self.labs.values():
            if lab.phase == "closed" or not lab.members:
                continue
            out.append({"lab_id": lab.lab_id, "encounter_id": lab.encounter_id, "path": lab.path,
                        "members": list(lab.members),
                        "joinable": lab.path == "group_lab" and lab.phase == "forming"
                        and len(lab.members) < self._cfg("lab_group_max")})
        return out

    def _scene_msg(self) -> Outbound:
        return Outbound(ALL, server_message("EXP_SCENE", {"effects": list(self.effects), "labs": self.labs_public()}))

    def _current_item(self, p) -> Optional[str]:
        cur = p.current
        if cur and cur.get("lab") and cur["lab"] in self.labs:
            return self.labs[cur["lab"]].item_id
        recs = (p.eai.get("pending") or {}).get(self._pkey()) or {}
        return next(iter(recs), None)

    def private_of(self, p, with_draft: bool = False) -> Optional[dict]:
        """EXP_STATE.private（SPEC-PROTO EAI §2）：只送本人。

        protocol「EAI P1-A」：草稿內容不得進 EXP_STATE、推播、重連快照或重播；with_draft 只給本人
        EXP_LAB 回覆（RESULT）用，把作者本人的草稿放進 private.draft。"""
        if not self.exp_ai:
            return None
        item = self._current_item(p)
        if item is None:
            return None
        rec = self._rec_ro(p, self._pkey(), item)
        s = self._model(item)
        stage = rec.get("stage", "idle")
        revealed = stage in ("evidence", "variant", "done", "retry_later") or bool(rec.get("seen_visit"))
        locked = ({"choice_id": rec["choice_id"], "level": rec["level"], "use_charm": rec.get("use_charm", False)}
                  if rec.get("choice_id") else None)
        out = {"lab_id": rec.get("lab_id"), "attempt_id": rec.get("attempt_id"), "stage": stage,
               "item": s.public_item(revealed), "locked": locked, "result": rec.get("result"),
               "assist": sorted(set(rec.get("assist", []))), "variant_left": rec.get("variant_left",
                                                                                      self._cfg("lab_variant_max_per_island")),
               "guide": None}
        if stage == "variant" and rec.get("variant_id"):
            out["variant"] = s.public_variant(rec["variant_id"])
        if rec.get("demo"):
            out["demo"] = rec["demo"]
        if rec.get("probe") and not rec["probe"].get("outcome"):
            out["probe"] = rec["probe"]["public"]
        notices = []
        if rec.get("shared_hold"):
            notices.append(NOTICE_HOLD)
        if rec.get("knock_pending"):
            notices.append(NOTICE_KNOCK)
        if notices:
            out["notices"] = notices
        if with_draft:                                       # PM-4：作者本人的草稿只在本人的 EXP_LAB 回覆
            own = self._own_draft(p.user, item)
            if own is not None:
                out["draft"] = own
        if self.flags.get("lab_continue_solo"):              # I-14：離組續做入口（旗標關時不出現）
            out["can_continue_solo"] = self._can_continue_solo(p, rec, item)
        return out

    def _own_draft(self, user: str, item: str) -> Optional[dict]:
        d = next((g.drafts[user] for g in self.labs.values() if user in g.drafts and g.item_id == item), None)
        return {"author": user, "role": d["role"], "text": d["text"]} if d is not None else None

    def _can_continue_solo(self, p, rec: dict, item: str) -> bool:
        """已 locked、仍在原組（揭曉前、不是續做實例）、尚未進私人副本 → 可以 continue_solo。"""
        cur = p.current or {}
        g = self.labs.get(cur.get("lab")) if cur.get("lab") else None
        return (rec.get("stage") == "locked" and g is not None and g.item_id == item and g.path == "group_lab"
                and not g.continues and g.phase in PRE_REVEAL and p.user in g.members)

    # ------------------------------------------------------------------ plan 組裝

    def _plan(self, w: _Work, reply: dict, outbound: Callable[[], list[Outbound]]) -> LabPlan:
        """把工作副本包成 LabPlan：writes 寫存檔與證據；apply 指派；outbound 在 apply 之後組裝。"""
        pack_id = self.pack.pack_id

        lesson_ops: dict[str, list] = {}
        effects = self._w_new_effects(w)

        def writes(tx) -> None:
            for u in w.saves:
                c = w.players.get(u)
                if c is not None:
                    tx.save_expedition(u, pack_id, c.save())
            marked = self._effect_rows(w, effects)
            for i, e in enumerate(w.events):
                row = self._to_row(e)
                if i in marked:                              # SYNC §1：套用效果時寫一筆證據的 effect_id 欄
                    row["effect_id"] = marked[i]
                tx.add_evidence(row)
            # SYNC §2.6：合格結算事件的 lesson_attempts 寫在同一筆交易；每次 writes 都依「當下」的快取重算，
            # 所以 Conflict → reload_learning 後不論重跑 writes 或重新規劃，都看得到重讀後的嘗試
            lesson_ops.clear()
            lesson_ops.update(self._lesson_ops(w.events))
            if lesson_ops:
                from ...learning.analysis import apply_lesson_ops
                for u, ops in lesson_ops.items():
                    apply_lesson_ops(tx, u, self.session_id, ops, self.wall_clock())

        def apply() -> None:
            for u, c in w.players.items():
                live = self.players.get(u) or self._gone.get(u)
                if live is not None:
                    _commit_player(live, c)
            for lid, lab in w.labs.items():
                if lid in w.drop:
                    continue
                self.labs[lid] = lab
            for lid in w.drop:
                self.labs.pop(lid, None)
            self.shared_total, self.shared_reached = w.shared_total, w.shared_reached
            if w.orphans_taken:
                self._orphan_events = []
            if w.flush_done:
                self._flush_due = False
            self._apply_lesson_cache(lesson_ops)
            for eff in effects:
                if eff not in self.effects:
                    self.effects.append(eff)
            for fn in w.assign:
                fn()
            if not self._has_pending():
                self._pending_at = None
            for u in list(self._gone):
                if not self._still_needed(u):
                    self._gone.pop(u, None)

        def out() -> list[Outbound]:
            msgs: list[Outbound] = []
            for fn in w.post:
                try:
                    msgs += fn()
                except Exception:                    # 通知組裝失敗不影響已提交的狀態
                    log.exception("lab: post-apply step failed")
            msgs += outbound()
            if effects and not any(ob.message.get("type") == "EXP_SCENE" for ob in msgs):
                msgs.append(self._scene_msg())               # SYNC §1：同一處理步驟推 EXP_SCENE.effects
            if w.shared_gain > 0:                    # §2.3：全島燈火一筆交易只推一則；島民的 boss_ready 一起更新
                msgs += self._shared_msgs(w.milestone, w.shared_gain)
                stated = {ob.audience.key for ob in msgs if ob.message.get("type") == "EXP_STATE"}
                msgs += [self._state_msg(self.players[u]) for u in self.online() if u not in stated]
            return msgs

        # W2c：這筆 plan 的結算事件屬於誰（Conflict 時 Hub 只為他們重讀錯題快取；含已離島者）
        users = tuple(sorted({e["username"] for e in w.events}))
        return LabPlan(reply=reply, writes=writes, apply=apply, outbound=out, users=users)

    # ------------------------------------------------------------------ SYNC §2.6：結算交易內的錯題嘗試

    def _lesson_ops(self, events: list[dict]) -> dict[str, list]:
        """依本人登島時載入的錯題快取（learning_ctx[user] 的 lessons、attempts_by_lesson）規劃 lesson_attempts。
        沒有快取（Hub 尚未提供）就不寫。純計算。"""
        from ...learning.analysis import settlement_lesson_ops
        out: dict[str, list] = {}
        by_user: dict[str, list] = {}
        for e in events:
            by_user.setdefault(e["username"], []).append(e)
        for u, evs in by_user.items():
            ctx = self.learning_ctx.get(u) or {}
            if not ctx.get("lessons"):
                continue
            ops = settlement_lesson_ops(ctx["lessons"], ctx.get("attempts_by_lesson") or {}, evs)
            if ops:
                out[u] = ops
        return out

    def _apply_lesson_cache(self, lesson_ops: dict[str, list]) -> None:
        """commit 之後把寫入的嘗試與 lesson_book 欄位併回記憶體快取（下一筆結算的 challenge() 看得到）。
        ADR-0001 §10：併回用 learning.analysis.fold_lesson_ops（等於重讀 lessons／lesson_attempts）。"""
        if not lesson_ops:
            return
        from ...learning import analysis
        for u, ops in lesson_ops.items():
            ctx = self.learning_ctx.setdefault(u, {})
            analysis.fold_lesson_ops(ctx.setdefault("lessons", []), ctx.setdefault("attempts_by_lesson", {}), ops)

    async def reload_learning(self, user: str) -> None:
        """SYNC §2.6：Conflict 後 Hub 先呼叫這裡重讀本人的錯題快取，再重新規劃一次。沒有 loader 時不動。"""
        loader = getattr(self, "learning_loader", None)
        if loader is None:
            return
        self.learning_ctx[user] = await loader(user)

    # ------------------------------------------------------------------ SYNC §1：effect_id

    def _w_new_effects(self, w: _Work) -> list[str]:
        """這筆交易第一次發布正的全島燈火貢獻的活動 → 要套用的 effect_id（同一座島只套用一次）。"""
        out: list[str] = []
        for item in w.effect_items:
            try:
                eff = self._model(item).effect_id
            except Exception:                              # 不是活動（不會發生；保守略過）
                continue
            if eff and eff not in self.effects and eff not in out:
                out.append(eff)
        return out

    def _effect_rows(self, w: _Work, effects: list[str]) -> dict[int, str]:
        """每個新套用的 effect_id 標在觸發它的那筆證據：優先本活動的 predicted，其次 encounter_left。"""
        marked: dict[int, str] = {}
        for eff in effects:
            item = next(i for i in w.effect_items if self._model(i).effect_id == eff)
            for verbs in (("predicted",), ("encounter_left",), None):
                idx = next((i for i, e in enumerate(w.events) if i not in marked
                            and (e.get("item_id") == item or self._hosts(e.get("encounter_id"), item))
                            and (verbs is None or e["verb"] in verbs)
                            and (e["verb"] != "predicted" or e.get("verdict") != "wrong")), None)
                if idx is not None:
                    marked[idx] = eff
                    break
        return marked

    def _still_needed(self, user: str) -> bool:
        if user in self.players:
            return False
        for lab in self.labs.values():
            if user in lab.departed or any(h["user"] == user for h in lab.departed_shared):
                return True
        return False

    def _shared_msgs(self, milestone: Optional[int], gained: int) -> list[Outbound]:
        """全島燈火只推一則（§2.3）；跨過里程碑時在線者的狀態一起更新。"""
        if gained <= 0:
            return []
        payload = self.shared_public()
        if milestone is not None:
            payload = {**payload, "milestone": milestone, "reward": {"item": "hint"}}
        return [Outbound(ALL, server_message("EXP_SHARED", payload))]

    def _w_shared_add(self, w: _Work, n: int, item_id: Optional[str] = None) -> None:
        """_shared_add 的純函式版本（SYNC §7.3 第 5 點）：在線者的燈塔提示與存檔進同一筆交易。
        item_id：貢獻來自哪個活動（SYNC §1：該活動第一次發布正貢獻時套用 effect_id）。"""
        from .game import ITEM_MAX, SHARED_GOALS
        if n <= 0:
            return
        if item_id is not None and item_id not in w.effect_items:
            w.effect_items.append(item_id)
        w.shared_total += n
        w.shared_gain += n
        while w.shared_reached < len(SHARED_GOALS) and w.shared_total >= SHARED_GOALS[w.shared_reached]:
            w.milestone = SHARED_GOALS[w.shared_reached]
            w.shared_reached += 1
            for u in self.online():
                c = w.p(u)
                c.items["hint"] = min(ITEM_MAX, c.items["hint"] + 1)
                w.save(u)

    @staticmethod
    def _w_award(c, delta: int, zone: Optional[int]) -> tuple[int, bool]:
        """_award 的工作副本版本（不推 EXP_SHARED；由呼叫端合計後只推一則）。"""
        level_before, before = c.level, c.lights
        c.lights = max(0, c.lights + delta)
        actual = c.lights - before
        c.peak = max(c.peak, c.lights)
        c.visit_lights += actual
        if zone is not None:
            c.zone_lights[zone] = max(0, c.zone_lights.get(zone, 0) + actual)
        leveled = c.level > level_before
        if leveled:
            c.hp = min(c.hp_max, c.hp + 1)
        return actual, leveled

    # ------------------------------------------------------------------ 入口：EXP_INTERACT（P01、P02、P21–P24、L01、L02）

    def lab_interact(self, user: str, pl) -> LabPlan:
        from .game import REACH
        p = self._player(user)
        enc = self.world.encounters.get(pl.encounter_id)
        if enc is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown encounter")
        item = self.activity_for(p, enc.encounter_id)
        if item is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no lab at this encounter")
        if self.in_peer(user):
            raise ProtocolError(ErrorCode.BUSY, "in a peer session")
        cur = p.current
        if cur is not None:
            lab = self.labs.get(cur.get("lab")) if cur.get("lab") else None
            if lab is not None and lab.encounter_id == enc.encounter_id:      # 已在這個實例：回目前快照
                w = _Work(self)
                return self._plan(w, {"lab": self._lab_public(lab), "private": self.private_of(p)}, lambda: [])
            raise ProtocolError(ErrorCode.BUSY, "already in an encounter")
        if not self._unlocked(p, enc):
            raise ProtocolError(ErrorCode.LOCKED, "this area is locked")
        rec = self._rec_ro(p, self._pkey(), item)
        stage = rec.get("stage", "idle")
        dist = math.hypot(p.x - enc.x, p.z - enc.z)
        probe_open = bool(rec.get("probe")) and not rec["probe"].get("outcome")
        if pl.path == "solo_lab" and probe_open and (stage == "done" or (
                stage == "retry_later" and rec.get("variant_left", 0) <= 0)):
            if dist > REACH:                                              # 探針的文字版入口（技術主管補，W2）
                raise ProtocolError(ErrorCode.TOO_FAR)
            return self._probe_instance(p, enc, item)
        if stage == "done":
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already completed")
        if stage in ("evidence", "variant", "retry_later", "locked"):
            if dist > REACH:
                raise ProtocolError(ErrorCode.TOO_FAR)
            return self._continue_instance(p, enc, item, rec)
        vid = self.port_transfer_seed(p, enc.encounter_id, item) if stage == "idle" else None
        if vid is not None:                                  # W5h：遷移卡承諾的反推情境，直接從那一題開始（不換題）
            if dist > REACH:
                raise ProtocolError(ErrorCode.TOO_FAR)
            att = self._new_id("att")
            return self._continue_instance(p, enc, item, rec, seed={
                "stage": "variant", "variant_id": vid, "seen_variants": [vid], "variant_left": 0, "path": "solo_lab",
                "group_size": 1, "attempt_id": att, "root_id": att, "encounter_id": enc.encounter_id,
                "transfer_card": True})
        group = next((lab for lab in self.labs.values() if lab.encounter_id == enc.encounter_id
                      and lab.path == "group_lab" and lab.phase in ACTIVE_PHASES), None)
        if pl.path == "group_lab" and group is not None:
            if group.phase != "forming":
                raise ProtocolError(ErrorCode.BUSY, "this group already started; try it yourself")   # L03
            return self._join(p, group)
        if dist > REACH:
            raise ProtocolError(ErrorCode.TOO_FAR)
        plan = self._create(p, enc, item, pl.path)
        line = self._npc_line(p, item)
        if line is not None:
            plan.reply["npc"] = line                                    # 私人回憶：只在本人的回覆
        return plan

    def _create(self, p, enc, item: str, path: str) -> LabPlan:
        """L01（多人組 forming）或單人實例（建立即 predict，無窗口、無 observe，§3.2 末段）。"""
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        lab = LabGroup(self._new_id("lab"), enc.encounter_id, item, path, "forming", now, members=[p.user],
                       status={p.user: "joined"}, initiator=p.user, value_id=self._model(item).initial_value())
        w.add_lab(lab)
        c.current = {"encounter_id": enc.encounter_id, "kind": "villager", "lab": lab.lab_id}
        c.talk = None
        if self._freeze_ctx(c, enc.encounter_id, item):                  # G-2：第一次互動時凍結情境
            w.save(p.user)
        self._event(w, c, "encounter_entered", encounter_id=enc.encounter_id, path=path, resume=False,
                    lab_id=lab.lab_id)
        if path == "solo_lab":
            self._w_start(w, lab, now)
        reply = {"lab": self._lab_public(lab), "private": self._w_private(c, item)}
        return self._plan(w, reply, lambda: [self._scene_msg()])

    def _join(self, p, lab: LabGroup) -> LabPlan:
        """L02：forming 且未滿 lab_group_max；距離用 RALLY_REACH（P02）。"""
        enc = self.world.encounters[lab.encounter_id]
        if math.hypot(p.x - enc.x, p.z - enc.z) > RALLY_REACH:
            raise ProtocolError(ErrorCode.TOO_FAR)
        if len(lab.members) >= self._cfg("lab_group_max"):
            raise ProtocolError(ErrorCode.BUSY, "the group is full")
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if rec.get("stage", "idle") != "idle":
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already answered this one")
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        g.members.append(p.user)
        g.status[p.user] = "joined"
        if len(g.members) == 2:
            g.start_open_at = now + self._cfg("lab_start_open_s")        # L04：第二位組員加入時起算
        c.current = {"encounter_id": g.encounter_id, "kind": "villager", "lab": g.lab_id}
        c.talk = None
        if self._freeze_ctx(c, g.encounter_id, g.item_id):              # G-1：組員用開組者選的公共情境
            w.save(p.user)
        self._event(w, c, "encounter_entered", encounter_id=g.encounter_id, path="group_lab", resume=False,
                    lab_id=g.lab_id)
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id)}

        def out():
            lab_now = self.labs[g.lab_id]
            return self._members_msgs(lab_now, skip=p.user) + [self._scene_msg()]
        return self._plan(w, reply, out)

    def _continue_instance(self, p, enc, item: str, rec: dict, seed: Optional[dict] = None) -> LabPlan:
        """P21–P24：已有首答的人回到村民。evidence／variant → 單人續做（revealed）；retry_later → 下一題變式；
        locked（已離組、原組未揭曉）→ 個人續做實例（operate、continues、自己是 holder）。"""
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, item)
        s = self._model(item)
        if seed:
            r.update(seed)
            w.save(p.user)
        stage = r["stage"]
        if stage == "retry_later":
            if r.get("variant_left", 0) <= 0:                         # P22
                r["result"] = {**(r.get("result") or {}), "notice": NOTICE_RETRY}
                return self._plan(w, {"lab": None, "private": self._w_private(c, item)}, lambda: [])
            nxt = s.next_variant(r.get("seen_variants", []))
            if nxt is None:
                return self._plan(w, {"lab": None, "private": self._w_private(c, item)}, lambda: [])
            r["stage"], r["variant_id"] = "variant", nxt                 # P21
            r["seen_variants"] = r.get("seen_variants", []) + [nxt]
            w.save(p.user)
        phase = "operate" if stage == "locked" else "revealed"
        lab = LabGroup(self._new_id("lab"), enc.encounter_id, item, "solo_lab", phase, now, members=[p.user],
                       roster=[p.user], status={p.user: "locked" if stage == "locked" else "joined"},
                       value_id=s.initial_value() if phase == "operate" else self._end_value(s))
        if stage == "locked":                                            # P24
            lab.seen = [lab.value_id]
            w.assign.append(lambda lid=lab.lab_id: self._continuation_labs.add(lid))
            lab.continues = r.get("attempt_id")
            lab.origin_lab = r.get("lab_id")
            lab.holder, lab.idle_since, lab.operate_since = p.user, now, now
            lab.attempts[p.user] = r.get("attempt_id")
            r["result"] = {**(r.get("result") or {}), "notice": NOTICE_CONTINUE}
        w.add_lab(lab)
        c.current = {"encounter_id": enc.encounter_id, "kind": "villager", "lab": lab.lab_id}
        c.talk = None
        self._event(w, c, "encounter_entered", encounter_id=enc.encounter_id, path="solo_lab", resume=True,
                    lab_id=lab.lab_id)
        reply = {"lab": self._lab_public(lab), "private": self._w_private(c, item)}
        return self._plan(w, reply, lambda: [self._scene_msg()])

    def _w_continue_locked(self, w: _Work, c, enc_id: str, item: str, now: float) -> LabGroup:
        """P24 個人續做實例（operate、continues、自己是 holder），供 continue_solo 在同一筆交易內使用。"""
        r = self._rec(c, item)
        lab = LabGroup(self._new_id("lab"), enc_id, item, "solo_lab", "operate", now, members=[c.user],
                       roster=[c.user], status={c.user: "locked"}, value_id=self._model(item).initial_value())
        lab.seen = [lab.value_id]
        w.assign.append(lambda lid=lab.lab_id: self._continuation_labs.add(lid))
        lab.continues = r.get("attempt_id")
        lab.origin_lab = r.get("lab_id")
        lab.holder, lab.idle_since, lab.operate_since = c.user, now, now
        lab.attempts[c.user] = r.get("attempt_id")
        r["result"] = {**(r.get("result") or {}), "notice": NOTICE_CONTINUE}
        w.add_lab(lab)
        c.current = {"encounter_id": enc_id, "kind": "villager", "lab": lab.lab_id}
        c.talk = None
        self._event(w, c, "encounter_entered", encounter_id=enc_id, path="solo_lab", resume=True, lab_id=lab.lab_id)
        return lab

    def _probe_instance(self, p, enc, item: str) -> LabPlan:
        """探針的文字版入口：開單人實例（revealed），本人 stage 維持 done／retry_later，不建新 attempt_id、
        不進 predicting；以 predict 作答（_probe_answer），離開即 skipped（_w_probe_skip）。"""
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, item)
        lab = LabGroup(self._new_id("lab"), enc.encounter_id, item, "solo_lab", "revealed", now, members=[p.user],
                       roster=[p.user], status={p.user: "joined"}, value_id=self._end_value(self._model(item)))
        r["probe"] = {**r["probe"], "lab_id": lab.lab_id, "encounter_id": enc.encounter_id}
        w.add_lab(lab)
        c.current = {"encounter_id": enc.encounter_id, "kind": "villager", "lab": lab.lab_id}
        c.talk = None
        self._event(w, c, "encounter_entered", encounter_id=enc.encounter_id, path="solo_lab", resume=True,
                    lab_id=lab.lab_id)
        reply = {"lab": self._lab_public(lab), "private": self._w_private(c, item)}
        return self._plan(w, reply, lambda: [self._scene_msg()])

    def _w_private(self, c, item: str) -> Optional[dict]:
        """工作副本上的 private（回覆用；與 private_of 相同格式）。W4-SEC-4：不帶草稿——草稿內容只走
        draft／draft_view 的 RESULT（I-15），其他 EXP_LAB 回覆與其帳本列都沒有。"""
        saved = c.current
        try:
            return self.private_of(c)
        finally:
            c.current = saved

    # ------------------------------------------------------------------ L04 開始

    def _w_start(self, w: _Work, lab: LabGroup, now: float) -> None:
        """凍結名單、每人核發 attempt_id、多人組設共用預測窗口（L04、SYNC §1 attempt_id）。"""
        lab.phase = "predict"
        lab.roster = list(lab.members)
        lab.group_size = max(1, min(4, len(lab.members)))
        if lab.group_size >= 2:
            lab.predict_deadline = now + self._cfg("lab_predict_window_s")
        for u in lab.members:
            c = w.p(u)
            r = self._rec(c, lab.item_id)
            att = self._new_id("att")
            lab.attempts[u] = att
            lab.status[u] = "predicting"
            r.update(stage="predicting", lab_id=lab.lab_id, attempt_id=att, root_id=att, path=lab.path,
                     group_size=lab.group_size, encounter_id=lab.encounter_id, ev_tries=0, seq=0, settled=False,
                     hint_used=False)
            r.pop("result", None)
            r.pop("demo", None)
            if r.get("seen_visit") and "seen_solution" not in r.get("assist", []):
                r.setdefault("assist", []).append("seen_solution")
        if self._roles_on(lab):
            key = tuple(sorted(lab.roster))
            lab.role_rotate = self._role_rotate.get(key, 0)
            w.assign.append(lambda k=key, n=lab.role_rotate + 1: self._role_rotate.__setitem__(k, n))
            self._roles_refresh(lab, now)
            lab.start_roles = dict(lab.roles)

    # ------------------------------------------------------------------ EXP_LAB

    def lab_action(self, user: str, pl) -> LabPlan:
        """SYNC §4.1 第 4 點的驗證順序：組存在且未關閉 → 名單成員 → 組階段 → rev → 控制權 → 值域 → 首答 → 距離。"""
        if not self.exp_ai:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        p = self._player(user)
        lab = self.labs.get(pl.lab_id)
        if lab is None or lab.phase == "closed":
            raise ProtocolError(ErrorCode.WRONG_STEP, "this lab is closed")            # L20
        if lab.frozen:
            raise ProtocolError(ErrorCode.STORAGE_RETRY, "storage unavailable; resend", detail={"action_id": pl.action_id})
        a = pl.action
        if a == "join":
            if lab.phase != "forming":
                raise ProtocolError(ErrorCode.BUSY, "the group already started; try it yourself")   # L03
            if user in lab.members:
                return self._plan(_Work(self), {"lab": self._lab_public(lab), "private": self.private_of(p)}, lambda: [])
            if p.current is not None:
                raise ProtocolError(ErrorCode.BUSY, "already in an encounter")
            if self.in_peer(user):
                raise ProtocolError(ErrorCode.BUSY, "in a peer session")
            if not self._unlocked(p, self.world.encounters[lab.encounter_id]):
                raise ProtocolError(ErrorCode.LOCKED)
            if lab.encounter_id in p.done:
                raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
            return self._join(p, lab)
        if user not in lab.members:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "not a member of this lab")
        return getattr(self, "_lab_" + a)(p, lab, pl)

    def _lab_start(self, p, lab: LabGroup, pl) -> LabPlan:
        if lab.phase != "forming":
            raise ProtocolError(ErrorCode.WRONG_STEP, "already started")                 # L04 同時 start 的後到者
        now = self.clock()
        open_ok = lab.start_open_at is not None and now >= lab.start_open_at and self._online(p.user)
        if p.user != lab.initiator and not open_ok:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "only the initiator can start yet")
        w = _Work(self)
        g = w.lab(lab.lab_id)
        self._w_start(w, g, now)
        c = w.p(p.user)
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id)}

        def out():
            lab_now = self.labs[g.lab_id]
            return self._members_msgs(lab_now, skip=p.user, state=True) + [self._state_msg(p)] + [self._scene_msg()]
        return self._plan(w, reply, out)

    def _check_first_answer(self, p, lab: LabGroup) -> dict:
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if rec.get("stage") not in ("idle", "predicting", "observing"):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "first answer already given")
        return rec

    def _lab_predict(self, p, lab: LabGroup, pl) -> LabPlan:
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        probe = rec.get("probe")
        if rec.get("stage") in ("done", "retry_later") and probe and not probe.get("outcome"):
            return self._probe_answer(p, lab, pl)
        self._check_first_answer(p, lab)                                    # P26 反向、AC-LAB-20
        if lab.phase != "predict" or rec.get("stage") != "predicting":
            raise ProtocolError(ErrorCode.WRONG_STEP, "not predicting")
        s = self._model(lab.item_id)
        try:
            s.grade_predict(pl.choice_id)
        except InvalidChoice as exc:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc)) from None
        if pl.use_charm and p.items.get("charm", 0) < 1:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no charm left")
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        r = self._rec(c, lab.item_id)
        if pl.use_charm:
            c.items["charm"] -= 1                                           # P04：護符先預扣
        r.update(stage="locked", choice_id=pl.choice_id, level=pl.level, use_charm=bool(pl.use_charm),
                 locked_at=self._iso(), locked_t_ms=self._t_ms(c), settled=False, awarded=[])
        r.setdefault("locked_visit", c.visit_id)                            # SYNC §7.3 第 4 步：結算證據用鎖定當趟
        r["result"] = {"line": s.line("locked", False)}                     # 揭曉前只用 after_reveal_only: false
        g.status[p.user] = "locked"
        g.lock_order.append(p.user)
        w.save(p.user)
        self._first_action(w, c, "lab_submit")
        trans = self._w_declared(w, g, now)
        return self._after_member_change(w, g, p.user, trans)

    def _lab_observe(self, p, lab: LabGroup, pl) -> LabPlan:
        """P05：只限多人組（2–4 人）；單人回 WRONG_STEP（AC-LAB-03）。"""
        if lab.phase != "predict" or lab.group_size < 2:
            raise ProtocolError(ErrorCode.WRONG_STEP, "observe is only for groups while predicting")
        rec = self._check_first_answer(p, lab)
        if rec.get("stage") != "predicting":
            raise ProtocolError(ErrorCode.WRONG_STEP, "not predicting")
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        self._w_observe(w, g, c, "chose_observe")
        trans = self._w_declared(w, g, now)
        return self._after_member_change(w, g, p.user, trans)

    def _w_observe(self, w: _Work, g: LabGroup, c, reason: str) -> None:
        r = self._rec(c, g.item_id)
        r["stage"] = "observing"
        g.status[c.user] = "observing"
        w.save(c.user)
        self._event(w, c, "skipped", lab_id=g.lab_id, encounter_id=g.encounter_id, skip_reason=reason,
                    group_size=g.group_size, path=g.path, item_id=g.item_id, **self._ids(g.item_id))

    def _ids(self, item_id: str) -> dict:
        f = self._item_fields(item_id)
        return {"concept_id": f["concept_id"], "point_id": f["point_id"]}

    def _w_declared(self, w: _Work, g: LabGroup, now: float) -> Optional[str]:
        """L06：全部組員都 locked 或 observing → 至少一人 locked 進 operate，否則 closed（不結算）。"""
        if g.phase != "predict" or not g.members:
            return None
        if any(g.status.get(u) not in ("locked", "observing") for u in g.members):
            return None
        if any(g.status.get(u) == "locked" for u in g.members) or any(
                self._rec(w.p(u), g.item_id).get("stage") == "locked" for u in g.departed):
            self._w_operate(g, now)
            self._w_gate_release(w, g)
            return "operate"
        self._w_gate_release(w, g)
        self._w_close(w, g, now, reveal=False)
        return "closed"

    def _w_operate(self, g: LabGroup, now: float) -> None:
        """L08：holder = 最早鎖定且在線者；沒有就最早在線者；都不在線為 null。"""
        g.phase = "operate"
        g.predict_deadline = None
        g.ready_at = self._iso()
        locked = [u for u in g.lock_order if u in g.members and self._online(u)]
        online = [u for u in g.members if self._online(u)]
        g.holder = (locked or online or [None])[0]
        if self._roles_on(g):                                # lab_roles：控制項歸擁有它的角色
            self._roles_refresh(g, now)
            g.holder = lab_roles.owner(self._model(g.item_id).control.control_id, g.roles) or g.holder
        g.value_id = self._model(g.item_id).initial_value()
        g.seen = [g.value_id]                                # 起始值一開始就顯示，算看過
        g.rev, g.operate_since, g.idle_since, g.noon_any = 0, now, now, False

    def _after_member_change(self, w: _Work, g: LabGroup, user: str, trans: Optional[str]) -> LabPlan:
        c = w.p(user)
        reply = {"lab": self._lab_public(g, chat=g.phase in ("revealed", "closed")),
                 "private": self._w_private(c, g.item_id)}

        def out():
            lab_now = self.labs.get(g.lab_id) or g
            msgs = self._members_msgs(lab_now, skip=user, chat=lab_now.phase in ("closed",),
                                      state=lab_now.phase == "closed")
            if trans:
                msgs.append(self._scene_msg())
            return msgs
        return self._plan(w, reply, out)

    def _members_msgs(self, lab: LabGroup, skip: Optional[str] = None, chat: bool = False,
                      state: bool = False, extra: tuple = ()) -> list[Outbound]:
        """EXP_LAB 只送名單成員，逐一 to_user（SPEC-PROTO EAI 推送 1）。"""
        out: list[Outbound] = []
        pub = self._lab_public(lab, chat=chat)
        for u in list(lab.members) + [x for x in extra if x not in lab.members]:
            if u == skip or not self._online(u):
                continue
            out.append(Outbound(to_user(u), server_message("EXP_LAB", {"lab": pub})))
            if state:
                out.append(self._state_msg(self.players[u]))
        return out

    def _first_action(self, w: _Work, c, kind: str) -> None:
        if getattr(c, "first_action_done", True):
            return
        c.first_action_done = True
        self._event(w, c, "first_action", action_kind=kind)

    def first_action_buffered(self, p, kind: Optional[str]) -> None:
        """遭遇作答、遺跡操作、文字反問（不在 plan 內的舊路徑）的 first_action：本趟第一次被接受的有效操作或正式提交
        （SPEC-EVENT §3；action_kind＝遭遇種類）。和該作答的其他事件走同一條緩衝路徑（_buffer_event：併入下一筆交易）。
        一般房（exp_ai 0）不寫。"""
        from ...learning.events import ACTION_KINDS
        if kind not in ACTION_KINDS or getattr(p, "first_action_done", True) or not self.exp_ai \
                or self.session_id is None:
            return
        p.first_action_done = True
        self._buffer_event(p, "first_action", action_kind=kind)

    # ------------------------------------------------------------------ 控制（L09–L14、§3.3）

    def _check_rev(self, lab: LabGroup, pl) -> None:
        cid = self._model(lab.item_id).control.control_id
        if pl.control_id is not None and pl.control_id != cid:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown control")
        if pl.rev != lab.rev:
            raise ProtocolError(ErrorCode.STALE_REVISION, "stale revision",
                                detail={"control_id": cid, "rev": lab.rev})

    def _lab_move(self, p, lab: LabGroup, pl) -> LabPlan:
        if lab.phase != "operate":
            raise ProtocolError(ErrorCode.WRONG_STEP, "the sun cannot move now")          # §3.3、L18
        self._check_rev(lab, pl)
        s = self._model(lab.item_id)
        noon = s.can_move_to(pl.value_id) and s.reveals(pl.value_id, frozenset(lab.seen) | {pl.value_id})
        if lab.holder != p.user and not (lab.noon_any and noon):
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you are not holding the sun")
        if not s.can_move_to(pl.value_id):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown angle")
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        g.value_id, g.rev, g.idle_since = pl.value_id, g.rev + 1, now
        if pl.value_id not in g.seen:
            g.seen = g.seen + [pl.value_id]
        self._first_action(w, c, "lab_control")
        self._event(w, c, "manipulated", lab_id=g.lab_id, encounter_id=g.encounter_id, control_id=s.control.control_id,
                    value_id=pl.value_id)
        if not noon:
            reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id)}
            return self._plan(w, reply, lambda: self._members_msgs(self.labs[g.lab_id], skip=p.user))
        if g.continues:
            return self._personal_reveal(w, g, c)
        return self._reveal(w, g, trigger=p.user)

    def _lab_yield(self, p, lab: LabGroup, pl) -> LabPlan:
        if lab.phase != "operate":
            raise ProtocolError(ErrorCode.WRONG_STEP)
        if lab.holder != p.user:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you are not holding the sun")
        w = _Work(self)
        g = w.lab(lab.lab_id)
        g.holder, g.rev, g.idle_since = None, g.rev + 1, None
        return self._plan(w, {"lab": self._lab_public(g)}, lambda: self._members_msgs(self.labs[g.lab_id], skip=p.user))

    def _lab_role_yield(self, p, lab: LabGroup, pl) -> LabPlan:
        """lab_roles：讓出本人拿著的全部控制項（日影只有一個，同 P0 yield 的時序與 rev 規則）。"""
        if not self._roles_on(lab):
            raise ProtocolError(ErrorCode.WRONG_STEP, "roles are not enabled")
        return self._lab_yield(p, lab, pl)

    def _roles_on(self, g: LabGroup) -> bool:
        return bool(self.flags.get("lab_roles")) and g.path == "group_lab" and not g.continues

    def _roles_refresh(self, g: LabGroup, now: float) -> None:
        """lab_roles：依加入順序重派在線組員（離線、離組者除外）；拿著控制項的人不在了，立即交給新的擁有者。"""
        if not self._roles_on(g) or g.phase not in ("predict", "operate"):
            return
        active = [u for u in g.members if self._online(u)]
        s = self._model(g.item_id)
        g.roles = lab_roles.assign(active, s.roles, g.role_rotate)
        g.role_set_id = lab_roles.role_set_id(g.roles, active, g.role_rotate)
        if g.phase == "operate" and g.holder is not None and g.holder not in active:
            new = lab_roles.owner(s.control.control_id, g.roles)
            g.holder, g.rev, g.idle_since = new, g.rev + 1, (now if new else None)

    def _lab_continue_solo(self, p, lab: LabGroup, pl) -> LabPlan:
        """lab_continue_solo（w4-lab §2.2）：已 locked 的人不必先離組，直接轉入同一題的私人副本——
        一筆交易內做 P09（離組、首答掛 departed）＋ P24（個人續做實例）。首答仍是原鎖定那一筆。"""
        if not self.flags.get("lab_continue_solo"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "continue_solo is not enabled")
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if lab.path != "group_lab" or lab.continues or lab.phase not in PRE_REVEAL or rec.get("stage") != "locked":
            raise ProtocolError(ErrorCode.WRONG_STEP, "only a locked group member can continue alone")
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        self._w_leave(w, g, c, now, reason="leave")
        received = self._iso()                               # I-6：同 leave，記離開回應延遲（§7.2）
        w.assign.append(lambda: self._leave_pairs.append((received, self._iso())))
        solo = self._w_continue_locked(w, c, g.encounter_id, g.item_id, now)
        reply = {"lab": self._lab_public(solo), "private": self._w_private(c, g.item_id)}

        def out():
            msgs: list[Outbound] = []
            lab_now = self.labs.get(g.lab_id)
            if lab_now is not None:
                msgs += self._members_msgs(lab_now)
            msgs.append(self._scene_msg())
            return msgs
        return self._plan(w, reply, out)

    # ------------------------------------------------------------------ PM-4 草稿（I-1–I-3）

    DRAFT_ROLES = ("verifier", "explainer")
    DRAFT_MAX = 200

    def _draft_root(self, g: LabGroup, w: Optional[_Work] = None) -> Optional[LabGroup]:
        """草稿屬於原組：私人副本的草稿掛在 origin_lab。"""
        lid = g.origin_lab if g.continues else g.lab_id
        if lid is None:
            return None
        return w.lab(lid) if w is not None else self.labs.get(lid)

    def _draft_role(self, g: LabGroup, user: str) -> Optional[str]:
        """當值角色：原組用目前角色；私人副本一人用全部工具（座位角色若已含查證／講解就沿用）。"""
        def ok(label):
            return any(lab_roles.has_role(label, x) for x in self.DRAFT_ROLES)
        if g.continues:
            root = self.labs.get(g.origin_lab)
            seat = root.start_roles.get(user) if root else None
            return seat if ok(seat) else "+".join(self._model(g.item_id).roles)
        label = g.roles.get(user)
        return label if ok(label) else None

    def _lab_draft(self, p, lab: LabGroup, pl) -> LabPlan:
        if not self.flags.get("lab_roles"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "roles are not enabled")
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if lab.phase not in ("operate", "revealed") or rec.get("stage") not in (
                "locked", "evidence", "variant", "done", "retry_later"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "drafts open after operate starts")
        role = self._draft_role(lab, p.user)
        root = self._draft_root(lab)
        if role is None or root is None or root.path != "group_lab":
            raise ProtocolError(ErrorCode.WRONG_STEP, "only the verifier or explainer writes a draft")
        if p.user in root.drafts:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "draft already sent")
        text = strip_unsafe(getattr(pl, "text", None) or "").strip()
        if not 1 <= len(text) <= self.DRAFT_MAX:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "draft must be 1-200 characters")
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        rg = g if root.lab_id == g.lab_id else w.lab(root.lab_id)
        rg.drafts = {**rg.drafts, p.user: {"role": role, "text": text}}
        reply = {"lab": self._lab_public(g),                 # I-15：RESULT.private 只有 {draft}
                 "private": {"draft": {"author": p.user, "role": role, "text": text}}}
        return self._plan(w, reply, lambda: self._members_msgs(self.labs[rg.lab_id], skip=p.user)
                          if rg.lab_id in self.labs else [])

    def _lab_draft_view(self, p, lab: LabGroup, pl) -> LabPlan:
        """作者已送出且原組已共同揭曉才回內容；否則 WRONG_STEP，不帶任何內容。展開即標記下一次提交的步驟記 peer。"""
        if not self.flags.get("lab_roles"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "roles are not enabled")
        author = getattr(pl, "user", None)
        root = self._draft_root(lab)
        d = root.drafts.get(author) if root is not None else None
        own = author == p.user                               # 作者取回自己的草稿（例如重連後）：不必等共同揭曉
        if root is None or (not root.joint and not own) or author not in root.roster or d is None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no draft to open")
        w = _Work(self)
        c = w.p(p.user)
        if author != p.user:
            r = self._rec(c, lab.item_id)
            if r.get("stage") in ("evidence", "variant"):
                r["draft_peer"] = True
                w.save(p.user)
        reply = {"lab": self._lab_public(lab),               # I-15：RESULT.private 只有 {draft}
                 "private": {"draft": {"author": author, "role": d["role"], "text": d["text"]}}}
        return self._plan(w, reply, lambda: [])

    def _lab_take(self, p, lab: LabGroup, pl) -> LabPlan:
        if lab.phase != "operate":
            raise ProtocolError(ErrorCode.WRONG_STEP)
        self._check_rev(lab, pl)
        now = self.clock()
        h = lab.holder
        idle = lab.idle_since is not None and now - lab.idle_since >= self._cfg("lab_control_idle_s")
        if h is not None and h != p.user and self._online(h) and not idle:
            raise ProtocolError(ErrorCode.BUSY, "the holder is still using the sun")       # L11、L13
        w = _Work(self)
        g = w.lab(lab.lab_id)
        g.holder, g.rev, g.idle_since = p.user, g.rev + 1, now
        return self._plan(w, {"lab": self._lab_public(g)}, lambda: self._members_msgs(self.labs[g.lab_id], skip=p.user))

    # ------------------------------------------------------------------ 揭曉與結算（§2.3、§3.4、L15、L16）

    def _settle_one(self, w: _Work, c, r: dict, g_item: str, zone: int, hold: bool) -> tuple[int, dict]:
        """一筆已鎖首答的結算（§2.3）。hold=True（P30）時區域燈火暫存，不計入 zone_lights。"""
        from .game import HINT_CAP, HP_LOSS, add_mistake, lights_delta
        from ..scoring import calibration_points
        s = self._model(g_item)
        enc_id = r.get("encounter_id") or next(e for e in self.world.activities if self._hosts(e, g_item))
        verdict = s.grade_predict(r["choice_id"])
        level = r["level"]
        assisted = bool(set(r.get("assist", [])) & {"hint", "seen_solution", "peer"})
        delta = lights_delta(level, verdict)
        if assisted:
            delta = min(delta, HINT_CAP)
        hp_loss = HP_LOSS[level] if verdict == "wrong" else 0
        charm_used = False
        if r.get("use_charm"):
            if hp_loss or delta < 0:
                hp_loss, delta, charm_used = 0, 0, True
            else:
                c.items["charm"] = c.items.get("charm", 0) + 1               # 答對：退回預扣的護符
        c.attempts[enc_id] = c.attempts.get(enc_id, 0) + 1
        actual, leveled = self._w_award(c, delta, None if hold else zone)
        c.hp = max(0, c.hp - hp_loss)
        corr = s.predict_correction()
        f = self._item_fields(g_item)
        entry = {"encounter_id": enc_id, "kind": "villager", "qtype": "predict", "concept_id": f["concept_id"],
                 "point_id": f["point_id"], "prompt": s.activity.prompt, "answer": r["choice_id"], "level": level,
                 "verdict": verdict, "lights": actual, "hp_loss": hp_loss, "correction": corr["correction"],
                 "source": corr["source"]}
        c.log.append(entry)
        c.visit.append({**entry, "calibration": calibration_points(level, verdict == "ok")})
        if verdict == "wrong" and level >= 2:
            add_mistake(c, {"concept_id": f["concept_id"], "point_id": f["point_id"], "prompt": entry["prompt"],
                            "wrong": None, "correction": corr["correction"], "source": corr["source"], "level": level})
        result = {"verdict": verdict, "lights": actual, "hp_loss": hp_loss, "charm_used": charm_used,
                  "correction": corr["correction"], "source": corr["source"],
                  "line": s.line("reveal_ok" if verdict == "ok" else "reveal_wrong", True)}
        if leveled:
            result["level_up"] = c.level
        r.update(stage="evidence", settled=True, awarded=["lights", "hp"], first_verdict=verdict, result=result,
                 ev_tries=0)
        pred = self._event(w, c, "predicted", occurred_at=r["locked_at"], t_ms=r.get("locked_t_ms", 0),
                    visit_id=r.get("locked_visit"),                       # 舊 pending 沒有：沿用結算當下的趟次
                    settled_at=self._iso(), lab_id=r.get("lab_id"), group_size=r.get("group_size", 1),
                    path=r.get("path", "solo_lab"), encounter_id=enc_id, item_id=g_item,
                    context_id=s.context_id, origin="pack", attempt_id=r["attempt_id"],
                    root_id=r["attempt_id"], qtype="predict", modality="operate", stage="locked",
                    stage_after="evidence", choice_ids=[r["choice_id"]], confidence=level,
                    assistance=self._assistance(c, r), verdict=verdict, judge="rule", **f)
        if pred is not None:                                                 # H-1：本人結算 → 學徒
            self._w_teach(w, c, enc_id, apprentice.Fact("predicted", f["concept_id"], f["point_id"],
                                                        pred["event_id"], verdict=verdict))
        w.save(c.user)
        return actual, result

    def _w_knock(self, w: _Work, c, g: Optional[LabGroup], result: dict) -> None:
        """P12：體力歸零 → 回區域入口、體力回滿、離組。目前在其他遭遇（關主戰）時於 apply 後經 _release 釋放。"""
        zone = min(self.world.zone_of_z(c.z), len(self.world.zones) - 1)
        c.x, c.z = self.world.zones[zone].entrance
        c.hp = c.hp_max
        result["knocked_out"] = {"x": c.x, "z": c.z}
        cur = c.current
        if cur and cur.get("lab"):
            c.current = None
            if g is not None and c.user in g.members:
                g.members.remove(c.user)
        elif cur is not None and c.user in self.players:
            user = c.user

            def release() -> list[Outbound]:
                live = self.players.get(user)
                return self._release(live) if live is not None else []
            w.post.append(release)
        if c.user in self.players:
            w.post.append(lambda u=c.user: [self._broadcast_pos(self.players[u])] if u in self.players else [])

    def _reveal(self, w: _Work, g: LabGroup, trigger: Optional[str]) -> LabPlan:
        """L16：揭曉。一筆交易結算全部已鎖首答（含 departed）；全島一則 EXP_SHARED。"""
        self._w_settle_group(w, g, reveal=True)
        g.phase, g.holder = "revealed", None
        g.joint = g.path == "group_lab" and not g.continues
        g.value_id = self._end_value(self._model(g.item_id))
        return self._settlement_plan(w, g, trigger)

    def _w_close(self, w: _Work, g: LabGroup, now: float, reveal: bool) -> None:
        """L06 無人鎖定或 L15 最後一位離組：關閉；有已鎖者（含 departed）照 §2.3 結算。"""
        self._w_settle_group(w, g, reveal=False)
        g.phase, g.holder = "closed", None
        for u in list(g.members):
            c = w.p(u)
            if c is not None and c.current and c.current.get("lab") == g.lab_id:
                c.current = None
        w.drop.add(g.lab_id)

    def _w_settle_group(self, w: _Work, g: LabGroup, reveal: bool) -> None:
        if g.settled:
            return
        g.settled = True
        zone = self.world.encounters[g.encounter_id].zone
        users = list(dict.fromkeys(list(g.roster) + list(g.departed)))
        positive = 0
        for u in users:
            c = w.p(u)
            if c is None:
                continue
            r = self._rec(c, g.item_id)
            if r.get("attempt_id") != g.attempts.get(u):
                continue
            if r.get("stage") == "locked" and not self._attempt_settled(r, g.attempts.get(u)):
                actual, result = self._settle_one(w, c, r, g.item_id, zone, hold=False)
                positive += max(0, actual)
                cur_lab = (c.current or {}).get("lab")
                if c.hp <= 0 and cur_lab is not None and cur_lab != g.lab_id:
                    r["knock_pending"] = True                                # 人在私人副本：等副本收尾再回入口
                elif c.hp <= 0:
                    self._w_knock(w, c, g, result)
                if reveal and self._online(u):
                    self._w_revealed(w, g, c, "locked")
            elif r.get("stage") == "observing":
                if reveal:                                                   # P13：無獎懲、seen_solution
                    r["stage"] = "idle"
                    r["seen_visit"] = c.visit_id
                    r["assist"] = sorted(set(r.get("assist", [])) | {"seen_solution"})
                    r["result"] = {"observed": True, "line": self._model(g.item_id).line("observe_reveal", True)}
                    if self._online(u):
                        self._w_revealed(w, g, c, "observing")
                else:                                                        # P14：沒看到正午
                    r["stage"] = "idle"
                r.pop("attempt_id", None)
                w.save(u)
            elif r.get("stage") == "predicting" and not reveal:
                r["stage"] = "idle"
        for hold in list(g.departed_shared):                                # §2.5 收尾點 ①：併入這一則
            positive += self._w_publish_hold(w, g, hold)
        g.departed = []                                                      # 延後結算完成（SYNC §7.3）
        self._w_shared_add(w, positive, g.item_id)

    def _w_revealed(self, w: _Work, g: LabGroup, c, as_: str) -> None:
        if c.user in g.revealed_to:
            return
        g.revealed_to.append(c.user)
        self._event(w, c, "revealed", lab_id=g.lab_id, encounter_id=g.encounter_id, revealed_as=as_,
                    ready_at=g.ready_at, covers_item_ids=[g.item_id], group_size=g.group_size, path=g.path,
                    item_id=g.item_id, **self._ids(g.item_id))

    def _settlement_plan(self, w: _Work, g: LabGroup, trigger: Optional[str]) -> LabPlan:
        users = list(dict.fromkeys(list(g.roster) + list(g.departed)))
        reply: dict = {}
        if trigger is not None:
            c = w.p(trigger)
            r = self._rec(c, g.item_id)
            reply = {"lab": self._lab_public(g, chat=True), "private": self._w_private(c, g.item_id)}
            if r.get("result"):
                reply["result"] = r["result"]

        def out():
            lab_now = self.labs.get(g.lab_id) or g
            msgs: list[Outbound] = []
            pub = self._lab_public(lab_now, chat=True)
            for u in users:
                if u == trigger or not self._online(u):
                    continue
                msgs.append(Outbound(to_user(u), server_message("EXP_LAB", {"lab": pub})))
                msgs.append(self._state_msg(self.players[u]))
            if trigger is not None and self._online(trigger):
                msgs.append(self._state_msg(self.players[trigger]))
            msgs.append(self._scene_msg())
            return msgs
        return self._plan(w, reply, out)

    # ------------------------------------------------------------------ 離組續做：P24、P30、P31、§2.5

    def _personal_reveal(self, w: _Work, g: LabGroup, c) -> LabPlan:
        """P30：個人提前揭曉。個人部分立即結算、只送本人；全島貢獻暫存在原組 departed_shared（§2.5）。"""
        r = self._rec(c, g.item_id)
        zone = self.world.encounters[g.encounter_id].zone
        if self._attempt_settled(r, g.attempts.get(c.user)):
            return self._personal_reveal_settled(w, g, c, r)          # w4-lab §2.2：首答已由原組結算 → 以 attempt_id 跳過
        actual, result = self._settle_one(w, c, r, g.item_id, zone, hold=True)
        g.phase, g.holder, g.value_id = "revealed", None, self._end_value(self._model(g.item_id))
        g.p30_at = self.clock()
        self._w_revealed(w, g, c, "locked")
        hold = {"user": c.user, "attempt_id": r["attempt_id"], "zone": zone, "lights": actual,
                "effect_id": self._model(g.item_id).effect_id,
                "deadline": self.clock() + self._cfg("lab_departed_hold_s"), "wrapped": False}
        orig = w.lab(g.origin_lab)
        published = 0
        if orig is not None and orig.phase in ACTIVE_PHASES:
            orig.departed_shared.append(hold)
            r["shared_hold"] = {k: hold[k] for k in ("effect_id", "zone", "lights")}
            result["notice"] = NOTICE_HOLD
        else:                                                              # 原組已不存在：同一筆交易推送
            self._w_apply_hold(w, c, hold)
            published = max(0, actual)
        if c.hp <= 0:
            r["knock_pending"] = True                                      # 位置跳回等收尾點 ② 或 ③
            result["notice_knock"] = NOTICE_KNOCK
        result["leave_notice"] = NOTICE_LEAVE
        self._w_shared_add(w, published, g.item_id)
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id), "result": result}
        return self._plan(w, reply, lambda: [self._state_msg(self.players[c.user])])

    @staticmethod
    def _attempt_settled(r: dict, attempt_id: Optional[str]) -> bool:
        """這一筆首答（attempt_id）已經結算過：記憶體的 settled，或 DB 已有那筆結算（Hub 撞 guard 後標記的 settled_ids）。"""
        if attempt_id is None or r.get("attempt_id") != attempt_id:
            return True                                                 # 本人的紀錄已不是這一筆：不再結算
        return bool(r.get("settled")) or r.get("stage") != "locked" or attempt_id in (r.get("settled_ids") or [])

    def _personal_reveal_settled(self, w: _Work, g: LabGroup, c, r: dict) -> LabPlan:
        """P30 但首答已結算（原組先收尾）：副本照樣揭曉、給本人看原本的判定與更正；不再發燈火、體力、證據或全島貢獻。"""
        s = self._model(g.item_id)
        g.phase, g.holder, g.value_id = "revealed", None, self._end_value(s)
        g.p30_at = self.clock()
        if r.get("stage") == "locked":                                   # 只有 DB 知道已結算（記憶體落後）：補齊本人狀態
            verdict = s.grade_predict(r["choice_id"])
            corr = s.predict_correction()
            r.update(stage="evidence", settled=True, awarded=["lights", "hp"], first_verdict=verdict, ev_tries=0,
                     result={"verdict": verdict, "lights": 0, "hp_loss": 0, "charm_used": False,
                             "correction": corr["correction"], "source": corr["source"],
                             "line": s.line("reveal_ok" if verdict == "ok" else "reveal_wrong", True)})
        self._w_revealed(w, g, c, "locked")
        result = {k: v for k, v in (r.get("result") or {}).items() if k != "notice"}
        result["leave_notice"] = NOTICE_LEAVE
        w.save(c.user)
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id), "result": result}
        return self._plan(w, reply, lambda: [self._state_msg(self.players[c.user])])

    def lab_mark_settled(self, user: str, event_ids) -> bool:
        """Hub：交易撞到已存在的結算證據（DB 比記憶體新）→ 把那些 attempt 記成已結算，之後重新規劃就會跳過。"""
        p = self.players.get(user)
        if p is None:
            return False
        attempts = {e.split(":", 1)[0] for e in event_ids if e.endswith(":predicted:1")}
        hit = False
        for rec in ((p.eai.get("pending") or {}).get(self._pkey()) or {}).values():
            if isinstance(rec, dict) and rec.get("attempt_id") in attempts:
                rec["settled_ids"] = sorted(set(rec.get("settled_ids") or []) | {rec["attempt_id"]})
                hit = True
        return hit

    def _w_apply_hold(self, w: _Work, c, hold: dict) -> int:
        c.zone_lights[hold["zone"]] = max(0, c.zone_lights.get(hold["zone"], 0) + hold["lights"])
        for rec in ((c.eai.get("pending") or {}).get(self._pkey()) or {}).values():
            if rec.get("attempt_id") == hold["attempt_id"]:
                rec.pop("shared_hold", None)
        w.save(c.user)
        return max(0, hold["lights"])

    def _w_publish_hold(self, w: _Work, orig: LabGroup, hold: dict) -> int:
        c = w.p(hold["user"])
        orig.departed_shared = [h for h in orig.departed_shared if h is not hold and h != hold]
        if c is None:
            return 0
        n = self._w_apply_hold(w, c, hold)
        if n > 0:
            self._w_peer_seen(w, orig, hold["user"])
        return n

    def _w_peer_seen(self, w: _Work, g: LabGroup, source: str) -> None:
        """w4-rulings X-4、SPEC-EVENT §4：本組成員造成的共享變化送到組員面前時（P0 唯一把隊友結果給組員看到的時刻），
        對在線、仍在組內的其他成員各寫一筆 peer_result_seen（covers 本題；不記對方帳號）。不改 assistance。"""
        for u in g.members:
            if u == source or not self._online(u):
                continue
            c = w.p(u)
            if c is None:
                continue
            self._event(w, c, "peer_result_seen", encounter_id=g.encounter_id, covers_item_ids=[g.item_id],
                        lab_id=g.lab_id, item_id=g.item_id, **self._ids(g.item_id))

    def _w_gate_release(self, w: _Work, g: LabGroup) -> None:
        """原組離開 predict 的同一處理步驟：發布已到收尾點的暫存貢獻、補送凍結位置、觀摩者加 peer（§2.5）。"""
        published = 0
        for hold in list(g.departed_shared):
            if hold.get("wrapped") or hold.get("timed_out"):
                published += self._w_publish_hold(w, g, hold)
        if published > 0:
            for u in g.members:
                if g.status.get(u) == "observing":
                    r = self._rec(w.p(u), g.item_id)
                    r["assist"] = sorted(set(r.get("assist", [])) | {"peer"})
                    r["peer_visit"] = w.p(u).visit_id
                    w.save(u)
        self._w_shared_add(w, published, g.item_id)
        frozen = list(g.frozen_pos)
        g.frozen_pos = {}
        members = list(g.members)
        if frozen:
            def positions() -> list[Outbound]:
                msgs = []
                for d in frozen:
                    q = self.players.get(d)
                    if q is None:
                        continue
                    payload = {"user": q.user, "x": round(q.x, 2), "z": round(q.z, 2), "heading": round(q.heading, 3)}
                    msgs += [Outbound(to_user(m), server_message("EXP_PLAYERS", payload)) for m in members
                             if self._online(m)]
                return msgs
            w.post.append(positions)

    # ------------------------------------------------------------------ leave（P07、P09、P28、L05、L12、L15、L19、收尾點 ②）

    def _lab_leave(self, p, lab: LabGroup, pl=None) -> LabPlan:
        now = self.clock()
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        result = self._w_leave(w, g, c, now, reason="leave")
        received = self._iso()
        w.assign.append(lambda: self._leave_pairs.append((received, self._iso())))   # 解除＝交易提交後 apply 的時刻
        reply = {"lab": None, "private": self._w_private(c, g.item_id)}
        if result:
            reply["result"] = result
        if getattr(w, "talk_left", None):                    # I-12：追問卡未答就離開
            reply["talk_result"] = w.talk_left

        def out():
            msgs: list[Outbound] = []
            lab_now = self.labs.get(g.lab_id)
            if lab_now is not None:
                msgs += self._members_msgs(lab_now)
            msgs.append(self._state_msg(self.players[p.user]))
            msgs.append(self._scene_msg())
            return msgs
        return self._plan(w, reply, out)

    def _w_leave(self, w: _Work, g: LabGroup, c, now: float, reason: str) -> Optional[dict]:
        """組員離開實例（主動、或離島佇列）。回傳要給本人的提示（收尾點 ② 的位置跳回）。"""
        user = c.user
        r = self._rec(c, g.item_id)
        result = None
        self._w_close_followup(w, c, r, g, "left")
        if c.current and c.current.get("lab") == g.lab_id:
            c.current = None
        self._event(w, c, "encounter_left", encounter_id=g.encounter_id, left_reason=reason,
                    lab_id=g.lab_id) if c.user in self.players or reason == "visit_ended" else None
        if user in g.members:
            g.members.remove(user)
        was_holder = g.holder == user
        if g.phase == "forming":                                             # L05
            g.status.pop(user, None)
            if g.initiator == user:
                g.initiator = g.members[0] if g.members else None
            if len(g.members) < 2:
                g.start_open_at = None
            if not g.members:
                g.phase = "closed"
                w.drop.add(g.lab_id)
            return None
        if g.continues:                                                      # 個人續做實例：收尾點 ②
            if r.get("knock_pending"):
                r.pop("knock_pending", None)
                result = {}
                self._w_knock(w, c, None, result)
            orig = w.lab(g.origin_lab)
            if orig is not None:
                for hold in list(orig.departed_shared):
                    if hold["user"] == user:
                        hold["wrapped"] = True
                        if not self._gate_active(orig):
                            self._w_shared_add(w, self._w_publish_hold(w, orig, hold), orig.item_id)
            g.phase = "closed"
            w.drop.add(g.lab_id)
            w.save(user)
            return result
        stage = r.get("stage")
        if g.phase in PRE_REVEAL:
            if stage == "predicting":                                        # P07
                r["stage"] = "idle"
                r.pop("attempt_id", None)
            elif stage == "observing":
                r["stage"] = "idle"
                r.pop("attempt_id", None)
                w.save(user)
            elif stage == "locked":                                          # P09：保留首答，掛在 departed
                if user not in g.departed:
                    g.departed.append(user)
                if g.phase == "predict":
                    g.frozen_pos[user] = (c.x, c.z, c.heading)
                result = {"notice": NOTICE_CONTINUE}
            g.status.pop(user, None)
            self._roles_refresh(g, now)                                      # lab_roles：離組即遞補
            if was_holder and g.holder == user:                              # L12：立即釋出
                g.holder, g.rev, g.idle_since = None, g.rev + 1, None
            if not g.members:                                                # L15：最後一位組員離組
                self._w_gate_release(w, g)
                self._w_close(w, g, now, reveal=False)
            elif g.phase == "predict":
                self._w_declared(w, g, now)
            return result
        if g.phase == "revealed":                                            # L19、P28
            if stage in ("done", "retry_later"):
                self._w_probe_skip(w, c, g)
            if not g.members:
                g.phase = "closed"
                w.drop.add(g.lab_id)
        return None

    # ------------------------------------------------------------------ 證據與變式（P15–P22）

    def _lab_evidence(self, p, lab: LabGroup, pl) -> LabPlan:
        if lab.phase != "revealed":
            raise ProtocolError(ErrorCode.WRONG_STEP, "nothing revealed yet")
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if rec.get("stage") != "evidence":
            raise ProtocolError(ErrorCode.WRONG_STEP, "not choosing evidence")
        s = self._model(lab.item_id)
        if pl.item_id != s.evidence_item_id:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "not your current evidence item")
        demo = rec.get("demo")
        if demo and not s.matches_demo(demo, pl.choice_ids):                 # P18a
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "follow the demonstration")
        try:
            ev = s.grade_evidence(pl.choice_ids)
        except InvalidChoice as exc:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc)) from None
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        r = self._rec(c, lab.item_id)
        peer = bool(r.pop("draft_peer", False))                             # I-3：展開草稿後下一次提交的步驟
        r["seq"] = r.get("seq", 0) + 1
        r["ev_tries"] = r.get("ev_tries", 0) + 1
        before = r["stage"]
        result: dict = {"evidence": {"verdict": ev.verdict, "kind": ev.kind}, "line": ev.line}
        if ev.verdict == "ok":
            if r.get("first_verdict") == "ok":                               # P15
                self._w_done(w, c, r, g, result, first_ok=not demo and not peer and self._independent(c, r))
            else:                                                            # P16
                nxt = s.next_variant(r.get("seen_variants", []))
                r["stage"], r["variant_id"] = "variant", nxt
                r["seen_variants"] = r.get("seen_variants", []) + ([nxt] if nxt else [])
                result["variant"] = s.public_variant(nxt) if nxt else None
            r.pop("demo", None)
        elif r["ev_tries"] >= self._cfg("lab_evidence_tries"):              # P18
            kept = ev.kept_pair or r.get("kept_pair")
            r["demo"] = s.demo(kept)
            r["assist"] = sorted(set(r.get("assist", [])) | {"evidence_shown"})
            result["demo"] = r["demo"]
        elif ev.kept_pair:
            r["kept_pair"] = list(ev.kept_pair)
        r["result"] = {**(r.get("result") or {}), **result}
        w.save(p.user)
        f = self._item_fields(lab.item_id)
        row = self._event(w, c, "provided_evidence", _seq=r["seq"], settled_at=self._iso(), lab_id=g.lab_id,
                    group_size=r.get("group_size", 1), path=r.get("path", "solo_lab"), encounter_id=g.encounter_id,
                    item_id=s.evidence_item_id, context_id=s.context_id, origin="pack",
                    attempt_id=r["attempt_id"], root_id=r.get("root_id", r["attempt_id"]), qtype="evidence",
                    modality="operate", stage=before, stage_after=r["stage"], choice_ids=list(pl.choice_ids),
                    assistance=(["answer"] if demo else []) + (["peer"] if peer else []), verdict=ev.verdict,
                    judge="rule", **f)
        self._w_after_step(w, c, r, g, result, row, "evidence", ev.verdict, before, assisted=peer, demo=bool(demo))
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id), "result": result}
        return self._plan(w, reply, lambda: self._done_msgs(p.user, g, result))

    # ------------------------------------------------------------------ 學徒（companion apprentice.py H-1、H-4、H-6）

    def _w_teach(self, w: _Work, c, encounter_id: str, fact) -> None:
        """H-1：在同一份工作副本更新本人學徒；轉移時寫 taught（只前進；觀摩不會走到這裡，PM-6）。"""
        res = apprentice.on_settled(c.eai, self.pack, fact, pack_revision=self.pack_revision())
        for ev in res.events:
            self._event(w, c, ev.verb, encounter_id=encounter_id, **ev.fields)

    def _w_after_step(self, w: _Work, c, r: dict, g: LabGroup, result: dict, row: Optional[dict], kind: str,
                      verdict: str, before: str, assisted: bool, demo: bool) -> None:
        """證據／變式提交後：H-1（evidence／variant、到 done 時 item_done）；到 done 時 ask_slot 決定追問（X-1、H-4）。"""
        if row is None:
            return
        f = self._item_fields(g.item_id)
        self._w_teach(w, c, g.encounter_id, apprentice.Fact(kind, f["concept_id"], f["point_id"], row["event_id"],
                                                            verdict=verdict))
        if r.get("stage") != "done" or before == "done":
            return
        user, cid = c.user, f["concept_id"]
        w.post.append(lambda: self.direct_for(self.players.get(user), "encounter_done", cid))   # 導演觸發點
        self._w_teach(w, c, g.encounter_id, apprentice.Fact(
            "item_done", f["concept_id"], f["point_id"], row["event_id"], verdict="ok",
            assisted=assisted or not self._independent(c, r), evidence_demo=demo or "evidence_shown" in r.get("assist", []),
            first_verdict=r.get("first_verdict"), variant_passed=kind == "variant"))
        from .game import ask_slot
        probe = bool(r.get("probe")) and not r["probe"].get("outcome")
        fu = None if probe else self._lab_followup(c, r, g, f)
        slot = ask_slot(probe=probe, fog=False, apprentice=fu is not None)
        if slot == "apprentice":
            r["followup"] = dataclasses.asdict(fu)
            result["followup"] = fu.public()                                 # 只在本人的 result
            c.talk = {"encounter_id": g.encounter_id, "zone": self.world.encounters[g.encounter_id].zone,  # I-12
                      "concept_id": fu.concept_id, "point_id": fu.point_id, "stage": "followup",
                      "point_name": fu.key.get("point_name", ""), "original": None, "question": fu.prompt,
                      "card": fu.card, "peer_hint": False, "awaiting": None, "lab_followup": True,
                      "followup": r["followup"]}

    def _lab_followup(self, c, r: dict, g: LabGroup, f: dict):
        """H-4＋PM-8：首答錯時以 predict_diagnosis 給候選；沒有或多種合理錯因 → 只描述觀察（observe）。"""
        cands = None
        if r.get("first_verdict") not in (None, "ok") and r.get("choice_id"):
            try:
                d = self._model(g.item_id).predict_diagnosis(r["choice_id"])
            except Exception:                                                # 模型沒有診斷：照舊不猜
                d = None
            cands = (d.misconception_id,) if d is not None and getattr(d, "misconception_id", None) else ()
        ctx = apprentice.FollowupCtx(f["concept_id"], f["point_id"], verdict=r.get("first_verdict") or "ok",
                                     path="lab", lab_stage="done", misconception_candidates=cands)
        return apprentice.followup_candidate(c.eai, self.pack, ctx)

    def _w_close_followup(self, w: _Work, c, r: dict, g: LabGroup, outcome: str) -> None:
        """H-6：追問卡關閉（離開）時才知道結果，寫 followup_offered。"""
        d = r.pop("followup", None)
        if not d:
            return
        fu = followup_from(d)
        ev = apprentice.close_followup(c.eai, fu, outcome)
        self._event(w, c, ev.verb, encounter_id=g.encounter_id, **ev.fields)
        if (c.talk or {}).get("lab_followup"):                 # I-12：追問卡也在 talk.followup，一起關
            c.talk = None
        if outcome == "left":                                  # I-12：離開也呈現更正與出處（SPEC-EXP-AI §3.1）
            w.talk_left = {"encounter_id": g.encounter_id, "stage": "followup", "left": True,
                           "correction": fu.correction()}
        w.save(c.user)

    def _lab_talk_followup(self, p, t: dict, pl) -> LabPlan:
        """I-12：實驗 done 後的學徒追問卡經 EXP_TALK stage=followup 作答（choice_id／text／skip）。
        文字以自動比對判定（不走 AI）；略過、答錯回 correction；關閉時寫一筆 followup_offered。"""
        from ..judge import judge_followup
        item = self.world.activities.get(t["encounter_id"])
        rec = self._rec_ro(p, self._pkey(), item) if item else {}
        d = rec.get("followup")
        if not d:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no follow-up card")
        fu = followup_from(d)
        choice_id = getattr(pl, "choice_id", None)
        verdict = None
        if not pl.skip:
            verdict = check_followup_answer(fu, getattr(pl, "text", None), choice_id)
            if verdict is None:
                verdict, _ = judge_followup(pl.text.strip(), fu.key["answer_card"], fu.key.get("wrongs", []))
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, item)
        enc_id = t["encounter_id"]
        r.pop("followup", None)
        outcome = "skipped" if pl.skip else "answered"
        ev = apprentice.close_followup(c.eai, fu, outcome)
        self._event(w, c, ev.verb, encounter_id=enc_id, **ev.fields)
        c.talk = None
        w.save(c.user)
        tr = {"encounter_id": enc_id, "stage": "followup", "point_name": fu.key.get("point_name", ""),
              "correction": fu.correction() if pl.skip or verdict != "ok" else None, "lights": 0, "talk": None}
        if pl.skip:
            tr["skipped"] = True
        else:
            tr["verdict"] = verdict
        return self._plan(w, {"talk_result": tr}, lambda: [self._state_msg(self.players[p.user])])

    def _independent(self, c, r: dict) -> bool:
        return not (set(r.get("assist", [])) & {"hint", "seen_solution", "peer"})

    def _w_done(self, w: _Work, c, r: dict, g: LabGroup, result: dict, first_ok: bool) -> None:
        """P15、P19：done +1、提示卷 +1（沿用村民獎勵）。首答獨立且第一次作答時 points_first_ok +1。"""
        from .game import ITEM_MAX
        r["stage"] = "done"
        if "done" not in r.get("awarded", []):
            c.done.add(g.encounter_id)
            c.items["hint"] = min(ITEM_MAX, c.items["hint"] + 1)
            r["awarded"] = r.get("awarded", []) + ["done", "item:hint"]
            if first_ok and c.attempts.get(g.encounter_id, 0) <= 1:
                c.counts["points_first_ok"] = c.counts.get("points_first_ok", 0) + 1
        result["completed"] = True
        result["reward"] = {"item": "hint"}
        self._w_offer_probe(w, c, r, g)

    def _w_offer_probe(self, w: _Work, c, r: dict, g: LabGroup) -> None:
        """§2.4 探針（PM Q4）：本人在這座島第一次走到 done／retry_later 時提供一次；每人每探針終身一次。"""
        self._offer_probe(c, r, g.item_id, g.lab_id, g.encounter_id)

    def _offer_probe(self, c, r: dict, item_id: str, lab_id: Optional[str], encounter_id: str) -> None:
        f = self._item_fields(item_id)
        probe = probe_for(self.pack, f["concept_id"], f["point_id"])
        seen = c.eai.setdefault("probes_seen", [])
        if probe is None or probe.variant_id in seen or r.get("probe"):
            return
        seen.append(probe.variant_id)
        r["probe"] = {"item_id": probe.variant_id, "public": public_probe(probe), "outcome": None,
                      "lab_id": lab_id, "encounter_id": encounter_id}

    def _done_msgs(self, user: str, g: LabGroup, result: dict) -> list[Outbound]:
        msgs = [self._state_msg(self.players[user])]
        if result.get("completed"):
            msgs.append(Outbound(to_user(user), server_message("EXP_ENCOUNTER_UPDATE", {
                "encounter_id": g.encounter_id, "completed": True})))
        return msgs

    def _lab_transfer(self, p, lab: LabGroup, pl) -> LabPlan:
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if rec.get("stage") != "variant":
            raise ProtocolError(ErrorCode.WRONG_STEP, "no variant to answer")
        if pl.item_id != rec.get("variant_id"):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "not your current variant")
        s = self._model(lab.item_id)
        try:
            v = s.grade_variant(pl.item_id, pl.choice_ids)
        except InvalidChoice as exc:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc)) from None
        w = _Work(self)
        c = w.p(p.user)
        g = w.lab(lab.lab_id)
        r = self._rec(c, lab.item_id)
        peer = bool(r.pop("draft_peer", False))                             # I-3
        result: dict = {"transfer": {"verdict": v.verdict}, "line": v.line}
        if v.verdict == "ok":                                                # P19：不給燈火、不修錯題
            self._w_done(w, c, r, g, result, first_ok=False)
        else:                                                                # P20
            r["stage"] = "retry_later"
            r["variant_left"] = max(0, r.get("variant_left", 0) - 1)
            result.update(correction=v.correction, source=v.source)
            self._event(w, c, "answer_seen", encounter_id=g.encounter_id, answer_kind="correction",
                        covers_item_ids=[pl.item_id], lab_id=g.lab_id, item_id=pl.item_id, **self._ids(g.item_id))
            self._w_offer_probe(w, c, r, g)
        r["result"] = {**(r.get("result") or {}), **result}
        w.save(p.user)
        variant = s.variants[pl.item_id]
        f = self._item_fields(g.item_id)
        before = "variant"
        row = self._event(w, c, "revised", settled_at=self._iso(), lab_id=g.lab_id, group_size=r.get("group_size", 1),
                    path=r.get("path", "solo_lab"), encounter_id=g.encounter_id, item_id=pl.item_id,
                    context_id=variant.context_id or variant.variant_id, origin="pack", attempt_id=self._new_id("att"),
                    root_id=r.get("root_id") or r.get("attempt_id"), qtype="variant", modality="operate",
                    stage="variant", stage_after=r["stage"], choice_ids=list(pl.choice_ids),
                    assistance=["peer"] if peer else [], verdict=v.verdict, judge="rule", **f)
        self._w_after_step(w, c, r, g, result, row, "variant", v.verdict, before, assisted=peer, demo=False)
        reply = {"lab": self._lab_public(g), "private": self._w_private(c, g.item_id), "result": result}
        return self._plan(w, reply, lambda: self._done_msgs(p.user, g, result))

    def _probe_answer(self, p, lab: LabGroup, pl) -> LabPlan:
        """探針作答：以實例的 predict 送出、立即判定；不改燈火、體力、錯題、done（SPEC-PACK §1.10）。"""
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        probe_id = rec["probe"]["item_id"]
        try:
            v = grade_probe(self.pack, probe_id, pl.choice_id)
        except InvalidChoice as exc:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, str(exc)) from None
        if pl.use_charm:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no charm on probes")
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, lab.item_id)
        r["probe"]["outcome"] = "answered"
        variant = self.pack.variant(probe_id)
        f = self._item_fields(lab.item_id)
        att = self._new_id("att")
        self._event(w, c, "probe_offered", encounter_id=lab.encounter_id, item_id=probe_id, probe_outcome="answered",
                    lab_id=lab.lab_id, concept_id=f["concept_id"], point_id=f["point_id"])
        self._event(w, c, "predicted", settled_at=self._iso(), lab_id=lab.lab_id, group_size=1, path="solo_lab",
                    encounter_id=lab.encounter_id, item_id=probe_id,
                    context_id=variant.context_id or variant.variant_id, origin="pack", attempt_id=att, root_id=att,
                    qtype="predict", modality="operate", choice_ids=[pl.choice_id], confidence=pl.level,
                    assistance=[], verdict=v.verdict, judge="rule", **f)
        w.save(p.user)
        result = {"probe": {"verdict": v.verdict, "correction": v.correction, "source": v.source}}
        return self._plan(w, {"lab": self._lab_public(lab), "private": self._w_private(c, lab.item_id),
                              "result": result}, lambda: [])

    def _w_probe_skip(self, w: _Work, c, g: LabGroup) -> None:
        r = self._rec(c, g.item_id)
        probe = r.get("probe")
        if not probe or probe.get("outcome"):
            return
        probe["outcome"] = "skipped"
        self._event(w, c, "probe_offered", encounter_id=g.encounter_id, item_id=probe["item_id"],
                    probe_outcome="skipped", lab_id=g.lab_id, **self._ids(g.item_id))
        w.save(c.user)

    # ------------------------------------------------------------------ 提示卷（P27）

    def lab_hint(self, p, source: Optional[str] = None) -> LabPlan:
        lab = self._lab_of(p.user)
        rec = self._rec_ro(p, self._pkey(), lab.item_id)
        if rec.get("stage") != "predicting" or rec.get("hint_used"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "use the hint while predicting, once")
        if p.items.get("hint", 0) <= 0:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no such item left")
        w = _Work(self)
        c = w.p(p.user)
        r = self._rec(c, lab.item_id)
        c.items["hint"] -= 1
        r["hint_used"] = True
        r["assist"] = sorted(set(r.get("assist", [])) | {"hint"})
        self._event(w, c, "hint_used", encounter_id=lab.encounter_id, covers_item_ids=[lab.item_id],
                    lab_id=lab.lab_id, item_id=lab.item_id, **self._ids(lab.item_id),
                    **({"hint_source": source} if source else {}))           # X-5：學徒求助記 apprentice
        hint = self._model(lab.item_id).hint("predicting")                  # 活動的 hint_pre，不是重點 hint
        return self._plan(w, {"hint": hint}, lambda: [self._state_msg(self.players[p.user])])

    # ------------------------------------------------------------------ 計時（SYNC §8）

    def lab_next_deadline(self) -> Optional[float]:
        ds: list[float] = []
        if self._has_pending() and self._pending_at is not None:
            ds.append(self._pending_at)                     # 排入時的時間：穩定、不讀時鐘（W3 DEFECT-3）
        for lab in self.labs.values():
            if lab.frozen:
                continue
            if lab.phase == "predict" and lab.group_size >= 2 and lab.predict_deadline is not None:
                ds.append(lab.predict_deadline)
            if lab.phase == "operate" and not lab.noon_any and lab.operate_since is not None and not lab.continues:
                ds.append(lab.operate_since + self._cfg("lab_noon_any_s"))
            for hold in lab.departed_shared:
                if not hold.get("wrapped") and not hold.get("timed_out"):
                    ds.append(hold["deadline"])
        return min(ds) if ds else None

    def lab_on_timer(self, now: float) -> list:
        """SYNC §8：同一次觸發的所有伺服器端轉移依序折疊進「一個」工作副本、一個 LabPlan（W3 DEFECT-4）：
        離島佇列（依排入順序）→ 各組的窗口到期與暫存貢獻到期 → 待寫事件 flush。後一步看得到前一步留下的狀態，
        所以多人同時離島也只會關組結算一次；記憶體只在 apply 改，交易失敗或 Conflict 重新規劃都從 live 狀態重來。"""
        items: list = []
        w = _Work(self)
        outs: list[Callable[[], list[Outbound]]] = []
        departed_labs: dict[str, LabGroup] = {}
        queued = list(self._lab_queue)
        for entry in queued:
            w.assign.append(lambda e=entry: self._lab_queue.remove(e) if e in self._lab_queue else None)
            kind, user = entry
            for g in self._w_queued(w, user, now):
                departed_labs[g.lab_id] = g
        if departed_labs:
            outs.append(self._departed_out(list(departed_labs.values())))
        timed_out: list[LabGroup] = []
        for lid in sorted(set(self.labs) | set(w.labs)):
            if lid in w.drop:
                continue
            lab = w.labs.get(lid) or self.labs.get(lid)
            if lab is None or lab.frozen:
                continue
            if lab.phase == "predict" and lab.group_size >= 2 and lab.predict_deadline is not None \
                    and now >= lab.predict_deadline:
                g = w.lab(lid)
                self._w_timeout(w, g, now)
                timed_out.append(g)
            elif lab.phase == "operate" and not lab.noon_any and not lab.continues \
                    and lab.operate_since is not None and now >= lab.operate_since + self._cfg("lab_noon_any_s"):
                if lid in w.labs:                                            # 已在這筆 plan 裡：apply 時一起指派
                    w.labs[lid].noon_any = True
                    if lid not in departed_labs:
                        outs.append(lambda lid=lid: self._members_msgs(self.labs[lid]) if lid in self.labs else [])
                else:
                    lab.noon_any = True                                      # L14：只改公開布林，不寫資料庫
                    items += self._members_msgs(lab)
            if lid in w.drop:
                continue
            for hold in list(lab.departed_shared):
                if not hold.get("wrapped") and not hold.get("timed_out") and now >= hold["deadline"]:
                    self._w_hold_timeout(w, w.lab(lid), hold)
        if timed_out:
            outs.append(self._timeout_out(timed_out))
        if departed_labs or timed_out:
            outs.append(lambda: [self._scene_msg()])
        if self._flush_due or self._orphan_events:
            self._w_flush(w)
        if queued or w.labs or w.players or w.events or w.flush_done:
            items.append(self._plan(w, {}, lambda: [m for fn in outs for m in fn()]))
        return items

    def _w_queued(self, w: _Work, user: str, now: float) -> list[LabGroup]:
        """離島（remove_player）造成的組轉移，走交易（L15 關組結算、收尾點 ③）。在同一個工作副本上依序處理，
        所以看得到前面離島者留下的組狀態（W3 DEFECT-4）。佇列項目在 apply 才移除（W2c）。"""
        if (self._gone.get(user) or self.players.get(user)) is None:
            return []
        c = w.p(user)
        touched: list[LabGroup] = []
        for lid in sorted(set(self.labs) | set(w.labs)):
            if lid in w.drop:
                continue
            cur = w.labs.get(lid) or self.labs.get(lid)
            if cur is None:
                continue
            if user in cur.members:
                g = w.lab(lid)
                self._w_leave(w, g, c, now, reason="visit_ended")
                touched.append(g)
                if lid in w.drop:
                    continue
                cur = g
            if any(h["user"] == user and not h.get("wrapped") for h in cur.departed_shared):
                g = w.lab(lid)
                for h in g.departed_shared:
                    if h["user"] == user and not h.get("wrapped"):
                        h["wrapped"] = True
                        if not self._gate_active(g):
                            self._w_shared_add(w, self._w_publish_hold(w, g, h), g.item_id)
                touched.append(g)
        return touched

    def _departed_out(self, touched: list[LabGroup]) -> Callable[[], list[Outbound]]:
        def out() -> list[Outbound]:
            msgs: list[Outbound] = []
            for g in touched:
                lab_now = self.labs.get(g.lab_id)
                if lab_now is not None:
                    msgs += self._members_msgs(lab_now)
                else:
                    for u in g.roster:
                        if self._online(u):
                            msgs.append(self._state_msg(self.players[u]))
            return msgs
        return out

    def _w_timeout(self, w: _Work, g: LabGroup, now: float) -> None:
        """P06／M3：窗口到期，未表態者轉 observing（不判錯、不扣體力），L06 再判斷 operate／closed。"""
        for u in list(g.members):
            if g.status.get(u) == "predicting":
                self._w_observe(w, g, w.p(u), "predict_timeout")
        self._w_declared(w, g, now)

    def _timeout_out(self, labs: list[LabGroup]) -> Callable[[], list[Outbound]]:
        snaps = [(g, list(g.roster)) for g in labs]

        def out() -> list[Outbound]:
            msgs: list[Outbound] = []
            for g, roster in snaps:
                lab_now = self.labs.get(g.lab_id)
                if lab_now is not None:
                    msgs += self._members_msgs(lab_now, state=True)
                else:
                    pub = self._lab_public(g, chat=True)
                    for u in roster:
                        if self._online(u):
                            msgs.append(Outbound(to_user(u), server_message("EXP_LAB", {"lab": pub})))
                            msgs.append(self._state_msg(self.players[u]))
            return msgs
        return out

    def _w_hold_timeout(self, w: _Work, g: LabGroup, hold: dict) -> None:
        """收尾點 ④：P30 後 lab_departed_hold_s，本人仍在實例內 → 只推送暫存的全島貢獻，不跳回位置。"""
        h = next(x for x in g.departed_shared if x["user"] == hold["user"] and x["attempt_id"] == hold["attempt_id"])
        h["timed_out"] = True
        if not self._gate_active(g):
            self._w_shared_add(w, self._w_publish_hold(w, g, h), g.item_id)

    def _w_flush(self, w: _Work) -> None:
        """緩衝中的曝光與趟次事件（SYNC §1 寫入時機）。"""
        for u in list(self.players) + list(self._gone):
            q = self.players.get(u) or self._gone.get(u)
            if q is not None and q.event_buf:
                w.p(u)
        w.events.extend(self._orphan_events)
        w.orphans_taken = True
        w.flush_done = True

    def lab_timer_giveup(self, now: float) -> list[Outbound]:
        """ADR-0001 §5.4：伺服器端轉移連續失敗 → 凍結到期的組，不再回到 next_deadline。"""
        for lab in self.labs.values():
            due = (lab.phase == "predict" and lab.predict_deadline is not None and now >= lab.predict_deadline) \
                or any(now >= h["deadline"] for h in lab.departed_shared if not h.get("timed_out"))
            if due:
                lab.frozen = True
        self._flush_due = False
        self._lab_queue = []
        self._orphan_events = []
        self._pending_at = None
        return []

    # ------------------------------------------------------------------ 斷線、重連、離島（舊路徑掛鉤）

    def lab_on_disconnect(self, p) -> list[Outbound]:
        """P08、P10、L07、L12：留在組內（離線），控制者立即釋出。"""
        lab = self._lab_of(p.user)
        if lab is None:
            return []
        self._buffer_event(p, "encounter_left", encounter_id=lab.encounter_id, left_reason="disconnect",
                           lab_id=lab.lab_id)
        self._roles_refresh(lab, self.clock())                   # lab_roles：離線即遞補（控制鎖只在記憶體，SYNC §3.3）
        if lab.holder == p.user:
            lab.holder, lab.rev, lab.idle_since = None, lab.rev + 1, None
        return self._members_msgs(lab, skip=p.user)

    def lab_on_reconnect(self, p) -> list[Outbound]:
        """SYNC §6.1：EXP_WORLD → EXP_LAB → EXP_STATE（由 _welcome 組）；補寫離線期間揭曉的 revealed 曝光。"""
        lab = self._lab_of(p.user)
        if lab is None:
            return []
        if lab.phase == "revealed" and p.user not in lab.revealed_to:
            lab.revealed_to.append(p.user)
            rec = self._rec_ro(p, self._pkey(), lab.item_id)
            as_ = "observing" if rec.get("result", {}).get("observed") else "locked"
            self._buffer_event(p, "revealed", lab_id=lab.lab_id, encounter_id=lab.encounter_id, revealed_as=as_,
                               ready_at=lab.ready_at, covers_item_ids=[lab.item_id], group_size=lab.group_size,
                               path=lab.path, item_id=lab.item_id, **self._ids(lab.item_id))
        self._buffer_event(p, "encounter_entered", encounter_id=lab.encounter_id, path=lab.path, resume=True,
                           lab_id=lab.lab_id)
        self._roles_refresh(lab, self.clock())
        return self._members_msgs(lab, skip=p.user)

    def lab_on_remove(self, p) -> None:
        """離島：保留玩家物件給延後結算與收尾點 ③（存檔寫成入口、體力回滿）。"""
        for item_recs in ((p.eai.get("pending") or {}).get(self._pkey()) or {}).values():
            if item_recs.get("knock_pending"):
                item_recs.pop("knock_pending", None)
                zone = min(self.world.zone_of_z(p.z), len(self.world.zones) - 1)
                p.x, p.z = self.world.zones[zone].entrance
                p.hp = p.hp_max
        involved = any(p.user in lab.members or p.user in lab.departed
                       or any(h["user"] == p.user for h in lab.departed_shared) for lab in self.labs.values())
        if involved:
            self._gone[p.user] = p
            self._lab_queue.append(("remove", p.user))
            self._mark_pending()
        if p.event_buf:
            self._orphan_events.extend(p.event_buf)
            p.event_buf = []
            self._flush_due = True
            self._mark_pending()

    # ------------------------------------------------------------------ 隔離（§3.5、§2.5 閘門）

    def lab_filter(self, outbound: Outbound, users: set[str]) -> set[str]:
        """EXP_CHAT：predict／operate 組內成員收不到（本人回顯除外）。EXP_PLAYERS：閘門開著時對原組成員凍結離組者。"""
        if not self.exp_ai or not self.labs:
            return users
        t = outbound.message.get("type")
        if t == "EXP_CHAT":
            sender = (outbound.message.get("payload") or {}).get("user")
            hidden = {u for lab in self.labs.values() if lab.phase in PRE_REVEAL for u in lab.members}
            return {u for u in users if u not in hidden or u == sender}
        if t == "EXP_PLAYERS":
            mover = (outbound.message.get("payload") or {}).get("user")
            hidden = {u for lab in self.labs.values() if mover in lab.frozen_pos and self._gate_active(lab)
                      for u in lab.members}
            return users - hidden
        return users

    def frozen_view(self, viewer: str, other) -> Optional[tuple]:
        for lab in self.labs.values():
            if viewer in lab.members and other.user in lab.frozen_pos and self._gate_active(lab):
                return lab.frozen_pos[other.user]
        return None

    def in_pre_reveal(self, user: str) -> bool:
        lab = self._lab_of(user)
        return lab is not None and lab.phase in PRE_REVEAL

    def lab_then_rally(self, p, enc) -> LabPlan:
        """實驗中的人走到關主集合（AC-LAB-15、AC-SYNC-34）：同一筆交易先離組（已鎖首答保留，P09），
        apply 之後加入集合。加入的檢查先做，apply 不會失敗。"""
        from .coop import RALLY_REACH as _RR, REACH as _R
        lab = self._lab_of(p.user)
        if not self._unlocked(p, enc):
            raise ProtocolError(ErrorCode.LOCKED, "this area is locked")
        if enc.encounter_id in self.opened:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already defeated")
        if enc.encounter_id in self.battles:
            raise ProtocolError(ErrorCode.BUSY, "a battle is in progress")
        if enc.zone >= 0 and not self._boss_ready(p, enc.zone):
            raise ProtocolError(ErrorCode.LOCKED, "complete more encounters in this zone first")
        if math.hypot(p.x - enc.x, p.z - enc.z) > (_RR if enc.encounter_id in self.rallies else _R):
            raise ProtocolError(ErrorCode.TOO_FAR)
        leave = self._lab_leave(p, lab)
        joined: dict = {}

        def apply() -> None:
            leave.apply()
            joined["reply"], joined["out"] = self._rally_join(self.players[p.user], enc)

        def out() -> list[Outbound]:
            return leave.outbound() + joined.get("out", [])
        reply = {**leave.reply, "rally": {"encounter_id": enc.encounter_id}}
        return LabPlan(reply=reply, writes=leave.writes, apply=apply, outbound=out, users=leave.users)

    # ------------------------------------------------------------------ 文字入口（P25、P26）

    def lab_check_text_answer(self, p, encounter_id: str) -> None:
        item = self.activity_for(p, encounter_id)
        if item is None:
            return
        stage = self._rec_ro(p, self._pkey(), item).get("stage", "idle")
        if stage not in ("idle", "predicting"):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "first answer already given")

    def lab_text_settled(self, p, cur: dict, verdict: str, detail: dict) -> bool:
        """P25：沿用 _apply 立即結算之後，把文字首答記進個人紀錄（ok → done，否則 → variant），寫 answered。
        舊路徑（非 LabPlan）：紀錄隨 _saves 存檔，事件進 event_buf 併入下一筆交易。"""
        item = cur["lab_text"]
        s = self._model(item)
        r = self._rec(p, item)                           # 舊路徑：直接改正式玩家
        att = cur["attempt_id"]
        assist = ["hint"] if cur.get("hint_used") else []
        r.update(attempt_id=att, root_id=att, path="talk", group_size=1, encounter_id=cur["encounter_id"],
                 settled=True, first_verdict=verdict, awarded=["lights", "hp"], assist=sorted(set(r.get("assist", []))
                                                                                          | set(assist)))
        if verdict == "ok":
            r["stage"] = "done"
            r["awarded"] += ["done", "item:hint"]            # _encounter_outcome 已給 done 與提示卷
        else:
            nxt = s.next_variant(r.get("seen_variants", []))
            r["stage"], r["variant_id"] = ("variant", nxt) if nxt else ("retry_later", None)
            r["seen_variants"] = r.get("seen_variants", []) + ([nxt] if nxt else [])
        offered = False
        if r["stage"] in ("done", "retry_later"):          # §2.4 探針：文字版也在原回饋卡提供一次（首答前不會有探針）
            self._offer_probe(p, r, item, None, cur["encounter_id"])
            offered = bool(r.get("probe"))
        f = self._item_fields(item)
        enc_id = cur["encounter_id"]
        judge = "ai" if detail.get("judge") == "ai" else "auto"
        self._buffer_event(p, "answered", occurred_at=cur.get("answered_at"), settled_at=self._iso(), path="talk",
                           encounter_id=enc_id, item_id=item, context_id=s.context_id, origin="pack",
                           attempt_id=att, root_id=att, qtype="talk", modality="text", stage="idle",
                           stage_after=r["stage"], choice_ids=[], confidence=cur.get("level", 1),
                           assistance=assist, verdict=verdict, judge=judge, repair_offered=verdict != "ok",
                           concept_id=f["concept_id"], point_id=f["point_id"])
        return offered                                  # SPEC-PROTO：文字入口結果的 probe_available

    # ------------------------------------------------------------------ 學習分析與試玩指標（SPEC-EXP-LEARN）

    def analysis_for(self, p) -> Optional[dict]:
        """EXP_LOG／EXP_CLEAR 的 analysis：本人歷史（Hub 登島前讀好）＋本趟事件，指標只計本趟。
        有 history_view（ADR-0001 §10 增量彙總的 UserHistory）就用它；舊的 ctx 只帶 history 時走全量 build_analysis。"""
        if not self.exp_ai:
            return None
        from ...learning.analysis import build_analysis, pack_items, point_order
        ctx = self.learning_ctx.get(p.user) or {}
        try:
            view = ctx.get("history_view")
            if view is not None:                   # ADR-0001 §10（DEFECT-6）：增量彙總，不重讀證據
                return view.analysis(self.pack, p.events_mem, visit_id=p.visit_id or None,
                                     due_points=ctx.get("due_points", ()))
            return build_analysis(list(ctx.get("history", ())) + list(p.events_mem), items=pack_items(self.pack),
                                  point_order=point_order(self.pack), due_points=ctx.get("due_points", ()),
                                  pack_id=self.pack.pack_id, visit_id=p.visit_id or None)
        except Exception:                      # 分析失敗不影響遊戲（不記原始答案）
            log.exception("lab: analysis failed")
            return None

    def playtest_inputs(self) -> dict:
        """§7.2 試玩指標的輸入：leave_latency(pairs, never_left) 與 continuation_stats(events, continuation_labs)。"""
        never_left = sum(1 for lab in self.labs.values() if lab.continues and lab.members)
        return {"leave_pairs": list(self._leave_pairs), "never_left": never_left,
                "continuation_labs": set(self._continuation_labs)}

    # ------------------------------------------------------------------ game.py 的掛鉤

    def _lab_route(self, p, pl) -> bool:
        """EXP_INTERACT 是否走實驗：帶 path（solo_lab／group_lab）、已在這個實例、或本人已有首答（P21–P24、P26）。
        不帶 path 且本人還是 idle → 文字入口（P25，沿用村民題）。"""
        item = self.activity_for(p, pl.encounter_id)
        if item is None:
            return False
        if getattr(pl, "path", None) in ("solo_lab", "group_lab"):
            return True
        cur = p.current
        if cur and cur.get("lab") and cur.get("encounter_id") == pl.encounter_id:
            return True
        return self._rec_ro(p, self._pkey(), item).get("stage", "idle") != "idle"

    def _lab_on_add(self, p) -> None:
        """擴充房登島：新的 visit_id（SYNC §1）、pending 清理（§3.2）、visit_started。"""
        p.visit_id = self._new_id("v")
        p.visit_t0 = self.clock()
        p.event_seq = 0
        p.first_action_done = False
        p.events_mem = []
        self.lab_on_join(p)
        src = (self.learning_ctx.get(p.user) or {}).get("entry_source")
        feats = sorted(k for k in VISIT_FEATURES if self.flags.get(k))          # PM-2：本趟房間開啟的 P1 旗標
        self._buffer_event(p, "visit_started", entry_source=src if src in ("self", "assigned") else "unknown",
                           features=feats)

    def _lab_before_remove(self, p) -> None:
        """離島（remove_player）：visit_ended、把組內的人交給計時器走交易（L15、收尾點 ③）。"""
        reason = "grace_expired" if p.user in self.disconnected else "leave"
        self._buffer_event(p, "visit_ended", end_reason=reason)
        self.lab_on_remove(p)
        if p.current and p.current.get("lab"):
            p.current = None                             # 實驗不占 busy，_release 不需要處理

    # ------------------------------------------------------------------ 登島清理（SYNC §3.2）

    def lab_on_join(self, p) -> None:
        """擴充房登島：pending 中鍵 ≠ 目前島的項目——已結算的移除；未結算的 locked 記 skipped{restart_closed}
        （不扣不獎、不寫 predicted、不帶選項與信心）後移除。"""
        pend = p.eai.get("pending") or {}
        key = self._pkey()
        for k in [k for k in pend if k != key]:
            for item_id, r in list(pend[k].items()):
                if r.get("stage") == "done":                 # SPEC-WORLD §1「本人同包」：完成的事實留給之後的回憶
                    vil = villagers.villager_of_item(self.pack, item_id)
                    if vil is not None:
                        villagers.remember(p.eai, self.pack.pack_id, vil.npc_id, fact=item_id)
                hold = r.pop("shared_hold", None)
                if hold:                     # AC-LAB-34 (iii)：重啟後 P30 暫存的區域貢獻只套用一次（存檔即清除）
                    z = int(hold.get("zone", 0))
                    p.zone_lights[z] = max(0, p.zone_lights.get(z, 0) + int(hold.get("lights", 0)))
                if not r.get("settled") and r.get("stage") == "locked" and r.get("locked_at"):
                    try:
                        enc = r.get("encounter_id")
                        f = self._ids(item_id) if item_id in {a.item_id for _, a in self.pack.activities()} else {}
                        self._buffer_event(p, "skipped", occurred_at=r["locked_at"], t_ms=0,
                                           visit_id=r.get("locked_visit"),       # SYNC §7.3：鎖定當趟（舊存檔沿用本趟）
                                           lab_id=r.get("lab_id"), encounter_id=enc, skip_reason="restart_closed",
                                           item_id=item_id, **f)
                    except Exception:
                        log.exception("lab: could not record restart_closed")
            del pend[k]
        ctx = p.eai.get("ctx")
        if ctx:                                             # 凍結的情境只在本島有效（G-2）；歷程在 eai_v1.npc
            for k in [k for k in ctx if k != key]:
                del ctx[k]
            if not ctx:
                p.eai.pop("ctx", None)
        if p.talk_bonus:                                    # w4-rulings G-6：舊存檔的遭遇鍵換成 npc_id
            p.talk_bonus = villagers.migrate_bonus(self, p.talk_bonus)
