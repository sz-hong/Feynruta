"""G05 私人學徒與追問：純邏輯（SPEC-EXP-AI §3.1；docs/plans/w4-companion.md、w4-rulings.md）。

這個模組只做三件事，不送訊息、不碰其他玩家、不呼叫模型（rulings G-1：W4 只交規則＋範本）：

1. 學徒狀態機：每位真人一份，存在本人存檔的 `eai_v1.companion`，單位是 (concept_id, point_id)。
   未學 `new` → 練習中 `practicing` → 可示範 `ready`，只前進。這是角色記憶，不是掌握。
2. 追問候選：依判定選新條件／補因果／反例／原題（§2.2）。是否發問由 game.py 的 `ask_slot` 仲裁（X-1）。
3. 示範與求助：作答後示範、作答前求助走提示卷（記 `apprentice`，X-5）、證據階段沿用 P18（PM-7）；迷思對應缺席或多種錯因時只描述觀察（PM-8）。

掛鉤（H 編號見 w4-companion.md §5.2），每個都只吃**一位**玩家的 `eai` dict（實驗路徑傳 `_Work` 的副本）：

| 掛鉤 | 函式 |
| --- | --- |
| H-1 本人結算事件 | `on_settled` |
| H-2、H-4 追問候選（村民文字路徑、操作路徑 done） | `followup_candidate` |
| H-3 探針優先 | `FollowupCtx.probe_offered` → 沒有候選 |
| H-5 加成 | `bonus_for` |
| H-6 跳過、離開、作答 | `close_followup`（更正用 `Followup.correction()`） |
| H-7 求助 | `on_help` |
| H-8 作答後示範 | `on_answer_result` |
| H-9 命中迷思 | `FollowupCtx.misconception_id`（judge.py 提供） |
| H-11 重連 | `guide_public` |
| 模式 | `set_mode` |

H-10（AI 結果）與 H-12（私人台詞快取）屬延後的 `exp_dialogue`，W4 沒有。

新動詞與新欄位值（`taught`、`followup_offered`、`answer_kind = apprentice_demo`、`hint_source = apprentice`）
以 `EventIntent` 回傳，欄位名與值照 SPEC-EVENT §2、§3（`backend/learning/events.py` 的 `validate_event`）。
`fields` 只放動詞專屬欄位與題目欄位；呼叫端補共同欄位：schema_version、username、event_id、session_id、
visit_id、occurred_at、t_ms、pack_id、pack_revision、encounter_id，`hint_used` 另補 covers_item_ids。
`GatedSink` 預設放行 X-7 已支援的值（learning 452fe42）；`supported` 收窄時才暫存。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from .questions import FOLLOWUP_TEMPLATES, followup_question

NEW, PRACTICING, READY = "new", "practicing", "ready"
STATES = (NEW, PRACTICING, READY)
_RANK = {s: i for i, s in enumerate(STATES)}
MODES = ("follow", "hidden", "muted")
# PM-6：介面文字。內部仍叫 muted，對玩家一律寫「關閉主動示範」（不再叫靜音）
MODE_LABELS = {"follow": "跟隨", "hidden": "收起", "muted": "關閉主動示範"}
EVIDENCE_HELP_LABEL = "看示範，這次會記為受助"          # PM-7：證據階段求助按鈕，不另確認
SAVE_KEY = "companion"
SAVE_VERSION = 1

INTENTS = ("new_condition", "causal_link", "counterexample", "original", "observe")
# observe（PM-8：只描述觀察並邀請驗證）依 I-8 記為 SPEC-EVENT 的獨立 followup_kind observe
EVENT_FOLLOWUP_KIND = {"new_condition": "new_condition", "causal_link": "causal_link",
                       "counterexample": "counterexample", "original": "original", "observe": "observe"}
OBSERVE_TEMPLATE = "你想用哪一筆觀察來檢查剛才的想法？"   # G08 §G.8：沒有逐重點覆寫、也沒有教具時的通用觀察邀請
OUTCOMES = ("answered", "skipped", "left")                              # rulings learning 3：只有 skipped 算略過

FACT_KINDS = ("talk_answered", "retell", "predicted", "evidence", "variant", "item_done", "observed_reveal",
              "followup", "probe", "boss")
_IGNORED_KINDS = ("followup", "probe", "boss")

PRE_ANSWER_STAGES = ("idle", "predicting", "question", "variant")      # 內容提示：扣提示卷
NO_HELP_STAGES = ("locked", "observing")                                 # 有待揭曉或觀摩：不示範
DONE_STAGES = ("done", "retry_later")


@dataclass(frozen=True)
class Rules:
    """PM-5、PM-6、PM-7 的決定（w4-rulings §3）做成資料；PM 改判只改這裡的值。"""
    ready_allows_assisted: bool = False        # PM-5：受提示卷或同伴協助的完成不算可示範
    retell_ok_state: str = PRACTICING          # PM-5：重講講對只到練習中
    observe_counts: bool = False               # PM-6：觀摩他人不算
    muted_shows_demo: bool = False             # PM-6：關閉主動示範＝只停主動示範；求助與追問照常
    evidence_help_uses_demo: bool = True       # PM-7：證據階段求助 → P18 示範模式
    text_skip_threshold: int = 2               # SPEC-JOURNEY §4：連續兩次略過文字追問
    basis_max: int = 3


DEFAULT_RULES = Rules()


# ---------------------------------------------------------------------- 存檔

@dataclass
class Companion:
    mode: str = "follow"
    text_skips: int = 0
    memory: dict = field(default_factory=dict)      # "concept/point" → {"state", "rev", "basis", ...}
    extra: dict = field(default_factory=dict)       # 不認得的子鍵：原樣寫回
    frozen: Optional[dict] = None                   # 未來版本：不解讀、不改寫

    def is_default(self) -> bool:
        return self.frozen is None and self.mode == "follow" and not self.text_skips and not self.memory \
            and not self.extra


def _mkey(concept_id: str, point_id: str) -> str:
    return f"{concept_id}/{point_id}"


def _has_point(pack, concept_id: str, point_id: str) -> bool:
    if pack is None:
        return True
    try:
        pack.concept(concept_id).point(point_id)
        return True
    except KeyError:
        return False


def load(eai: Optional[dict], pack=None) -> Companion:
    """讀 `eai_v1.companion`。壞資料一律當預設；主題包已沒有的引用丟棄（SPEC-WORLD §1）。"""
    raw = (eai or {}).get(SAVE_KEY) if isinstance(eai, dict) else None
    if not isinstance(raw, dict):
        return Companion()
    v = raw.get("v", SAVE_VERSION)
    if v != SAVE_VERSION:
        return Companion(frozen=copy.deepcopy(raw))
    c = Companion(extra={k: copy.deepcopy(x) for k, x in raw.items()
                         if k not in ("v", "mode", "text_skips", "memory")})
    if raw.get("mode") in MODES:
        c.mode = raw["mode"]
    skips = raw.get("text_skips")
    if isinstance(skips, int) and not isinstance(skips, bool) and skips >= 0:
        c.text_skips = skips
    mem = raw.get("memory")
    if isinstance(mem, dict):
        for k, e in mem.items():
            if not (isinstance(k, str) and isinstance(e, dict) and e.get("state") in (PRACTICING, READY)):
                continue
            concept_id, sep, point_id = k.partition("/")
            if not sep or not _has_point(pack, concept_id, point_id):
                continue
            entry = copy.deepcopy(e)
            basis = entry.get("basis")
            entry["basis"] = [b for b in basis if isinstance(b, str)] if isinstance(basis, list) else []
            c.memory[k] = entry
    return c


def store(eai: dict, c: Companion) -> None:
    """寫回 `eai_v1.companion`；預設狀態就不留鍵，沒互動過的存檔與舊版相同。"""
    if c.frozen is not None:
        eai[SAVE_KEY] = copy.deepcopy(c.frozen)
        return
    if c.is_default():
        eai.pop(SAVE_KEY, None)
        return
    out = {**copy.deepcopy(c.extra), "v": SAVE_VERSION, "mode": c.mode, "text_skips": c.text_skips,
           "memory": copy.deepcopy(c.memory)}
    eai[SAVE_KEY] = out


def state_of(c: Companion, concept_id: str, point_id: str) -> str:
    if c.frozen is not None:
        return NEW
    return (c.memory.get(_mkey(concept_id, point_id)) or {}).get("state", NEW)


def set_mode(eai: dict, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"unknown apprentice mode {mode!r}")
    c = load(eai)
    if c.frozen is not None:
        return
    c.mode = mode
    store(eai, c)


def _speaker(c: Companion) -> str:
    return "villager" if c.mode == "hidden" else "apprentice"


def _ready_points(c: Companion, pack, concept_id: str) -> list[str]:
    try:
        concept = pack.concept(concept_id)
    except KeyError:
        return []
    return [p.point_id for p in concept.points if state_of(c, concept_id, p.point_id) == READY]


def _basis_point(c: Companion, pack, concept_id: str, point_id: str) -> Optional[str]:
    """示範依據：同重點優先，否則依主題包順序第一個已可示範的重點。"""
    ready = _ready_points(c, pack, concept_id)
    if point_id in ready:
        return point_id
    return ready[0] if ready else None


# ---------------------------------------------------------------------- 事件介面（X-7）

@dataclass(frozen=True)
class EventIntent:
    verb: str
    fields: dict


NEW_VERBS = frozenset({"taught", "followup_offered"})
NEW_ANSWER_KINDS = frozenset({"apprentice_demo"})
NEW_SOURCES = frozenset({"apprentice"})
READER_FEATURES_X7 = frozenset({"verb:taught", "verb:followup_offered", "answer_kind:apprentice_demo",
                                "hint_source:apprentice"})              # learning 已交讀取支援（452fe42）
# 存檔用 new/practicing/ready；事件用 SPEC-EVENT 的 APPRENTICE_STATES
EVENT_STATE = {NEW: "unlearned", PRACTICING: "practicing", READY: "can_demo"}


def _features(e: EventIntent) -> set[str]:
    need = set()
    if e.verb in NEW_VERBS:
        need.add(f"verb:{e.verb}")
    if e.fields.get("answer_kind") in NEW_ANSWER_KINDS:
        need.add(f"answer_kind:{e.fields['answer_kind']}")
    if e.fields.get("hint_source") in NEW_SOURCES:
        need.add(f"hint_source:{e.fields['hint_source']}")
    return need


class GatedSink:
    """把 EventIntent 交給寫入端；需要讀取端尚未支援的動詞或值時先暫存（X-7）。"""

    def __init__(self, write: Callable[[EventIntent], None], supported: Iterable[str] = READER_FEATURES_X7) -> None:
        self.write = write
        self.supported = frozenset(supported)
        self.held: list[EventIntent] = []

    def emit(self, e: EventIntent) -> bool:
        if _features(e) <= self.supported:
            self.write(e)
            return True
        self.held.append(e)
        return False


# ---------------------------------------------------------------------- H-1 狀態機

@dataclass(frozen=True)
class Fact:
    """本人一筆已結算的事實（由 game.py／lab.py 依自己的事件組成，只放本人的值）。

    kind：`talk_answered`（文字正式首答）、`retell`、`predicted`、`evidence`、`variant`、
    `item_done`（操作題到 done：`assisted`＝提示卷／同伴／觀摩後再做；`evidence_demo`＝示範模式完成；
    `first_verdict`、`variant_passed`）、`observed_reveal`；`followup`、`probe`、`boss` 一律不改狀態。
    """
    kind: str
    concept_id: str
    point_id: str
    event_id: str
    verdict: Optional[str] = None
    assisted: bool = False
    origin: str = "pack"
    evidence_demo: bool = False
    first_verdict: Optional[str] = None
    variant_passed: bool = False


@dataclass(frozen=True)
class Transition:
    concept_id: str
    point_id: str
    from_state: str
    to_state: str
    basis: tuple


@dataclass(frozen=True)
class SettleResult:
    transition: Optional[Transition]
    events: tuple = ()


def target_state(f: Fact, rules: Rules = DEFAULT_RULES) -> Optional[str]:
    """§1.2 與 PM-5、PM-6：這筆事實最多能把學徒推到哪個狀態；None＝不影響。"""
    if f.kind not in FACT_KINDS:
        raise ValueError(f"unknown fact kind {f.kind!r}")
    if f.kind in _IGNORED_KINDS or f.origin != "pack":
        return None
    good = f.verdict in ("ok", "partial")
    if f.kind == "talk_answered":
        if f.verdict == "ok" and not f.assisted:
            return READY
        return PRACTICING if good else None
    if f.kind == "retell":
        return rules.retell_ok_state if f.verdict == "ok" else None
    if f.kind in ("predicted", "variant"):
        return PRACTICING if f.verdict == "ok" else None
    if f.kind == "evidence":
        return PRACTICING if good else None
    if f.kind == "item_done":
        complete = f.first_verdict == "ok" or f.variant_passed
        clean = (rules.ready_allows_assisted or not f.assisted) and not f.evidence_demo
        return READY if complete and clean else PRACTICING
    if f.kind == "observed_reveal":
        return PRACTICING if rules.observe_counts else None
    return None


def on_settled(eai: dict, pack, f: Fact, rules: Rules = DEFAULT_RULES, pack_revision: str = "") -> SettleResult:
    """H-1：本人結算事件寫入後呼叫，在同一份 eai（同一筆交易）更新學徒；轉移時回 `taught`。"""
    to = target_state(f, rules)
    if to is None or not _has_point(pack, f.concept_id, f.point_id):
        return SettleResult(None)
    c = load(eai, pack)
    if c.frozen is not None:
        return SettleResult(None)
    key = _mkey(f.concept_id, f.point_id)
    entry = c.memory.get(key) or {"state": NEW, "basis": []}
    before = entry.get("state", NEW)
    if _RANK[to] <= _RANK[before]:
        return SettleResult(None)
    basis = (list(entry.get("basis", [])) + [f.event_id])[-rules.basis_max:]
    c.memory[key] = {**entry, "state": to, "rev": pack_revision or entry.get("rev", ""), "basis": basis}
    store(eai, c)
    tr = Transition(f.concept_id, f.point_id, before, to, tuple(basis))
    ev = EventIntent("taught", {"concept_id": f.concept_id, "point_id": f.point_id,
                                "state_from": EVENT_STATE[before], "state_to": EVENT_STATE[to],
                                "basis": list(basis)})
    return SettleResult(tr, (ev,))


# ---------------------------------------------------------------------- H-2、H-4 追問

@dataclass(frozen=True)
class FollowupCtx:
    concept_id: str
    point_id: str
    verdict: str                                   # 本事件最後一次判定：ok／partial／wrong
    path: str = "talk"                             # talk（村民文字）或 lab（操作）
    lab_stage: Optional[str] = None                # 操作路徑：本人的 private.stage
    misconception_id: Optional[str] = None         # 已知命中的迷思（H-9，文字判定）；未知時 None，不猜
    # PM-8：選項 → 迷思對應的查詢結果（只含已核可者，content-model 載入時未核可即缺席）。
    # None＝沒有查詢（照舊）；() 缺席、或兩個以上合理錯因 → 只描述觀察；恰一個 → 反例。
    misconception_candidates: Optional[tuple] = None
    missing_point_id: Optional[str] = None         # 已知缺的因果環節（同概念另一重點）
    sequence_partial: bool = False                 # 操作路徑 ev_sequence：配對對、順序錯
    probe_offered: bool = False                    # 本次回饋已提供探針（X-1：探針優先）


@dataclass(frozen=True)
class Followup:
    intent: str
    asker: str
    card: str
    prompt: str
    key: dict
    bonus_eligible: bool
    modality: str = "text"
    choices: tuple = ()
    answer_choice: Optional[str] = None
    concept_id: str = ""
    point_id: str = ""
    allow_text: bool = False                       # 點選式也可改用文字回應（迷霧追問，G08 §C）

    def public(self) -> dict:
        """給本人畫面的部分：不含答案卡、正解或更正。"""
        out = {"intent": self.intent, "asker": self.asker, "card": self.card, "prompt": self.prompt,
               "modality": self.modality, "point_name": self.key.get("point_name", ""),
               "bonus_eligible": self.bonus_eligible}
        if self.choices:
            out["choices"] = [dict(ch) for ch in self.choices]
        if self.allow_text:
            out["allow_text"] = True
        return out

    def correction(self) -> dict:
        """跳過或離開時也要呈現的更正與出處（SPEC-EXP-AI §3.1）。"""
        return {"correction": self.key["correction"], "source": self.key["source"]}


def _base(concept, point) -> dict:
    return {"concept_id": concept.concept_id, "point_id": point.point_id, "point_name": point.name}


def _point_followup(concept, point, ask_point, card: str) -> tuple[str, dict]:
    prompt = FOLLOWUP_TEMPLATES[card].format(name=ask_point.name)
    key = {**_base(concept, point), "answer_card": {"name": ask_point.name, "content": ask_point.content},
           "wrongs": [m.wrong for m in concept.misconceptions], "original": None,
           "correction": ask_point.content, "source": ask_point.source}
    return prompt, key


def _observe_followup(concept, point, override=None) -> tuple[str, dict]:
    """PM-8：不指認錯因，只邀請再觀察。G08 §G.8：逐重點覆寫句（`override(concept_id, point_id)`，日後由主題包提供）
    優先；其次有教具活動時用活動已核可的證據題幹；都沒有時用通用句。"""
    act = next((a for a in concept.activities if a.point_id == point.point_id), None)
    custom = override(concept.concept_id, point.point_id) if override is not None else None
    prompt = custom or (act.evidence.prompt if act is not None else OBSERVE_TEMPLATE)
    key = {**_base(concept, point), "answer_card": {"name": point.name, "content": point.content},
           "wrongs": [m.wrong for m in concept.misconceptions], "original": None,
           "correction": point.content, "source": point.source or (act.source if act else "")}
    return prompt, key


def _evidence_cards(act) -> list[tuple[str, str]]:
    """活動證據可選的卡片 (card_id, 顯示文字)，依活動順序。
    `solar` 類：`evidence.cards`；`evidence_cards`（史料）：`evidence.card_ids` 對到 `parameters.cards` 的標題。"""
    ev = act.evidence
    cards = getattr(ev, "cards", None)
    if cards is not None:
        return [(c.card_id, c.text) for c in cards]
    ids = getattr(ev, "card_ids", None) or []
    params = {c.card_id: c for c in (getattr(act.parameters, "cards", None) or [])}
    return [(cid, params[cid].title) for cid in ids if cid in params]


def _evidence_order(rubric) -> list[str]:
    """判準的因果／時間順序：`sequence`（solar 類）或 `order`（史料卡片）。"""
    ev = rubric.evidence
    return list(getattr(ev, "sequence", None) or getattr(ev, "order", None) or [])


def _choice_followup(pack, concept, point) -> Optional[tuple[str, dict, tuple, str]]:
    """點選式補因果：活動的證據排序卡與 `ev_sequence` 台詞（都已核可），正解是因果順序的第一張。"""
    act = next((a for a in concept.activities if a.point_id == point.point_id), None)
    if act is None:
        return None
    rubric = next((r for r in pack.rubrics if r.rubric_id == act.rubric_id), None)
    line = next((ln for ln in act.lines if ln.event == "ev_sequence"), None)
    if rubric is None or line is None:
        return None
    ok_line = next((ln.text for ln in act.lines if ln.event == "ev_ok"), None)
    content = ok_line or point.content
    key = {**_base(concept, point), "answer_card": {"name": point.name, "content": content},
           "wrongs": [m.wrong for m in concept.misconceptions], "original": None,
           "correction": content, "source": act.source}
    cards = _evidence_cards(act)
    order = _evidence_order(rubric)
    if len(cards) < 2 or not order or order[0] not in {cid for cid, _ in cards}:
        return None
    choices = tuple({"choice_id": cid, "text": text} for cid, text in cards)
    return line.text, key, choices, order[0]


def followup_candidate(eai: dict, pack, ctx: FollowupCtx, rules: Rules = DEFAULT_RULES,
                       observe_override: Optional[Callable[[str, str], Optional[str]]] = None) -> Optional[Followup]:
    """H-2／H-4：本事件可以問的追問候選（是否真的問由 `ask_slot` 決定）。純讀取，不改存檔。"""
    if ctx.probe_offered:
        return None
    if ctx.path == "lab" and ctx.lab_stage != "done":
        return None
    concept = pack.concept(ctx.concept_id)
    point = concept.point(ctx.point_id)
    c = load(eai, pack)
    asker = _speaker(c)
    common = dict(asker=asker, concept_id=concept.concept_id, point_id=point.point_id)

    choice = _choice_followup(pack, concept, point)
    prefer_choice = c.text_skips >= rules.text_skip_threshold
    if choice is not None and (prefer_choice or (ctx.path == "lab" and ctx.sequence_partial)):
        prompt, key, choices, answer = choice
        return Followup("causal_link", card="choice", prompt=prompt, key=key, bonus_eligible=False,
                        modality="choice", choices=choices, answer_choice=answer, **common)

    mis_id = ctx.misconception_id
    if ctx.misconception_candidates is not None:
        known = [m for m in ctx.misconception_candidates if any(x.id == m for x in concept.misconceptions)]
        if len(known) != 1:
            prompt, key = _observe_followup(concept, point, observe_override)
            return Followup("observe", card="observe", prompt=prompt, key=key, bonus_eligible=False, **common)
        mis_id = known[0]
    mis = next((m for m in concept.misconceptions if m.id == mis_id), None)
    if mis is not None:
        prompt = f"可是，{mis.wrong.rstrip('。！？')}……不是嗎？"
        key = {**_base(concept, point), "answer_card": {"name": point.name, "content": mis.correct},
               "wrongs": [mis.wrong], "original": mis.wrong,
               "correction": f"{mis.correct}（{mis.why}）" if mis.why else mis.correct,
               "source": mis.source or point.source}
        return Followup("counterexample", card="misconception", prompt=prompt, key=key, bonus_eligible=False,
                        **common)
    if ctx.verdict == "partial" and ctx.missing_point_id and ctx.missing_point_id != point.point_id:
        missing = next((p for p in concept.points if p.point_id == ctx.missing_point_id), None)
        if missing is not None:
            prompt, key = _point_followup(concept, point, missing, "why")
            return Followup("causal_link", card="why", prompt=prompt, key=key, bonus_eligible=False, **common)
    if ctx.verdict == "ok":
        prompt, key = _point_followup(concept, point, point, "whatif")       # rulings G-3：只用 whatif 範本
        return Followup("new_condition", card="whatif", prompt=prompt, key=key, bonus_eligible=False, **common)
    pub, key = followup_question(concept, point.point_id)                    # 不猜錯因：原題（可領加成，G-7）
    return Followup("original", card=pub["card"], prompt=pub["prompt"], key=key, bonus_eligible=True, **common)


def grade_choice(f: Followup, choice_id: str) -> str:
    if f.modality != "choice":
        raise ValueError("not a choice follow-up")
    if choice_id not in {ch["choice_id"] for ch in f.choices}:
        raise ValueError(f"unknown choice {choice_id!r}")
    return "ok" if choice_id == f.answer_choice else "wrong"


def bonus_for(f: Followup, verdict: str, npc_key: str, claimed: set) -> int:
    """H-5：§4.2 加成。只有原題、答對、這座島這位村民還沒拿過才 +1；呼叫端以 zone=None 加（不計區域燈火）。"""
    return 1 if f.bonus_eligible and verdict == "ok" and npc_key not in claimed else 0


def close_followup(eai: dict, f: Followup, outcome: str, rules: Rules = DEFAULT_RULES) -> EventIntent:
    """H-6：追問卡關閉。明確略過文字追問才累計；作答文字追問歸零；離開不算（rulings learning 3）。"""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown follow-up outcome {outcome!r}")
    c = load(eai)
    if c.frozen is None and f.modality == "text":
        if outcome == "skipped":
            c.text_skips += 1
        elif outcome == "answered":
            c.text_skips = 0
        store(eai, c)
    return EventIntent("followup_offered", {"concept_id": f.concept_id, "point_id": f.point_id,
                                            "asker": f.asker, "followup_kind": EVENT_FOLLOWUP_KIND[f.intent],
                                            "followup_outcome": outcome})


# ---------------------------------------------------------------------- H-7 求助、H-8 示範

@dataclass(frozen=True)
class Demo:
    basis: tuple                     # (concept_id, point_id)
    text: str
    source: str
    speaker: str


@dataclass(frozen=True)
class DisplayIntent:
    """PM-7：Client 實際展示示範時，lab-engine 才照這裡記錄（請求當下不記）。"""
    assist_flag: str = "evidence_shown"        # private.assist
    assistance: str = "answer"                 # 該次證據事件的 assistance
    points_first_ok: bool = False              # 不給 points_first_ok
    completion_reward: bool = True             # 玩家自己依示範完成，照常 done 與完成獎勵
    keep_prediction: bool = True               # 前一步的預測與其結算不變


def apply_display(assist: list, intent: Optional[DisplayIntent]) -> list:
    """PM-7：示範實際展示給本人時由 lab-engine 呼叫，回傳新的 `private.assist`（加 `evidence_shown`，冪等）。
    該次證據事件的 assistance 用 `intent.assistance`，`points_first_ok` 依 `intent.points_first_ok`。
    求助請求本身不呼叫這個函式，所以沒展示就不會記受助。"""
    if intent is None:
        return sorted(set(assist))
    return sorted(set(assist) | {intent.assist_flag})


@dataclass(frozen=True)
class Help:
    kind: str                        # hint（扣提示卷）／evidence_demo（P18）／demo（已完成，免費）
    text: str
    speaker: Optional[str]           # None＝一般提示卷，沒有學徒
    assistance: Optional[str]        # 寫入首答 assistance 的值
    basis: Optional[tuple]
    costs_scroll: bool
    events: tuple = ()
    on_display: Optional[DisplayIntent] = None  # 有值時：實際展示後才記錄
    needs_confirmation: bool = False            # PM-7：不另確認


@dataclass(frozen=True)
class AnswerResult:
    demo: Optional[Demo]
    events: tuple = ()


def _demo(c: Companion, pack, concept_id: str, point_id: str) -> Optional[Demo]:
    bp = _basis_point(c, pack, concept_id, point_id)
    if bp is None:
        return None
    p = pack.concept(concept_id).point(bp)
    return Demo((concept_id, bp), p.content, p.source, _speaker(c))


def on_help(eai: dict, pack, *, concept_id: str, point_id: str, stage: str, hint_text: str, fallback_text: str,
            rules: Rules = DEFAULT_RULES) -> Optional[Help]:
    """H-7：本人主動求助。操作引導（按鍵、拖曳）在 Client，不會到這裡。

    作答前：內容提示，扣卷與上限照提示卷（game.py 負責扣），學徒可示範時記 `apprentice`（X-5）。
    文字一律是主題包的 `hint`（日影盤 predicting 傳 `hint_pre`），沒有就用呼叫端的通用句，不用更正前綴（X-3）。
    證據階段（PM-7）：立即進 P18、不另確認；受助（`evidence_shown`、`answer`）只在實際展示時由 lab-engine
    依 `on_display` 記錄，不給 `points_first_ok`，玩家自己完成照常給完成獎勵，前一步預測不變。locked／observing：不示範。done／retry_later：免費示範。
    """
    if stage not in PRE_ANSWER_STAGES + NO_HELP_STAGES + DONE_STAGES + ("evidence",):
        raise ValueError(f"unknown stage {stage!r}")
    c = load(eai, pack)
    bp = _basis_point(c, pack, concept_id, point_id)
    if stage in PRE_ANSWER_STAGES:
        text = hint_text or fallback_text
        if bp is None:
            return Help("hint", text, None, "hint", None, True)
        ev = EventIntent("hint_used", {"concept_id": concept_id, "point_id": point_id,
                                       "hint_source": "apprentice"})
        return Help("hint", text, _speaker(c), "apprentice", (concept_id, bp), True, (ev,))
    if stage in NO_HELP_STAGES or bp is None:
        return None
    if stage == "evidence":
        if not rules.evidence_help_uses_demo:
            return None
        return Help("evidence_demo", "", _speaker(c), None, (concept_id, bp), False, on_display=DisplayIntent())
    d = _demo(c, pack, concept_id, point_id)
    return Help("demo", d.text, d.speaker, None, d.basis, False)


def on_answer_result(eai: dict, pack, *, concept_id: str, point_id: str, pending_steps: bool, is_probe: bool,
                     covers_item_ids: list, rules: Rules = DEFAULT_RULES) -> AnswerResult:
    """H-8：本人在同概念遭遇作答並判定之後。只在沒有待做的評量步驟、不是探針、沒有「關閉主動示範」時主動示範。"""
    if pending_steps or is_probe:
        return AnswerResult(None)
    c = load(eai, pack)
    if c.mode == "muted" and not rules.muted_shows_demo:
        return AnswerResult(None)
    d = _demo(c, pack, concept_id, point_id)
    if d is None:
        return AnswerResult(None)
    if not covers_item_ids:                       # SPEC-EVENT：曝光事件的 covers_item_ids 至少 1 筆
        return AnswerResult(d)
    ev = EventIntent("answer_seen", {"concept_id": d.basis[0], "point_id": d.basis[1],
                                     "covers_item_ids": list(covers_item_ids), "answer_kind": "apprentice_demo"})
    return AnswerResult(d, (ev,))


# ---------------------------------------------------------------------- H-11 EXP_GUIDE

def guide_public(c: Companion, pack, turn_id: int) -> dict:
    """本人的學徒快照（`EXP_GUIDE`、`EXP_STATE.private.guide`）。不含 basis 事件 ID。"""
    mem = []
    if c.frozen is None:
        for concept in pack.concepts:
            for p in concept.points:
                st = state_of(c, concept.concept_id, p.point_id)
                if st != NEW:
                    mem.append({"concept_id": concept.concept_id, "point_id": p.point_id, "state": st})
    return {"turn_id": turn_id, "mode": c.mode if c.frozen is None else "follow", "memory": mem}


# ---------------------------------------------------------------------- W5-4 回港「已教會學徒」：學徒示範、玩家檢查

TEACH_CHECK_VERSION = 1
TEACH_CHECK_ACTIONS = ("change_condition", "missing_evidence", "finish")


class TeachCheckError(ValueError):
    """動作不合法或 state 已過期（主題包改了、已結束、已指過）。lab-engine 回 WRONG_STEP。"""


@dataclass(frozen=True)
class TeachCheck:
    """一步的結果。`state` 可直接存 JSON；`display_events` 只在這個畫面實際展示給本人時寫（PM-7 同原則）；
    `exposed_variant_ids` 要記為本人已見（之後不算未見首答、也不再當新場景）。永遠不加分、不加掌握。"""
    state: dict
    view: dict
    display_events: tuple = ()
    exposed_variant_ids: tuple = ()
    bonus: int = 0
    mastery: bool = False

    def public(self) -> dict:
        return copy.deepcopy(self.view)


def _tc_material(pack, concept_id: str, point_id: str):
    """(活動, 判準, 證據排序) 或 None。"""
    act = pack.activity_for(concept_id, point_id)
    if act is None:
        return None
    try:
        rubric = pack.rubric(act.rubric_id)
    except KeyError:
        return None
    seq = _evidence_order(rubric)
    cards = dict(_evidence_cards(act))
    if len(seq) < 2 or not all(s in cards for s in seq[:2]):
        return None
    return act, rubric, seq


def _tc_scenes(pack, concept_id: str, point_id: str, act, rubric) -> list[str]:
    """可當新場景的變式：活動 variant_ids 順序、非探針、同重點、判準有答案。"""
    out = []
    for vid in act.variant_ids:
        try:
            v = pack.variant(vid)
        except KeyError:
            continue
        if v.probe or v.concept_id != concept_id or v.point_id != point_id or vid not in rubric.variants:
            continue
        ans = rubric.variants[vid].answer
        if ans and any(ch.choice_id == ans[0] for ch in v.choices):
            out.append(vid)
    return out


def _tc_pick_point(c: Companion, pack, concept_id: str, point_id: Optional[str], seen: set):
    ready = _ready_points(c, pack, concept_id)
    order = ([point_id] if point_id in ready else []) + [p for p in ready if p != point_id]
    for pid in order:
        m = _tc_material(pack, concept_id, pid)
        if m is None:
            continue
        scenes = [v for v in _tc_scenes(pack, concept_id, pid, m[0], m[1]) if v not in seen]
        if scenes:
            return pid, m, scenes
    return None


def _tc_view(pack, st: dict, m) -> dict:
    act, rubric, seq = m
    concept = pack.concept(st["concept_id"])
    p = concept.point(st["point_id"])
    v = pack.variant(st["scene"])
    ans = rubric.variants[st["scene"]].answer[0]
    cards = [{"card_id": cid, "text": t} for cid, t in _evidence_cards(act)]
    text = {c["card_id"]: c["text"] for c in cards}
    result = None
    if st["picked"] is not None:
        ok_line = next((ln.text for ln in act.lines if ln.event == "ev_ok"), None)
        result = {"verdict": "ok" if st["picked"] == seq[0] else "wrong",
                  "picked": st["picked"], "missing": {"card_id": seq[0], "text": text[seq[0]]},
                  "correction": ok_line or p.content, "source": act.source}
    actions = []
    if not st["done"]:
        if not st["no_more"]:
            actions.append("change_condition")
        if st["picked"] is None:
            actions.append("missing_evidence")
        actions.append("finish")
    return {"concept_id": st["concept_id"], "point_id": st["point_id"], "speaker": "apprentice",
            "rule": {"name": p.name, "content": p.content, "source": p.source},
            "scene": {"variant_id": v.variant_id, "prompt": v.prompt},
            "claim": {"choice_id": ans, "text": next(ch.text for ch in v.choices if ch.choice_id == ans)},
            "shown": [{"card_id": seq[1], "text": text[seq[1]]}],
            "evidence_choices": cards, "actions": actions, "result": result,
            "no_more_conditions": st["no_more"], "done": st["done"]}


def _tc_exposure(st: dict) -> tuple:
    return (EventIntent("answer_seen", {"concept_id": st["concept_id"], "point_id": st["point_id"],
                                        "covers_item_ids": [st["item_id"]], "answer_kind": "apprentice_demo"}),)


def teach_check_available(eai: Optional[dict], pack, *, concept_id: str, point_id: Optional[str] = None,
                          seen_variant_ids: Iterable[str] = ()) -> bool:
    """lab-engine 算回港卡時用：這張「已教會學徒」卡有沒有可玩的互動。純讀取。"""
    return teach_check_start(eai, pack, concept_id=concept_id, point_id=point_id,
                             seen_variant_ids=seen_variant_ids) is not None


def teach_check_start(eai: Optional[dict], pack, *, concept_id: str, point_id: Optional[str] = None,
                      seen_variant_ids: Iterable[str] = ()) -> Optional[TeachCheck]:
    """W5-4：本人接受邀請後，學徒在本人未見的新場景依已教規則示範。沒有可示範重點、沒有未見非探針變式、
    或沒有活動與判準 → None（不假裝有新內容）。不改 `eai`；「收起」與「關閉主動示範」都不擋。"""
    c = load(eai, pack)
    if c.frozen is not None:
        return None
    seen = set(seen_variant_ids)
    picked = _tc_pick_point(c, pack, concept_id, point_id, seen)
    if picked is None:
        return None
    pid, m, scenes = picked
    st = {"v": TEACH_CHECK_VERSION, "concept_id": concept_id, "point_id": pid, "item_id": m[0].item_id,
          "seen": sorted(seen), "used": [scenes[0]], "scene": scenes[0], "picked": None,
          "no_more": False, "done": False}
    return TeachCheck(st, _tc_view(pack, st, m), _tc_exposure(st), (scenes[0],))


def _tc_restore(pack, state) -> tuple[dict, tuple]:
    if not isinstance(state, dict) or state.get("v") != TEACH_CHECK_VERSION:
        raise TeachCheckError("unknown teach-check state")
    try:
        st = {k: copy.deepcopy(state[k]) for k in ("concept_id", "point_id", "item_id", "seen", "used", "scene",
                                                    "picked", "no_more", "done")}
        st["v"] = TEACH_CHECK_VERSION
        m = _tc_material(pack, st["concept_id"], st["point_id"])
        if m is None or m[0].item_id != st["item_id"] or \
                st["scene"] not in _tc_scenes(pack, st["concept_id"], st["point_id"], m[0], m[1]):
            raise KeyError(st["scene"])
    except (KeyError, TypeError) as exc:
        raise TeachCheckError(f"stale teach-check state: {exc}") from None
    return st, m


def teach_check_act(pack, state: dict, action: str, *, choice_id: Optional[str] = None) -> TeachCheck:
    """W5-4：玩家檢查學徒的做法。`change_condition` 換下一個未見、本次未用的變式（沒有就標 no_more_conditions，
    不重用）；`missing_evidence` 從證據卡選一張（每個場景一次，正解為證據排序第一張，一律附更正與出處）；
    `finish` 結束。不寫評量事件、不改存檔、不加分；只有新場景帶曝光事件。"""
    st, m = _tc_restore(pack, state)
    if st["done"] or action not in TEACH_CHECK_ACTIONS:
        raise TeachCheckError(f"action {action!r} not allowed")
    events, exposed = (), ()
    if action == "finish":
        st["done"] = True
    elif action == "missing_evidence":
        cards = {cid for cid, _ in _evidence_cards(m[0])}
        if st["picked"] is not None or choice_id not in cards:
            raise TeachCheckError("missing_evidence needs one unused pick of a listed card")
        st["picked"] = choice_id
    else:
        if st["no_more"]:
            raise TeachCheckError("no other condition to change")
        skip = set(st["seen"]) | set(st["used"])
        nxt = next((v for v in _tc_scenes(pack, st["concept_id"], st["point_id"], m[0], m[1]) if v not in skip),
                   None)
        if nxt is None:
            st["no_more"] = True
        else:
            st["scene"], st["picked"] = nxt, None
            st["used"] = st["used"] + [nxt]
            events, exposed = _tc_exposure(st), (nxt,)
    return TeachCheck(st, _tc_view(pack, st, m), events, exposed)


# ---------------------------------------------------------------------- G08 §C、§G.4 迷霧怪證據追問

MONSTER_MAX = {False: 1, True: 2}                  # FogSegment.elite → 最多幾則
MONSTER_PROMPT = "可是，{wrong}……不是嗎？"          # 與村民反例同一句框（W4 起使用）
# G08 W5h：精英怪第 2 則把已核可反例句（原文、去句尾標點）放進固定問句框，請玩家解釋。
# 反例句上限 80 字，套框後 ≤ 92 字，在追問題幹上限（300）內。
MONSTER_CX_PROMPT = "「{counterexample}」這件事，你要怎麼解釋？"
# 收尾句框（列入 PM 內容審核清單）：只有已核可診斷的觀察才算「證據」，否則只說正解與出處
MONSTER_CLOSING_EVIDENCE = "{evidence}，所以「{wrong}」不成立。正確說法：{correct}（{source}）"
MONSTER_CLOSING_PLAIN = "正確說法：{correct}（{source}）"


def _segment(pack, concept_id: str, fog_id: str):
    try:
        concept = pack.concept(concept_id)
    except KeyError:
        return None, None
    return concept, next((f for f in concept.fog if f.fog_id == fog_id), None)


def _approved_diagnoses(concept, mis_id: str) -> list:
    return [d for a in concept.activities for d in a.diagnoses
            if d.misconception_id == mis_id and d.approval == "approved" and d.reviewer]


def _monster_candidates(concept, seg) -> list[tuple[str, object, str, str]]:
    """(monster_id, 迷思, 題幹, 出處)，依順序：每個錯句的反例句，再各迷思已核可診斷的反例句。"""
    if seg.origin != "pack" or seg.review != "approved":
        return []
    out, seen = [], set()
    mis_list = []
    for s in seg.sentences:
        if not s.is_error or s.misconception in seen:
            continue
        m = next((x for x in concept.misconceptions if x.id == s.misconception), None)
        source = seg.source or (m.source if m is not None else "")
        if m is None or not source:
            continue
        seen.add(m.id)
        mis_list.append((m, source))
        out.append((f"{seg.fog_id}:{m.id}:base", m, MONSTER_PROMPT.format(wrong=m.wrong.rstrip("。！？")), source))
    for m, source in mis_list:
        for i, d in enumerate(_approved_diagnoses(concept, m.id)):
            for j, cx in enumerate(d.counterexamples):
                prompt = MONSTER_CX_PROMPT.format(counterexample=cx.rstrip("。！？.!?"))
                out.append((f"{seg.fog_id}:{m.id}:cx{i}.{j}", m, prompt, source))
    return out


def _stable(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def monster_followup(pack, *, concept_id: str, fog_id: str, asked: Iterable[str] = ()) -> Optional[Followup]:
    """G08 §C：迷霧遭遇結算後的一則怪物追問。`asked` 是本遭遇已提出的 `key["monster_id"]`（依序）。
    只用 origin pack、已審核、有出處的段落；一般 ≤ 1、精英 ≤ 2；第 2 則換錯句的迷思或已核可反例句，
    都沒有就 None（不重複、不生成）。不給加成，不新增診斷。"""
    concept, seg = _segment(pack, concept_id, fog_id)
    if seg is None:
        return None
    asked = list(asked)
    if len(asked) >= MONSTER_MAX[bool(seg.elite)]:
        return None
    used_prompts = set()
    cands = _monster_candidates(concept, seg)
    for mid, _, prompt, _ in cands:
        if mid in asked:
            used_prompts.add(prompt)
    used_mis = {mid.split(":")[1] for mid in asked}
    fresh = [c for c in cands if c[0] not in asked and c[2] not in used_prompts]
    # 先換迷思，再換同迷思的反例句
    fresh.sort(key=lambda c: (c[1].id in used_mis,))
    if not fresh:
        return None
    monster_id, m, prompt, source = fresh[0]
    opts = [m.correct] + [x.wrong for x in concept.misconceptions if x.id != m.id][:3]
    opts = sorted(dict.fromkeys(opts), key=_stable)
    choices = tuple({"choice_id": f"c{i + 1}", "text": t} for i, t in enumerate(opts))
    answer = next(ch["choice_id"] for ch in choices if ch["text"] == m.correct)
    key = {"concept_id": concept.concept_id, "point_id": "", "point_name": "", "monster_id": monster_id,
           "fog_id": seg.fog_id, "misconception_id": m.id,
           "answer_card": {"name": m.wrong, "content": m.correct}, "wrongs": [m.wrong], "original": m.wrong,
           "correction": m.correct, "source": source}
    common = dict(intent="counterexample", asker="monster", card="misconception", prompt=prompt, key=key,
                  bonus_eligible=False, concept_id=concept.concept_id, point_id="")
    if len(choices) < 2:
        return Followup(**common)
    return Followup(**common, modality="choice", choices=choices, answer_choice=answer, allow_text=True)


def monster_closing(pack, f: Followup) -> dict:
    """G08 §G.4：追問收尾（答完、略過或離開都一樣）。證據只取該迷思已核可診斷的觀察；沒有就只說正解與出處。"""
    concept = pack.concept(f.key["concept_id"])
    m = next(x for x in concept.misconceptions if x.id == f.key["misconception_id"])
    source = f.key["source"]
    diags = _approved_diagnoses(concept, m.id)
    evidence = diags[0].observation if diags else None
    if evidence:
        text = MONSTER_CLOSING_EVIDENCE.format(evidence=evidence.rstrip("。"), wrong=m.wrong, correct=m.correct,
                                               source=source)
    else:
        text = MONSTER_CLOSING_PLAIN.format(correct=m.correct, source=source)
    return {"text": text, "evidence": evidence, "wrong": m.wrong, "correct": m.correct, "source": source}
