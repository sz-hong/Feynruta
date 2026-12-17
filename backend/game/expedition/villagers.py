"""G06 村民與世界（SPEC-EXP-AI §3.2、§4.2；SPEC-WORLD §1、§2；w4-lab.md §1；w4-rulings G-1、G-2、G-6、G-10、PM-1）。

純函式，不碰 I/O、不改遊戲狀態（存檔上的寫入只改呼叫端給的 dict）。主題包的 `villagers`／`travels`、
`pack.contexts()` 由 G02 提供（w4-content.md §4.1、§4.2；schema.Villager／Travel／ContextSpec）；沒有表時一律回 P0 行為（世界掛的原題、沒有回憶句）。

- **村民**：`npc_id` 穩定綁定；私人回憶只引用本人已完成的事實，否則只能說「村子已經有示範」。
- **第二情境**：`choose_context` 依「概念 → 重點 → 模型／版本 → 已解鎖區域」篩選；≥ 2 個候選時排除上次；
  以固定順序、種子與歷程抽一個（可重現）；只有一個可重用；零個回原題。第一次互動時選（G-2），之後凍結。
- **記憶**：`eai_v1.npc[pack_id][npc_id] = {"facts": [item_id…] ≤ 32, "contexts": [context_id…] ≤ 8}`，
  依 pack_id 分區（換包同名不繼承，AC-EXT-06a）。只存 ID。
"""
from __future__ import annotations

import random
from typing import Any, Iterable, Mapping, Optional

FACTS_MAX = 32
CONTEXTS_MAX = 8


# ---------------------------------------------------------------- 主題包的村民表（G02 介面）

def villager_table(pack) -> dict[str, Any]:
    """{npc_id: villager}；沒有表（P0 包）時為空。"""
    return {v.npc_id: v for v in (getattr(pack, "villagers", None) or [])}


def villager_of_item(pack, item_id: str):
    """活動所屬的村民（活動的 context_id 在該村民的 context_ids 內，或活動的 npc_id 就是該村民）；沒有表 → None。"""
    table = villager_table(pack)
    if not table:
        return None
    try:
        act = pack.activity(item_id)
    except KeyError:
        return None
    for v in table.values():
        if act.context_id in (v.context_ids or ()):
            return v
    return table.get(getattr(act, "npc_id", None))         # 世界掛的原題：以活動的 npc_id 對到村民


def candidates(pack, villager) -> list:
    """村民的情境候選（活動物件），順序取自 G02 的 `pack.contexts(concept_id, point_id)`（依村民表 context_ids），
    只留這位村民的情境。"""
    mine = set(villager.context_ids or ())
    return [pack.activity(c.item_id) for c in pack.contexts(villager.concept_id, villager.point_id)
            if c.context_id in mine]


def concept_of(pack, act) -> Optional[str]:
    try:
        return next(c.concept_id for c, a in pack.activities() if a is act or a.item_id == act.item_id)
    except StopIteration:
        return None


# ---------------------------------------------------------------- 第二情境

def choose_context(cands: Iterable, *, base, unlocked_zone: int, seed, user: str,
                   last_context: Optional[str], history_len: int,
                   zone_of: Optional[Mapping[str, int]] = None, concept_of=None):
    """EAI §3.2：回傳要用的活動（`base` 是世界掛在這位村民的原題）。純函式、可重現。"""
    zone_of = zone_of or {}
    pool = []
    for a in cands:
        if concept_of is not None and concept_of(a) != concept_of(base):
            continue
        if getattr(a, "point_id", None) != base.point_id:
            continue
        if getattr(a, "model", None) != base.model or getattr(a, "model_version", None) != base.model_version:
            continue
        if zone_of.get(a.item_id, getattr(a, "zone_min", 0) or 0) > unlocked_zone:
            continue
        pool.append(a)
    if not pool:
        return base                                         # 零個：回原題
    if len(pool) >= 2 and last_context is not None:
        rest = [a for a in pool if a.context_id != last_context]
        pool = rest or pool                                 # 有其他合格情境才排除上次
    if len(pool) == 1:
        return pool[0]                                      # 只有一個：可重用
    rng = random.Random(f"{seed}:{user}:{base.point_id}:{history_len}")
    return pool[rng.randrange(len(pool))]


# ---------------------------------------------------------------- 個人記憶（eai_v1.npc）

def memory(eai: Mapping, pack_id: str, npc_id: str) -> dict:
    """唯讀：本人在這個包對這位村民的記憶（沒有就是空的）。"""
    return ((eai.get("npc") or {}).get(pack_id) or {}).get(npc_id) or {}


def remember(eai: dict, pack_id: str, npc_id: str, fact: Optional[str] = None,
             context: Optional[str] = None) -> None:
    """就地寫入（呼叫端負責只在工作副本或舊路徑上呼叫）。facts 去重、保留最新 32 筆；contexts 保留最近 8 筆。"""
    m = eai.setdefault("npc", {}).setdefault(pack_id, {}).setdefault(npc_id, {})
    if fact is not None:
        facts = [f for f in m.get("facts", []) if f != fact] + [fact]
        m["facts"] = facts[-FACTS_MAX:]
    if context is not None:
        m["contexts"] = (list(m.get("contexts", [])) + [context])[-CONTEXTS_MAX:]


def memory_line(villager, *, self_done: bool, village_demo: bool) -> Optional[Any]:
    """EAI §3.2：本人完成過 → recall_self；本人沒完成但本島已有示範 → recall_village；否則沒有回憶句。"""
    want = "self_done" if self_done else ("village_demo" if village_demo else None)
    if want is None:
        return None
    return next((ln for ln in (getattr(villager, "memory_lines", None) or ()) if ln.requires == want), None)


def travel_line(pack, npc_id: str, sources: Mapping[str, Iterable[str]]) -> Optional[Any]:
    """SPEC-WORLD §2、AC-EXT-06b：目的包宣告了這位村民的 travel，且本人在來源包仍有效的成果含本包期待的
    對方成果（`partner_achievement_ids`）→ 一句 recall_line（template_id、text）；否則 None。
    `sources = {story_id: [來源包仍有效的成果 ID]}` 由 Hub 依 packs.travels.active_travels 與來源存檔提供。"""
    for t in getattr(pack, "travels", None) or ():
        if t.npc_id != npc_id:
            continue
        valid = set(sources.get(t.story_id) or ())
        if valid & set(t.partner_achievement_ids or ()):
            return t.recall_line
    return None


# ---------------------------------------------------------------- 反問加成鍵（G-6）

def npc_of_encounter(game, encounter_id: str) -> Optional[str]:
    item = game.world.activities.get(encounter_id) if getattr(game, "exp_ai", 0) else None
    if item is None:
        return None
    try:
        return game.pack.activity(item).npc_id
    except KeyError:
        return None


def bonus_key(game, encounter_id: str) -> str:
    """w4-rulings G-6：同一座島同一人同一村民最多 +1。有 npc_id 的村民以 npc_id 計，其他照舊以遭遇計。"""
    return npc_of_encounter(game, encounter_id) or encounter_id


def migrate_bonus(game, keys: Iterable[str]) -> set:
    """讀舊存檔：遭遇鍵能對到 npc_id 的換成 npc_id；對不到的保留原樣（照舊生效、不重發加成）。"""
    return {bonus_key(game, k) if k in game.world.encounters else k for k in keys}
