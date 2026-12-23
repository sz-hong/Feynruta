"""G10 回港與再登島（W5；docs/plans/w5-g10.md；w4-rulings W5-1..W5-10）。

- 回港卡（SPEC-JOURNEY §3）：離島時依本趟結束時的 analysis（SPEC-EXP-LEARN §3.5 的逐概念「下一步」）選**一張**
  私人卡，存進本人存檔 ``eai_v1.port.card``；Hub 在離房後與 ``HARBOR_ENTER`` 時從存檔送出（W5-1，G01）。
- 選擇（``EXP_PORT_CHOICE``，訊息名待 G01 定案）：``apply_choice`` 是給 Hub 呼叫的純函式。只有明確 ``decline``
  算拒絕（W5-2），寫進 ``port.declined``，之後的卡與登島目標都排除它。
- 再登島（W5-3）：``landing_goal`` 每趟算一次後凍結，放 ``EXP_STATE.private.landing_goal``；以新島的教材、
  鎖區與占用重新檢查，不可行就換同目標的可行任務，再沒有就是 None（自由探索），不假裝有新內容。
- 回顧（AC-JNY-08）：規則句先上；``exp_recap`` 生成結果只有「合法且在本人畫面關閉前到達並展示」才採用。
- 旗標 ``port_cards``（W5-9，預設關）；一般房什麼都不做（W5-8）；``cross_pack_recall`` 不影響（W5-6）。

兩張依賴別組的卡留接縫（W5-4、W5-5）：``transfer_seam``（content-model：未見的第二情境）與 ``teach_seam``
（companion：學徒示範、玩家檢查）。預設都回「沒有」，所以不出遷移卡與教學徒卡。
"""
from __future__ import annotations

import hashlib
import logging
from typing import Callable, Iterable, Mapping, Optional, Sequence

log = logging.getLogger(__name__)

PORT_FLAG = "port_cards"
PORT_KEY = "port"
DECLINED_MAX = 16

# SPEC-EXP-LEARN §3.5 的順序（已到期者優先）；同級依主題包章節（概念）與重點順序
NEXT_ORDER = ("next.lesson_due", "next.sure_wrong", "next.supported", "next.try_yourself", "next.transfer")
CARD_KIND = {"next.lesson_due": "lesson_due", "next.sure_wrong": "sure_wrong", "next.supported": "supported_retry",
             "next.try_yourself": "try_yourself", "next.transfer": "transfer"}
TEACH_KIND, TEACH_TEMPLATE = "teach_check", "port.teach_check"
# SPEC-JOURNEY §3 的邀請句（只描述行為；重點名稱由程式插入）
CARD_TEXT = {
    "lesson_due": "錯題本裡「{name}」到了再挑戰的時間，下次登島自己答一次看看？",
    "sure_wrong": "上次你很有把握的「{name}」結果和預想不同，下次換個情境驗證看看？",
    "supported_retry": "上次你在提示後完成了「{name}」，這次能自己選出公平的比較嗎？",
    "try_yourself": "這次你看了大家怎麼做「{name}」，下次要自己試一次嗎？",
    "transfer": "你已經能用「{name}」答對了，下次換一個新的情境試試？",
    TEACH_KIND: "學徒想用「{name}」幫村民的忙，你要檢查牠的做法嗎？",
}
NO_TYPING_KINDS = ("villager",)        # 再登島：教具（world.activities）優先；文字村民其次


def _no_transfer(pack, concept_id: str, point_id: str, seen_contexts: Iterable[str]) -> Optional[str]:
    """W5-5 接縫：content-model 確認有未見的第二情境前，一律沒有（不出遷移卡）。"""
    return None


def _no_teach(eai: Mapping, pack, concept_id: str, point_id: str) -> bool:
    """W5-4 接縫：companion 補「學徒示範、玩家檢查」的規則 API 前，一律沒有（不出教學徒卡）。"""
    return False


def port_state(eai: dict) -> dict:
    st = eai.get(PORT_KEY)
    if not isinstance(st, dict):
        st = {}
    st.setdefault("card", None)
    st.setdefault("declined", [])
    st.setdefault("last_context", {})
    st.setdefault("recap_used", [])
    return st


def _key(kind: str, concept_id: str, point_id: Optional[str]) -> list:
    return [kind, concept_id, point_id or ""]


def card_id_for(visit_id: str) -> str:
    return "pc_" + hashlib.sha256(f"port:{visit_id}".encode()).hexdigest()[:16]


def choose_card(analysis: Optional[Mapping], pack, *, eai: Mapping, declined: Sequence, visit_id: str,
                created_at, transfer_seam: Callable = _no_transfer, teach_seam: Callable = _no_teach,
                seen_contexts: Optional[Mapping] = None) -> dict:
    """一張回港卡。候選：每個概念的 analysis.next（§3.5），依 NEXT_ORDER、概念與重點的主題包順序排序；
    排除已拒絕的 (kind, concept, point)；遷移卡要有未見情境（接縫）。都沒有時看教學徒卡（接縫），
    再沒有就是 kind none（只顯示回大廳）。純函式。"""
    declined_set = {tuple(d) for d in declined}
    order = {c.concept_id: i for i, c in enumerate(pack.concepts)}
    point_rank = {(c.concept_id, p.point_id): j for c in pack.concepts for j, p in enumerate(c.points)}
    cands = []
    for c in (analysis or {}).get("concepts", []) or []:
        n = c.get("next")
        cid = c.get("concept_id")
        if not n or cid not in order or n.get("template_id") not in CARD_KIND:
            continue
        pid = n.get("point_id")
        kind = CARD_KIND[n["template_id"]]
        if tuple(_key(kind, cid, pid)) in declined_set:
            continue
        ctx = None
        if kind == "transfer":
            ctx = transfer_seam(pack, cid, pid, (seen_contexts or {}).get(f"{cid}:{pid}", ()))
            if ctx is None:
                continue                                  # W5-5：沒有未見的第二情境 → 不出遷移卡
        cands.append((NEXT_ORDER.index(n["template_id"]), order[cid], point_rank.get((cid, pid), 999),
                      kind, n["template_id"], cid, pid, list(n.get("basis") or [])[-10:], ctx))
    base = {"card_id": card_id_for(visit_id), "visit_id": visit_id, "created_at": created_at, "state": "offered"}
    if cands:
        _, _, _, kind, tid, cid, pid, basis, ctx = min(cands)
        return {**base, "kind": kind, "template_id": tid, "reason_key": tid, "basis": basis,
                "target": {"concept_id": cid, "point_id": pid, **({"context_id": ctx} if ctx else {})},
                "text": _text(pack, kind, cid, pid)}
    for c in pack.concepts:                                # 教學徒卡：§3.5 沒有可行項時（W5-4 接縫）
        for p in c.points:
            if tuple(_key(TEACH_KIND, c.concept_id, p.point_id)) in declined_set:
                continue
            if teach_seam(eai, pack, c.concept_id, p.point_id):
                return {**base, "kind": TEACH_KIND, "template_id": TEACH_TEMPLATE, "reason_key": TEACH_TEMPLATE,
                        "basis": [], "target": {"concept_id": c.concept_id, "point_id": p.point_id},
                        "text": _text(pack, TEACH_KIND, c.concept_id, p.point_id)}
    return {**base, "kind": "none", "template_id": "port.none", "reason_key": "port.none", "basis": [],
            "target": None, "text": ""}


def _text(pack, kind: str, cid: str, pid: Optional[str]) -> str:
    try:
        name = pack.concept(cid).point(pid).name if pid else pack.concept(cid).name
    except Exception:
        name = ""
    return CARD_TEXT[kind].format(name=name)[:200]


def card_public(card: Optional[Mapping]) -> Optional[dict]:
    """EXP_PORT_CARD（暫定）的內容：不帶 basis（事件 ID）、visit_id、狀態。"""
    if not card:
        return None
    return {k: card.get(k) for k in ("card_id", "kind", "template_id", "text", "target", "reason_key")}


def apply_choice(eai: dict, card_id: str, action: str) -> bool:
    """給 Hub（港口）呼叫：accept → chosen；decline → 寫進 declined（W5-2，只有明確拒絕才算）。
    卡不是這張、或已不是 offered → False（冪等，不改）。"""
    if action not in ("accept", "decline"):
        raise ValueError(f"unknown port choice {action!r}")
    st = port_state(eai)
    card = st["card"]
    if not card or card.get("card_id") != card_id or card.get("state") != "offered":
        return False
    if action == "accept":
        card["state"] = "chosen"
    else:
        card["state"] = "declined"
        t = card.get("target") or {}
        if card.get("kind") not in (None, "none"):
            st["declined"] = (st["declined"] + [_key(card["kind"], t.get("concept_id", ""), t.get("point_id"))])[-DECLINED_MAX:]
    eai[PORT_KEY] = st
    return True


# ---------------------------------------------------------------------- 回顧（AC-JNY-08）

def rule_recap(analysis: Optional[Mapping], events: Sequence[Mapping], pack) -> dict:
    """規則句回顧：首屏「一項具體成功、一次修正和下一步」（client-ui §2）。事實只取本人本趟的結算事件，
    fact_id 是事件 ID；沒有就不列（不創造沒做過的事）。"""
    facts = []
    ok = next((e for e in events if e.get("verb") in ("predicted", "answered", "provided_evidence", "variant")
               and e.get("verdict") == "ok" and e.get("point_id")), None)
    if ok is not None:
        facts.append({"fact_id": ok["event_id"], "kind": "success",
                      "text": f"你自己完成了「{_point_name(pack, ok)}」。"})
    fix = next((e for e in events if e.get("verb") in ("variant", "provided_evidence") and e.get("verdict") == "ok"
                and e is not ok and e.get("point_id")), None)
    if fix is not None:
        facts.append({"fact_id": fix["event_id"], "kind": "repair",
                      "text": f"你修正了「{_point_name(pack, fix)}」的做法。"})
    return {"facts": facts, "source": "rule"}


def _point_name(pack, e: Mapping) -> str:
    try:
        return pack.concept(e["concept_id"]).point(e["point_id"]).name
    except Exception:
        return ""


def adopt_recap(rule: Mapping, result: Optional[Mapping], *, user: str, visit_id: str, shown_open: bool,
                templates: Mapping[str, str]) -> tuple[dict, Optional[str]]:
    """``exp_recap`` 生成結果（SPEC-AI G10 契約）：``{fact_id, template_id, slots, user, visit_id}``。
    合法＝事實屬於本人本趟規則回顧、範本在白名單、slots 只填文字（不改數字）；且本人回顧畫面仍開著（shown_open）。
    回傳（要展示的回顧, reject_reason 或 None）。不合法或遲到 → 原規則回顧不變（遲到不換畫面）。"""
    if result is None:
        return dict(rule), "timeout"
    if not shown_open:
        return dict(rule), "late"
    if result.get("user") != user or result.get("visit_id") != visit_id:
        return dict(rule), "cross_user"
    fact = next((f for f in rule.get("facts", []) if f["fact_id"] == result.get("fact_id")), None)
    if fact is None:
        return dict(rule), "unknown_fact"
    tpl = templates.get(result.get("template_id"))
    slots = result.get("slots") or {}
    if tpl is None or not isinstance(slots, dict):
        return dict(rule), "bad_template"
    if any(not isinstance(v, str) or any(ch.isdigit() for ch in v) for v in slots.values()):
        return dict(rule), "changed_numbers"
    try:
        text = tpl.format(**slots)[:200]
    except (KeyError, IndexError):
        return dict(rule), "bad_template"
    facts = [{**f, "text": text} if f["fact_id"] == fact["fact_id"] else dict(f) for f in rule["facts"]]
    return {"facts": facts, "source": "ai"}, None


# ---------------------------------------------------------------------- 再登島（AC-JNY-07）

def goal_id_for(visit_id: str, encounter_id: Optional[str]) -> str:
    return "lg_" + hashlib.sha256(f"goal:{visit_id}:{encounter_id}".encode()).hexdigest()[:16]


def contexts_seen(events: Iterable[Mapping]) -> dict:
    """本趟本人看過的情境：{"concept:point": context_id}（最後一筆為準），供未見情境與排除上次。"""
    out = {}
    for e in events:
        if e.get("context_id") and e.get("concept_id") and e.get("point_id"):
            out[f"{e['concept_id']}:{e['point_id']}"] = e["context_id"]
    return out


class PortMixin:
    """ExpeditionGame 的 G10 接線。只在擴充房且 ``port_cards`` 開啟時動作（W5-8、W5-9）。"""

    def _port_on(self) -> bool:
        return bool(self.exp_ai) and bool(self.flags.get(PORT_FLAG))

    # ------------------------------------------------------------ 離島：算卡（W5-1，Hub 投遞）
    def _port_on_remove(self, p) -> None:
        if not self._port_on():
            return
        try:
            st = port_state(p.eai)
            st["last_context"] = {**st["last_context"], **contexts_seen(p.events_mem)}
            card = choose_card(self.analysis_for(p), self.pack, eai=p.eai, declined=st["declined"],
                               visit_id=p.visit_id or "", created_at=round(self.clock(), 3),
                               transfer_seam=self._port_transfer_seam, teach_seam=self._port_teach_seam,
                               seen_contexts={k: (v,) for k, v in st["last_context"].items()})
            st["card"] = card
            p.eai[PORT_KEY] = st
        except Exception:                                   # 算卡失敗不影響離島與存檔（不記作答文字）
            log.exception("port: card failed")

    # 接縫（W5-4、W5-5）：別組交付後以子類別／指派覆寫
    def _port_transfer_seam(self, pack, concept_id, point_id, seen):
        return _no_transfer(pack, concept_id, point_id, seen)

    def _port_teach_seam(self, eai, pack, concept_id, point_id):
        return _no_teach(eai, pack, concept_id, point_id)

    def port_card_of(self, user: str, save: Optional[Mapping]) -> Optional[dict]:
        """給 Hub：存檔中 offered 的卡（EXP_PORT_CARD 的內容）；沒有或已處理 → None。"""
        card = (((save or {}).get("eai_v1") or {}).get(PORT_KEY) or {}).get("card")
        if not card or card.get("state") != "offered":
            return None
        return card_public(card)

    # ------------------------------------------------------------ 再登島：目標（W5-3，同趟凍結）
    def _port_on_add(self, p) -> None:
        p.landing_goal = None
        if not self._port_on():
            return
        st = port_state(p.eai) if isinstance(p.eai.get(PORT_KEY), dict) else None
        card = (st or {}).get("card")
        if not card or card.get("state") != "chosen" or not card.get("target"):
            return
        enc, swapped = self._port_find(p, card)
        card["state"] = "free" if enc is None else ("swapped" if swapped else "landed")
        card["landed_visit"] = p.visit_id
        if enc is None:
            return                                          # 沒有可行任務 → 自由探索，不假裝有新內容
        p.landing_goal = {"goal_id": goal_id_for(p.visit_id or "", enc.encounter_id), "kind": card["kind"],
                          "encounter_id": enc.encounter_id, "zone": enc.zone, "template_id": card["template_id"],
                          "text": card["text"], "from_card": True}

    def _port_find(self, p, card) -> tuple:
        """新島上可行的任務：同重點的教具（原活動）→ 同重點的村民（同目標換任務）→ 無。
        可行＝在島上、已開區、本趟未完成、沒被占用。回傳 (encounter | None, 是否換過)。"""
        t = card["target"]
        cid, pid = t.get("concept_id"), t.get("point_id")
        encs = sorted(self.world.encounters.values(), key=lambda e: e.encounter_id)

        def ok(e) -> bool:
            return (e.concept_id == cid and self._unlocked(p, e) and e.encounter_id not in p.done
                    and e.encounter_id not in self.busy)

        for e in encs:
            item = self.world.activities.get(e.encounter_id)
            if item and ok(e):
                try:
                    if self.pack.activity(item).point_id == pid:
                        return e, False
                except KeyError:
                    continue
        for e in encs:
            if e.kind == "villager" and e.encounter_id not in self.world.activities and ok(e) \
                    and (e.ref or {}).get("point_id") == pid:
                return e, True
        return None, False

    def landing_goal_of(self, p) -> Optional[dict]:
        return getattr(p, "landing_goal", None) if self._port_on() else None

    # ------------------------------------------------------------ 回顧（AC-JNY-08）
    def recap_for(self, p) -> Optional[dict]:
        """EXP_CLEAR／EXP_LOG 的 recap。同趟第一次展示後凍結（回顧不能改寫已展示的事實）。"""
        if not self._port_on():
            return None
        shown = getattr(p, "recap_shown", None)
        if shown is not None and shown.get("visit_id") == p.visit_id:
            return shown["recap"]
        recap = rule_recap(self.analysis_for(p), list(p.events_mem), self.pack)
        p.recap_shown = {"visit_id": p.visit_id, "recap": recap, "open": True}
        return recap

    def recap_group(self, user: str) -> Optional[str]:
        """W5-7：固定分組由 Hub（G01）放進 learning_ctx；lab-engine 只讀，不自行分組。鍵名暫定。"""
        return (self.learning_ctx.get(user) or {}).get("ai_group")

    def port_recap_result(self, user: str, result: Optional[Mapping], templates: Mapping[str, str]) -> dict:
        """exp_recap 結果到達（G01 AI 佇列回呼；介面暫定）。回 {adopted, reject_reason, recap}。
        已離島、未展示、分組為 control → 不採用、畫面不換。採用時記進 port.recap_used（每趟最多 1 次）。"""
        p = self.players.get(user)
        shown = getattr(p, "recap_shown", None) if p is not None else None
        if p is None or not self._port_on() or shown is None or shown.get("visit_id") != (result or {}).get("visit_id"):
            return {"adopted": False, "reject_reason": "late", "recap": None}
        if self.recap_group(user) == "control":
            return {"adopted": False, "reject_reason": "control_group", "recap": shown["recap"]}
        st = port_state(p.eai)
        if shown.get("adopted"):
            return {"adopted": False, "reject_reason": "once_per_visit", "recap": shown["recap"]}
        recap, why = adopt_recap(shown["recap"], result, user=user, visit_id=p.visit_id or "",
                                 shown_open=bool(shown.get("open")), templates=templates)
        if why is not None:
            return {"adopted": False, "reject_reason": why, "recap": shown["recap"]}
        shown["recap"], shown["adopted"] = recap, True
        st["recap_used"] = (st["recap_used"] + [result["fact_id"]])[-DECLINED_MAX:]
        p.eai[PORT_KEY] = st
        return {"adopted": True, "reject_reason": None, "recap": recap}
