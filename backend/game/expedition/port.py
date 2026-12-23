"""G10 回港與再登島（W5；docs/plans/w5-g10.md；w4-rulings W5-1..W5-10）。

- 回港卡（SPEC-JOURNEY §3）：離島時依本趟結束時的 analysis（SPEC-EXP-LEARN §3.5 的逐概念「下一步」）選**一張**
  私人卡，存進本人存檔 ``eai_v1.port.card``；Hub 在離房後與 ``HARBOR_ENTER`` 時從存檔送出（W5-1，G01）。
- 選擇（``EXP_PORT_CHOICE``，訊息名待 G01 定案）：``apply_choice`` 是給 Hub 呼叫的純函式。只有明確 ``decline``
  算拒絕（W5-2），寫進 ``port.declined``，之後的卡與登島目標都排除它。
- 再登島（W5-3）：``landing_goal`` 每趟算一次後凍結，放 ``EXP_STATE.private.landing_goal``；以新島的教材、
  鎖區與占用重新檢查，不可行就換同目標的可行任務，再沒有就是 None（自由探索），不假裝有新內容。
- 回顧（AC-JNY-08）：規則句先上；``exp_recap`` 生成結果只有「合法且在本人畫面關閉前到達並展示」才採用。
- 旗標 ``port_cards``（W5-9，預設關）；一般房什麼都不做（W5-8）；``cross_pack_recall`` 不影響（W5-6）。

遷移卡用 G02 的 ``Pack.transfer_contexts``（只取 reverse，W5-11）；教學徒卡用 companion 的 teach_check API（W5-4）。
兩者共用「已見」：``port.last_context`` 的情境＋本人實際被展示過的變式（W5-12）。
"""
from __future__ import annotations

import copy
import hashlib
import logging
from typing import Callable, Iterable, Mapping, Optional, Sequence

from shared.protocol import ErrorCode, ProtocolError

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
    "transfer": "你已經能用「{name}」答對了，下次換一個新的情境試試：",
    TEACH_KIND: "學徒想用「{name}」幫村民的忙，你要檢查牠的做法嗎？",
}
FREE_TEMPLATE = "port.free"
FREE_TEXT = "這座島上沒有找到上次說好的任務，自由探索看看吧。"   # W5-17：只描述行為
NO_TYPING_KINDS = ("villager",)        # 再登島：教具（world.activities）優先；文字村民其次


def transfer_context(pack, concept_id: str, point_id: str, seen: Iterable[str]):
    """W5-5、W5-11：G02 的 ``Pack.transfer_contexts``（永不回探針；待審包回空）只取 variant_kind 含 reverse 者，
    第一個；沒有 → None（不出遷移卡，退到下一優先）。"""
    try:
        ctxs = pack.transfer_contexts(concept_id, point_id, seen=tuple(seen))
    except Exception:
        log.exception("port: transfer_contexts failed")
        return None
    return next((t for t in ctxs if "reverse" in t.variant_kind), None)


def teach_point(eai: Mapping, pack, concept_id: str, seen: Iterable[str]) -> Optional[str]:
    """W5-4：companion 的 teach_check_start（純讀取）有可玩互動 → 示範的重點；否則 None。"""
    from . import apprentice
    try:
        tc = apprentice.teach_check_start(eai, pack, concept_id=concept_id, seen_variant_ids=tuple(seen))
    except Exception:
        log.exception("port: teach_check_start failed")
        return None
    return tc.state["point_id"] if tc is not None else None


def port_state(eai: dict) -> dict:
    st = eai.get(PORT_KEY)
    if not isinstance(st, dict):
        st = {}
    st.setdefault("card", None)
    st.setdefault("declined", [])
    st.setdefault("last_context", {})
    st.setdefault("recap_used", [])
    st.setdefault("seen_variants", [])
    return st


SEEN_MAX = 64


def seen_of(st: Mapping) -> list:
    """W5-11、W5-12：已見＝上一趟看過的情境＋本人實際被展示過的變式（更正變式、學徒新場景）。"""
    return list(dict.fromkeys(list((st.get("last_context") or {}).values()) + list(st.get("seen_variants") or [])))


def _key(kind: str, concept_id: str, point_id: Optional[str]) -> list:
    return [kind, concept_id, point_id or ""]


def card_id_for(visit_id: str) -> str:
    return "pc_" + hashlib.sha256(f"port:{visit_id}".encode()).hexdigest()[:16]


def choose_card(analysis: Optional[Mapping], pack, *, eai: Mapping, declined: Sequence, visit_id: str,
                created_at, seen: Iterable[str] = (), transfer_seam: Callable = transfer_context,
                teach_seam: Callable = teach_point) -> dict:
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
            ctx = transfer_seam(pack, cid, pid, seen)
            if ctx is None:
                continue                                  # W5-5、W5-11：沒有未見的反推情境 → 不出遷移卡
        cands.append((NEXT_ORDER.index(n["template_id"]), order[cid], point_rank.get((cid, pid), 999),
                      kind, n["template_id"], cid, pid, list(n.get("basis") or [])[-10:], ctx))
    base = {"card_id": card_id_for(visit_id), "visit_id": visit_id, "created_at": created_at, "state": "offered"}
    seen = list(seen)
    if cands:
        _, _, _, kind, tid, cid, pid, basis, ctx = min(cands, key=lambda c: c[:7])
        target = {"concept_id": cid, "point_id": pid}
        text = _text(pack, kind, cid, pid)
        if ctx is not None:                               # W5-11：範本＋所選情境的 prompt（不描述探針）
            target.update(context_id=ctx.context_key, variant_id=ctx.variant_id)
            text = (text + ctx.prompt)[:200]
        return {**base, "kind": kind, "template_id": tid, "reason_key": tid, "basis": basis,
                "target": target, "text": text}
    for c in pack.concepts:                                # 教學徒卡：§3.5 沒有可行項時（W5-4、W5-12）
        pid = teach_seam(eai, pack, c.concept_id, seen)
        if pid is None or tuple(_key(TEACH_KIND, c.concept_id, pid)) in declined_set:
            continue
        return {**base, "kind": TEACH_KIND, "template_id": TEACH_TEMPLATE, "reason_key": TEACH_TEMPLATE,
                "basis": [], "target": {"concept_id": c.concept_id, "point_id": pid},
                "text": _text(pack, TEACH_KIND, c.concept_id, pid)}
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

RECAP_KINDS = ("success", "repair", "next")     # specs/protocol.md 回顧：一般順序
RECAP_MAX = 3
OK_VERBS = ("predicted", "answered", "provided_evidence", "variant")
FIX_VERBS = ("provided_evidence", "variant")


def rule_recap(analysis: Optional[Mapping], events: Sequence[Mapping], pack) -> dict:
    """規則句回顧：首屏「一項具體成功、一次修正和下一步」（client-ui §2）。事實只取本人本趟的結算事件，
    fact_id 是事件 ID；沒有就不列（不創造沒做過的事）。
    success：無協助的合格結果，且該重點本趟沒有先答錯／部分對（W5-18：答錯後才做對不誇「自己完成」）。
    repair：證據或變式做對，且該重點本趟**先有**答錯或部分對（任何結算動詞，W5-19）；全對的玩家沒有 repair。
    next 不在這裡：只在 EXP_CLEAR 由 recap_for 加（W5-19）。"""
    missed: set = set()
    ok = fix = None
    for e in events:
        if not e.get("point_id") or e.get("verb") not in OK_VERBS:
            continue
        key = (e.get("concept_id"), e.get("point_id"))
        verdict = e.get("verdict")
        if verdict in ("wrong", "partial"):
            missed.add(key)
        elif verdict == "ok":
            if key in missed:
                if fix is None and e.get("verb") in FIX_VERBS:
                    fix = e
            elif ok is None and not e.get("assistance"):
                ok = e
    facts = []
    if ok is not None:
        facts.append({"fact_id": ok["event_id"], "kind": "success",
                      "text": f"你自己完成了「{_point_name(pack, ok)}」。"})
    if fix is not None:
        facts.append({"fact_id": fix["event_id"], "kind": "repair",
                      "text": f"你修正了「{_point_name(pack, fix)}」的做法。"})
    return {"facts": facts, "source": "rule"}


def merge_recap(shown: Optional[Mapping], rule: Mapping) -> dict:
    """W5-18：已展示的事實（含已採用的 AI 句）保留 fact_id、順序與文字；規則回顧裡尚未展示過的種類依一般順序
    接在後面，合計 ≤ RECAP_MAX。source 照已展示的（採用後維持 ai）。"""
    if not shown:
        return {"facts": [dict(f) for f in rule["facts"]][:RECAP_MAX], "source": rule.get("source", "rule")}
    facts = [dict(f) for f in shown["facts"]]
    kinds = {f.get("kind") for f in facts}
    ids = {f["fact_id"] for f in facts}
    for f in sorted(rule["facts"], key=lambda f: RECAP_KINDS.index(f["kind"]) if f.get("kind") in RECAP_KINDS else 99):
        if len(facts) >= RECAP_MAX:
            break
        if f.get("kind") not in kinds and f["fact_id"] not in ids:
            facts.append(dict(f))
            kinds.add(f.get("kind"))
    return {"facts": facts, "source": shown.get("source", "rule")}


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
            st["card"] = self._port_card(p, st)
            p.eai[PORT_KEY] = st
        except Exception:                                   # 算卡失敗不影響離島與存檔（不記作答文字）
            log.exception("port: card failed")

    def _port_card(self, p, st: dict) -> dict:
        """回港卡（§3.5 選擇）。會把本趟展示過的變式併進 st["seen_variants"]；回顧的下一步用 st 的副本呼叫，
        與離島時算的卡同一套輸入（W5-19：中間沒有新事件就不矛盾）。"""
        shown = [v for recs in (p.eai.get("pending") or {}).values() for r in recs.values()
                 for v in (r.get("seen_variants") or [])]
        st["seen_variants"] = list(dict.fromkeys(st["seen_variants"] + shown))[-SEEN_MAX:]
        return choose_card(self.analysis_for(p), self.pack, eai=p.eai, declined=st["declined"],
                           visit_id=p.visit_id or "", created_at=round(self.clock(), 3), seen=seen_of(st),
                           transfer_seam=self._port_transfer_seam, teach_seam=self._port_teach_seam)

    def _recap_next(self, p) -> Optional[dict]:
        """W5-19：回顧的下一步＝離島時會出的那張卡（不改存檔）；沒有或 none → None。"""
        try:
            st = port_state(copy.deepcopy(p.eai))
            st["last_context"] = {**st["last_context"], **contexts_seen(p.events_mem)}
            card = self._port_card(p, st)
        except Exception:
            log.exception("port: recap next failed")
            return None
        if not card or card.get("kind") in (None, "none") or not card.get("text"):
            return None
        return {"fact_id": f"{p.visit_id}:next:{card['template_id']}", "kind": "next", "text": card["text"][:200]}

    # 接縫（W5-4 companion、W5-5 G02）；測試可覆寫
    def _port_transfer_seam(self, pack, concept_id, point_id, seen):
        return transfer_context(pack, concept_id, point_id, seen)

    def _port_teach_seam(self, eai, pack, concept_id, seen):
        return teach_point(eai, pack, concept_id, seen)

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
        if card["kind"] == TEACH_KIND:                     # W5-4：學徒在新場景示範，不綁遭遇
            zone = next((z.index for z in self.world.zones if z.concept_id == card["target"]["concept_id"]), None)
            card["state"], card["landed_visit"] = "landed", p.visit_id
            p.landing_goal = {"goal_id": goal_id_for(p.visit_id or "", f"teach:{card['card_id']}"),
                              "state": "landed", "kind": TEACH_KIND, "encounter_id": None, "zone": zone,
                              "template_id": card["template_id"], "text": card["text"], "from_card": True}
            return
        enc, swapped = self._port_find(p, card)
        card["state"] = "free" if enc is None else ("swapped" if swapped else "landed")
        card["landed_visit"] = p.visit_id
        if enc is None:                                     # 沒有可行任務 → 自由探索，不假裝有新內容（W5-17：仍送目標）
            p.landing_goal = {"goal_id": goal_id_for(p.visit_id or "", None), "state": "free", "kind": card["kind"],
                              "encounter_id": None, "zone": None, "template_id": FREE_TEMPLATE, "text": FREE_TEXT,
                              "from_card": True}
            return
        p.landing_goal = {"goal_id": goal_id_for(p.visit_id or "", enc.encounter_id),
                          "state": card["state"], "kind": card["kind"],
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

    def port_teach_check(self, user: str, action: Optional[str] = None, choice_id: Optional[str] = None):
        """W5-4 檢查學徒（訊息名待 G01 定案）：action None＝開始（已開始就重送同一畫面，不再寫事件）；
        其餘交給 companion 的 teach_check_act，TeachCheckError → WRONG_STEP。回覆只給本人；
        display_events 只在畫面實際送出時寫（PM-7），exposed_variant_ids 記為已見；不加分、不加掌握。"""
        from . import apprentice
        p = self.players.get(user)
        goal = self.landing_goal_of(p) if p is not None else None
        if goal is None or goal.get("kind") != TEACH_KIND:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no apprentice check on this visit")
        st = port_state(p.eai)
        card = st.get("card") or {}
        t = card.get("target") or {}
        cur = getattr(p, "teach_check", None)
        try:
            if action is None:
                if cur is not None:
                    return {"teach_check": cur["view"]}, []
                tc = apprentice.teach_check_start(p.eai, self.pack, concept_id=t.get("concept_id"),
                                                  point_id=t.get("point_id"), seen_variant_ids=tuple(seen_of(st)))
                if tc is None:                                # 新島上已無可示範的新場景：不假裝有新內容
                    return {"teach_check": None}, []
            else:
                if cur is None:
                    raise ProtocolError(ErrorCode.WRONG_STEP, "apprentice check not started")
                tc = apprentice.teach_check_act(self.pack, cur["state"], action, choice_id=choice_id)
        except apprentice.TeachCheckError as exc:
            raise ProtocolError(ErrorCode.WRONG_STEP, str(exc)[:80]) from None
        view = tc.public()
        p.teach_check = {"state": tc.state, "view": view}        # state 原樣保存、原樣傳回
        host = next((e for e, item in sorted(self.world.activities.items()) if item == tc.state.get("item_id")), None)
        for ev in tc.display_events:                           # 畫面就在這則回覆送出（PM-7）
            if host is None:                                   # SPEC-EVENT 要 encounter_id；本島沒掛這個活動就不寫
                log.warning("port: teach-check exposure without host encounter")
                continue
            self._buffer_event(p, ev.verb, encounter_id=host, **ev.fields)
        if tc.exposed_variant_ids:
            st["seen_variants"] = list(dict.fromkeys(st["seen_variants"] + list(tc.exposed_variant_ids)))[-SEEN_MAX:]
            p.eai[PORT_KEY] = st
        return {"teach_check": view}, []

    def landing_goal_of(self, p) -> Optional[dict]:
        return getattr(p, "landing_goal", None) if self._port_on() else None

    # ------------------------------------------------------------ 回顧（AC-JNY-08）
    def recap_for(self, p, final: bool = False) -> Optional[dict]:
        """EXP_CLEAR／EXP_LOG 的 recap（W5-18）：空的不凍結；已展示的事實同趟不改寫；之後每次展示接上
        尚未展示過的種類（≤ 3），所以 EXP_CLEAR 涵蓋整趟。新的一趟（visit_id 不同）從空的開始。"""
        if not self._port_on():
            return None
        shown = getattr(p, "recap_shown", None)
        if shown is not None and shown.get("visit_id") != p.visit_id:
            shown = None
        rule = rule_recap(self.analysis_for(p), list(p.events_mem), self.pack)
        recap = merge_recap(shown["recap"] if shown else None, rule)
        if not recap["facts"]:
            return copy.deepcopy(recap)                      # 空的回顧不凍結（不記為已展示）
        kinds = {f.get("kind") for f in recap["facts"]}
        if final and "next" not in kinds and kinds & {"success", "repair"} and len(recap["facts"]) < RECAP_MAX:
            nxt = self._recap_next(p)                        # W5-19：只在 EXP_CLEAR
            if nxt is not None:
                recap["facts"].append(nxt)
        if shown is None:
            p.recap_shown = {"visit_id": p.visit_id, "recap": recap, "open": True}
        else:
            shown["recap"] = recap
        out = copy.deepcopy(recap)
        if not final:                                        # EXP_LOG 永遠不帶下一步
            out["facts"] = [f for f in out["facts"] if f.get("kind") != "next"]
        return out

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
