"""遊戲導演與關主個人化選題的接線（lab-engine；W4 步驟 5）。

規則全在 ``backend/learning/director.py``（純函式，G03）；這裡只做：

- 觸發點（SPEC-EXP-AI §3.4）：``zone_entered``（EXP_MOVE 換區）、``encounter_done``（文字遭遇或實驗完成）、
  ``peer_ended``（互問結束）、``free_explore``（離開遭遇回到自由探索）。``boss_round`` 走 coop.py。
- 本人的 ``DirectorView``：Hub 登島前放進 ``learning_ctx[user]["history_view"]`` 的
  ``UserHistory.director_view``；舊的 ctx 只帶 ``history`` 時用全量 ``build_director_view``。
- 選項：本概念、已解鎖、沒人占用、本人還沒完成、掛了活動的遭遇；``option_id = encounter_id``。
- 結果只送本人（``EXP_DIRECTOR``，to_user），只有和本趟上一筆不同才送並寫一筆 ``suggested``。
- 旗標：``strategy_registry_enabled``（config：導演／學徒走策略登錄器；PM-2 預設關）。關閉時完全不呼叫，
  不讀策略登錄表、不讀歷史，P0 訊息不變。
"""
from __future__ import annotations

import logging
from typing import Optional

from shared.protocol import server_message

from ..base import Outbound, to_user

log = logging.getLogger(__name__)

DIRECTOR_FLAG = "strategy_registry_enabled"
FALLBACK_INTENT = "next"          # 第 5 列（沿用下一步提示）沒有意圖；EXP_DIRECTOR.intent 必填，用這個值


class DirectorMixin:
    """ExpeditionGame 的導演接線。"""

    def _director_on(self) -> bool:
        return bool(self.exp_ai) and bool(self.flags.get(DIRECTOR_FLAG))

    def _zone_concept(self, zone: int) -> Optional[str]:
        encs = sorted((e for e in self.world.encounters.values() if e.zone == zone and e.concept_id),
                      key=lambda e: e.encounter_id)
        lab = [e for e in encs if e.encounter_id in self.world.activities]
        pick = (lab or encs)[:1]
        return pick[0].concept_id if pick else None

    def _due_of(self, ctx: dict, concept_id: str) -> list[str]:
        out = []
        for d in ctx.get("due_points", ()) or ():
            if isinstance(d, (tuple, list)) and len(d) == 2 and d[0] == concept_id:
                out.append(d[1])
        return out

    def director_view_for(self, p, concept_id: str):
        """本人、本包、本概念的 DirectorView（增量版優先）。失敗回 None（不影響遊戲）。"""
        ctx = self.learning_ctx.get(p.user) or {}
        due = self._due_of(ctx, concept_id)
        try:
            hv = ctx.get("history_view")
            if hv is not None:
                return hv.director_view(self.pack, list(p.events_mem), visit_id=p.visit_id or None,
                                        concept_id=concept_id, due_points=due)
            from ...learning.analysis import pack_items, point_order
            from ...learning.director import build_director_view
            return build_director_view(list(ctx.get("history", ())) + list(p.events_mem), pack_id=self.pack.pack_id,
                                       concept_id=concept_id, point_order=point_order(self.pack).get(concept_id, []),
                                       due_points=due, items=pack_items(self.pack))
        except Exception:
            log.exception("director: view failed")
            return None

    def _director_options(self, p, concept_id: str, reg) -> tuple[list, list[str]]:
        """(選項, 教材 strategy_ids 順序)。選項只取掛了活動的遭遇（教材的 strategy_ids 掛在活動上）。"""
        from ...learning.director import Option
        acts = {a.item_id: a for c, a in self.pack.activities() if c.concept_id == concept_id}
        order: list[str] = []
        for a in acts.values():
            for sid in a.strategy_ids:
                if sid not in order and reg.has(sid):
                    order.append(sid)
        opts = []
        for enc_id, item in sorted(self.world.activities.items()):
            enc = self.world.encounters.get(enc_id)
            a = acts.get(item)
            if enc is None or a is None or enc_id in p.done or enc_id in self.busy:
                continue
            if any(g.encounter_id == enc_id and g.path == "group_lab" and g.phase == "forming"
                   and p.user not in g.members for g in self.labs.values()):
                continue
            if not self._unlocked(p, enc):
                continue
            sids = tuple(s for s in a.strategy_ids if reg.has(s))
            opts.append(Option(enc_id, concept_id, (a.point_id,), sids))
        return opts, order

    def _peer_close(self, s: dict, status: str, by: Optional[str] = None):
        """互問結束（做完或中途取消；被拒絕的邀請沒開始，不算）→ 兩人各自的導演觸發點 peer_ended。"""
        out = super()._peer_close(s, status, by)
        if status in ("done", "cancelled") and self._director_on():
            for u in (s["a"], s["b"]):
                out = list(out) + self.direct_for(self.players.get(u), "peer_ended")
        return out

    def direct_after(self, plan, user: str, trigger: str, concept_id: Optional[str] = None):
        """LabPlan 的 outbound 之後補本人的導演建議（apply 之後才算，不進交易）。"""
        if not self._director_on():
            return plan
        import dataclasses
        base = plan.outbound

        def out():
            return base() + self.direct_for(self.players.get(user), trigger, concept_id)
        return dataclasses.replace(plan, outbound=out)

    # ------------------------------------------------------------------ 不疊卡（SPEC-JOURNEY §1、AC-JNY-03）

    def _card_open(self, p) -> bool:
        """本人有修正（村民的再講一次）、學徒或村民追問、或未關的無提示探針開著（Server 看得到的狀態）。"""
        if p.talk is not None:
            return True
        if not (p.current and p.current.get("lab")):       # 探針只在實驗裡看得到；離開後又回來，存檔裡未關的不算
            return False
        key = self._pkey()
        return any((r := self._rec_ro(p, key, item).get("probe")) and not r.get("outcome")
                   for item in set(self.world.activities.values()))

    def _director_release(self, user: str) -> list[Outbound]:
        """卡片關了：被擋下的建議依本人當下紀錄重算，仍成立才送，至多一次（和本趟上一筆相同也不送）。"""
        held = self.__dict__.get("_director_held") or {}
        p = self.players.get(user)
        if user not in held or p is None or user in self.disconnected or self._card_open(p):
            return []
        trigger, concept_id = held.pop(user)
        return self.direct_for(p, trigger, concept_id)

    def handle(self, user: str, msg_type: str, payload):
        res = super().handle(user, msg_type, payload)
        if user not in (self.__dict__.get("_director_held") or {}):
            return res
        if isinstance(res, tuple):
            reply, out = res
            return reply, list(out) + self._director_release(user)
        if getattr(res, "is_noop", True):
            return res
        import dataclasses
        orig = res.outbound
        return dataclasses.replace(res, outbound=lambda: orig() + self._director_release(user))

    def direct_for(self, p, trigger: str, concept_id: Optional[str] = None) -> list[Outbound]:
        """在觸發點更新本人建議：和本趟上一筆不同才送 EXP_DIRECTOR（只送本人）並寫 suggested。
        本人有修正、追問或探針開著時先擋下（只留最新一個觸發點），卡片關了再由 `_director_release` 重算。"""
        if not self._director_on() or p is None or p.user in self.disconnected or p.user not in self.players:
            return []
        if self._card_open(p):
            self.__dict__.setdefault("_director_held", {})[p.user] = (trigger, concept_id)
            return []
        cid = concept_id or self._zone_concept(min(self.world.zone_of_z(p.z), len(self.world.zones) - 1))
        if cid is None:
            return []
        view = self.director_view_for(p, cid)
        if view is None:
            return []
        from ...learning.director import REASON_TEMPLATES, direct, suggested_fields
        from ...packs.strategies import default_strategies
        reg = default_strategies()
        options, order = self._director_options(p, cid, reg)
        strategies = {sid: reg.get(sid) for sid in reg.ids()}
        try:
            s = direct(view, trigger=trigger, options=options, strategies=strategies, strategy_order=order,
                       seed=f"{self.world.seed}:{self.session_id}:{p.user}")
        except Exception:
            log.exception("director: direct failed")
            return []
        if s is None:
            return []
        key = (p.visit_id, s.intent, s.template_id, s.reason_key, s.option_id, s.point_id)
        last = self.__dict__.setdefault("_director_last", {})
        if last.get(p.user) == key:                        # 和本趟上一筆相同：不送、不寫
            return []
        last[p.user] = key
        n = self.__dict__.setdefault("_director_n", {})
        n[p.user] = n.get(p.user, 0) + 1
        msg = {"suggestion_id": f"sg-{n[p.user]}", "intent": s.intent or FALLBACK_INTENT,
               "reason_key": s.reason_key, "text": REASON_TEMPLATES.get(s.reason_key, "")[:200],
               "option_id": s.option_id, "point_id": s.point_id}
        self._buffer_event(p, "suggested", **suggested_fields(s, trigger=trigger, concept_id=cid))
        return [Outbound(to_user(p.user), server_message("EXP_DIRECTOR", msg))]
