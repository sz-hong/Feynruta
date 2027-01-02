"""遊戲導演與關主個人化選題的規則（純函式）。

規格：SPEC-EXP-AI §3.4（導演表、關主選題）、SPEC-STRATEGY §2（意圖 → 策略 → 選項）、SPEC-EVENT §3
（``suggested`` 事件）、``docs/plans/w4-learning.md`` 與 ``w4-rulings.md``（裁定 1–4、8、9、X-5～X-8）。

- 不讀時鐘、不讀世界、不碰遊戲亂數；等價選項依 ``seed`` 的雜湊排序（SPEC-STRATEGY §2「獨立種子」）。
- ``DirectorView`` 是本人、一個 (pack, concept) 的小摘要（O(1)）：``build_director_view`` 是全量參考實作，
  ``learning.aggregate.UserHistory.director_view`` 是增量版，兩者必須相等。
- 建議與選題原因只屬於本人（SPEC-EXP-LEARN §6 A7）：呼叫端只能放進本人的訊息與本人的 ``suggested`` 事件。"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Protocol, Sequence

from .events import NON_ASSESSED_VERBS, SETTLE_VERBS, TRANSFER_VERBS, derive_flags, order_key, readable
from .metrics import BASIS_MAX, _first_candidate, _memberships, next_step

__all__ = ["DirectorView", "SureWrong", "Option", "Suggestion", "BossCandidate", "build_director_view", "direct",
           "pick_boss_items", "suggested_fields", "boss_suggested_fields", "BOSS_REASON", "BOSS_REASON_ITEM", "TRIGGERS",
           "INTENT_ROWS", "REASON_TEMPLATES"]

TRIGGERS = ("zone_entered", "encounter_done", "peer_ended", "free_explore")     # §3.4：只在這四個時點更新

# §3.4 導演表（由上往下取第一個可解析的意圖）：(intent, reason_key)
INTENT_ROWS = (
    ("counterexample", "director.sure_wrong"),     # 1 未解決的信心 3 答錯
    ("scaffold", "director.two_not_ok"),           # 2 最近兩次正式首答都未完全答對
    ("no_typing", "director.two_skips"),           # 3 同概念最近兩次文字反問都明確跳過（裁定 1、3）
    ("vary_context", "director.two_indep_ok"),     # 4 最近兩次正式首答都無協助答對
)
FALLBACK_REASON = "director.fallback"               # 5 沒有足夠紀錄：沿用現有下一步提示（裁定 2）
BOSS_REASON = "boss.sure_wrong_new_context"         # 關主第一級：同一重點的新情境
BOSS_REASON_ITEM = "boss.sure_wrong_new_item"       # 關主第二級：沒有新情境時，同一重點、本人沒結算過的題（W4-SEC-8）

# 本人日誌的「選題原因」：只描述行為，不評論能力（SPEC-EXP-LEARN §3.5）
REASON_TEMPLATES: dict[str, str] = {
    "director.sure_wrong": "上次你很有把握的一題結果和預想不同，先找一個能驗證它的反例。",
    "director.two_not_ok": "最近兩題都還沒完全答對，換成教具或一次只改一個條件來看。",
    "director.two_skips": "最近兩次反問都先跳過了，這次改用不必打字的證據或排列任務。",
    "director.two_indep_ok": "最近兩題都自己答對了，換一個不同的場景用同一個道理。",
    "director.fallback": "依你目前的紀錄，沿用下一步建議。",
    BOSS_REASON: "這一回合給你換了新情境，驗證你上次很有把握的那個想法。",
    BOSS_REASON_ITEM: "換個例子，看看上次的想法還適用嗎？",     # W6-8：PM 2026-12-26 核可（W4-SEC-8）
}


# ================================================================ 摘要

@dataclass(frozen=True)
class SureWrong:
    point_id: str
    basis: tuple[str, ...]            # 未解決的信心 3 獨立答錯（最近 BASIS_MAX 筆）
    contexts: frozenset               # 本人在這個重點已結算過的 context_id（判定「新情境」）
    items: frozenset = frozenset()    # 本人在這個重點已結算過的 item_id（關主第二級「沒結算過的題」；W4-SEC-8）
    known: bool = True                # W6-R12：歷程已知（沒有不知道是哪一題的已結算舊列）；不明 → 關主兩級都不宣稱「新」


@dataclass(frozen=True)
class DirectorView:
    pack_id: str
    concept_id: str
    sure_wrong: tuple[SureWrong, ...] = ()                  # 依主題包重點順序
    firsts: tuple[tuple[str, str, bool, str], ...] = ()     # 最近兩次正式首答 (event_id, verdict, independent, point_id)
    followups: tuple[tuple[str, str, str], ...] = ()        # 最近兩次 followup_offered (event_id, outcome, point_id)
    next: Optional[dict] = None                             # metrics.next_step 的結果（第 5 列）


def is_formal_first(e: Mapping) -> bool:
    """§3.4 表頭的「正式首答」（第 1、2、4 列，裁定 1）：is_first 的 predicted／answered，
    排除 AI 段落、重講與反問；受助也算（裁定 4）。e 須已帶 flags。"""
    return _first_candidate(e)


def is_director_followup(e: Mapping) -> bool:
    """導演第 3 列讀的追問：學徒與村民的文字反問。迷霧怪追問（asker monster）屬於概念、沒有重點可指，
    不進第 3 列（不得產生 point_id 為空的建議目標，W5 G08 協調者裁定）。"""
    return e["verb"] == "followup_offered" and e.get("asker") != "monster"


def build_director_view(events: Iterable[Mapping], *, pack_id: str, concept_id: str, point_order: Sequence[str],
                        due_points: Iterable[str] = (), items: Optional[Mapping] = None) -> DirectorView:
    """全量參考實作：本人全部事件 → 一個概念的 DirectorView。due_points：本概念有到期錯題的重點。"""
    evs, _ = readable(events)
    mine = sorted((e for e in evs if e.get("pack_id") == pack_id and e.get("concept_id") == concept_id),
                  key=order_key)
    assessed = [e for e in mine if e["verb"] not in NON_ASSESSED_VERBS]
    derived = derive_flags(assessed, items or {})
    member = _memberships(derived)
    firsts = tuple((e["event_id"], e["verdict"], e["flags"]["independent"], e["point_id"])
                   for e in derived if is_formal_first(e))[-2:]
    followups = tuple((e["event_id"], e["followup_outcome"], e["point_id"])
                      for e in mine if is_director_followup(e))[-2:]
    sw = []
    for pid in point_order:
        evp = [e for e in derived if e.get("point_id") == pid and not e["flags"]["ai_item"]]
        hits = [e["event_id"] for e in evp
                if "sure_wrong" in member.get(e["event_id"], ()) and e["verdict"] == "wrong"
                and not any(x["verb"] in TRANSFER_VERBS and x["flags"]["independent"] and x["verdict"] == "ok"
                            and order_key(x) > order_key(e) for x in evp)]
        if hits:
            ctx = frozenset(e.get("context_id") for e in evp if e["verb"] in SETTLE_VERBS) - {None}
            its = frozenset(e.get("item_id") for e in evp if e["verb"] in SETTLE_VERBS)
            sw.append(SureWrong(pid, tuple(hits[-BASIS_MAX:]), ctx, its - {None}, None not in its))
    nxt = next_step(list(point_order), mine, due_points=set(due_points), items=items or {})
    return DirectorView(pack_id, concept_id, tuple(sw), firsts, followups, nxt)


# ================================================================ 導演

class StrategySpec(Protocol):
    """content-model 的策略登錄（backend/packs/strategies.py）：涵蓋的意圖（含退回時的 next.* 範本 ID，
    裁定 8）與是否需要打字。"""
    intents: Iterable[str]
    typing: bool


@dataclass(frozen=True)
class Option:
    """lab-engine 從世界組出的可用選項（已解鎖、未佔用）。strategy_ids：此選項可用的策略。"""
    option_id: str
    concept_id: str
    point_ids: tuple[str, ...]
    strategy_ids: tuple[str, ...]


@dataclass(frozen=True)
class Suggestion:
    intent: Optional[str]             # None＝第 5 列（沿用下一步提示）
    template_id: str                  # director.<intent> 或 next.*
    reason_key: str
    strategy_id: Optional[str]
    option_id: Optional[str]          # 第 5 列不指定選項（照舊由呼叫端依 template_id 決定）
    point_id: Optional[str]
    basis: tuple[str, ...]


def _rank(seed: str, option_id: str) -> str:
    return hashlib.sha256(f"{seed}\x00{option_id}".encode()).hexdigest()


def _matched_rows(view: DirectorView) -> list[tuple[str, str, Optional[str], tuple]]:
    """成立的列（依序）：(intent, reason_key, point_id, basis)。"""
    out = []
    f = view.firsts
    if view.sure_wrong:
        s = view.sure_wrong[0]
        out.append(("counterexample", "director.sure_wrong", s.point_id, s.basis))
    if len(f) == 2 and all(x[1] in ("wrong", "partial") for x in f):
        out.append(("scaffold", "director.two_not_ok", f[-1][3], tuple(x[0] for x in f)))
    fu = view.followups
    if len(fu) == 2 and all(x[1] == "skipped" for x in fu):
        out.append(("no_typing", "director.two_skips", fu[-1][2], tuple(x[0] for x in fu)))
    if len(f) == 2 and all(x[1] == "ok" and x[2] for x in f):
        out.append(("vary_context", "director.two_indep_ok", f[-1][3], tuple(x[0] for x in f)))
    return out


def _spec(strategies: Mapping, sid: str):
    s = strategies.get(sid)
    if s is None:
        return None, False
    intents = s["intents"] if isinstance(s, Mapping) else s.intents
    typing = s.get("typing", False) if isinstance(s, Mapping) else s.typing
    return frozenset(intents), bool(typing)


def direct(view: DirectorView, *, trigger: str, options: Sequence[Option], strategies: Mapping,
           strategy_order: Sequence[str], seed: str) -> Optional[Suggestion]:
    """§3.4：依導演表取第一個「有相容選項」的意圖；SPEC-STRATEGY §2：依教材 strategy_ids 順序取第一個
    涵蓋該意圖的策略，等價選項依 seed 雜湊排序。都沒有則第 5 列沿用 view.next；再沒有就不建議（None）。
    第 3 列只接受不需打字的策略；第 1 列的選項必須涵蓋該重點。"""
    if trigger not in TRIGGERS:
        raise ValueError(f"director only updates at {TRIGGERS}, not {trigger!r}")
    for intent, reason, pid, basis in _matched_rows(view):
        for sid in strategy_order:
            intents, typing = _spec(strategies, sid)
            if intents is None or intent not in intents or (intent == "no_typing" and typing):
                continue
            cands = [o for o in options if sid in o.strategy_ids and o.concept_id == view.concept_id
                     and (intent != "counterexample" or pid in o.point_ids)]
            if cands:
                pick = min(cands, key=lambda o: _rank(seed, o.option_id))
                return Suggestion(intent, f"director.{intent}", reason, sid, pick.option_id, pid, basis[-BASIS_MAX:])
    n = view.next
    if n is None:
        return None
    sid = next((s for s in strategy_order if n["template_id"] in (_spec(strategies, s)[0] or ())), None)
    return Suggestion(None, n["template_id"], FALLBACK_REASON, sid, None, n["point_id"],
                      tuple(n["basis"][-BASIS_MAX:]))


def suggested_fields(s: Suggestion, *, trigger: str, concept_id: str) -> dict:
    """寫 ``suggested`` 事件（SPEC-EVENT §3）的動詞欄位；呼叫端補共用欄位與 event_id。"""
    out = {"concept_id": concept_id, "source": "director", "trigger": trigger, "reason_key": s.reason_key,
           "template_id": s.template_id, "basis": list(s.basis[-BASIS_MAX:])}
    if s.intent is not None:
        out["intent"] = s.intent
    if s.point_id is not None:
        out["point_id"] = s.point_id
    if s.strategy_id is not None:
        out["strategy_id"] = s.strategy_id
    if s.option_id is not None:
        out["encounter_id"] = s.option_id
    return out


# ================================================================ 關主個人化選題（AC-EAI-07 P1）

@dataclass(frozen=True)
class BossCandidate:
    slot: int                         # 原出題順序（offset）
    point_id: Optional[str]
    item_id: str
    context_id: Optional[str]


def _new_context(c: BossCandidate, sw: SureWrong) -> bool:
    return (sw.known and c.point_id == sw.point_id and c.context_id is not None
            and c.context_id not in sw.contexts)


def _new_item(c: BossCandidate, sw: SureWrong) -> bool:
    return sw.known and c.point_id == sw.point_id and c.item_id not in sw.items


_BOSS_TIERS = ((_new_context, BOSS_REASON), (_new_item, BOSS_REASON_ITEM))


def pick_boss_items(views: Mapping[str, DirectorView], *, players: Sequence[str], concept_id: str,
                    candidates: Sequence[BossCandidate]) -> dict[str, tuple[int, Optional[str]]]:
    """AC-EAI-07（P1；W4-SEC-8）：這一回合每位在場者各一題。全隊的 (概念, 題型) 由 lab-engine 照舊決定，這裡不改。

    candidates：lab-engine 照舊用 boss_round_question 依 offset 產生的同型候選（保持遊戲亂數序列），
    slot 即 offset；可以比人數多——slot < len(players) 是「原出題」（須每人一個），其餘只供個人化選題。
    players：b["alive"] 的順序。views：本人在本回合概念的 DirectorView。

    「個人化」只給本人在本概念有未解決信心 3 答錯（sure_wrong）的重點，候選須同一 point_id：
    1. 第一級（BOSS_REASON）：候選帶 context_id，且本人在此重點沒結算過這個情境（沒有 context_id 不判新，裁定 6）。
    2. 第二級（BOSS_REASON_ITEM）：第一級之後仍沒有題的人；候選的 item_id 本人在此重點沒結算過（SureWrong.items）。
    公平：先依 players 順序把所有人的第一級挑完，再依 players 順序挑第二級（一位玩家的第二級不搶別人的第一級）；
    每人依 sure_wrong 的重點順序取第一個符合、未被取走的候選（slot 小者先）。
    3. 其餘人依 players 順序取最小的未被取走的「原出題」slot，原因 None；額外候選不給未個人化的人。
       沒有任何個人化時結果等於原出題順序。
    彼此不重複、不用亂數、與 candidates 的排列無關。原因只回給本人，呼叫端不得放進共用狀態。
    原出題少於人數時 ValueError（每人一題、彼此不同）。"""
    by_slot = sorted(candidates, key=lambda c: c.slot)
    original = [c for c in by_slot if c.slot < len(players)]
    if len(original) < len(players):
        raise ValueError("boss round needs one candidate per player")
    taken: set[int] = set()
    out: dict[str, tuple[int, Optional[str]]] = {}
    for fits, reason in _BOSS_TIERS:
        for u in players:
            v = views.get(u)
            if u in out or v is None or v.concept_id != concept_id:
                continue
            for sw in v.sure_wrong:
                c = next((c for c in by_slot if c.slot not in taken and fits(c, sw)), None)
                if c is not None:
                    out[u] = (c.slot, reason)
                    taken.add(c.slot)
                    break
    for u in players:
        if u not in out:
            c = next(c for c in original if c.slot not in taken)   # 未個人化的人數 ≤ 剩下的原出題數
            out[u] = (c.slot, None)
            taken.add(c.slot)
    return {u: out[u] for u in players}


def boss_suggested_fields(view: DirectorView, cand: BossCandidate, reason: Optional[str] = None) -> dict:
    """本人的 ``suggested {source: boss}`` 事件欄位（SPEC-EVENT §3）：只寫進本人的證據，供本人日誌查原因。

    reason：pick_boss_items 實際用的原因（建議傳入）；省略時依同樣的分級推回（第一級 → BOSS_REASON，
    否則第二級 → BOSS_REASON_ITEM）。suggested 不評量：不影響任何指標、分母或遷移判定。"""
    sw = next((s for s in view.sure_wrong if s.point_id == cand.point_id), None)
    if reason is None:
        reason = next((r for fits, r in _BOSS_TIERS if sw is not None and fits(cand, sw)), BOSS_REASON)
    out = {"concept_id": view.concept_id, "source": "boss", "trigger": "boss_round", "reason_key": reason,
           "item_id": cand.item_id, "basis": list(sw.basis[-BASIS_MAX:]) if sw else []}
    if cand.point_id is not None:
        out["point_id"] = cand.point_id
    return out
