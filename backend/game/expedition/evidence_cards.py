"""`evidence_cards` 史料卡片模型 v1（specs/activity-system.md §2、§3、AC-EXT-08a；specs/content-pack.md §1.1 港史片段；
docs/plans/w4-content.md §1.2；docs/plans/w4-rulings.md §1.3 G-1、G-5）。

純計算，沒有 I/O、不讀時鐘、不呼叫 AI；**不匯入 solar、沒有公式**。判定只看判準。

- 參數：`cards`（2–6 張 `{card_id, title, text, date: "YYYY-MM-DD" | null, source}`）、
  `predict_claims`（每個預測選項主張「哪張卡的事件先發生」，`null` 表示「看不出來」）。
- 控制 `page`：值為 card_id，每次 move 翻一張；全部翻過才揭曉（G-1，`reveal_value()` 為 None）。
  lab-engine 在 operate 開始時把 `initial_value()` 放進 `seen`，之後每次 move 加入。
- 證據：玩家依序選卡。集合與順序都對 ok；集合對、順序錯 partial（`partial_rule: set_only`，G-5）；
  含 `exclude` 的卡 wrong（`ev_undated`）；其他 wrong（`ev_incomplete`）。
"""
from __future__ import annotations

import datetime as _dt
from typing import Iterable, Optional, Sequence

from pydantic import Field, field_validator, model_validator
from typing_extensions import Annotated

from ...packs.registry import ControlInfo, EvidenceResult, InvalidChoice, ModelSpec, Verdict, grade_choices
from ...packs.schema import Id, Source, Text, _dups, _Model

ROLES = ("reader", "organizer")
LINE_EVENTS = ("locked", "reveal_ok", "reveal_wrong", "observe_reveal", "ev_sequence", "ev_ok", "ev_undated",
               "ev_incomplete", "variant_ok", "variant_wrong")
PRE_REVEAL_EVENTS = ("locked",)
INTERACTIONS = frozenset({"compare", "sequence", "teach"})


# ---------------------------------------------------------------------- 結構

class Card(_Model):
    card_id: Id
    title: Annotated[str, Field(min_length=1, max_length=20)]
    text: Annotated[str, Field(min_length=1, max_length=80)]
    date: Optional[str] = None
    source: Source

    @field_validator("date")
    @classmethod
    def _date(cls, v):
        if v is None:
            return v
        try:
            if len(v) != 10:
                raise ValueError
            _dt.date.fromisoformat(v)
        except ValueError:
            raise ValueError("date must be YYYY-MM-DD or null") from None
        return v


class CardsParams(_Model):
    cards: list[Card] = Field(min_length=2, max_length=6)
    predict_claims: dict[Id, Optional[Id]] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def _check(self):
        ids = [c.card_id for c in self.cards]
        if _dups(ids):
            raise ValueError(f"parameters.cards: duplicate card_id {_dups(ids)}")
        claimed = [v for v in self.predict_claims.values() if v is not None]
        for cid in claimed:
            if cid not in ids:
                raise ValueError(f"parameters.predict_claims: unknown card {cid!r}")
        if _dups(claimed):
            raise ValueError("parameters.predict_claims: two choices claim the same card")
        if len(self.predict_claims) - len(claimed) > 1:
            raise ValueError("parameters.predict_claims: at most one 'cannot tell' (null) choice")
        return self

    def card(self, card_id: str) -> Card:
        for c in self.cards:
            if c.card_id == card_id:
                return c
        raise KeyError(card_id)


class CardsEvidence(_Model):
    item_id: Id
    prompt: Text
    card_ids: list[Id] = Field(min_length=2, max_length=6)


class CardsEvidenceKey(_Model):
    item_id: Id
    order: list[Id] = Field(min_length=2, max_length=6)
    exclude: list[Id] = Field(default_factory=list)
    partial_rule: Optional[Annotated[str, Field(pattern="^set_only$")]] = None


# ---------------------------------------------------------------------- 載入檢查

def expected_answer(params: CardsParams) -> Optional[str]:
    """模型重算預測正解：被主張的卡中日期最早且唯一者的選項；有無日期卡或同日則為「看不出來」（null）選項。"""
    claims = {cid: ch for ch, cid in params.predict_claims.items() if cid is not None}
    dates = {cid: params.card(cid).date for cid in claims}
    if dates and all(dates.values()):
        first = min(dates.values())
        winners = [cid for cid, d in dates.items() if d == first]
        if len(winners) == 1:
            return claims[winners[0]]
    return next((ch for ch, cid in params.predict_claims.items() if cid is None), None)


def validate_activity(a) -> None:
    p: CardsParams = a.parameters
    choice_ids = [c.choice_id for c in a.predict_choices]
    if sorted(p.predict_claims) != sorted(choice_ids):
        raise ValueError(f"parameters.predict_claims: keys must be exactly the predict choice ids {choice_ids}")
    cards = {c.card_id for c in p.cards}
    for i, cid in enumerate(a.evidence.card_ids):
        if cid not in cards:
            raise ValueError(f"evidence.card_ids[{i}]: unknown card {cid!r}")
    if _dups(a.evidence.card_ids):
        raise ValueError("evidence.card_ids: duplicate ids")


def validate_rubric(pack, c, a, r, ri: int) -> None:
    at = f"rubrics[{ri}]"
    p: CardsParams = a.parameters
    want = expected_answer(p)
    if r.predict.answer != want:
        raise ValueError(f"{at}.predict.answer: {r.predict.answer!r} disagrees with the card dates ({want!r})")
    ev: CardsEvidenceKey = r.evidence
    usable = set(a.evidence.card_ids)
    for key in ("order", "exclude"):
        ids = getattr(ev, key)
        for i, cid in enumerate(ids):
            if cid not in usable:
                raise ValueError(f"{at}.evidence.{key}[{i}]: unknown evidence card {cid!r}")
        if _dups(ids):
            raise ValueError(f"{at}.evidence.{key}: duplicate ids")
    dates = [p.card(cid).date for cid in ev.order]
    if any(d is None for d in dates):
        raise ValueError(f"{at}.evidence.order: every ordered card needs a date")
    if any(b <= a_ for a_, b in zip(dates, dates[1:])):
        raise ValueError(f"{at}.evidence.order: dates must be strictly increasing")
    for i, cid in enumerate(ev.exclude):
        if cid in ev.order:
            raise ValueError(f"{at}.evidence.exclude[{i}]: {cid!r} is also in order")
        if p.card(cid).date is not None:
            raise ValueError(f"{at}.evidence.exclude[{i}]: excluded card {cid!r} has a date; only undated cards "
                             f"may be excluded")


# ---------------------------------------------------------------------- 執行期（ActivityLab）

class CardsLab:
    """一個 `evidence_cards` 活動：投影與判定。建構後不變。"""

    def __init__(self, activity, rubric, variants: dict, point_hint: str = ""):
        if rubric.item_id != activity.item_id:
            raise ValueError("rubric does not belong to this activity")
        self.activity = activity
        self.rubric = rubric
        self.variants = variants
        self.point_hint = point_hint
        self.notice: Optional[dict] = None     # PM-3 虛構練習標示（from_pack 填入）
        self.params: CardsParams = activity.parameters
        self._ids = tuple(c.card_id for c in self.params.cards)
        self._ev_ids = list(activity.evidence.card_ids)

    @classmethod
    def from_pack(cls, pack, item_id: str) -> "CardsLab":
        activity = pack.activity(item_id)
        concept = next(c for c, a in pack.activities() if a is activity)
        rubric = pack.rubric(activity.rubric_id)
        variants = {vid: pack.variant(vid) for vid in rubric.variants}
        lab = cls(activity, rubric, variants, concept.point(activity.point_id).hint)
        n = pack.practice_notice
        lab.notice = {"label": n.label, "text": n.text} if n is not None else None   # PM-3
        return lab

    @property
    def item_id(self) -> str:
        return self.activity.item_id

    @property
    def control(self) -> ControlInfo:
        return ControlInfo("page", self._ids, self._ids[0], None)

    def initial_value(self) -> str:
        return self._ids[0]

    def reveal_value(self) -> Optional[str]:
        return None

    def can_move_to(self, value_id: str) -> bool:
        return value_id in self._ids

    def reveals(self, value_id: str, seen: frozenset = frozenset()) -> bool:
        """G-1：全部卡片都翻過（含這一張）才揭曉。"""
        return set(self._ids) <= set(seen) | {value_id}

    def _card_view(self, card, flipped: bool) -> dict:
        out = {"card_id": card.card_id, "title": card.title, "seen": flipped}
        if flipped:
            out.update(text=card.text, date=card.date, source=card.source)
        return out

    def view(self, phase: str, value_id: Optional[str] = None, seen: frozenset = frozenset()) -> dict:
        out = self._view(phase, value_id, seen)
        if self.notice is not None:
            out["notice"] = dict(self.notice)
        return out

    def _view(self, phase: str, value_id: Optional[str], seen: frozenset) -> dict:
        """forming／predict 只有標題；operate 只有翻過（含目前這張）的內容；revealed／closed 全部。"""
        if phase in ("forming", "predict"):
            return {"cards": [self._card_view(c, False) for c in self.params.cards]}
        if phase in ("revealed", "closed"):
            return {"cards": [self._card_view(c, True) for c in self.params.cards]}
        if phase != "operate":
            raise ValueError(f"unknown phase {phase!r}")
        current = value_id or self._ids[0]
        if current not in self._ids:
            raise InvalidChoice(f"card {current!r} is not in this item")
        flipped = set(seen) | {current}
        return {"cards": [self._card_view(c, c.card_id in flipped) for c in self.params.cards]}   # I-16：不回 current（由 controls 表示）

    def public_item(self, revealed: bool) -> dict:
        """EXP_STATE.private.item：題目、卡片標題、預測選項與證據的公開部分。卡片內容只走 view。"""
        a = self.activity
        out = {"item_id": a.item_id, "prompt": a.prompt,
                "parameters": {"cards": [{"card_id": c.card_id, "title": c.title} for c in self.params.cards]},
                "predict_choices": [{"choice_id": c.choice_id, "text": c.text} for c in a.predict_choices],
                "evidence": {"item_id": a.evidence.item_id, "prompt": a.evidence.prompt,
                             "card_ids": list(a.evidence.card_ids)}}
        if self.notice is not None:
            out["notice"] = dict(self.notice)
        return out

    # ---------------------------------------------------------------- 預測

    def grade_predict(self, choice_id: str) -> str:
        if choice_id not in {c.choice_id for c in self.activity.predict_choices}:
            raise InvalidChoice(f"unknown choice {choice_id!r}")
        return "ok" if choice_id == self.rubric.predict.answer else "wrong"

    def predict_diagnosis(self, choice_id: str):
        """核可且唯一的錯因（PM-8）；沒有、未核可或多種合理錯因時 None——只描述觀察並邀請驗證。"""
        if choice_id not in {c.choice_id for c in self.activity.predict_choices}:
            raise InvalidChoice(f"unknown choice {choice_id!r}")
        return self.activity.diagnosis_for(choice_id)

    def predict_misconception(self, choice_id: str) -> Optional[str]:
        d = self.predict_diagnosis(choice_id)
        return d.misconception_id if d else None

    def predict_correction(self) -> dict:
        return {"correction": self.rubric.predict.correction, "source": self.rubric.predict.source}

    # ---------------------------------------------------------------- 證據（G-5）

    def _parse(self, choice_ids) -> list[str]:
        if not isinstance(choice_ids, (list, tuple)) or not choice_ids \
                or not all(isinstance(x, str) for x in choice_ids):
            raise InvalidChoice("evidence needs a non-empty list of card ids")
        if len(set(choice_ids)) != len(choice_ids) or any(x not in self._ev_ids for x in choice_ids):
            raise InvalidChoice("evidence cards must be distinct cards of this item")
        return list(choice_ids)

    def grade_evidence(self, choice_ids: Sequence[str]) -> EvidenceResult:
        picked = self._parse(choice_ids)
        ev = self.rubric.evidence
        if set(picked) & set(ev.exclude):
            return EvidenceResult("wrong", "undated", "ev_undated", self._line_by_template("ev_undated"), None)
        if set(picked) == set(ev.order):
            if picked == list(ev.order):
                return EvidenceResult("ok", "order", "ev_ok", self.line("ev_ok", True), None)
            verdict = "partial" if ev.partial_rule == "set_only" else "wrong"
            kept = tuple(ev.order) if verdict == "partial" else None
            return EvidenceResult(verdict, "sequence", "ev_sequence", self.line("ev_sequence", True), kept)
        return EvidenceResult("wrong", "incomplete", "ev_incomplete", self.line("ev_incomplete", True), None)

    def demo(self, kept_pair: Optional[Sequence[str]] = None) -> dict:
        order = list(self.rubric.evidence.order)
        if kept_pair is not None and set(kept_pair) != set(order):
            raise InvalidChoice("kept cards are not the ordered set")
        return {"choice_ids": order, "line": self.line("ev_ok", True),
                "correction": self.rubric.predict.correction, "source": self.rubric.predict.source}

    def matches_demo(self, demo: dict, choice_ids: Sequence[str]) -> bool:
        try:
            return self._parse(choice_ids) == list(demo["choice_ids"])
        except InvalidChoice:
            return False

    # ---------------------------------------------------------------- 變式

    def next_variant(self, seen: Iterable[str]) -> Optional[str]:
        seen = set(seen)
        return next((v for v in self.activity.variant_ids if v not in seen), None)

    def _own_variant(self, variant_id: str):
        if variant_id not in self.activity.variant_ids:
            raise InvalidChoice(f"{variant_id!r} is not a variant of this item")
        return self.variants[variant_id]

    def public_variant(self, variant_id: str) -> dict:
        v = self._own_variant(variant_id)
        return {"item_id": v.variant_id, "prompt": v.prompt,
                "choices": [{"choice_id": c.choice_id, "text": c.text} for c in v.choices]}

    def grade_variant(self, variant_id: str, choice_ids: Sequence[str]) -> Verdict:
        v = self._own_variant(variant_id)
        return grade_choices(v, self.rubric.variants[variant_id], choice_ids,
                             lambda ok: self.line("variant_ok" if ok else "variant_wrong", True))

    # ---------------------------------------------------------------- 台詞與提示

    def _line_by_template(self, template_id: str) -> Optional[dict]:
        ln = self.activity.line(template_id)
        return {"template_id": ln.template_id, "text": ln.text} if ln else None

    def line(self, event: str, revealed: bool) -> Optional[dict]:
        if event not in LINE_EVENTS:
            raise ValueError(f"unknown line event {event!r}")
        ln = next((x for x in self.activity.lines if x.event == event), None)
        if ln is None or (ln.after_reveal_only and not revealed):
            return None
        return {"template_id": ln.template_id, "text": ln.text}

    def hint(self, stage: str) -> str:
        return self.activity.hint_pre if stage == "predicting" else self.point_hint

    @property
    def evidence_item_id(self) -> str:
        return self.activity.evidence.item_id

    @property
    def effect_id(self) -> str:
        return self.activity.effect_id

    @property
    def context_id(self) -> str:
        return self.activity.context_id

    @property
    def roles(self) -> tuple:
        return ROLES


SPEC = ModelSpec(
    name="evidence_cards", version=1, renderer_id="evidence_cards",
    params_schema=CardsParams, evidence_schema=CardsEvidence, evidence_key_schema=CardsEvidenceKey,
    line_events=LINE_EVENTS, pre_reveal_events=PRE_REVEAL_EVENTS, interactions=INTERACTIONS, roles=ROLES,
    validate_activity=validate_activity, validate_rubric=validate_rubric, build=CardsLab.from_pack)
