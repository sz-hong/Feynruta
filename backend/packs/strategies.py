"""教學策略登錄（specs/teaching-strategies.md §2、§3；docs/plans/w4-content.md §3；
docs/plans/w4-rulings.md §1.3、PM-2）。

純資料與純函式：不呼叫模型、不讀時鐘、不碰遊戲或全域亂數。

- **旗標**：`strategy_registry_enabled` 預設關（PM-2）。呼叫端一律經 `registry_if_enabled(settings)` 取得登錄表；
  關閉時回 None，且不建立、不讀取登錄表（AC-EXT-03p「沒有讀取任何策略登錄」）。`READS` 計算讀取次數供測試。
- `StrategySpec`：策略 ID、能滿足的導演意圖（learning §1.3：counterexample／scaffold／no_typing／vary_context）、
  所需互動、關閉 AI 可否完成、是否需要打字、答後追問上限（不得超過 SPEC-EXP-AI §3.1 的每事件一次）。
- `option_profile(strategy_ids)`：learning 的 `Option.intents`、`Option.typing`。
- `select(intents, candidates, registry, ctx)`：依意圖順序 → 教材 strategy_ids 順序取第一個相容策略；等價選項以
  `sha256(seed:intent:item_id)` 排序；有其他候選時排除上一次；都沒有回 None（AC-EXT-03a）。
- 台詞來源（AC-EXT-03b 範本端）：`TemplateLines` 取主題包範本；`narrate(template, text)` 只換 text、保留
  template_id，生成缺席或不合規一律回範本。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

from .schema import STRATEGIES

INTENTS = ("counterexample", "scaffold", "no_typing", "vary_context")
FOLLOWUP_CAP_MAX = 1          # SPEC-EXP-AI §3.1：同一事件至多一次答後追問（w4-rulings X-1）
READS = 0                     # 預設登錄表被讀取的次數（AC-EXT-03p 測試用）


class StrategyError(Exception):
    pass


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    intents: frozenset
    requires: frozenset           # 所需互動（活動 interactions 須包含）
    offline: bool                 # 關閉 AI 可完成
    typing: bool                  # 需要打字
    followup_cap: int             # 答後追問上限

    def __post_init__(self):
        bad = set(self.intents) - set(INTENTS)
        if bad:
            raise StrategyError(f"{self.strategy_id}: unknown intents {sorted(bad)}")
        if not 0 <= self.followup_cap <= FOLLOWUP_CAP_MAX:
            raise StrategyError(f"{self.strategy_id}: followup_cap must be 0..{FOLLOWUP_CAP_MAX}")


class StrategyRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, StrategySpec] = {}
        self._frozen = False

    def register(self, spec: StrategySpec) -> None:
        if self._frozen:
            raise StrategyError(f"strategy registry is frozen; cannot register {spec.strategy_id}")
        if spec.strategy_id in self._specs:
            raise StrategyError(f"strategy {spec.strategy_id} already registered")
        self._specs[spec.strategy_id] = spec

    def freeze(self) -> None:
        self._frozen = True

    @property
    def frozen(self) -> bool:
        return self._frozen

    def get(self, strategy_id: str) -> StrategySpec:
        return self._specs[strategy_id]

    def has(self, strategy_id: str) -> bool:
        return strategy_id in self._specs

    def ids(self) -> list[str]:
        return list(self._specs)


def _f(*xs) -> frozenset:
    return frozenset(xs)


# SPEC-STRAT §2 的六個策略。意圖對照 learning §1.3 表；離線依 schema.OFFLINE_STRATEGIES 再加既有複習服務（spaced，
# P0 對應表已有）。其餘策略的離線備案待試玩審查（PM-2），先標不可離線。
_DEFAULT_SPECS = (
    StrategySpec("probe", _f("counterexample"), _f(), offline=False, typing=False, followup_cap=1),
    StrategySpec("teach_back", _f(), _f("teach"), offline=False, typing=True, followup_cap=1),
    StrategySpec("peer", _f(), _f(), offline=False, typing=True, followup_cap=0),
    StrategySpec("inquiry", _f("scaffold", "no_typing"), _f("compare"), offline=True, typing=False, followup_cap=1),
    StrategySpec("retrieval", _f("vary_context"), _f(), offline=False, typing=False, followup_cap=1),
    StrategySpec("spaced", _f(), _f(), offline=True, typing=False, followup_cap=0),
)
_DEFAULT: Optional[StrategyRegistry] = None


def default_strategies() -> StrategyRegistry:
    global _DEFAULT, READS
    READS += 1
    if _DEFAULT is None:
        reg = StrategyRegistry()
        for s in _DEFAULT_SPECS:
            reg.register(s)
        assert sorted(reg.ids()) == sorted(STRATEGIES)
        reg.freeze()
        _DEFAULT = reg
    return _DEFAULT


def registry_if_enabled(settings: Any) -> Optional[StrategyRegistry]:
    """PM-2：`strategy_registry_enabled` 為真才回登錄表；否則 None，且不讀登錄表。"""
    if getattr(settings, "strategy_registry_enabled", False) is not True:
        return None
    return default_strategies()


def option_profile(strategy_ids: Sequence[str], registry: StrategyRegistry) -> tuple[frozenset, bool]:
    """(能滿足的意圖聯集, 是否可能需要打字)。未登錄的策略 ID 丟 KeyError。"""
    specs = [registry.get(s) for s in strategy_ids]
    intents = frozenset().union(*(s.intents for s in specs)) if specs else frozenset()
    return intents, any(s.typing for s in specs)


# ---------------------------------------------------------------------- 選擇（AC-EXT-03a）

@dataclass(frozen=True)
class Candidate:
    item_id: str
    concept_id: str
    strategy_ids: tuple
    interactions: frozenset
    renderer_id: str
    typing: bool = False


@dataclass(frozen=True)
class SelectCtx:
    ai_on: bool
    renderers: frozenset          # 全員 Client 都支援的呈現器
    last_item_id: Optional[str]
    seed: str                     # 例如 f"{room_seed}:{session}:{user}"；不是遊戲 rng


@dataclass(frozen=True)
class Selection:
    intent: str
    strategy_id: str
    item_id: str


def _compatible(spec: StrategySpec, intent: str, c: Candidate, ctx: SelectCtx) -> bool:
    if intent not in spec.intents or not spec.requires <= c.interactions:
        return False
    if c.renderer_id not in ctx.renderers or (not ctx.ai_on and not spec.offline):
        return False
    if intent == "no_typing" and (spec.typing or c.typing):
        return False
    return True


def select(intents: Sequence[str], candidates: Sequence[Candidate], registry: StrategyRegistry,
           ctx: SelectCtx) -> Optional[Selection]:
    for intent in intents:
        if intent not in INTENTS:
            raise ValueError(f"unknown intent {intent!r}")
    for intent in intents:
        found: list[tuple[int, str, str, Candidate]] = []
        for c in sorted(candidates, key=lambda x: x.item_id):
            for rank, sid in enumerate(c.strategy_ids):
                if registry.has(sid) and _compatible(registry.get(sid), intent, c, ctx):
                    h = hashlib.sha256(f"{ctx.seed}:{intent}:{c.item_id}".encode()).hexdigest()
                    found.append((rank, h, sid, c))
                    break
        if not found:
            continue
        others = [f for f in found if f[3].item_id != ctx.last_item_id]
        rank, _, sid, c = min(others or found, key=lambda f: (f[0], f[1]))
        return Selection(intent=intent, strategy_id=sid, item_id=c.item_id)
    return None


def candidates(pack, model_registry) -> list[Candidate]:
    """主題包活動 → 候選（item_id 排序）。typing 一律 False：現有活動的作答都是選項 ID。"""
    out = []
    for c, a in pack.activities():
        spec = model_registry.get(a.model, a.model_version)
        out.append(Candidate(item_id=a.item_id, concept_id=c.concept_id, strategy_ids=tuple(a.strategy_ids),
                             interactions=frozenset(a.interactions), renderer_id=spec.renderer_id, typing=False))
    return sorted(out, key=lambda x: x.item_id)


# ---------------------------------------------------------------------- 台詞來源（AC-EXT-03b 範本端）

class TemplateLines:
    """預設台詞來源：主題包範本（ActivityLab.line）。"""

    def line(self, lab, event: str, revealed: bool) -> Optional[dict]:
        return lab.line(event, revealed)


def narrate(template: Optional[dict], text: Optional[str]) -> Optional[dict]:
    """敘事改寫只換 text、保留 template_id。沒有範本、生成缺席（逾時、關閉、遲到）或不合台詞規則（1–40 字純文字）
    時回範本原樣。判定、題目、正解、獎勵與分母不經這裡。"""
    if template is None:
        return None
    if not isinstance(text, str) or not 1 <= len(text) <= 40 or any(ch in text for ch in "{}<>$%"):
        return template
    return {"template_id": template["template_id"], "text": text}
