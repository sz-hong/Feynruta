"""主題包 JSON 格式（specs/data-model.md §3；版本 2 見 specs/content-pack.md §1）。

版本 1（無 `format_version`）照舊。版本 2 新增概念層的 `activities`、包層的 `rubrics` 與 `variants`，
以及迷霧段落的 `origin`、`review`、`source`、`elite`（§1.8）。跨欄位的一致性檢查在 `Pack._check_v2`，
錯誤訊息一律以欄位路徑開頭（例如 `concepts[2].activities[0].variant_ids[0]: ...`），由 loader 轉成 PackError。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations
from typing import Annotated, Any, Iterable, Literal, Optional

from pydantic import (AfterValidator, BaseModel, StrictBool, ConfigDict, Field, PrivateAttr, StringConstraints, ValidationError, ValidationInfo,
                      field_validator, model_serializer, model_validator)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# 版本 2 的 ID：只允許英數、底線、連字號，擋掉路徑（/、..）、URL（:）與空白（§3 越界路徑、外部 URL）
Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
ObsId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}@[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=300)]
Source = Annotated[str, StringConstraints(min_length=1, max_length=120)]

FORMAT_VERSIONS = (1, 2)
MODELS = {"solar_shadow": (1,)}                                   # 內建模型（實際可用者以登錄表為準，backend/packs/registry.py）
INTERACTIONS = ("manipulate", "simulate", "compare", "sequence", "teach")   # SPEC-ACT §2 已登錄者
STRATEGIES = ("probe", "teach_back", "peer", "inquiry", "retrieval", "spaced")  # SPEC-STRAT §2
OFFLINE_STRATEGIES = ("inquiry",)                                 # P0 確定能在關閉 AI 時完成者（SPEC-STRAT §1 P0 對應）
COOPERATIONS = ("solo", "single_control")                         # P0 只接受這兩種（§1.1）
PREDICT_CHOICE_IDS = ("inside", "on", "outside")                  # §1.3 固定三個
LINE_EVENTS = ("locked", "reveal_ok", "reveal_wrong", "observe_reveal", "ev_confounded", "ev_same_angle",
               "ev_sequence", "ev_ok", "variant_ok", "variant_wrong")
PRE_REVEAL_EVENTS = ("locked",)                                   # §1.7：P0 揭曉前的事件只有 locked
VARIANT_KINDS = ("reverse", "control", "numeric")
TRANSFER_KINDS = ("reverse", "control")                           # §1.6：至少含其一才算實質變式


def _dups(values) -> list:
    seen, out = set(), []
    for v in values:
        if v in seen and v not in out:
            out.append(v)
        seen.add(v)
    return out


class Chapter(_Model):
    chapter_id: str
    title: str
    order: int = 1


# ---------------------------------------------------------------------- 組句判準（§1.13；w5-g08-contract §A.4、§G.2）

def _no_markup(v: str) -> str:
    if any(ch in v for ch in "{}<>$%"):
        raise ValueError("text must be plain text without placeholders or markup")
    return v


ComposeText = Annotated[str, StringConstraints(min_length=1, max_length=60), AfterValidator(_no_markup)]
ComposeSource = Annotated[str, StringConstraints(min_length=1, max_length=120)]
ComposeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]


class ComposeEvidence(_Model):
    model_config = ConfigDict(extra="forbid", frozen=True)
    evidence_id: ComposeId
    text: ComposeText
    source: ComposeSource
    distractor_reason: Optional[Annotated[str, StringConstraints(min_length=1, max_length=80),
                                          AfterValidator(_no_markup)]] = None


class ComposeExamples(_Model):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ok: list[list[ComposeId]] = Field(min_length=1)
    wrong: list[list[ComposeId]] = Field(min_length=1)


class Compose(_Model):
    """重點的組句判準。answers 是等價的正確順序（任一即 ok）；有 distractor_reason 的是干擾卡，不得出現在答案。
    每個答案都是全部非干擾卡的一種排列。只有 approved（且有 reviewer、包為 reviewed）才生效。"""
    model_config = ConfigDict(extra="forbid", frozen=True)
    goal: ComposeText
    evidence: list[ComposeEvidence] = Field(min_length=3, max_length=8)
    answers: list[list[ComposeId]] = Field(min_length=1, max_length=6)
    examples: ComposeExamples
    status: Literal["approved", "pending"] = "pending"
    reviewer: Optional[Annotated[str, StringConstraints(min_length=1, max_length=40)]] = None

    @model_validator(mode="after")
    def _check(self):
        ids = [e.evidence_id for e in self.evidence]
        if _dups(ids):
            raise ValueError(f"evidence: duplicate evidence_id {_dups(ids)[0]!r}")
        known = set(ids)
        decoys = {e.evidence_id for e in self.evidence if e.distractor_reason is not None}
        cards = [i for i in ids if i not in decoys]
        if not decoys:
            raise ValueError("evidence: needs at least one distractor (a card with distractor_reason)")
        if len(cards) < 2:
            raise ValueError("evidence: needs at least two non-distractor cards")

        def check_ids(seq, at):
            for k, x in enumerate(seq):
                if x not in known:
                    raise ValueError(f"{at}[{k}]: unknown evidence_id {x!r}")

        for i, ans in enumerate(self.answers):
            at = f"answers[{i}]"
            check_ids(ans, at)
            bad = [x for x in ans if x in decoys]
            if bad:
                raise ValueError(f"{at}: distractor {bad[0]!r} may not appear in an answer")
            if _dups(ans):
                raise ValueError(f"{at}: evidence_id {_dups(ans)[0]!r} used more than once")
            if len(ans) != len(self.answers[0]):
                raise ValueError(f"{at}: every answer must have the same length ({len(self.answers[0])})")
            if ans in self.answers[:i]:
                raise ValueError(f"{at}: duplicate of an earlier answer")
        unused = [x for x in cards if x not in self.answers[0]]
        if unused:
            raise ValueError(f"evidence: card {unused[0]!r} is neither in the answers nor marked as a distractor")
        for i, ex in enumerate(self.examples.ok):
            check_ids(ex, f"examples.ok[{i}]")
            if ex not in self.answers:
                raise ValueError(f"examples.ok[{i}]: ok example is not one of the answers")
        for i, ex in enumerate(self.examples.wrong):
            check_ids(ex, f"examples.wrong[{i}]")
            if ex in self.answers:
                raise ValueError(f"examples.wrong[{i}]: wrong example is one of the answers")
        if self.status == "approved" and not self.reviewer:
            raise ValueError("reviewer: approved compose needs a reviewer")
        return self

    @property
    def slots(self) -> int:
        return len(self.answers[0])

    def distractors(self) -> list[ComposeEvidence]:
        return [e for e in self.evidence if e.distractor_reason is not None]

    def grade(self, answer) -> str:
        """ok：等於任一答案；partial：恰好選了全部非干擾卡、沒有干擾卡，但順序不在答案中；其餘 wrong。"""
        if not isinstance(answer, list) or not all(isinstance(x, str) for x in answer):
            return "wrong"
        if answer in self.answers:
            return "ok"
        if len(answer) == self.slots and set(answer) == set(self.answers[0]):
            return "partial"
        return "wrong"


class Point(_Model):
    point_id: str
    name: str
    content: str
    source: str = ""
    hint: str = ""
    compose: Optional[Compose] = None          # §1.13；pending 驗證後移除；沒有時不序列化

    @model_serializer(mode="wrap")
    def _omit_compose(self, handler):
        out = handler(self)
        if isinstance(out, dict) and out.get("compose") is None:
            out.pop("compose", None)
        return out


class Misconception(_Model):
    id: str
    wrong: str
    correct: str
    why: str
    source: str = ""


class FogSentence(_Model):
    id: str
    text: str
    is_error: bool = False
    misconception: Optional[str] = None


class FogSegment(_Model):
    fog_id: str
    stage: str = "novice"
    sentences: list[FogSentence] = Field(min_length=3, max_length=4)
    reason_choices: list[str] = Field(default_factory=list)
    correct_choice: Optional[int] = None
    # §1.8：來源、審核與精英。舊檔缺欄位用預設值；review 缺省時由 Pack 依 status 補上
    origin: Literal["pack", "ai"] = "pack"
    review: Optional[Literal["approved", "pending"]] = None
    source: str = ""
    elite: StrictBool = False

    @property
    def followup_limit(self) -> int:
        """§C：精英怪證據追問最多 2 次，其餘 1 次。"""
        return 2 if self.elite else 1

    @model_validator(mode="after")
    def _check(self):
        errors = [s for s in self.sentences if s.is_error]
        if self.stage == "novice":
            if len(errors) != 1:
                raise ValueError(f"fog {self.fog_id}: novice segment must have exactly 1 error sentence")
            if not self.reason_choices or self.correct_choice is None:
                raise ValueError(f"fog {self.fog_id}: novice segment needs reason_choices and correct_choice")
        if self.correct_choice is not None and not (0 <= self.correct_choice < len(self.reason_choices)):
            raise ValueError(f"fog {self.fog_id}: correct_choice out of range")
        if len(errors) > 2:
            raise ValueError(f"fog {self.fog_id}: at most 2 error sentences")
        return self


class QuizItem(_Model):
    """奇花：是非題或選擇題（specs/expedition.md §12）。"""
    quiz_id: str
    prompt: str
    choices: list[str] = Field(min_length=2, max_length=4)
    answer: int
    explain: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _check(self):
        if not 0 <= self.answer < len(self.choices):
            raise ValueError(f"quiz {self.quiz_id}: answer out of range")
        return self


class Scenario(_Model):
    """寶箱：新情境的應用題（specs/expedition.md §12）。"""
    scenario_id: str
    prompt: str
    choices: list[str] = Field(min_length=2, max_length=4)
    answer: int
    explain: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _check(self):
        if not 0 <= self.answer < len(self.choices):
            raise ValueError(f"scenario {self.scenario_id}: answer out of range")
        return self


class InterleaveItem(_Model):
    item_id: str
    prompt: str



# ---------------------------------------------------------------------- 版本 2：活動（§1.1–§1.7）

class Pole(_Model):
    pole_id: Id
    label: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    height: float = Field(gt=0, allow_inf_nan=False)
    show_from: Literal["predict", "revealed"] = "predict"


class AngleStep(_Model):
    angle_id: Id
    deg: float = Field(gt=0, lt=90, allow_inf_nan=False)


class SolarShadowParams(_Model):
    """`solar_shadow` 的參數（§1.3）。幾何判定在 backend/game/expedition/solar.py。"""
    poles: list[Pole] = Field(min_length=1, max_length=3)
    angles: list[AngleStep] = Field(min_length=1)
    subject_pole: Id
    morning: Id
    noon: Id
    path: list[Id] = Field(min_length=1)
    on_tolerance: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check(self):
        if _dups(p.pole_id for p in self.poles):
            raise ValueError(f"parameters.poles: duplicate pole_id {_dups(p.pole_id for p in self.poles)}")
        if _dups(a.angle_id for a in self.angles):
            raise ValueError(f"parameters.angles: duplicate angle_id {_dups(a.angle_id for a in self.angles)}")
        degs = [a.deg for a in self.angles]
        if any(b <= a for a, b in zip(degs, degs[1:])):
            raise ValueError("parameters.angles: deg must be strictly increasing")
        poles = {p.pole_id: p for p in self.poles}
        if self.subject_pole not in poles:
            raise ValueError(f"parameters.subject_pole: unknown pole {self.subject_pole!r}")
        if poles[self.subject_pole].show_from != "predict":
            raise ValueError("parameters.subject_pole: subject pole must have show_from 'predict'")
        deg = {a.angle_id: a.deg for a in self.angles}
        for name in ("morning", "noon"):
            if getattr(self, name) not in deg:
                raise ValueError(f"parameters.{name}: unknown angle {getattr(self, name)!r}")
        for i, aid in enumerate(self.path):
            if aid not in deg:
                raise ValueError(f"parameters.path[{i}]: unknown angle {aid!r}")
        if deg[self.morning] >= deg[self.noon]:
            raise ValueError("parameters.morning: morning must be lower than noon")
        if any(deg[b] <= deg[a] for a, b in zip(self.path, self.path[1:])):
            raise ValueError("parameters.path: must be strictly increasing")
        if self.morning not in self.path:
            raise ValueError("parameters.path: must contain morning")
        if self.path[-1] != self.noon:
            raise ValueError("parameters.path: last angle must be noon")
        # §1.4：答案不是 on 時要求 |L − R| ≥ 3ε，避免畫面上看起來模糊
        from ..game.expedition.solar import SolarShadow   # 延後匯入：solar 是純模組，這裡只借用同一套幾何
        m = SolarShadow(self)
        gap = abs(m.length(self.subject_pole, self.noon) - m.radius)
        if m.epsilon < gap < 3 * m.epsilon:
            raise ValueError(f"parameters.on_tolerance: |L - R| = {gap:.3f} falls in (eps, 3*eps) = "
                             f"({m.epsilon:.3f}, {3 * m.epsilon:.3f}); the answer would look ambiguous")
        return self

    def pole(self, pole_id: str) -> Pole:
        for p in self.poles:
            if p.pole_id == pole_id:
                return p
        raise KeyError(pole_id)

    def angle(self, angle_id: str) -> AngleStep:
        for a in self.angles:
            if a.angle_id == angle_id:
                return a
        raise KeyError(angle_id)


class Choice(_Model):
    choice_id: Id
    text: Annotated[str, StringConstraints(min_length=1, max_length=60)]


class PredictChoice(Choice):
    """預測選項。選項到迷思的對應一律放活動的 `diagnoses`（需審核，PM-8），不放在選項上。"""


class EvidenceCard(_Model):
    card_id: Id
    text: Annotated[str, StringConstraints(min_length=1, max_length=40)]


class EvidenceSpec(_Model):
    item_id: Id
    prompt: Text
    observation_ids: list[ObsId] = Field(min_length=2, max_length=8)
    cards: list[EvidenceCard] = Field(min_length=2, max_length=8)


class Line(_Model):
    """回饋台詞範本（§1.7）：純文字 1–40 字，不含佔位符。"""
    template_id: Id
    event: Id                       # 可用事件由模型宣告（ModelSpec.line_events），在 Activity 檢查
    after_reveal_only: bool
    text: Annotated[str, StringConstraints(min_length=1, max_length=40)]

    @field_validator("text")
    @classmethod
    def _plain(cls, v: str) -> str:
        if any(ch in v for ch in "{}<>$%"):
            raise ValueError("line text must be plain text without placeholders or markup")
        return v


class SpoilerRefs(_Model):
    scenario_ids: list[str] = Field(default_factory=list)
    quiz_ids: list[str] = Field(default_factory=list)
    fog_ids: list[str] = Field(default_factory=list)


def _registry(info: Optional[ValidationInfo]):
    ctx = info.context if info is not None else None
    if isinstance(ctx, dict) and ctx.get("registry") is not None:
        return ctx["registry"]
    from .registry import default_registry
    return default_registry()


def _sub_error(prefix: str, exc: ValidationError) -> ValueError:
    """把子結構的 ValidationError 轉成「prefix.子路徑: 訊息」（只取第一個錯誤）。"""
    from .loader import _loc
    err = exc.errors()[0]
    msg = err["msg"]
    if msg.startswith("Value error, "):
        msg = msg[len("Value error, "):]
    loc = _loc(tuple(p for p in err["loc"] if p not in ("function-after", "function-before")))
    if not loc:
        return ValueError(msg if msg.startswith(prefix) else f"{prefix}: {msg}")
    return ValueError(f"{prefix}.{loc}: {msg}")


def model_spec(activity: "Activity", registry=None):
    from .registry import default_registry
    return (registry or default_registry()).get(activity.model, activity.model_version)


def _plain(v: str) -> str:
    if any(ch in v for ch in "{}<>$%"):
        raise ValueError("text must be plain text without placeholders or markup")
    return v


DiagLine = Annotated[str, StringConstraints(min_length=1, max_length=40), AfterValidator(_plain)]
DiagText = Annotated[str, StringConstraints(min_length=1, max_length=80), AfterValidator(_plain)]


class ChoiceDiagnosis(_Model):
    """PM-8：錯誤預測選項 → 候選迷思（companion G-2）。逐條審核：`approval: approved` 且有 `reviewer` 才生效；
    pending 者載入時先驗證、再當作不存在。同一選項有多個核可錯因時，執行期視為多種合理錯因（不猜）。"""
    choice_id: Id
    observation: DiagText                     # 可觀察證據（玩家在揭曉時看得到的現象）
    misconception_id: Id
    apprentice_lines: list[DiagLine] = Field(default_factory=list, max_length=3)
    counterexamples: list[DiagText] = Field(default_factory=list, max_length=3)
    approval: Literal["approved", "pending"] = "pending"
    reviewer: Optional[Annotated[str, StringConstraints(min_length=1, max_length=40)]] = None
    source: Source


class Activity(_Model):
    """概念層的一筆活動（§1.1–§1.3；SPEC-ACT §1）。模型與版本須已登錄；參數與證據的結構由模型宣告。"""
    item_id: Id
    point_id: str
    context_id: Id
    npc_id: Id
    model: Id
    model_version: int = Field(ge=1)
    cooperation: Literal[COOPERATIONS]
    interactions: list[Literal[INTERACTIONS]] = Field(min_length=1)
    strategy_ids: list[Literal[STRATEGIES]] = Field(min_length=1)
    prompt: Text
    parameters: Any                 # ModelSpec.params_schema
    predict_choices: list[PredictChoice] = Field(min_length=2, max_length=4)
    evidence: Any                   # ModelSpec.evidence_schema（須有 item_id、prompt）
    variant_ids: list[Id] = Field(min_length=1)
    rubric_id: Id
    hint_pre: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    spoiler_refs: SpoilerRefs = Field(default_factory=SpoilerRefs)
    spoiler_terms: list[Annotated[str, StringConstraints(min_length=1, max_length=20)]] = Field(default_factory=list)
    lines: list[Line] = Field(default_factory=list)
    effect_id: Id
    source: Source
    diagnoses: list[ChoiceDiagnosis] = Field(default_factory=list)   # PM-8；載入後只留核可者；空時不序列化

    @model_serializer(mode="wrap")
    def _omit_empty_diagnoses(self, handler):
        out = handler(self)
        if isinstance(out, dict) and not out.get("diagnoses"):
            out.pop("diagnoses", None)
        return out

    def diagnosis_for(self, choice_id: str) -> Optional[ChoiceDiagnosis]:
        """核可且唯一的錯因；沒有、未核可或多種合理錯因時 None（companion 只描述觀察並邀請驗證）。"""
        hits = [d for d in self.diagnoses if d.choice_id == choice_id and d.approval == "approved"]
        return hits[0] if len(hits) == 1 else None

    @model_validator(mode="before")
    @classmethod
    def _resolve_model(cls, data, info: ValidationInfo):
        """依登錄表解析 parameters 與 evidence（SPEC-ACT §1）。未登錄的模型或版本在此報錯。"""
        if not isinstance(data, dict):
            return data
        name, version = data.get("model"), data.get("model_version")
        if not isinstance(name, str) or not isinstance(version, int) or isinstance(version, bool):
            return data
        reg = _registry(info)
        if not reg.versions(name):
            raise ValueError(f"model: unknown model {name!r} (registered: {reg.names()})")
        if not reg.has(name, version):
            raise ValueError(f"model_version: {name!r} has no version {version} (registered: {reg.versions(name)})")
        spec = reg.get(name, version)
        data = dict(data)
        for key, schema in (("parameters", spec.params_schema), ("evidence", spec.evidence_schema)):
            if key not in data or isinstance(data[key], schema):
                continue
            try:
                data[key] = schema.model_validate(data[key], context=info.context)
            except ValidationError as exc:
                raise _sub_error(key, exc) from None
        return data

    @model_validator(mode="after")
    def _check(self, info: ValidationInfo):
        spec = _registry(info).get(self.model, self.model_version)
        if not isinstance(self.parameters, spec.params_schema):
            raise ValueError("parameters: missing")
        if not isinstance(self.evidence, spec.evidence_schema):
            raise ValueError("evidence: missing")
        if _dups(self.interactions):
            raise ValueError("interactions: duplicate ids")
        bad = [x for x in self.interactions if x not in spec.interactions]
        if bad:
            raise ValueError(f"interactions: {bad} not supported by model {self.model!r} "
                             f"(allowed: {sorted(spec.interactions)})")
        if _dups(self.strategy_ids):
            raise ValueError("strategy_ids: duplicate ids")
        if not set(self.strategy_ids) & set(OFFLINE_STRATEGIES):
            raise ValueError(f"strategy_ids: need at least one strategy usable with AI off {list(OFFLINE_STRATEGIES)}")
        if _dups(c.choice_id for c in self.predict_choices):
            raise ValueError("predict_choices: duplicate choice_id")
        spec.validate_activity(self)
        if _dups(self.variant_ids):
            raise ValueError("variant_ids: duplicate ids")
        for term in self.spoiler_terms:
            if term in self.hint_pre:
                raise ValueError(f"hint_pre: contains spoiler term {term!r}")
        seen: set[str] = set()
        for i, ln in enumerate(self.lines):
            if ln.event not in spec.line_events:
                raise ValueError(f"lines[{i}].event: unknown event {ln.event!r} for model {self.model!r}")
            if ln.event in seen:
                raise ValueError(f"lines[{i}]: duplicate event {ln.event!r} (at most one line per event)")
            seen.add(ln.event)
            if not ln.after_reveal_only:
                if ln.event not in spec.pre_reveal_events:
                    raise ValueError(f"lines[{i}].after_reveal_only: event {ln.event!r} happens after reveal; must be true")
                for term in self.spoiler_terms:
                    if term in ln.text:
                        raise ValueError(f"lines[{i}].text: pre-reveal line contains spoiler term {term!r}")
        if _dups(ln.template_id for ln in self.lines):
            raise ValueError("lines: duplicate template_id")
        return self

    def line(self, template_id: str) -> Optional[Line]:
        return next((ln for ln in self.lines if ln.template_id == template_id), None)


class Variant(_Model):
    """包層的變式或探針（§1.6、§1.10）。不能再引用變式（不遞迴）。答案只在判準。"""
    variant_id: Id
    probe: bool = False
    concept_id: str
    point_id: str
    context_id: Optional[Id] = None
    variant_kind: list[Literal[VARIANT_KINDS]] = Field(min_length=1)
    prompt: Text
    choices: list[Choice] = Field(min_length=2, max_length=4)
    source: Source
    # §1.12：遷移卡／練習卡的邀請句。只有 reviewed 包裡 approved＋reviewer 才留下；pending 驗證後移除，不序列化
    invite: Optional[Annotated[str, StringConstraints(min_length=1, max_length=40), AfterValidator(_no_markup)]] = None
    invite_status: Optional[Literal["approved", "pending"]] = None
    invite_reviewer: Optional[Annotated[str, StringConstraints(min_length=1, max_length=40)]] = None

    @model_validator(mode="after")
    def _check(self):
        if self.invite is None and (self.invite_status is not None or self.invite_reviewer is not None):
            raise ValueError("invite: invite_status and invite_reviewer need an invite")
        if self.invite is not None and self.probe:
            raise ValueError("invite: a probe has no invite (probes stay hint-free, §1.10)")
        if self.invite_status == "approved" and not self.invite_reviewer:
            raise ValueError("invite_reviewer: an approved invite needs a reviewer")
        if _dups(self.variant_kind):
            raise ValueError("variant_kind: duplicate kinds")
        if not set(self.variant_kind) & set(TRANSFER_KINDS):
            raise ValueError("variant_kind: must contain 'reverse' or 'control' (numeric or a new look alone "
                             "is not a substantive variant)")
        if _dups(c.choice_id for c in self.choices):
            raise ValueError("choices: duplicate choice_id")
        return self

    @model_serializer(mode="wrap")
    def _omit_invite(self, handler):
        out = handler(self)
        if isinstance(out, dict):
            for key in ("invite", "invite_status", "invite_reviewer"):
                if out.get(key) is None:
                    out.pop(key, None)
        return out


class PredictKey(_Model):
    answer: Id
    partial_rule: Optional[str] = None
    correction: Source
    source: Source

    @field_validator("partial_rule")
    @classmethod
    def _no_partial(cls, v):
        if v is not None:
            raise ValueError("P0 predictions have no partial credit; partial_rule must be null")
        return v


class Distractor(_Model):
    pair: tuple[ObsId, ObsId]
    kind: Literal["confounded", "same_angle"]
    template_id: Id


class EvidenceKey(_Model):
    item_id: Id
    fair_pairs: list[tuple[ObsId, ObsId]] = Field(min_length=1)
    sequence: list[Id] = Field(min_length=2, max_length=2)
    partial_rule: Optional[Literal["fair_pair_only"]] = None
    distractors: list[Distractor] = Field(default_factory=list)


class VariantKey(_Model):
    answer: list[Id] = Field(min_length=1)
    correction: Source
    source: Source


class Rubric(_Model):
    rubric_id: Id
    version: int = Field(ge=1)
    item_id: Id
    predict: PredictKey
    evidence: Any                   # ModelSpec.evidence_key_schema；Pack 依活動的模型解析
    variants: dict[Id, VariantKey] = Field(default_factory=dict)


# ---------------------------------------------------------------------- P1：村民情境與跨包映射（w4-content §4；SPEC-EXP-AI §3.2）

ShortLine = Annotated[str, StringConstraints(min_length=1, max_length=40)]
MEMORY_REQUIRES = ("self_done", "village_demo")       # §3.2：未完成時只能說「村子已經有示範」


def _plain_line(v: str) -> str:
    if any(ch in v for ch in "{}<>$%"):
        raise ValueError("line text must be plain text without placeholders or markup")
    return v


class MemoryLine(_Model):
    template_id: Id
    requires: Literal[MEMORY_REQUIRES]
    text: ShortLine

    @field_validator("text")
    @classmethod
    def _plain(cls, v: str) -> str:
        return _plain_line(v)


class Villager(_Model):
    """村民 → 同一知識的情境候選（依序）。G-3：有此表時，活動的 npc_id 只需屬於該村民的情境清單。"""
    npc_id: Id
    name: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    look: Optional[Id] = None
    concept_id: str
    point_id: str
    context_ids: list[Id] = Field(min_length=1)
    memory_lines: list[MemoryLine] = Field(default_factory=list)


class TravelLine(_Model):
    template_id: Id
    text: ShortLine

    @field_validator("text")
    @classmethod
    def _plain(cls, v: str) -> str:
        return _plain_line(v)


class Travel(_Model):
    """跨包映射（SPEC-WORLD §2、AC-EXT-06b）。雙方宣告同一 story_id、互指對方、彼此記得的成果 ID 仍存在才啟用
    （backend/packs/travels.py；G-6 不比摘要）。"""
    story_id: Id
    npc_id: Id
    partner_pack_id: Id
    partner_npc_id: Id
    achievement_ids: list[Id] = Field(min_length=1)            # 本包核可成果（活動的 effect_id）
    partner_achievement_ids: list[Id] = Field(min_length=1)    # 期待對方仍有的核可成果
    recall_line: TravelLine


PRACTICE_LABEL = "虛構練習"
DEFAULT_PRACTICE_TEXT = "本島內容為虛構練習資料，不作史實引用。"


class PracticeNotice(_Model):
    """PM-3：虛構練習標示。Client 在進場、卡片與回顧顯示 label 與 text。"""
    kind: Literal["fictional_practice"]
    label: Literal[PRACTICE_LABEL]
    text: Annotated[str, StringConstraints(min_length=1, max_length=80)]


class ReviewRecord(_Model):
    """PM-3：審稿紀錄（審稿人、日期、範圍）。"""
    reviewer: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    reviewed_on: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    scope: Annotated[str, StringConstraints(min_length=1, max_length=120)]


@dataclass(frozen=True)
class RecallLine:
    template_id: str
    requires: str
    text: str


@dataclass(frozen=True)
class Npc:
    """lab-engine 用的村民（w4-lab §1.5）。沒有 villagers 表時只有 npc_id。"""
    npc_id: str
    names: tuple
    look: Optional[str]
    line_templates: tuple
    recall: tuple


@dataclass(frozen=True)
class ContextSpec:
    """同一重點的一個情境（w4-lab §1.5）。zone_min 目前主題包沒有對應欄位，一律 None（島的區域由建島決定）。"""
    context_id: str
    item_id: str
    model: str
    model_version: int
    zone_min: Optional[int]
    npc_id: str
    parameters: Any
    prompt: str
    effect_id: str


@dataclass(frozen=True)
class TransferContext:
    """回港遷移卡可用的未見第二情境（W5-5；SPEC-PACK §1.12）。判準在 `rubric_id` 的 `variants[variant_id]`。
    `context_key` 是 lab-engine 記「看過」用的鍵：變式有 context_id 用它，否則用 variant_id。"""
    variant_id: str
    context_key: str
    concept_id: str
    point_id: str
    item_id: str
    rubric_id: str
    variant_kind: tuple[str, ...]
    prompt: str
    invite: str = ""            # 已核可的邀請句（PM PR #82）；空字串＝沒有核可句，卡片用範本句


@dataclass(frozen=True)
class StoryLink:
    story_id: str
    npc_id: str
    partner_pack_id: str
    partner_npc_id: str
    approved_outcome_ids: tuple
    partner_outcome_ids: tuple
    recall_template_id: str
    recall_text: str


class Concept(_Model):
    concept_id: str
    chapter_id: str
    title: str
    primer: str = ""
    points: list[Point] = Field(min_length=3, max_length=6)
    chain: list[tuple[str, str]] = Field(default_factory=list)
    acceptable: list[str] = Field(default_factory=list)
    misconceptions: list[Misconception] = Field(default_factory=list)
    fog: list[FogSegment] = Field(min_length=1)
    interleave: list[InterleaveItem] = Field(min_length=2)
    # 島嶼探險（選填；沒有時由程式自動產生，specs/expedition.md §12）
    causal_steps: list[list[str]] = Field(default_factory=list)      # 遺跡（因果鏈）：每組是正確順序的 3–5 句
    quiz: list[QuizItem] = Field(default_factory=list)
    scenarios: list[Scenario] = Field(default_factory=list)
    activities: list[Activity] = Field(default_factory=list)          # 版本 2（§1.1）

    @model_validator(mode="after")
    def _check(self):
        ids = {p.point_id for p in self.points}
        if len(ids) != len(self.points):
            raise ValueError(f"concept {self.concept_id}: duplicate point ids")
        for a, b in self.chain:
            if a not in ids or b not in ids:
                raise ValueError(f"concept {self.concept_id}: chain refers to unknown point")
        for steps in self.causal_steps:
            if not 3 <= len(steps) <= 5 or len(set(steps)) != len(steps):
                raise ValueError(f"concept {self.concept_id}: causal_steps need 3-5 distinct steps")
        return self

    def point(self, point_id: str) -> Point:
        for p in self.points:
            if p.point_id == point_id:
                return p
        raise KeyError(point_id)


class Pack(_Model):
    format_version: Literal[FORMAT_VERSIONS] = 1
    pack_id: str
    title: str
    status: str = "reviewed"
    chapters: list[Chapter] = Field(default_factory=list)
    concepts: list[Concept] = Field(min_length=1)
    rubrics: list[Rubric] = Field(default_factory=list)        # 版本 2（§1.1）
    variants: list[Variant] = Field(default_factory=list)      # 版本 2（§1.6、§1.10）
    villagers: list[Villager] = Field(default_factory=list)  # P1（w4-content §4.1）；空時不序列化
    travels: list[Travel] = Field(default_factory=list)      # P1（w4-content §4.2）；空時不序列化
    dev_only: StrictBool = False                               # §1.15：只限開發／測試，即使 reviewed 也不上線；false 時不序列化
    fictional: StrictBool = False                              # PM-3、I-9：明確宣告虛構練習內容；false 時不序列化
    practice_notice: Optional[PracticeNotice] = None           # PM-3；fictional 才可有，沒寫時補預設；未用時不序列化
    review_record: Optional[ReviewRecord] = None               # PM-3；未用時不序列化
    _revision: Optional[str] = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check(self, info: ValidationInfo):
        for ci, c in enumerate(self.concepts):
            for fi, f in enumerate(c.fog):
                if f.origin != "pack":     # §1.8、SPEC-AI §1.1 第 1 條：只有 Server 能標 ai
                    raise ValueError(f"concepts[{ci}].fog[{fi}].origin: pack files may not set origin "
                                     f"{f.origin!r} (fog_id {f.fog_id!r})")
                if f.review is None:
                    f.review = "approved" if self.status == "reviewed" else "pending"
        has_v2 = (self.rubrics or self.variants or self.villagers or self.travels
                  or any(c.activities for c in self.concepts))
        if has_v2 and self.format_version < 2:
            raise ValueError("format_version: activities, rubrics, variants, villagers and travels need format_version 2")
        if has_v2:
            _check_v2(self, _registry(info))
        # PM-3、I-9：明確宣告 fictional 才有虛構練習標示（沒寫標示補預設）；宣告者以 reviewed 載入須有審稿紀錄
        if self.practice_notice is not None and not self.fictional:
            raise ValueError("fictional: practice_notice is only allowed on packs that declare fictional: true")
        if self.fictional and self.practice_notice is None:
            self.practice_notice = PracticeNotice(kind="fictional_practice", label=PRACTICE_LABEL,
                                                  text=DEFAULT_PRACTICE_TEXT)
        if self.fictional and self.status == "reviewed" and self.review_record is None:
            raise ValueError("review_record: a fictional-practice pack can only load as reviewed with a reviewer record")
        # §1.13：組句判準只有 reviewed 包能核可；pending 驗證後視為不存在（不序列化、不改 pack_revision）
        for ci, c in enumerate(self.concepts):
            for pi, pt in enumerate(c.points):
                if pt.compose is None:
                    continue
                if pt.compose.status == "approved" and self.status != "reviewed":
                    raise ValueError(f"concepts[{ci}].points[{pi}].compose.status: approved compose needs a "
                                     f"reviewed pack (pack status is {self.status!r})")
                if pt.compose.status != "approved":
                    pt.compose = None
        # §1.12：邀請句只有 reviewed 包能核可；pending 驗證後移除
        for vi, v in enumerate(self.variants):
            if v.invite is None:
                continue
            if v.invite_status == "approved" and self.status != "reviewed":
                raise ValueError(f"variants[{vi}].invite_status: an approved invite needs a reviewed pack "
                                 f"(pack status is {self.status!r})")
            if v.invite_status != "approved":
                v.invite = v.invite_status = v.invite_reviewer = None
        # PM-8：未核可的錯因對應驗證後視為不存在
        for _, a in self.activities():
            if any(d.approval != "approved" for d in a.diagnoses):
                a.diagnoses = [d for d in a.diagnoses if d.approval == "approved"]
        return self

    @model_serializer(mode="wrap")
    def _omit_empty_p1(self, handler):
        out = handler(self)
        if isinstance(out, dict):
            for key in ("dev_only", "fictional", "villagers", "travels", "practice_notice", "review_record"):
                if not out.get(key):
                    out.pop(key, None)
        return out

    @property
    def shippable(self) -> bool:
        """§1.15：可以給正式房的包＝ reviewed 且不是 dev_only。"""
        return self.status == "reviewed" and not self.dev_only

    def concept(self, concept_id: str) -> Concept:
        for c in self.concepts:
            if c.concept_id == concept_id:
                return c
        raise KeyError(concept_id)

    # ---------------------------------------------------------------- P1：村民、情境、跨包（w4-lab §1.5）
    @property
    def npcs(self) -> dict[str, Npc]:
        out: dict[str, Npc] = {}
        for v in self.villagers:
            out[v.npc_id] = Npc(v.npc_id, (v.name,), v.look, tuple(m.template_id for m in v.memory_lines),
                                tuple(RecallLine(m.template_id, m.requires, m.text) for m in v.memory_lines))
        for _, a in self.activities():
            out.setdefault(a.npc_id, Npc(a.npc_id, (), None, (), ()))
        return out

    def contexts(self, concept_id: str, point_id: str) -> list[ContextSpec]:
        """該重點的情境，固定順序：有村民表時依村民 context_ids，其餘依活動順序。"""
        acts = [a for c, a in self.activities() if c.concept_id == concept_id and a.point_id == point_id]
        order: list[str] = []
        for v in self.villagers:
            if (v.concept_id, v.point_id) == (concept_id, point_id):
                order += [x for x in v.context_ids if x not in order]
        rank = {cid: i for i, cid in enumerate(order)}
        acts.sort(key=lambda a: rank.get(a.context_id, len(rank)))   # 穩定排序：未列者保持活動順序
        return [ContextSpec(a.context_id, a.item_id, a.model, a.model_version, None, a.npc_id, a.parameters,
                            a.prompt, a.effect_id) for a in acts]

    @property
    def story_links(self) -> list[StoryLink]:
        return [StoryLink(t.story_id, t.npc_id, t.partner_pack_id, t.partner_npc_id, tuple(t.achievement_ids),
                          tuple(t.partner_achievement_ids), t.recall_line.template_id, t.recall_line.text)
                for t in self.travels]

    # ---------------------------------------------------------------- 版本 2 查詢
    def activities(self) -> list[tuple[Concept, Activity]]:
        return [(c, a) for c in self.concepts for a in c.activities]

    def activity(self, item_id: str) -> Activity:
        for _, a in self.activities():
            if a.item_id == item_id:
                return a
        raise KeyError(item_id)

    def activity_for(self, concept_id: str, point_id: str) -> Optional[Activity]:
        """該概念該重點的活動（P0 每個重點至多一個；有多個時取第一個）。"""
        for c, a in self.activities():
            if c.concept_id == concept_id and a.point_id == point_id:
                return a
        return None

    def rubric(self, rubric_id: str) -> Rubric:
        for r in self.rubrics:
            if r.rubric_id == rubric_id:
                return r
        raise KeyError(rubric_id)

    def variant(self, variant_id: str) -> Variant:
        for v in self.variants:
            if v.variant_id == variant_id:
                return v
        raise KeyError(variant_id)

    def compose_for(self, concept_id: str, point_id: str) -> Optional[Compose]:
        """§1.13：該重點已核可的組句判準；沒有（含未知概念、重點）回 None。lab-engine 改抽與免打字檢查共用這個閘門。"""
        for c in self.concepts:
            if c.concept_id == concept_id:
                for p in c.points:
                    if p.point_id == point_id:
                        return p.compose
        return None

    def fog_followup_limit(self, concept_id: str, fog_id: str) -> int:
        """§C：迷霧怪證據追問上限（elite 2、其餘 1）。未知段落丟 KeyError。"""
        for f in self.concept(concept_id).fog:
            if f.fog_id == fog_id:
                return f.followup_limit
        raise KeyError(fog_id)

    def transfer_contexts(self, concept_id: str, point_id: str, seen: Iterable[str] = ()) -> list[TransferContext]:
        """W5-5：該重點可當遷移卡的未見第二情境（§1.12）。只取已審核包、由該重點活動引用、含 reverse 的變式
        （PM PR #82：control 變式只當練習）；永不回傳探針；排除 `seen` 中的 variant_id 或 context_id；
        依包內順序。`invite` 是已核可的邀請句，沒有時為空字串（卡片退回範本句）。
        沒有（含未知概念、重點）就回空清單。"""
        if self.status != "reviewed":
            return []
        seen = set(seen)
        owner = {vid: a for c, a in self.activities() if (c.concept_id, a.point_id) == (concept_id, point_id)
                 for vid in a.variant_ids}
        out = []
        for v in self.variants:
            a = owner.get(v.variant_id)
            if (v.probe or a is None or (v.concept_id, v.point_id) != (concept_id, point_id)
                    or "reverse" not in v.variant_kind):
                continue
            key = v.context_id or v.variant_id
            if v.variant_id in seen or key in seen or key == a.context_id:
                continue
            out.append(TransferContext(v.variant_id, key, concept_id, point_id, a.item_id, a.rubric_id,
                                       tuple(v.variant_kind), v.prompt, v.invite or ""))
        return out


def _check_v2(pack: Pack, registry) -> None:
    """跨欄位一致性（§1.3、§1.5–§1.7、§1.10）。訊息以欄位路徑開頭。"""
    concepts = {c.concept_id: c for c in pack.concepts}
    variants = {}
    for vi, v in enumerate(pack.variants):
        if v.variant_id in variants:
            raise ValueError(f"variants[{vi}].variant_id: duplicate {v.variant_id!r}")
        variants[v.variant_id] = (vi, v)
    rubrics = {}
    for ri, r in enumerate(pack.rubrics):
        if r.rubric_id in rubrics:
            raise ValueError(f"rubrics[{ri}].rubric_id: duplicate {r.rubric_id!r}")
        rubrics[r.rubric_id] = (ri, r)

    # 題號、情境與 NPC 在包內唯一（§1.1、§1.3）
    item_ids: dict[str, str] = {}
    def claim(item_id: str, where: str) -> None:
        if item_id in item_ids:
            raise ValueError(f"{where}: duplicate item id {item_id!r} (also at {item_ids[item_id]})")
        item_ids[item_id] = where
    contexts: dict[str, str] = {}
    npcs: dict[str, str] = {}
    villagers = {v.npc_id: v for v in pack.villagers}
    unlisted: list = []
    for ci, c in enumerate(pack.concepts):
        for ai, a in enumerate(c.activities):
            base = f"concepts[{ci}].activities[{ai}]"
            claim(a.item_id, f"{base}.item_id")
            claim(a.evidence.item_id, f"{base}.evidence.item_id")
            if a.context_id in contexts:
                raise ValueError(f"{base}.context_id: duplicate {a.context_id!r} (also at {contexts[a.context_id]})")
            contexts[a.context_id] = f"{base}.context_id"
            if a.npc_id in villagers:      # G-3：有村民表時，只需屬於該村民的情境清單（村民表檢查後再核對）
                if a.context_id not in villagers[a.npc_id].context_ids:
                    unlisted.append((base, a))
                continue
            if a.npc_id in npcs:
                raise ValueError(f"{base}.npc_id: duplicate {a.npc_id!r} (also at {npcs[a.npc_id]})")
            npcs[a.npc_id] = f"{base}.npc_id"
    for vi, v in enumerate(pack.variants):
        claim(v.variant_id, f"variants[{vi}].variant_id")
        if v.context_id is not None:
            if v.context_id in contexts:
                raise ValueError(f"variants[{vi}].context_id: duplicate {v.context_id!r} (also at {contexts[v.context_id]})")
            contexts[v.context_id] = f"variants[{vi}].context_id"

    # 原包題目與活動題幹（變式、探針不得逐字相同，§1.6、§1.10）
    originals: dict[str, str] = {}
    for ci, c in enumerate(pack.concepts):
        for i, sc in enumerate(c.scenarios):
            originals.setdefault(sc.prompt, f"concepts[{ci}].scenarios[{i}]")
        for i, q in enumerate(c.quiz):
            originals.setdefault(q.prompt, f"concepts[{ci}].quiz[{i}]")
        for i, it in enumerate(c.interleave):
            originals.setdefault(it.prompt, f"concepts[{ci}].interleave[{i}]")
        for ai, a in enumerate(c.activities):
            originals.setdefault(a.prompt, f"concepts[{ci}].activities[{ai}].prompt")
            originals.setdefault(a.evidence.prompt, f"concepts[{ci}].activities[{ai}].evidence.prompt")
    seen_prompts: dict[str, str] = {}
    for vi, v in enumerate(pack.variants):
        where = f"variants[{vi}]"
        if v.concept_id not in concepts:
            raise ValueError(f"{where}.concept_id: unknown concept {v.concept_id!r}")
        if v.point_id not in {p.point_id for p in concepts[v.concept_id].points}:
            raise ValueError(f"{where}.point_id: unknown point {v.point_id!r} in concept {v.concept_id!r}")
        if v.prompt in originals:
            raise ValueError(f"{where}.prompt: copies {originals[v.prompt]} word for word")
        if v.prompt in seen_prompts:
            raise ValueError(f"{where}.prompt: copies {seen_prompts[v.prompt]} word for word")
        seen_prompts[v.prompt] = where
        if v.probe:   # §1.10：探針不得與寶箱、奇花題號相同
            c = concepts[v.concept_id]
            if v.variant_id in {sc.scenario_id for sc in c.scenarios} | {q.quiz_id for q in c.quiz}:
                raise ValueError(f"{where}.variant_id: probe id {v.variant_id!r} reuses a chest or flower id")

    # X-3（w4-rulings §1.1）：v2 包每個重點都要有提示卷 hint
    for ci, c in enumerate(pack.concepts):
        for pi, p in enumerate(c.points):
            if not p.hint.strip():
                raise ValueError(f"concepts[{ci}].points[{pi}].hint: format_version 2 packs need a hint for every point")

    used_rubrics: set[str] = set()
    covered: dict[str, str] = {}                                  # variant_id → rubric_id
    for ci, c in enumerate(pack.concepts):
        points = {p.point_id for p in c.points}
        for ai, a in enumerate(c.activities):
            base = f"concepts[{ci}].activities[{ai}]"
            if a.point_id not in points:
                raise ValueError(f"{base}.point_id: unknown point {a.point_id!r} in concept {c.concept_id!r}")
            _check_spoiler_refs(c, a, base)
            predict_ids = {ch.choice_id for ch in a.predict_choices}
            for i, vid in enumerate(a.variant_ids):
                at = f"{base}.variant_ids[{i}]"
                if vid not in variants:
                    raise ValueError(f"{at}: unknown variant {vid!r}")
                vi, v = variants[vid]
                if v.probe:
                    raise ValueError(f"{at}: {vid!r} is a probe and may not be used as a variant")
                if (v.concept_id, v.point_id) != (c.concept_id, a.point_id):
                    raise ValueError(f"{at}: variant {vid!r} must have the same concept and point as the activity "
                                     f"({c.concept_id}/{a.point_id}), got {v.concept_id}/{v.point_id}")
                clash = predict_ids & {ch.choice_id for ch in v.choices}
                if clash:
                    raise ValueError(f"variants[{vi}].choices: reuses activity choice ids {sorted(clash)}")
            if a.rubric_id not in rubrics:
                raise ValueError(f"{base}.rubric_id: unknown rubric {a.rubric_id!r}")
            ri, r = rubrics[a.rubric_id]
            if r.item_id != a.item_id:
                raise ValueError(f"rubrics[{ri}].item_id: {r.item_id!r} does not match activity {a.item_id!r}")
            if a.rubric_id in used_rubrics:
                raise ValueError(f"{base}.rubric_id: rubric {a.rubric_id!r} already used by another activity")
            used_rubrics.add(a.rubric_id)
            spec = registry.get(a.model, a.model_version)
            if not isinstance(r.evidence, spec.evidence_key_schema):
                try:
                    r.evidence = spec.evidence_key_schema.model_validate(r.evidence)
                except ValidationError as exc:
                    raise _sub_error(f"rubrics[{ri}].evidence", exc) from None
            _check_rubric(pack, c, a, r, ri, variants, covered, spec)
            _check_diagnoses(pack, c, a, r, base, variants)
            _check_lines(pack, a, r, base, variants)
    for ri, r in enumerate(pack.rubrics):
        if r.rubric_id not in used_rubrics:
            raise ValueError(f"rubrics[{ri}].item_id: no activity {r.item_id!r} uses rubric {r.rubric_id!r}")
    for vi, v in enumerate(pack.variants):
        if v.variant_id not in covered:
            raise ValueError(f"variants[{vi}]: no rubric gives the answer for {v.variant_id!r}")
    _check_villagers(pack)
    for base, a in unlisted:
        raise ValueError(f"{base}: context {a.context_id!r} is not listed in villager {a.npc_id!r} context_ids")
    _check_travels(pack)
    for _, a in pack.activities():
        for vid in a.variant_ids:      # §1.10：探針不得出現在任何活動的 variant_ids（上面已擋），這裡確認變式不跨活動重用答案
            if covered[vid] != a.rubric_id:
                raise ValueError(f"rubrics: variant {vid!r} answered by {covered[vid]!r}, not by the activity's rubric")


def _check_spoiler_refs(c: Concept, a: Activity, base: str) -> None:
    known = {
        "scenario_ids": {sc.scenario_id for sc in c.scenarios},
        # 奇花題號：主題包 quiz，加上 questions.auto_quiz 由重點與迷思產生的 auto-<id>
        "quiz_ids": {q.quiz_id for q in c.quiz} | {f"auto-{p.point_id}" for p in c.points}
                    | {f"auto-{m.id}" for m in c.misconceptions},
        "fog_ids": {f.fog_id for f in c.fog},
    }
    for key, ids in known.items():
        for i, rid in enumerate(getattr(a.spoiler_refs, key)):
            if rid not in ids:
                raise ValueError(f"{base}.spoiler_refs.{key}[{i}]: unknown id {rid!r} in concept {c.concept_id!r}")


def _check_rubric(pack: Pack, c: Concept, a: Activity, r: Rubric, ri: int, variants: dict, covered: dict,
                  spec) -> None:
    """判準的共通檢查（預測正解是選項、證據題號一致、變式答案）；模型專屬檢查交給 spec.validate_rubric。"""
    at = f"rubrics[{ri}]"
    if r.predict.answer not in {ch.choice_id for ch in a.predict_choices}:
        raise ValueError(f"{at}.predict.answer: {r.predict.answer!r} is not a predict choice")
    if r.evidence.item_id != a.evidence.item_id:
        raise ValueError(f"{at}.evidence.item_id: {r.evidence.item_id!r} does not match activity evidence "
                         f"{a.evidence.item_id!r}")
    spec.validate_rubric(pack, c, a, r, ri)
    _check_variant_keys(c, a, r, at, variants, covered)


def solar_validate_activity(a: Activity) -> None:
    """`solar_shadow` v1 的活動檢查（§1.3、§1.5）。"""
    if sorted(c.choice_id for c in a.predict_choices) != sorted(PREDICT_CHOICE_IDS):
        raise ValueError(f"predict_choices: choice ids must be exactly {list(PREDICT_CHOICE_IDS)}")
    poles = {p.pole_id for p in a.parameters.poles}
    angles = {x.angle_id for x in a.parameters.angles}
    for i, oid in enumerate(a.evidence.observation_ids):
        pole, angle = oid.split("@")
        if pole not in poles or angle not in angles:
            raise ValueError(f"evidence.observation_ids[{i}]: unknown pole or angle in {oid!r}")
    if _dups(a.evidence.observation_ids):
        raise ValueError("evidence.observation_ids: duplicate ids")
    if _dups(c.card_id for c in a.evidence.cards):
        raise ValueError(f"evidence.cards: duplicate card_id {_dups(c.card_id for c in a.evidence.cards)}")


def solar_validate_rubric(pack: Pack, c: Concept, a: Activity, r: Rubric, ri: int) -> None:
    """`solar_shadow` v1 的判準檢查：模型重算預測、公平配對幾何、誘答分類、配對全覆蓋、因果順序（§1.4、§1.5）。"""
    from ..game.expedition.solar import SolarShadow   # 延後匯入，同 SolarShadowParams._check
    at = f"rubrics[{ri}]"
    model = SolarShadow(a.parameters)
    computed = model.predict_answer()
    if r.predict.answer != computed:
        raise ValueError(f"{at}.predict.answer: {r.predict.answer!r} disagrees with the model ({computed!r})")
    ev = r.evidence
    obs = set(a.evidence.observation_ids)
    cards = {cd.card_id for cd in a.evidence.cards}

    def split(o: str) -> tuple[str, float]:
        pole, angle = o.split("@")
        return pole, a.parameters.angle(angle).deg

    seen: dict[frozenset, str] = {}
    def take(pair, where):
        for o in pair:
            if o not in obs:
                raise ValueError(f"{where}: unknown observation {o!r}")
        if pair[0] == pair[1]:
            raise ValueError(f"{where}: a pair needs two different observations")
        key = frozenset(pair)
        if key in seen:
            raise ValueError(f"{where}: pair {list(pair)} already listed at {seen[key]}")
        seen[key] = where
        return split(pair[0]), split(pair[1])

    for i, pair in enumerate(ev.fair_pairs):
        (p1, d1), (p2, d2) = take(pair, f"{at}.evidence.fair_pairs[{i}]")
        if p1 != p2 or d1 == d2:     # §1.5：只有一個變因（太陽高度）不同
            raise ValueError(f"{at}.evidence.fair_pairs[{i}]: a fair pair is the same pole at two angles")
    for i, dis in enumerate(ev.distractors):
        (p1, d1), (p2, d2) = take(dis.pair, f"{at}.evidence.distractors[{i}].pair")
        kind = "same_angle" if d1 == d2 and p1 != p2 else "confounded" if p1 != p2 else None
        if kind != dis.kind:
            raise ValueError(f"{at}.evidence.distractors[{i}].kind: pair {list(dis.pair)} is {kind or 'fair'}, "
                             f"not {dis.kind!r}")
        if a.line(dis.template_id) is None:
            raise ValueError(f"{at}.evidence.distractors[{i}].template_id: no activity line {dis.template_id!r}")
    missing = [sorted(p) for p in combinations(sorted(obs), 2) if frozenset(p) not in seen]
    if missing:
        raise ValueError(f"{at}.evidence: pairs {missing} are neither fair_pairs nor distractors")
    for i, cid in enumerate(ev.sequence):
        if cid not in cards:
            raise ValueError(f"{at}.evidence.sequence[{i}]: unknown card {cid!r}")
    if ev.sequence[0] == ev.sequence[1]:
        raise ValueError(f"{at}.evidence.sequence: cards must differ")


def _check_variant_keys(c: Concept, a: Activity, r: Rubric, at: str, variants: dict, covered: dict) -> None:
    for vid in a.variant_ids:
        if vid not in r.variants:
            raise ValueError(f"{at}.variants: missing answer for variant {vid!r}")
    for vid, key in r.variants.items():
        where = f"{at}.variants.{vid}"
        if vid not in variants:
            raise ValueError(f"{where}: unknown variant {vid!r}")
        _, v = variants[vid]
        if vid not in a.variant_ids and not (v.probe and (v.concept_id, v.point_id) == (c.concept_id, a.point_id)):
            raise ValueError(f"{where}: rubric may only answer the activity's variants or a probe of the same point")
        ids = {ch.choice_id for ch in v.choices}
        for i, ans in enumerate(key.answer):
            if ans not in ids:
                raise ValueError(f"{where}.answer[{i}]: unknown choice {ans!r}")
        if _dups(key.answer):
            raise ValueError(f"{where}.answer: duplicate choice ids")
        if v.invite is not None:     # §1.12：邀請句不得寫出正解
            vi = variants[vid][0]
            for ch in v.choices:
                if ch.choice_id in key.answer and ch.text in v.invite:
                    raise ValueError(f"variants[{vi}].invite: spells out the answer {ch.text!r}")
        if vid in covered:
            raise ValueError(f"{where}: variant already answered by rubric {covered[vid]!r}")
        covered[vid] = r.rubric_id


def _check_lines(pack: Pack, a: Activity, r: Rubric, base: str, variants: dict) -> None:
    """§1.7：台詞不得寫出預測正解或變式正解的選項文字。"""
    answers = [ch.text for ch in a.predict_choices if ch.choice_id == r.predict.answer]
    for vid, key in r.variants.items():
        _, v = variants[vid]
        answers += [ch.text for ch in v.choices if ch.choice_id in key.answer]
    for i, ln in enumerate(a.lines):
        for text in answers:
            if text in ln.text:
                raise ValueError(f"{base}.lines[{i}].text: line spells out an answer choice {text!r}")


def _answer_texts(pack: Pack, acts) -> list[str]:
    out = []
    for a in acts:
        r = pack.rubric(a.rubric_id)
        out += [ch.text for ch in a.predict_choices if ch.choice_id == r.predict.answer]
        for vid, key in r.variants.items():
            out += [ch.text for ch in pack.variant(vid).choices if ch.choice_id in key.answer]
    return out


def _check_villagers(pack: Pack) -> None:
    """w4-content §4.1、G-3、AC-EAI-05：村民表的引用與台詞。"""
    where_act = {}
    for ci, c in enumerate(pack.concepts):
        for ai, a in enumerate(c.activities):
            where_act[a.context_id] = (f"concepts[{ci}].activities[{ai}]", c, a)
    seen: dict[str, str] = {}
    concepts = {c.concept_id: c for c in pack.concepts}
    for vi, v in enumerate(pack.villagers):
        at = f"villagers[{vi}]"
        if v.npc_id in seen:
            raise ValueError(f"{at}.npc_id: duplicate {v.npc_id!r} (also at {seen[v.npc_id]})")
        seen[v.npc_id] = f"{at}.npc_id"
        if v.concept_id not in concepts:
            raise ValueError(f"{at}.concept_id: unknown concept {v.concept_id!r}")
        if v.point_id not in {p.point_id for p in concepts[v.concept_id].points}:
            raise ValueError(f"{at}.point_id: unknown point {v.point_id!r} in concept {v.concept_id!r}")
        if _dups(v.context_ids):
            raise ValueError(f"{at}.context_ids: duplicate ids {_dups(v.context_ids)}")
        acts = []
        for i, cid in enumerate(v.context_ids):
            if cid not in where_act:
                raise ValueError(f"{at}.context_ids[{i}]: unknown context {cid!r} (must be an activity context_id)")
            base, c, a = where_act[cid]
            if (c.concept_id, a.point_id) != (v.concept_id, v.point_id):
                raise ValueError(f"{at}.context_ids[{i}]: context {cid!r} is {c.concept_id}/{a.point_id}, "
                                 f"not {v.concept_id}/{v.point_id}")
            if acts and (a.model, a.model_version) != (acts[0].model, acts[0].model_version):
                raise ValueError(f"{at}.context_ids[{i}]: context {cid!r} uses another model; candidates of one "
                                 f"villager must share model and version")
            if a.npc_id != v.npc_id:
                raise ValueError(f"{base}.npc_id: {a.npc_id!r} but villager {v.npc_id!r} lists context {cid!r}")
            acts.append(a)
        ids = [m.template_id for m in v.memory_lines]
        if _dups(ids):
            raise ValueError(f"{at}.memory_lines: duplicate template_id {_dups(ids)}")
        answers = _answer_texts(pack, acts)
        for i, m in enumerate(v.memory_lines):
            for text in answers:
                if text in m.text:
                    raise ValueError(f"{at}.memory_lines[{i}].text: line spells out an answer choice {text!r}")


def _check_travels(pack: Pack) -> None:
    """w4-content §4.2：單包檢查。跨包啟用在 travels.active_travels，不讓載入失敗。"""
    villagers = {v.npc_id for v in pack.villagers}
    effects = {a.effect_id for _, a in pack.activities()}
    answers = _answer_texts(pack, [a for _, a in pack.activities()])
    seen: dict[str, str] = {}
    for ti, t in enumerate(pack.travels):
        at = f"travels[{ti}]"
        if t.story_id in seen:
            raise ValueError(f"{at}.story_id: duplicate {t.story_id!r} (also at {seen[t.story_id]})")
        seen[t.story_id] = f"{at}.story_id"
        if t.npc_id not in villagers:
            raise ValueError(f"{at}.npc_id: unknown villager {t.npc_id!r}")
        if t.partner_pack_id == pack.pack_id:
            raise ValueError(f"{at}.partner_pack_id: must be another pack")
        for i, eid in enumerate(t.achievement_ids):
            if eid not in effects:
                raise ValueError(f"{at}.achievement_ids[{i}]: {eid!r} is not an approved outcome (effect_id) of this pack")
        for text in answers:
            if text in t.recall_line.text:
                raise ValueError(f"{at}.recall_line.text: line spells out an answer choice {text!r}")


def _check_diagnoses(pack: Pack, c: Concept, a: Activity, r: Rubric, base: str, variants: dict) -> None:
    """PM-8：全部條目（含 pending）都驗證；不得寫出正解。"""
    mids = {m.id for m in c.misconceptions}
    choices = {ch.choice_id for ch in a.predict_choices}
    answers = [ch.text for ch in a.predict_choices if ch.choice_id == r.predict.answer]
    for vid, key in r.variants.items():
        _, v = variants[vid]
        answers += [ch.text for ch in v.choices if ch.choice_id in key.answer]
    seen: set = set()
    for i, dg in enumerate(a.diagnoses):
        at = f"{base}.diagnoses[{i}]"
        if dg.choice_id not in choices:
            raise ValueError(f"{at}.choice_id: unknown predict choice {dg.choice_id!r}")
        if dg.choice_id == r.predict.answer:
            raise ValueError(f"{at}.choice_id: {dg.choice_id!r} is the correct answer; only wrong choices map to misconceptions")
        if dg.misconception_id not in mids:
            raise ValueError(f"{at}.misconception_id: unknown misconception {dg.misconception_id!r} in concept {c.concept_id!r}")
        if dg.approval == "approved" and not dg.reviewer:
            raise ValueError(f"{at}.reviewer: approved entries need a reviewer")
        key = (dg.choice_id, dg.misconception_id)
        if key in seen:
            raise ValueError(f"{at}: duplicate entry for choice {dg.choice_id!r} and misconception {dg.misconception_id!r}")
        seen.add(key)
        for field in ("observation", "apprentice_lines", "counterexamples"):
            vals = getattr(dg, field)
            for j, x in enumerate([vals] if isinstance(vals, str) else vals):
                for text in answers:
                    if text in x:
                        path = f"{at}.{field}" if isinstance(vals, str) else f"{at}.{field}[{j}]"
                        raise ValueError(f"{path}: spells out an answer choice {text!r}")
