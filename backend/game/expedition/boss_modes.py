"""G08 §A、§G.1：關主「講」回合的作答方式（旗標 `boss_explain_modes`；docs/plans/w5-g08-lab.md §3）。

回合抽到 talk 時，本人先拿 `mode_offer`（不帶題目），選 free（現行講解題）或 compose（證據組句），或 skip。
多人房（開戰名單 ≥ 2）每人各自倒數 `boss_mode_timeout_s`，從第一次 `ready` 起算，送出後 `boss_mode_ready_grace_s`
仍沒有 ready 就由 Server 起算；單人不限時。未作答（skipped／timeout／disconnected）不算錯、不扣血、不給燈火、
不推定自由講解；全員未作答照常結算進下一回合。組句記操作推理（log qtype `compose`），不算講解掌握。

核可組句判準來自主題包重點的 `compose`（content-model，`status: approved`）；這裡只讀屬性，
沒有核可判準的概念，全隊在抽題時就改抽（coop._battle_questions）。
"""
from __future__ import annotations

import hashlib
import logging
import math
import random
from typing import Iterable, Optional

from shared.protocol import ErrorCode, ProtocolError, check_compose_answer, check_compose_reveal, server_message

from ..base import Outbound, to_user

log = logging.getLogger(__name__)

MODE_FLAG = "boss_explain_modes"
OPTIONS = ["free", "compose"]
UNANSWERED = ("skip", "timeout", "disconnected")
REASON = {"skip": "skipped", "timeout": "timeout", "disconnected": "disconnected"}


def approved_compose(point) -> Optional[object]:
    """重點的核可組句判準；未核可、沒有、或形狀不對 → None（同 PM-8：視為缺席）。"""
    c = getattr(point, "compose", None)
    if c is None or getattr(c, "status", None) != "approved":
        return None
    try:
        if not c.answers or not c.evidence or len(c.evidence) < 2:
            return None
    except (AttributeError, TypeError):
        return None
    return c


def compose_points(pack, cid: str) -> list:
    return [pt for pt in pack.concept(cid).points if approved_compose(pt) is not None]


def compose_question(point, rng: random.Random) -> tuple[dict, list[list[str]]]:
    """(公開題面, 等價答案)。題面只有 evidence_id 與 text（順序打亂），不含答案、干擾說明、範例、狀態或出處。"""
    c = approved_compose(point)
    cards = [{"evidence_id": e.evidence_id, "text": e.text} for e in c.evidence]
    rng.shuffle(cards)
    answers = [list(a) for a in c.answers]
    q = {"qtype": "talk", "mode": "compose", "point_id": point.point_id, "point_name": point.name[:80],
         "prompt": c.goal, "evidence": cards, "slots": len(answers[0])}
    return q, answers


SOLUTIONS_KEY = "solutions_seen"          # eai_v1：本人看過完整解法的因果鏈（句子集合的摘要；跨趟）
SOLUTIONS_MAX = 64


def solution_digest(texts: Iterable[str]) -> str:
    """同一組句子不論順序同一個摘要（打亂卡片不算新題）。"""
    return hashlib.sha256("\n".join(sorted(t.strip() for t in texts)).encode("utf-8")).hexdigest()[:16]


def compose_digest(point) -> Optional[str]:
    c = approved_compose(point)
    if c is None:
        return None
    text = {e.evidence_id: e.text for e in c.evidence}
    return solution_digest(text[i] for i in c.answers[0] if i in text)


def compose_meta(point) -> dict:
    """{evidence_id: {text, source, distractor}}：揭曉與指標用（不進題面）。"""
    c = approved_compose(point)
    return {e.evidence_id: {"text": e.text, "source": e.source, "reason": getattr(e, "distractor_reason", None)}
            for e in c.evidence}


def compose_reveal(answers: list[list[str]], ids: list[str], meta: dict) -> tuple[dict, dict]:
    """(compose_reveal, 指標旗標)。顯示玩家排對的那一種合法順序，否則最接近的一種（同位置相同最多，平手取主題包順序）；
    一個關鍵差異＝由左到右第一個不同的位置（干擾卡 → distractor＋審核過的理由，否則 misplaced）。規則式，不生成文字。
    旗標：excluded_distractors＝沒選任何干擾卡；order_ok＝選到的真因果卡，照玩家的先後是某一種合法順序的子序列。"""
    shown = ids if ids in answers else max(answers, key=lambda a: sum(x == y for x, y in zip(a, ids)))
    valid = {i for a in answers for i in a}
    diff = None
    if ids != shown:
        slot = next(k for k, (x, y) in enumerate(zip(ids, shown)) if x != y)
        mine = ids[slot]
        outside = mine not in shown                     # 不在顯示的順序裡 → distractor（合法於別種排法的卡沒有干擾理由）
        diff = {"kind": "distractor" if outside else "misplaced", "slot": slot, "evidence_id": mine,
                "expected_id": shown[slot],
                "reason": (meta[mine].get("reason") or None) if outside and mine not in valid else None}
    reveal = {"order": [{"evidence_id": i, "text": meta[i]["text"], "source": meta[i]["source"]} for i in shown],
              "matched": ids == shown, "one_of_several": len(answers) > 1, "difference": diff}
    true = [i for i in ids if i in valid]

    def subseq(a):
        it = iter(a)
        return all(x in it for x in true)
    flags = {"excluded_distractors": all(i in valid for i in ids), "order_ok": bool(true) and any(subseq(a) for a in answers)}
    return reveal, flags


def grade_compose(answers: list[list[str]], answer: list[str]) -> str:
    """ok：等於任一等價順序；partial：證據選對（同一組卡）但順序錯（同 chain 規則）；其餘 wrong。"""
    if answer in answers:
        return "ok"
    if any(len(answer) == len(a) and set(answer) == set(a) for a in answers):
        return "partial"
    return "wrong"


class BossModeMixin:
    """回合狀態在 battle dict 的 `modes`（每人一筆）；本人的題面在本人的 cur。"""

    def _boss_modes_on(self) -> bool:
        return bool(self.exp_ai and self.flags.get(MODE_FLAG))

    # ------------------------------------------------------------------ 出題（coop._battle_questions 呼叫）

    def _boss_mode_drop(self, cid: str) -> set:
        """A.1：旗標開而這個概念沒有核可組句 → 本回合不抽 talk（全隊改抽）。"""
        return {"talk"} if self._boss_modes_on() and not compose_points(self.pack, cid) else set()

    def _boss_mode_round(self, b: dict, cid: str, qs: list) -> list:
        """talk 回合：每個候選改用有核可組句的重點（照 offset 輪流），並準備組句題；回傳新的候選。"""
        from .questions import make_question
        pts = compose_points(self.pack, cid)
        out = []
        for i in range(len(qs)):
            pt = pts[(b["round"] + i) % len(pts)]
            q, key = make_question(self.pack, "talk", cid, {"point_id": pt.point_id}, b["round"] + i, self.rng)
            out.append((q, key))
        return out

    def _boss_mode_setup(self, b: dict, cid: str) -> None:
        """回合題目已放進每人的 cur：改成先選方式（題面收起來）。"""
        now = self.clock()
        b["modes"] = {}
        for u in b.get("active", b["alive"]):
            p = self.players[u]
            cur = p.current
            pt = next(x for x in self.pack.concept(cid).points if x.point_id == cur["key"]["point_id"])
            pt = self._boss_compose_fresh(p, cid, pt, b)        # W5h：看過同組因果鏈的完整解法 → 同趟有等值新題就換
            cq, answers = compose_question(pt, self.rng)
            cur.update(free_question=cur["question"], compose_question=cq, compose_answers=answers,
                       compose_meta=compose_meta(pt), compose_exposed=self._boss_solution_seen(p, pt),
                       question=None, boss_mode=None)
            cur["public"]["question"] = None
            b["modes"][u] = {"state": "offered", "sent_at": now, "ready_at": None}

    def _boss_solution_seen(self, p, pt) -> bool:
        d = compose_digest(pt)
        return d is not None and d in (p.eai.get(SOLUTIONS_KEY) or [])

    def _boss_compose_fresh(self, p, cid: str, pt, b: dict):
        """同一概念另有核可、本人沒看過解法的組句 → 換那一題（自由講解題也一起換成同一重點）。都看過 → 原題（照洩答規則標記）。"""
        if not self._boss_solution_seen(p, pt):
            return pt
        alt = next((x for x in compose_points(self.pack, cid) if x.point_id != pt.point_id
                    and not self._boss_solution_seen(p, x)), None)
        if alt is None:
            return pt
        from .questions import make_question
        q, key = make_question(self.pack, "talk", cid, {"point_id": alt.point_id}, b["round"], self.rng)
        p.current.update(key=key, question=q)
        p.current.pop("pick_reason", None)                  # 選題原因指的是原重點：換題後不再附
        return alt

    def boss_record_solution(self, p, cur: dict) -> None:
        """因果鏈（遺跡拼圖、懸崖）結算會把完整順序給本人看 → 記下這組句子（之後的組句不算未見）。"""
        if not self.exp_ai or cur.get("qtype") != "chain":
            return
        q = cur.get("question") or (cur.get("public") or {}).get("question") or {}
        cards = q.get("cards") or []
        texts = [c.get("text") for c in cards if c.get("text")]
        if not texts:
            return
        d = solution_digest(texts)
        seen = [x for x in (p.eai.get(SOLUTIONS_KEY) or []) if x != d]
        p.eai[SOLUTIONS_KEY] = (seen + [d])[-SOLUTIONS_MAX:]

    # ------------------------------------------------------------------ 本人欄位

    def _boss_multi(self, b: dict) -> bool:
        return len(b["members"]) >= 2

    def _boss_start_at(self, b: dict, m: dict) -> Optional[float]:
        """倒數起算時刻：第一次 ready（在寬限內），否則 sent_at + 寬限；尚未起算 → None。"""
        grace = float(self.lab_cfg.get("boss_mode_ready_grace_s", 5))
        if m["ready_at"] is not None:
            return m["ready_at"]
        auto = m["sent_at"] + grace
        return auto if self.clock() >= auto else None

    def _boss_deadline(self, b: dict, m: dict) -> Optional[float]:
        if not self._boss_multi(b) or m["state"] != "offered":
            return None
        grace = float(self.lab_cfg.get("boss_mode_ready_grace_s", 5))
        timeout = float(self.lab_cfg.get("boss_mode_timeout_s", 30))
        start = m["ready_at"] if m["ready_at"] is not None else m["sent_at"] + grace
        return start + timeout

    def _boss_left_s(self, b: dict, m: dict) -> Optional[int]:
        if not self._boss_multi(b) or self._boss_start_at(b, m) is None:
            return None
        return max(0, math.ceil(self._boss_deadline(b, m) - self.clock()))

    def boss_owner_fields(self, user: str, b: dict) -> dict:
        """本人 EXP_BATTLE 副本／RESULT 的 G08 欄位；不是方式回合 → 現行 next_question。"""
        cur = self.players[user].current or {}
        m = (b.get("modes") or {}).get(user)
        if self._boss_w6() and user in (b.get("out") or ()):          # W6-2：這一回合不出題給他
            return {"sitting_out": True}
        done = b["answered"].get(user) or {}
        if m is None and done.get("unanswered"):                        # W6-2：離線未答（非方式回合）
            return {"unanswered": {"round": b["round"] + 1, "reason": done["unanswered"]}}
        if m is None:
            return {"next_question": cur.get("question")} if cur.get("question") is not None else {}
        st = m["state"]
        if st == "offered":
            return {"mode_offer": {"round": b["round"] + 1, "options": list(OPTIONS), "can_skip": True,
                                   "left_s": self._boss_left_s(b, m)}}
        if st in ("free", "compose"):
            return {"my_mode": st, "next_question": cur.get("question")}
        out = {"unanswered": {"round": b["round"] + 1, "reason": REASON[st]}}
        if st == "skip":
            out["my_mode"] = "skip"
        return out

    # ------------------------------------------------------------------ EXP_BOSS_MODE

    def _on_exp_boss_mode(self, user, pl) -> tuple[dict, list[Outbound]]:
        if not self._boss_modes_on():
            raise ProtocolError(ErrorCode.WRONG_STEP, "boss answer modes are off")
        p = self._player(user)
        cur = p.current
        b = cur.get("battle") if cur else None
        if not b or b["encounter_id"] != pl.encounter_id or b["over"] or pl.round != b["round"] + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not this boss round")
        self.boss_sitting_out(p, cur)                    # W6-2：這一回合不出題給他
        m = (b.get("modes") or {}).get(user)
        if m is None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "this round has no answer mode choice")
        now = self.clock()
        if pl.mode == "ready":
            grace = float(self.lab_cfg.get("boss_mode_ready_grace_s", 5))
            if m["state"] == "offered" and m["ready_at"] is None and now < m["sent_at"] + grace:
                m["ready_at"] = now                       # 重複的 ready 不重計
            return self.boss_owner_fields(user, b), []
        dl = self._boss_deadline(b, m)
        if m["state"] != "offered" or user in b["answered"] or (dl is not None and now >= dl):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "the answer mode is already settled")
        if pl.mode == "skip":
            rnd = b["round"] + 1                         # 先取回合號：最後一個跳過會結算、回合加一
            out = self._boss_unanswered(user, b, "skip")
            return {"my_mode": "skip", "unanswered": {"round": rnd, "reason": "skipped"}}, out
        m["state"] = pl.mode
        m["chosen_ms"] = self._boss_open_ms(b, m)
        q = cur["free_question"] if pl.mode == "free" else cur["compose_question"]
        cur.update(question=q, boss_mode=pl.mode)
        cur["public"]["question"] = q
        out: list[Outbound] = []
        if cur.get("pick_reason"):                       # 選題原因帶重點：選定後才送（本人副本；RESULT 形狀不收）
            out.append(Outbound(to_user(user), server_message("EXP_BATTLE", {
                "encounter_id": b["encounter_id"], "battle": self._battle_public(b), "my_mode": pl.mode,
                "next_question": q, "pick_reason": cur["pick_reason"]})))
        return {"my_mode": pl.mode, "next_question": q}, out

    def _boss_open_ms(self, b: dict, m: dict) -> int:
        start = self._boss_start_at(b, m)               # 倒數起算時刻（尚未起算：送出時刻）
        start = m["sent_at"] if start is None else start
        end = self.clock()
        dl = self._boss_deadline(b, m)
        if dl is not None:                               # 計時器晚跑也只算到截止（只有一個結果）
            end = min(end, dl)
        return max(0, int(round((end - start) * 1000)))

    def _boss_unanswered(self, user: str, b: dict, state: str, to_me: bool = False) -> list[Outbound]:
        """本人本回合未作答：不算錯、不扣血、不給燈火；所有在場的人都定了就結算。"""
        m = (b.get("modes") or {}).get(user)            # W6-2：不是方式回合的離線未答也走這裡（m 為 None）
        started = m is not None and self._boss_multi(b) and self._boss_start_at(b, m) is not None
        row = {"user": user, "round": b["round"] + 1, "reason": REASON[state],
               "mode_open_ms": self._boss_open_ms(b, m) if m is not None else None}
        if m is not None:
            m["state"] = state
        b.setdefault("unanswered_log", []).append(row)
        p = self.players.get(user)
        if p is not None:                                # SPEC-EVENT：unanswered（每人每回合一筆；不評量）
            key = (p.current or {}).get("key") or {}
            self._buffer_event(p, "unanswered", encounter_id=b["encounter_id"], concept_id=key.get("concept_id"),
                               round=min(99, b["round"] + 1), unanswered_reason=REASON[state],
                               mode_open_ms=row["mode_open_ms"] if started else None)
        b["answered"][user] = {"user": user, "verdict": None, "level": None, "damage": 0, "unanswered": REASON[state]}
        out: list[Outbound] = []
        if to_me and user in self.players:
            out.append(Outbound(to_user(user), server_message("EXP_BATTLE", {
                "encounter_id": b["encounter_id"], "battle": self._battle_public(b), **self.boss_owner_fields(user, b)})))
        if not self._boss_waiting(b):
            return out + self._battle_resolve(b)
        self._boss_wait_sync(b)
        return out + self._battle_push(b, [u for u in b["alive"] if u != user])

    def boss_answered_event(self, p, cur: dict, verdict: str, detail: dict) -> None:
        """SPEC-EVENT answered {path: boss}：講的回合的作答（free → explain／text；compose → operate）。"""
        mode = cur.get("boss_mode")
        if mode not in ("free", "compose"):
            return
        key = cur.get("key") or {}
        att = self._new_id("att")
        compose = mode == "compose"
        assist = ["hint"] if cur.get("hint_used") else []
        if compose and cur.get("compose_exposed"):
            assist.append("answer")                          # 洩答規則：看過遺跡完整解法 → 不是未見的正式證據
        extra = {}
        flags = cur.get("compose_flags") or {}
        if compose and flags:                                 # SPEC-EVENT 作答方式：組句的兩個試玩指標
            extra = {f"compose_{k}": flags[k] for k in ("excluded_distractors", "order_ok")}
        self._buffer_event(p, "answered", occurred_at=cur.get("answered_at"), settled_at=self._iso(), path="boss",
                           encounter_id=cur["encounter_id"], item_id=key.get("item_id"),
                           # 關主題沒有情境（w4-rulings §1.3）；answered 要 context_id → 以題號代（待 G03 確認）
                           context_id=key.get("context_id") or key.get("item_id"), origin="pack", attempt_id=att, root_id=att,
                           qtype="talk", modality="operate" if compose else "text", stage="idle", stage_after="done",
                           choice_ids=list(cur.get("compose_ids") or []) if compose else [],
                           confidence=cur.get("level", 1), assistance=assist, verdict=verdict,
                           judge="ai" if detail.get("judge") == "ai" else "auto", repair_offered=False,
                           answer_kind="compose" if compose else "explain",
                           input_mode=None if compose else cur.get("input_mode", "text"),
                           concept_id=key.get("concept_id"), point_id=key.get("point_id"), **extra)

    def boss_hint_allowed(self, p, cur: dict) -> None:
        """提示卷：選方式之前會洩露藏起來的題目重點 → WRONG_STEP（不扣卷）；跳過或逾時後同樣拒絕。"""
        b = cur.get("battle") if cur else None
        m = (b.get("modes") or {}).get(p.user) if b else None
        if m is not None and m["state"] not in ("free", "compose"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "choose an answer mode before using a hint")

    def boss_check_answer(self, p, cur: dict, answer) -> Optional[tuple]:
        """EXP_ANSWER 進方式回合：還沒選 → WRONG_STEP；compose → (verdict, detail)；free → None（照現行）。"""
        b = cur.get("battle")
        m = (b.get("modes") or {}).get(p.user) if b else None
        if m is None:
            return None
        if m["state"] == "offered":
            raise ProtocolError(ErrorCode.WRONG_STEP, "choose an answer mode first")
        if m["state"] in UNANSWERED:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "this round was not answered")
        if m["state"] != "compose":
            return None
        ids = check_compose_answer(answer, cur["question"])
        verdict = grade_compose(cur["compose_answers"], ids)
        reveal, flags = compose_reveal(cur["compose_answers"], ids, cur["compose_meta"])
        try:
            check_compose_reveal(reveal)
            cur["compose_reveal"] = reveal                   # 作答之後才送（RESULT.result，只給本人）
        except ValueError:
            log.exception("compose_reveal invalid")
        cur["compose_ids"], cur["compose_flags"] = ids, flags
        texts = {e["evidence_id"]: e["text"] for e in cur["question"]["evidence"]}
        cur["answer_text"] = " → ".join(texts[i] for i in ids)
        cur["answer_kind"] = "compose"                 # A.3：記操作推理，不算講解掌握（log／visit／報表）
        return verdict, {"mode": "compose"}

    # ------------------------------------------------------------------ 計時

    def boss_next_deadline(self) -> Optional[float]:
        if not self._boss_modes_on():
            return None
        ds = [self._boss_deadline(b, m) for b in self.battles.values() if not b["over"]
              and (not self._boss_w6() or self._boss_anyone_online(b))      # W6-R8：沒有人在線不記逾時
              for u, m in (b.get("modes") or {}).items() if u in b["alive"] and u not in b["answered"]]
        ds = [d for d in ds if d is not None]
        return min(ds) if ds else None

    def boss_on_timer(self, now: float) -> list[Outbound]:
        if not self._boss_modes_on():
            return []
        out: list[Outbound] = []
        for b in list(self.battles.values()):
            for u in list((b.get("modes") or {})):
                if b["over"] or b.get("modes") is None or u not in b["modes"]:
                    continue
                if self._boss_w6() and not self._boss_anyone_online(b):    # W6-R8：全員離線不推進
                    continue
                m = b["modes"][u]
                dl = self._boss_deadline(b, m)
                if dl is None or now < dl or u in b["answered"] or u not in b["alive"]:
                    continue
                state = "disconnected" if u in self.disconnected else "timeout"
                out += self._boss_unanswered(u, b, state, to_me=state == "timeout")
        return out

    # ------------------------------------------------------------------ 斷線與重連

    def boss_keep_on_disconnect(self, p) -> bool:
        """關主方式開著時斷線，留在戰鬥裡、寬限期內回來可續，回合結算時仍離線才離開（SPEC-EXP-SYNC §9.4）：
        「講」的回合還沒定（倒數照走），或本回合已經定了（任何回合；已在 answered，不拖延別人，
        SPEC-PROTO G08「已作答者照現行等待結算」）。不是「講」的回合、還沒作答 → 不留（立即退出，§6.1）。"""
        cur = p.current
        b = cur.get("battle") if cur else None
        if self._boss_w6():                              # W6-2：擴充房任何題型都留到寬限期滿（§9.4.1）
            return bool(b and not b["over"] and p.user in b["alive"])
        if not (self._boss_modes_on() and b and not b["over"] and p.user in b["alive"]):
            return False
        return p.user in b["answered"] or p.user in (b.get("modes") or {})

    def boss_drop_disconnected(self, b: dict) -> None:
        """回合結算後：仍離線的參戰者照現行離線規則退出戰鬥（不卡住下一回合）。"""
        for u in [u for u in b["alive"] if u in self.disconnected]:
            b["alive"].remove(u)
            b["left"].append(u)
            q = self.players.get(u)
            if q is not None and q.current and q.current.get("battle") is b:
                q.current = None

    def boss_on_reconnect(self, p) -> list[Outbound]:
        cur = p.current
        b = cur.get("battle") if cur else None
        if not ((self._boss_modes_on() or self._boss_w6()) and b and not b["over"]):
            return []
        pre = self.boss_back(p)                          # W6-2：停表、必要時出題（給其他人）
        if b["over"] or p.user not in b["alive"]:
            return pre
        return pre + [Outbound(to_user(p.user), server_message("EXP_BATTLE", {
            "encounter_id": b["encounter_id"], "encounter": cur["public"], "battle": self._battle_public(b),
            **self.boss_owner_fields(p.user, b)}))]
