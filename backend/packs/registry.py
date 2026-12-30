"""活動模型登錄表與 ActivityLab 介面（specs/activity-system.md §1；docs/plans/w4-content.md §1.1、§1.3；
docs/plans/w4-rulings.md §1.3）。

- `ModelSpec`：一個模型版本的宣告——參數、證據與證據判準的結構，台詞事件，可用的互動與角色，
  載入時的模型專屬檢查，以及建出 `ActivityLab` 的函式。
- `Registry`：`(name, version)` → `ModelSpec`。重複登錄、凍結後再登錄都丟 `RegistryError`。
  `default_registry()` 在第一次呼叫時登錄內建模型並凍結；測試可另建 `Registry()` 注入測試模型，
  再以 `load_packs(dir, registry=...)` 載入。
- `ActivityLab`：lab-engine 看到的活動介面。lab-engine 只透過 `control`（ControlInfo）知道可轉的控制項、
  起點與揭曉值，不必知道模型專屬的欄位名稱。
- 關主題型分類 `boss_category`（w4-rulings §1.2 G-7）：recall／contradiction／apply。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:
    from .schema import Pack


class RegistryError(Exception):
    """重複登錄或凍結後登錄。"""


# ---------------------------------------------------------------------- 各模型共用的執行期型別（solar 由此再匯出）

class InvalidChoice(ValueError):
    """選項、觀察、卡片或控制值不屬於本題（lab-engine 轉成 INVALID_MESSAGE）。"""


@dataclass(frozen=True)
class EvidenceResult:
    verdict: str                          # ok / partial / wrong
    kind: str                             # 模型自訂的判定類別（solar：fair／sequence／confounded／same_angle）
    template_id: Optional[str]            # 回饋台詞範本
    line: Optional[dict]                  # {template_id, text}；活動沒有該台詞時為 None
    kept_pair: Optional[tuple]            # partial 時保留的已選對部分（給示範模式）


@dataclass(frozen=True)
class Verdict:
    verdict: str                          # ok / wrong
    correction: str
    source: str
    line: Optional[dict] = None


def grade_choices(v: Any, key: Any, choice_ids: Sequence[str], line_for) -> Verdict:
    """變式與探針的選項判定：選取集合與判準 answer 相同才 ok。"""
    ids = {c.choice_id for c in v.choices}
    if isinstance(choice_ids, str) or not choice_ids or any(c not in ids for c in choice_ids):
        raise InvalidChoice(f"choices do not belong to {v.variant_id!r}")
    ok = set(choice_ids) == set(key.answer) and len(set(choice_ids)) == len(choice_ids)
    return Verdict("ok" if ok else "wrong", key.correction, key.source, line_for(ok))


@dataclass(frozen=True)
class ControlInfo:
    """活動唯一可轉的控制項（single_control）：可用值依序、起點、揭曉值（None 表示沒有單一揭曉值）。"""
    control_id: str
    values: tuple
    initial: str
    reveal: Optional[str]


@dataclass(frozen=True)
class ModelSpec:
    """一個模型版本。`evidence_schema` 須有 `item_id` 與 `prompt` 欄位（題號唯一、題幹不得被變式照抄）。

    - `validate_activity(activity)`：活動層的模型專屬檢查；錯誤以 ValueError 丟出，訊息以活動內的子路徑開頭。
    - `validate_rubric(pack, concept, activity, rubric, ri)`：判準的模型專屬檢查；訊息以 `rubrics[ri]...` 開頭。
    - `build(pack, item_id) -> ActivityLab`。
    """
    name: str
    version: int
    renderer_id: str
    params_schema: type
    evidence_schema: type
    evidence_key_schema: type
    line_events: tuple
    pre_reveal_events: tuple
    interactions: frozenset
    roles: tuple
    validate_activity: Callable[[Any], None]
    validate_rubric: Callable[..., None]
    build: Callable[["Pack", str], "ActivityLab"]
    predict_partial: bool = False
    extra: dict = field(default_factory=dict, compare=False, hash=False)


@runtime_checkable
class ActivityLab(Protocol):
    """lab-engine 用的活動介面（w4-content §1.3）。不合法的選擇丟 `InvalidChoice`（solar 模組）。"""
    item_id: str
    activity: Any
    rubric: Any
    control: ControlInfo

    def initial_value(self) -> str: ...
    def reveal_value(self) -> Optional[str]: ...
    def can_move_to(self, value_id: str) -> bool: ...
    def reveals(self, value_id: str, seen: frozenset = frozenset()) -> bool: ...
    def view(self, phase: str, value_id: Optional[str] = None, seen: frozenset = frozenset()) -> dict: ...
    def public_item(self, revealed: bool) -> dict: ...
    def grade_predict(self, choice_id: str) -> str: ...
    def predict_correction(self) -> dict: ...
    def grade_evidence(self, choice_ids: Sequence[str]) -> Any: ...
    def demo(self, kept_pair: Optional[Sequence[str]] = None) -> dict: ...
    def matches_demo(self, demo: dict, choice_ids: Sequence[str]) -> bool: ...
    def next_variant(self, seen: Iterable[str]) -> Optional[str]: ...
    def public_variant(self, variant_id: str) -> dict: ...
    def grade_variant(self, variant_id: str, choice_ids: Sequence[str]) -> Any: ...
    def line(self, event: str, revealed: bool) -> Optional[dict]: ...
    def hint(self, stage: str) -> str: ...

    @property
    def evidence_item_id(self) -> str: ...
    @property
    def effect_id(self) -> str: ...
    @property
    def context_id(self) -> str: ...
    @property
    def roles(self) -> tuple: ...


class Registry:
    def __init__(self) -> None:
        self._specs: dict[tuple[str, int], ModelSpec] = {}
        self._frozen = False

    def register(self, spec: ModelSpec) -> None:
        if self._frozen:
            raise RegistryError(f"registry is frozen; cannot register {spec.name} v{spec.version}")
        key = (spec.name, spec.version)
        if key in self._specs:
            raise RegistryError(f"model {spec.name} v{spec.version} already registered")
        self._specs[key] = spec

    def freeze(self) -> None:
        self._frozen = True

    @property
    def frozen(self) -> bool:
        return self._frozen

    def get(self, name: str, version: int) -> ModelSpec:
        return self._specs[(name, version)]

    def has(self, name: str, version: int) -> bool:
        return (name, version) in self._specs

    def names(self) -> list[str]:
        return sorted({n for n, _ in self._specs})

    def versions(self, name: str) -> list[int]:
        return sorted(v for n, v in self._specs if n == name)

    def build(self, pack: "Pack", item_id: str) -> "ActivityLab":
        a = pack.activity(item_id)
        return self.get(a.model, a.model_version).build(pack, item_id)

    def supports(self, pack: "Pack") -> bool:
        """包裡至少有一個活動，且每個活動的模型版本都已登錄。"""
        acts = [a for _, a in pack.activities()]
        return bool(acts) and all(self.has(a.model, a.model_version) for a in acts)


_DEFAULT: Optional[Registry] = None


def default_registry() -> Registry:
    """內建模型的登錄表（第一次呼叫時建立並凍結）。"""
    global _DEFAULT
    if _DEFAULT is None:
        from ..game.expedition import evidence_cards, solar   # 延後匯入：模型模組匯入 schema
        reg = Registry()
        reg.register(solar.SPEC)
        reg.register(evidence_cards.SPEC)
        reg.freeze()
        _DEFAULT = reg
    return _DEFAULT


# ---------------------------------------------------------------------- 關主題型分類（w4-rulings §1.2 G-7、§1.3）

BOSS_CATEGORIES = ("recall", "contradiction", "apply")
BOSS_CATEGORY = {"talk": "recall", "quiz": "recall", "fog": "contradiction", "chain": "apply", "scenario": "apply"}


def boss_category(qtype: str) -> str:
    """關主題型 → 分類。未知題型丟 KeyError。"""
    return BOSS_CATEGORY[qtype]


def boss_types(category: str) -> tuple:
    """分類 → 題型（依 BOSS_CATEGORY 宣告順序）。"""
    if category not in BOSS_CATEGORIES:
        raise KeyError(category)
    return tuple(q for q, c in BOSS_CATEGORY.items() if c == category)
