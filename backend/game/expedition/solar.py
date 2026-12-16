"""`solar_shadow` 日影盤模型（specs/content-pack.md §1.2–§1.7、§1.10；specs/expedition-lab.md §2.3、§2.4、§3.1）。

純計算，沒有 I/O、不讀時鐘、不呼叫 AI、不改存檔或加分。lab-engine 呼叫這裡取得影長、投影與判定，
再依 SPEC-EXP-LAB 的狀態機決定燈火、體力、`done` 與推送。

對外 API（穩定）：

- `project_shadow(height, deg) -> float`：影長 = height / tan(deg)。
- `SolarShadow(params)`：幾何。`path`、`morning`、`noon`、`radius`（晨線 R）、`epsilon`（ε）、
  `length(pole_id, angle_id)`、`display_length(...)`（四捨五入到 0.01）、`classify(length)`、`predict_answer()`、
  `is_noon(angle_id)`、`can_move_to(angle_id)`。
- `Lab(activity, rubric, variants, point_hint)` 或 `Lab.from_pack(pack, item_id)`：一個活動的投影與判定。
  `shadows(phase, value_id)`、`observations(phase)`、`public_item(revealed)`、`grade_predict(choice_id)`、
  `predict_correction()`、`grade_evidence(choice_ids)`、`demo(kept_pair)`、`matches_demo(demo, choice_ids)`、
  `next_variant(seen)`、`public_variant(variant_id)`、`grade_variant(variant_id, choice_ids)`、
  `line(event, revealed)`、`hint(stage)`。
- 變式與探針：`variant_kinds(variant)`、`is_transfer_kind(kinds)`、`probe_for(pack, concept_id, point_id)`、
  `public_probe(variant)`、`grade_probe(pack, variant_id, choice_id)`。

不合法的選擇一律丟 `InvalidChoice`（lab-engine 轉成 `INVALID_MESSAGE`）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, Optional, Sequence

if TYPE_CHECKING:   # 只為型別；schema 在驗證時才延後匯入本模組，避免循環
    from ...packs.registry import ControlInfo
    from ...packs.schema import Activity, Pack, Rubric, SolarShadowParams, Variant

PHASES = ("predict", "operate", "revealed")
TRANSFER_KINDS = frozenset({"reverse", "control"})


class InvalidChoice(ValueError):
    """選項、觀察、卡片或角度不屬於本題。"""


def project_shadow(height: float, deg: float) -> float:
    """影長 = height / tan(deg)（§1.2）。判定用原值，畫面四捨五入到 0.01。"""
    return height / math.tan(math.radians(deg))


class SolarShadow:
    """`solar_shadow` 版本 1 的幾何（§1.3、§1.4）。只比長度，不畫方位。"""

    def __init__(self, params: "SolarShadowParams"):
        self.params = params
        self._height = {p.pole_id: p.height for p in params.poles}
        self._deg = {a.angle_id: a.deg for a in params.angles}
        self.path: tuple[str, ...] = tuple(params.path)
        self.morning: str = params.morning
        self.noon: str = params.noon
        self.subject: str = params.subject_pole
        self.radius: float = self.length(self.subject, self.morning)                 # 晨線 R
        self.epsilon: float = params.on_tolerance * self._height[self.subject]     # ε

    def length(self, pole_id: str, angle_id: str) -> float:
        if pole_id not in self._height or angle_id not in self._deg:
            raise InvalidChoice(f"unknown pole or angle: {pole_id}@{angle_id}")
        return project_shadow(self._height[pole_id], self._deg[angle_id])

    def display_length(self, pole_id: str, angle_id: str) -> float:
        return round(self.length(pole_id, angle_id), 2)

    def obs_length(self, obs_id: str) -> float:
        pole, _, angle = obs_id.partition("@")
        return self.length(pole, angle)

    def classify(self, length: float) -> str:
        """L < R − ε → inside；|L − R| ≤ ε → on；L > R + ε → outside（§1.4）。"""
        if abs(length - self.radius) <= self.epsilon:
            return "on"
        return "inside" if length < self.radius else "outside"

    def predict_answer(self) -> str:
        return self.classify(self.length(self.subject, self.noon))

    def is_noon(self, angle_id: str) -> bool:
        return angle_id == self.noon

    def can_move_to(self, angle_id: str) -> bool:
        """日影盤只能轉到 path 內的角度（§1.3）。"""
        return angle_id in self.path

    def visible_poles(self, revealed: bool) -> list[str]:
        return [p.pole_id for p in self.params.poles if revealed or p.show_from == "predict"]


@dataclass(frozen=True)
class EvidenceResult:
    verdict: str                          # ok / partial / wrong
    kind: str                             # fair / sequence / confounded / same_angle
    template_id: Optional[str]            # 回饋台詞範本（PM Q2：錯時提示比較方法）
    line: Optional[dict]                  # {template_id, text}；活動沒有該台詞時為 None
    kept_pair: Optional[tuple[str, str]]  # partial 時保留已選對的配對


@dataclass(frozen=True)
class Verdict:
    verdict: str                          # ok / wrong
    correction: str
    source: str
    line: Optional[dict] = None


def _pair_key(a: str, b: str) -> frozenset:
    return frozenset((a, b))


class Lab:
    """一個 `solar_shadow` 活動：投影與判定。建構後不變，可在多個實例間共用。"""

    def __init__(self, activity: "Activity", rubric: "Rubric", variants: dict[str, "Variant"], point_hint: str = ""):
        if rubric.item_id != activity.item_id:
            raise ValueError("rubric does not belong to this activity")
        self.activity = activity
        self.rubric = rubric
        self.variants = variants
        self.point_hint = point_hint
        self.model = SolarShadow(activity.parameters)
        self._obs = list(activity.evidence.observation_ids)
        self._cards = [c.card_id for c in activity.evidence.cards]
        ev = rubric.evidence
        self._fair = [tuple(p) for p in ev.fair_pairs]
        self._fair_keys = {_pair_key(*p) for p in ev.fair_pairs}
        self._distractors = {_pair_key(*d.pair): d for d in ev.distractors}

    @classmethod
    def from_pack(cls, pack: "Pack", item_id: str) -> "Lab":
        activity = pack.activity(item_id)
        concept = next(c for c, a in pack.activities() if a is activity)
        rubric = pack.rubric(activity.rubric_id)
        variants = {vid: pack.variant(vid) for vid in rubric.variants}
        return cls(activity, rubric, variants, concept.point(activity.point_id).hint)

    @property
    def item_id(self) -> str:
        return self.activity.item_id

    # ---------------------------------------------------------------- ActivityLab 轉接（w4-content §1.3）

    @property
    def control(self) -> "ControlInfo":
        from ...packs.registry import ControlInfo
        m = self.model
        return ControlInfo("sun", m.path, m.morning, m.noon)

    def initial_value(self) -> str:
        return self.model.morning

    def reveal_value(self) -> str:
        return self.model.noon

    def can_move_to(self, value_id: str) -> bool:
        return self.model.can_move_to(value_id)

    def reveals(self, value_id: str, seen: frozenset = frozenset()) -> bool:
        """轉到正午即揭曉（SPEC-EXP-LAB §2.3）。"""
        return self.model.is_noon(value_id)

    def view(self, phase: str, value_id: Optional[str] = None, seen: frozenset = frozenset()) -> dict:
        """lab 階段 → 公開的 shadows（＋revealed 時的 observations），與 P0 lab._lab_public 相同：
        forming 用 predict 投影；revealed／closed 用揭曉投影；值缺省用早晨；不合法的值退回 predict 投影。"""
        post = phase in ("revealed", "closed")
        shadow_phase = "predict" if phase == "forming" else ("revealed" if post else phase)
        value = value_id or self.model.morning
        try:
            out = {"shadows": self.shadows(shadow_phase, None if shadow_phase == "predict" else value)}
        except InvalidChoice:
            out = {"shadows": self.shadows("predict")}
        if phase == "revealed":
            out["observations"] = self.observations("revealed")
        return out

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

    # ---------------------------------------------------------------- 投影（SPEC-EXP-LAB §3.1）

    def shadows(self, phase: str, value_id: Optional[str] = None) -> list[dict]:
        """`predict` 只有主桿的早晨影子；`operate` 依目前角度、只有 show_from: predict 的桿；
        `revealed` 所有桿（高桿揭曉後才出現）。"""
        m = self.model
        if phase == "predict":
            return [{"pole_id": m.subject, "length": m.display_length(m.subject, m.morning)}]
        if phase not in PHASES:
            raise ValueError(f"unknown phase {phase!r}")
        angle = value_id or (m.noon if phase == "revealed" else m.morning)
        if not m.can_move_to(angle):
            raise InvalidChoice(f"angle {angle!r} is not on the dial")
        return [{"pole_id": pid, "length": m.display_length(pid, angle)}
                for pid in m.visible_poles(phase == "revealed")]

    def observations(self, phase: str) -> list[dict]:
        """只在 revealed，供挑證據。"""
        if phase != "revealed":
            return []
        return [{"obs_id": o, "length": round(self.model.obs_length(o), 2)} for o in self._obs]

    def public_item(self, revealed: bool) -> dict:
        """`EXP_STATE.private.item`（SPEC-PACK §1.3）：題目、參數（揭曉前去掉 show_from: revealed 的桿）、
        預測選項與證據的公開部分。不含判準、更正、台詞、提示與洩答設定。"""
        a = self.activity
        params = a.parameters.model_dump()
        if not revealed:
            params["poles"] = [p for p in params["poles"] if p["show_from"] == "predict"]
        return {"item_id": a.item_id, "prompt": a.prompt, "parameters": params,
                "predict_choices": [c.model_dump() for c in a.predict_choices],
                "evidence": a.evidence.model_dump()}

    # ---------------------------------------------------------------- 預測（SPEC-EXP-LAB §2.3）

    def grade_predict(self, choice_id: str) -> str:
        """與判準相同為 ok，否則 wrong。P0 預測沒有 partial。"""
        if choice_id not in {c.choice_id for c in self.activity.predict_choices}:
            raise InvalidChoice(f"unknown choice {choice_id!r}")
        return "ok" if choice_id == self.rubric.predict.answer else "wrong"

    def predict_correction(self) -> dict:
        return {"correction": self.rubric.predict.correction, "source": self.rubric.predict.source}

    # ---------------------------------------------------------------- 證據（SPEC-PACK §1.5；SPEC-EXP-LAB §2.4）

    def _parse_evidence(self, choice_ids: Sequence[str]) -> tuple[tuple[str, str], tuple[str, str]]:
        if not isinstance(choice_ids, (list, tuple)) or len(choice_ids) != 4 \
                or not all(isinstance(x, str) for x in choice_ids):
            raise InvalidChoice("evidence needs 2 observation ids followed by 2 card ids")
        o1, o2, c1, c2 = choice_ids
        if o1 not in self._obs or o2 not in self._obs or o1 == o2:
            raise InvalidChoice("first two ids must be two different observations of this item")
        if c1 not in self._cards or c2 not in self._cards or c1 == c2:
            raise InvalidChoice("last two ids must be two different cards of this item")
        return (o1, o2), (c1, c2)

    def grade_evidence(self, choice_ids: Sequence[str]) -> EvidenceResult:
        """觀察不計順序、卡片計順序。公平配對＋正確順序 ok；配對對順序錯依 partial_rule；
        誘答配對 wrong，台詞依判準的 template_id（ev_confounded／ev_same_angle）。"""
        pair, seq = self._parse_evidence(choice_ids)
        key = _pair_key(*pair)
        ev = self.rubric.evidence
        if key in self._fair_keys:
            if list(seq) == list(ev.sequence):
                return EvidenceResult("ok", "fair", "ev_ok", self.line("ev_ok", True), None)
            verdict = "partial" if ev.partial_rule == "fair_pair_only" else "wrong"
            kept = tuple(sorted(pair)) if verdict == "partial" else None
            return EvidenceResult(verdict, "sequence", "ev_sequence", self.line("ev_sequence", True), kept)
        d = self._distractors[key]          # 載入時已保證每種配對都有分類
        return EvidenceResult("wrong", d.kind, d.template_id, self._line_by_template(d.template_id), None)

    def demo(self, kept_pair: Optional[Sequence[str]] = None) -> dict:
        """示範模式（P18）：正確配對、順序與理由。玩家先前 partial 保留的配對優先。"""
        if kept_pair is not None:
            if _pair_key(*kept_pair) not in self._fair_keys:
                raise InvalidChoice("kept pair is not a fair pair")
            pair = next(p for p in self._fair if _pair_key(*p) == _pair_key(*kept_pair))
        else:
            pair = self._fair[0]
        return {"choice_ids": [*pair, *self.rubric.evidence.sequence], "line": self.line("ev_ok", True),
                "correction": self.rubric.predict.correction, "source": self.rubric.predict.source}

    def matches_demo(self, demo: dict, choice_ids: Sequence[str]) -> bool:
        """P18a：只接受示範的配對（觀察不計順序）與順序。"""
        try:
            pair, seq = self._parse_evidence(choice_ids)
        except InvalidChoice:
            return False
        want = demo["choice_ids"]
        return _pair_key(*pair) == _pair_key(want[0], want[1]) and list(seq) == list(want[2:])

    # ---------------------------------------------------------------- 變式（§1.6；SPEC-EXP-LAB P16、P19–P21）

    def next_variant(self, seen: Iterable[str]) -> Optional[str]:
        """依 variant_ids 順序給下一題未見過的變式；沒有就 None。次數上限由 lab-engine 管。"""
        seen = set(seen)
        return next((v for v in self.activity.variant_ids if v not in seen), None)

    def _own_variant(self, variant_id: str) -> "Variant":
        if variant_id not in self.activity.variant_ids:
            raise InvalidChoice(f"{variant_id!r} is not a variant of this item")
        return self.variants[variant_id]

    def public_variant(self, variant_id: str) -> dict:
        v = self._own_variant(variant_id)
        return {"item_id": v.variant_id, "prompt": v.prompt, "choices": [c.model_dump() for c in v.choices]}

    def grade_variant(self, variant_id: str, choice_ids: Sequence[str]) -> Verdict:
        v = self._own_variant(variant_id)
        return _grade_choices(v, self.rubric.variants[variant_id], choice_ids,
                              lambda ok: self.line("variant_ok" if ok else "variant_wrong", True))

    # ---------------------------------------------------------------- 台詞與提示（§1.7、§1.9.4）

    def _line_by_template(self, template_id: str) -> Optional[dict]:
        ln = self.activity.line(template_id)
        return {"template_id": ln.template_id, "text": ln.text} if ln else None

    def line(self, event: str, revealed: bool) -> Optional[dict]:
        """該事件的範本台詞 `{template_id, text}`；沒有就 None。揭曉前只用 after_reveal_only: false。"""
        from ...packs.schema import LINE_EVENTS
        if event not in LINE_EVENTS:
            raise ValueError(f"unknown line event {event!r}")
        ln = next((x for x in self.activity.lines if x.event == event), None)
        if ln is None or (ln.after_reveal_only and not revealed):
            return None
        return {"template_id": ln.template_id, "text": ln.text}

    def hint(self, stage: str) -> str:
        """提示卷：`predicting` 顯示活動的 hint_pre（問觀察方法），其他（含文字入口）用重點原 hint。"""
        return self.activity.hint_pre if stage == "predicting" else self.point_hint


def _grade_choices(v: "Variant", key, choice_ids: Sequence[str], line_for) -> Verdict:
    ids = {c.choice_id for c in v.choices}
    if isinstance(choice_ids, str) or not choice_ids or any(c not in ids for c in choice_ids):
        raise InvalidChoice(f"choices do not belong to {v.variant_id!r}")
    ok = set(choice_ids) == set(key.answer) and len(set(choice_ids)) == len(choice_ids)
    return Verdict("ok" if ok else "wrong", key.correction, key.source, line_for(ok))


# ---------------------------------------------------------------------- 變式種類與探針（§1.6、§1.10）

def variant_kinds(variant: "Variant") -> frozenset:
    return frozenset(variant.variant_kind)


def is_transfer_kind(kinds: Iterable[str]) -> bool:
    """實質變式（可記遷移）需含 reverse 或 control；只有 numeric 或只換外觀不算（AC-EXT-01a）。"""
    return bool(TRANSFER_KINDS & set(kinds))


def probe_for(pack: "Pack", concept_id: str, point_id: str) -> Optional["Variant"]:
    return next((v for v in pack.variants if v.probe and v.concept_id == concept_id and v.point_id == point_id), None)


def public_probe(variant: "Variant") -> dict:
    return {"item_id": variant.variant_id, "prompt": variant.prompt, "choices": [c.model_dump() for c in variant.choices]}


def grade_probe(pack: "Pack", variant_id: str, choice_id: str) -> Verdict:
    """探針三選一立即判定；沒有台詞、沒有提示（§1.10）。"""
    try:
        v = pack.variant(variant_id)
    except KeyError:
        raise InvalidChoice(f"unknown probe {variant_id!r}") from None
    if not v.probe:
        raise InvalidChoice(f"{variant_id!r} is not a probe")
    key = next(r.variants[variant_id] for r in pack.rubrics if variant_id in r.variants)
    return _grade_choices(v, key, [choice_id], lambda ok: None)


# ---------------------------------------------------------------------- 登錄（SPEC-ACT §1；w4-content §1.1）

ROLES = ("operator", "observer", "verifier", "explainer")


def _spec():
    from ...packs import schema
    from ...packs.registry import ModelSpec
    return ModelSpec(
        name="solar_shadow", version=1, renderer_id="solar_shadow",
        params_schema=schema.SolarShadowParams, evidence_schema=schema.EvidenceSpec,
        evidence_key_schema=schema.EvidenceKey,
        line_events=schema.LINE_EVENTS, pre_reveal_events=schema.PRE_REVEAL_EVENTS,
        interactions=frozenset(schema.INTERACTIONS), roles=ROLES,
        validate_activity=schema.solar_validate_activity, validate_rubric=schema.solar_validate_rubric,
        build=Lab.from_pack)


SPEC = _spec()
