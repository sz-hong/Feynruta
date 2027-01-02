"""合作（specs/expedition.md §3、§4.1、§6.1）：關卡全隊共用、集合、合作關主戰、拼圖遺跡。

- 集合（rally）：關主（所有在線的人都要到齊）與拼圖遺跡（島上 2 人以上時，2–4 人）開始前，
  大家先在旁邊集合。集合中的人 p.current = {"rally": True, ...}：不能移動、不能開始別的遭遇。
- 合作關主戰：一場戰鬥 = 一個 battle dict（參戰者共用），每位參戰者有自己的 p.current（自己的題目）。
  每回合所有在場的人都答完才結算；只有一個人時就是 1 人的合作戰，和以前的單人戰一樣（答完立刻進下一題）。
- 拼圖遺跡：因果鏈的石塊分給每個人，每個人只能放、拿自己的石塊；放滿後每個人選信心同意，全部同意才判定。

需要（由 ExpeditionGame 提供）：players、world、pack、rng、busy、disconnected、_saves、
_state_msg、_apply、_clear、_boss_ready。
"""
from __future__ import annotations

import dataclasses
import logging
import math
import random

from shared.protocol import ErrorCode, ProtocolError, server_message

from ..base import ALL, Outbound, to_user
from .port import UNKNOWN_SHOWN_KEY
from .boss_phases import boss_phase_round, boss_plain_round
from .questions import LINES, boss_round_question, boss_round_type, grade, make_question

log = logging.getLogger(__name__)

REACH = 3.5                # 開始互動的距離（同 game.REACH）
RALLY_REACH = 6.5          # 加入集合的距離（規格 6，留一點延遲的餘裕）
JIGSAW_MIN = 2
JIGSAW_MAX = 4
BOSS_MAX_ROUNDS = 8
BOSS_EXTRA_MAX = 12                                # W5v：個人化選題的額外候選上限（每回合）
JIGSAW_PROMPT = "每個人只看得到自己手上的石塊。一起把石塊放進空位，排出正確的因果順序（從原因到結果）。"


class CoopMixin:
    def _coop_init(self) -> None:
        self.opened: set[str] = set()            # 這座島上已經打倒的關主（關卡全隊共用）
        self.rallies: dict[str, dict] = {}       # 遭遇 id → 集合
        self.battles: dict[str, dict] = {}       # 關主遭遇 id → 進行中的合作關主戰
        self.jigsaws: dict[str, dict] = {}       # 遺跡遭遇 id → 進行中的拼圖

    # ------------------------------------------------------------------ 查詢

    def online(self) -> list[str]:
        return [u for u in self.players if u not in self.disconnected]

    def coop_active(self) -> bool:
        return len(self.online()) >= JIGSAW_MIN

    def _boss_name(self, enc) -> str:
        return self.world.zones[enc.zone].boss_name if enc.zone >= 0 else "守塔者"

    def _coop_reply(self, user: str) -> dict:
        """自己現在在合作遭遇裡的樣子（EXP_INTERACT／EXP_RALLY_START 的回覆）。"""
        cur = self.players[user].current
        if cur is None:
            return {}
        if cur.get("rally"):
            return {"rally": self._rally_public(self.rallies[cur["encounter_id"]])}
        if "jigsaw" in cur:
            return {"jigsaw": self._jigsaw_view(cur["jigsaw"], user)}
        if "battle" in cur and cur["battle"].get("modes"):    # G08：本人的 mode_offer
            out = {"encounter": cur["public"], **self.boss_owner_fields(user, cur["battle"])}
            if cur.get("pick_reason") and "mode_offer" not in out and "unanswered" not in out:
                out["pick_reason"] = cur["pick_reason"]          # 選題原因帶重點：選定方式之後才給（G08 G.2）
            return out
        if cur.get("pick_reason"):                        # 關主第一回合：本人的選題原因只在本人的回覆
            return {"encounter": cur["public"], "pick_reason": cur["pick_reason"]}
        return {"encounter": cur["public"]}

    # ------------------------------------------------------------------ 集合

    def _rally_need(self, r: dict) -> list[str]:
        """SYNC §9.3：擴充房的關主集合，need 不含先不參戰（excused）的人；一般房維持「所有在線的人」。"""
        if self.exp_ai and r["kind"] == "boss":
            return [u for u in self.online() if u not in r.setdefault("excused", set())]
        return self.online()

    def _rally_public(self, r: dict, closed: bool = False) -> dict:
        need = self._rally_need(r)
        boss = r["kind"] == "boss"
        data = {"encounter_id": r["encounter_id"], "kind": r["kind"], "by": r["by"], "ready": list(r["ready"]),
                "need": need, "min": len(need) if boss else JIGSAW_MIN, "max": len(need) if boss else JIGSAW_MAX}
        if boss:
            data["boss_name"] = self._boss_name(self.world.encounters[r["encounter_id"]])
        if closed:
            data["closed"] = True
        return data

    def _rally_msg(self, r: dict, closed: bool = False) -> Outbound:
        if not closed:
            if self.exp_ai and r["kind"] == "boss" and not r.get("announced"):
                # SYNC §9.3：從首次集合公告起算 boss_invite_timeout_s，遲到與重連不延長
                r["invite_deadline"] = self.clock() + self._cfg("boss_invite_timeout_s")
            r["announced"] = True
        return Outbound(ALL, server_message("EXP_RALLY", self._rally_public(r, closed)))

    def _rally_join(self, p, enc) -> tuple[dict, list[Outbound]]:
        r = self.rallies.get(enc.encounter_id)
        if math.hypot(p.x - enc.x, p.z - enc.z) > (RALLY_REACH if r else REACH):
            raise ProtocolError(ErrorCode.TOO_FAR)
        if r is None:
            r = self.rallies[enc.encounter_id] = {"encounter_id": enc.encounter_id, "kind": enc.kind, "by": p.user,
                                                  "ready": [], "announced": False}
        elif enc.kind == "cliff" and len(r["ready"]) >= JIGSAW_MAX:
            raise ProtocolError(ErrorCode.BUSY, "the ruin team is full")
        r["ready"].append(p.user)
        r.setdefault("excused", set()).discard(p.user)     # AC-LAB-15：到場後 need 再含本人
        p.current = {"encounter_id": enc.encounter_id, "kind": enc.kind, "rally": True}
        out = self._rally_check(r, requester=p.user)
        if enc.encounter_id in self.rallies:
            out.append(self._rally_msg(r))
        return self._coop_reply(p.user), out

    def _rally_leave(self, user: str, enc_id: str) -> list[Outbound]:
        r = self.rallies.get(enc_id)
        if r is None or user not in r["ready"]:
            return []
        r["ready"].remove(user)
        if r["by"] == user and r["ready"]:
            r["by"] = r["ready"][0]
        out = self._rally_check(r)
        return out + ([self._rally_msg(r)] if enc_id in self.rallies else [])

    def _rally_check(self, r: dict, requester: str | None = None) -> list[Outbound]:
        """到齊就開始：所有在線的人都到了（關主一定要這樣；遺跡 2–4 人也可以先按開始）。"""
        r["ready"] = [u for u in r["ready"] if u in self.players and u not in self.disconnected]
        online = set(self._rally_need(r))
        if not r["ready"] or (r["kind"] == "cliff" and len(online) < JIGSAW_MIN):
            return self._rally_cancel(r)                # 沒人了，或島上只剩一個人（遺跡改回單人）
        if online <= set(r["ready"]) and (r["kind"] == "boss" or len(r["ready"]) >= JIGSAW_MIN):
            return self._rally_start(r, requester)
        return []

    def _rally_cancel(self, r: dict) -> list[Outbound]:
        del self.rallies[r["encounter_id"]]
        for u in r["ready"]:
            q = self.players.get(u)
            if q is not None and q.current and q.current.get("rally"):
                q.current = None
        return [self._rally_msg(r, closed=True)] if r["announced"] else []

    def _rally_start(self, r: dict, requester: str | None) -> list[Outbound]:
        del self.rallies[r["encounter_id"]]
        enc = self.world.encounters[r["encounter_id"]]
        out = [self._rally_msg(r, closed=True)] if r["announced"] else []
        if r["kind"] == "boss":
            return out + self._battle_start(enc, list(r["ready"]), requester)
        return out + self._jigsaw_start(enc, list(r["ready"]), requester)

    def _on_exp_rally_start(self, user, pl) -> tuple[dict, list[Outbound]]:
        r = self.rallies.get(pl.encounter_id)
        if r is None or user not in r["ready"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not in this rally")
        if r["kind"] != "cliff" or len(r["ready"]) < JIGSAW_MIN:
            raise ProtocolError(ErrorCode.WRONG_STEP, f"need at least {JIGSAW_MIN} people")
        out = self._rally_start(r, user)
        return self._coop_reply(user), out

    def _on_exp_rally_skip(self, user, pl) -> tuple[dict, list[Outbound]]:
        """SYNC §9.3：擴充房「先不參戰」：立即列入 excused、從 need 排除，回 RESULT {rally}。"""
        if not self.exp_ai:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an extension room")
        self._player(user)
        r = self.rallies.get(pl.encounter_id)
        if r is None or r["kind"] != "boss":
            raise ProtocolError(ErrorCode.WRONG_STEP, "no boss rally here")
        if user in r["ready"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "already at the rally; leave it instead")
        r.setdefault("excused", set()).add(user)
        out = self._rally_check(r)
        if pl.encounter_id in self.rallies:
            out.append(self._rally_msg(r))
        return {"rally": self._rally_public(r, closed=pl.encounter_id not in self.rallies)}, out

    def rally_next_deadline(self):
        ds = [r["invite_deadline"] for r in self.rallies.values() if r.get("invite_deadline") is not None]
        return min(ds) if ds else None

    def rally_on_timer(self, now: float) -> list[Outbound]:
        """邀請逾時：仍未到場者列入 excused；只剩已到場者就開戰，零人撤銷（只改記憶體，不寫資料庫）。"""
        out: list[Outbound] = []
        for r in list(self.rallies.values()):
            dl = r.get("invite_deadline")
            if dl is None or now < dl:
                continue
            r["invite_deadline"] = None
            r.setdefault("excused", set()).update(u for u in self.online() if u not in r["ready"])
            out += self._rally_check(r)
            if r["encounter_id"] in self.rallies:
                out.append(self._rally_msg(r))
        return out

    def _coop_recheck(self) -> list[Outbound]:
        """有人登島、離開、離線或回來之後：重新檢查每個集合（可能到齊了，或只剩一個人）。"""
        out: list[Outbound] = []
        for r in list(self.rallies.values()):
            out += self._rally_check(r)
            if r["encounter_id"] in self.rallies:
                out.append(self._rally_msg(r))
        return out

    def rallies_public(self) -> list[dict]:
        return [self._rally_public(r) for r in self.rallies.values()]

    # ------------------------------------------------------------------ 關主

    def _boss_interact(self, p, enc) -> tuple[dict, list[Outbound]]:
        if enc.encounter_id in self.opened:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already defeated")
        if enc.encounter_id in self.battles:
            raise ProtocolError(ErrorCode.BUSY, "a battle is in progress")
        if enc.zone >= 0 and not self._boss_ready(p, enc.zone):
            raise ProtocolError(ErrorCode.LOCKED, "complete more encounters in this zone first")
        return self._rally_join(p, enc)

    def _battle_start(self, enc, members: list[str], requester: str | None) -> list[Outbound]:
        hp = enc.ref.get("hp", 3) * len(members)
        b = {"encounter_id": enc.encounter_id, "hp": hp, "hp_max": hp, "round": 0, "last_type": None,
             "concept_ids": enc.ref.get("concept_ids") or [enc.concept_id], "members": list(members),
             "alive": list(members), "left": [], "answered": {}, "last": [], "over": False}
        if self.exp_ai:                                  # W6-1：整場不變的識別碼（快照、還原用）
            b["battle_id"], b["rev"] = self._new_id("boss"), 0
        self.battles[enc.encounter_id] = b
        self.busy[enc.encounter_id] = members[0]
        name = self._boss_name(enc)
        for u in members:
            self.players[u].current = {"encounter_id": enc.encounter_id, "kind": "boss", "battle": b,
                                       "public": {**enc.public(), "line": LINES["boss"].format(boss=name), "boss_name": name}}
        self._boss_rules_check(b)                        # G08 G.3：新規則不能輪替 → 這一場照原規則（仍可打贏）
        if not self._battle_questions(b):                # G.3：開戰就沒有合法題型 → 立刻撤退（不重抽）
            out = self._battle_end(b)
            return out + [Outbound(to_user(u), server_message("EXP_BATTLE", {
                "encounter_id": enc.encounter_id, "battle": {**self._battle_public(b), "retreat": True,
                                                                   "reason": "material_shortage"}}))
                for u in members]                          # 發起者的 RESULT 是空的，同樣收一則
        out = [Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": enc.encounter_id, "busy_by": members[0]}))]
        for u in members:
            if u != requester:
                msg = {"encounter_id": enc.encounter_id, "start": True, "encounter": self.players[u].current["public"],
                       "battle": self._battle_public(b)}
                if b.get("modes"):                                      # G08：本人的 mode_offer（只送本人）
                    msg.update(self.boss_owner_fields(u, b))
                if self.players[u].current.get("pick_reason") and not b.get("modes"):   # 本人的副本（X-8）；
                    msg["pick_reason"] = self.players[u].current["pick_reason"]          # 方式回合選定後才給
                out.append(Outbound(to_user(u), server_message("EXP_BATTLE", msg)))
        return out

    def _boss_phases_on(self) -> bool:
        return bool(self.exp_ai and self.flags.get("boss_phases"))

    def _boss_g08_on(self) -> bool:
        return self._boss_phases_on() or self._boss_modes_on()

    def _boss_rules_check(self, b: dict) -> None:
        """開戰時判定一次（戰鬥中可用題型不變）：任一概念在 G08 規則下少於兩種可用題型 → 沒有合法輪替。
        記 boss_material_shortage（每人每趟每關主一筆），這一場改用原規則（原題型含自由講解、不送 mode_offer、
        不分階段），讓關主一定打得贏；回合中途的教材不足只留作安全網。"""
        if not self._boss_g08_on():
            return
        from .boss_phases import boss_types_available
        exclude = self.world.excluded or None
        bad = next((cid for cid in b["concept_ids"]
                    if len(boss_types_available(self.pack, cid, exclude, self._boss_mode_drop(cid))) < 2), None)
        if bad is None:
            return
        b["legacy"] = True
        self._boss_shortage(b, bad)

    def _boss_shortage(self, b: dict, cid: str) -> None:
        row = {"encounter_id": b["encounter_id"], "round": b["round"], "concept_id": cid, "last_type": b["last_type"]}
        self.__dict__.setdefault("material_shortages", []).append(row)
        log.warning("boss_material_shortage %s", row)
        sent = self.__dict__.setdefault("_shortage_sent", set())
        for u in b["alive"]:                             # SPEC-EVENT boss_material_shortage（每人每趟每關主一筆；不評量）
            p = self.players.get(u)
            if p is None:
                continue
            if (u, p.visit_id, b["encounter_id"]) in sent:
                continue
            sent.add((u, p.visit_id, b["encounter_id"]))
            self._buffer_event(p, "boss_material_shortage", encounter_id=b["encounter_id"], concept_id=cid,
                               round=min(99, b["round"]))

    def _battle_questions(self, b: dict) -> bool:
        r = b.get("rng")                                 # W6-1：還原的戰鬥照快照的亂數接著抽
        if r is None:
            return self._battle_questions_draw(b)
        saved, self.rng = self.rng, r
        try:
            return self._battle_questions_draw(b)
        finally:
            self.rng = saved

    def _battle_questions_draw(self, b: dict) -> bool:
        """這一回合：每位在場的人各一題（同一種題型、不同題目）。
        G.3（旗標 boss_phases）：依階段定題型；沒有合法輪替 → 記教材不足、回 False（呼叫端以撤退結束）。"""
        exclude = self.world.excluded or None              # SPEC-PACK §1.9：擴充房的洩答排除（一般房為空）
        base = b.get("round_base")
        if self._boss_w6() and base is not None and base[0] == b["round"]:   # W6-2：同一回合重新出題，照原本的輪替
            b["last_type"], b["phase"] = base[1], base[2]
        elif self._boss_w6():
            b["round_base"] = (b["round"], b["last_type"], b.get("phase"))
        b["modes"] = None
        legacy = bool(b.get("legacy"))                   # G08 G.3：這一場照原規則
        drop = set() if legacy else self._boss_mode_drop(b["concept_ids"][b["round"] % len(b["concept_ids"])])
        if (self._boss_phases_on() and not legacy) or drop:
            if self._boss_phases_on():
                cid, qtype, phase = boss_phase_round(self.pack, b["concept_ids"], b["round"], b["last_type"],
                                                     b.get("phase"), self.rng, exclude=exclude, drop=drop)
            else:
                (cid, qtype), phase = boss_plain_round(self.pack, b["concept_ids"], b["round"], b["last_type"],
                                                       self.rng, exclude=exclude, drop=drop), None
            if qtype is None:
                b["shortage"] = True                     # 安全網（開戰判定已排除可預見的情況）
                self._boss_shortage(b, cid)
                return False
            if phase is not None:
                b["phase"] = phase
        else:
            cid, qtype = boss_round_type(self.pack, b["concept_ids"], b["round"], b["last_type"], self.rng,
                                         exclude=exclude)
        b["last_type"] = qtype
        active = list(b["alive"])
        if self._boss_w6():                              # W6-2：出題時仍離線的人這一回合不出題、不等他
            active = [u for u in b["alive"] if not self._boss_is_offline(u, b)]
            self._boss_round_reset(b, active)
        b["active"] = active
        pub = self._battle_public(b)
        # SPEC-AI §1.1 第 3 條：區域與最終關主的回合題只用主題包段落（一般房也適用）。
        # 候選照舊依 offset 產生（遊戲亂數序列不變），預設第 i 位拿第 i 題。
        qs = [boss_round_question(self.pack, cid, qtype, b["round"], self.rng, offset=i, ai_fogs=(), exclude=exclude)
              for i in range(len(active))]
        mode_round = qtype == "talk" and self._boss_modes_on() and not legacy
        if mode_round:                                   # G08 A.1：講的回合只用有核可組句的重點
            qs = self._boss_mode_round(b, cid, qs)
        picks = self._boss_picks(b, cid, qs, qtype=qtype, exclude=exclude, compose_only=mode_round)
        for i, u in enumerate(active):
            cur = self.players[u].current
            slot, reason = picks.get(u, (i, None))
            q, key = qs[slot]
            cur.update(qtype=qtype, key=key, question=q, awaiting=None, hint_used=False)
            cur["public"].update(question=q, battle=pub)
            if reason is not None:                       # 選題原因只在本人的 cur（不進 public、不進共用狀態）
                cur["pick_reason"] = {"reason_key": reason, "point_id": key.get("point_id")}
            else:
                cur.pop("pick_reason", None)
            for k in ("free_question", "compose_question", "compose_answers", "boss_mode", "answer_kind", "answered_at",
                      "input_mode", "compose_meta", "compose_exposed", "compose_reveal", "compose_ids", "compose_flags"):
                cur.pop(k, None)
        if mode_round:
            self._boss_mode_setup(b, cid)
        for u in active:                                 # W5v：選完題（含方式回合換題）才記本人拿到的那一題
            self.mark_shown(self.players[u], self.players[u].current.get("key"))
        return True

    def _boss_picks(self, b: dict, cid: str, qs: list, qtype: str | None = None, exclude=None,
                    compose_only: bool = False) -> dict:
        """AC-EAI-07（P1）：learning.director.pick_boss_items 依本人歷程換題；全隊 (概念, 題型) 不變。
        旗標關（PM-2）或出錯 → 原出題順序。相容者寫一筆本人的 suggested {source: boss}。
        W5v（W4-SEC-8）：有人在本概念有未解決的信心 3 答錯時，qs 後面另接同 (概念, 題型)、落在那些重點上的
        額外候選（_boss_extra_candidates；slot ≥ 人數，只給個人化選題用），單人也能換題。"""
        if not (self.exp_ai and self.flags.get("strategy_registry_enabled")):
            return {}
        from ...learning.director import (
            BossCandidate,
            boss_suggested_fields,
            pick_boss_items,
        )
        try:
            views = {}
            for u in b.get("active", b["alive"]):
                v = self.director_view_for(self.players[u], cid)
                if v is not None:
                    views[u] = v
            wanted: list[str] = []
            for v in views.values():
                if v.concept_id == cid:
                    wanted += [sw.point_id for sw in v.sure_wrong if sw.point_id not in wanted]
            if wanted and qtype is not None:
                qs.extend(self._boss_extra_candidates(b, cid, qtype, qs, wanted, exclude, compose_only))
            shown = {u: self.shown_items(self.players[u]) for u in views}
            seen_any = frozenset().union(*shown.values()) if shown else frozenset()
            # W5v：第一級「新情境」也要沒出過——任何在場者出過的候選不帶 context_id（已審核的關主題本來就沒有）
            cands = [BossCandidate(i, key.get("point_id"), key.get("item_id") or f"boss:{i}",
                                   None if key.get("item_id") in seen_any else key.get("context_id"))
                     for i, (_, key) in enumerate(qs)]
            # W5v：第二級要「沒出過」：把本人的已出題併進 SureWrong.items（副本，不改共用的 view）
            unknown = {u for u in views if self.players[u].eai.get(UNKNOWN_SHOWN_KEY)}   # W6-R12
            merged = {u: dataclasses.replace(v, sure_wrong=tuple(
                          dataclasses.replace(sw, items=sw.items | shown[u], known=sw.known and u not in unknown)
                          for sw in v.sure_wrong)) if shown[u] or u in unknown else v
                      for u, v in views.items()}
            picks = pick_boss_items(merged, players=list(b.get("active", b["alive"])), concept_id=cid, candidates=cands)
            for u, (slot, reason) in list(picks.items()):    # 保險：拿到的題已出過就不附原因
                if reason is not None and cands[slot].item_id in shown.get(u, ()):
                    picks[u] = (slot, None)
        except Exception:
            log.exception("boss picks failed")
            return {}
        for u, (slot, reason) in picks.items():
            if reason is not None:
                self._buffer_event(self.players[u], "suggested", encounter_id=b["encounter_id"],
                                   **boss_suggested_fields(views[u], cands[slot], reason))
        return picks

    def _boss_extra_candidates(self, b: dict, cid: str, qtype: str, qs: list, points: list, exclude,
                               compose_only: bool) -> list:
        """W5v：同 (概念, 題型)、重點在 points 裡、本回合還沒有的題（以 item_id 去重）。只用已審核的主題包內容
        （不含 AI 迷霧段落）、遵守這座島的洩答排除（World.excluded）；方式回合的「講」只用有核可組句的重點。
        不用遊戲的亂數（因果鏈洗牌用本回合固定種子的區域亂數），所以沒有被選上時一切與現行相同。"""
        from .boss_modes import compose_points
        from .questions import _excluded_ids, auto_quiz, pack_fog_ids
        c = self.pack.concept(cid)
        want = set(points)
        if qtype == "talk":
            pool = compose_points(self.pack, cid) if compose_only else list(c.points)
            refs = [{"point_id": pt.point_id} for pt in pool if pt.point_id in want]
        elif qtype in ("fog", "quiz", "scenario"):
            ids = _excluded_ids(self.pack, cid, qtype, exclude)
            if ids is None:
                ids = {"fog": lambda: pack_fog_ids(c), "quiz": lambda: [q["quiz_id"] for q in auto_quiz(c)],
                       "scenario": lambda: [s.scenario_id for s in c.scenarios]}[qtype]()
            field = {"fog": "fog_ids", "quiz": "quiz_ids", "scenario": "scenario_ids"}[qtype]
            refs = [{field: [i]} for i in ids]
        else:
            refs = [{}]                                   # chain：每個概念只有一題
        local = random.Random(f"boss-extra:{b['encounter_id']}:{b['round']}")
        have = {key.get("item_id") for _, key in qs}
        out = []
        for ref in refs:
            try:
                q, key = make_question(self.pack, qtype, cid, ref, 0, local)
            except (ValueError, KeyError):
                continue
            if key.get("point_id") in want and key.get("item_id") and key["item_id"] not in have:
                have.add(key["item_id"])
                out.append((q, key))
            if len(out) >= BOSS_EXTRA_MAX:
                break
        return out

    def _battle_public(self, b: dict) -> dict:
        pub = {"hp": b["hp"], "hp_max": b["hp_max"], "round": b["round"] + 1, "max_rounds": BOSS_MAX_ROUNDS,
               "members": [{"user": u, "alive": u in b["alive"], "answered": u in b["answered"]} for u in b["members"]],
               "waiting": [u for u in b["alive"] if u not in b["answered"]], "last": list(b["last"])}
        if self.exp_ai:                                   # SYNC §9.2：不逐人公布，只給全隊總傷害
            pub["last"] = []
            pub["last_damage"] = sum(a["damage"] for a in b["last"])
            self.boss_offline_public(b, pub)              # W6-2：離線與額度（共用）
        return pub

    def _battle_flush_shared(self, b: dict) -> list[Outbound]:
        """SYNC §9.2：回合結算後才把本回合的正燈火併成一則 EXP_SHARED。"""
        n, b["shared_pending"] = b.get("shared_pending", 0), 0
        return self._shared_add(n) if n > 0 else []

    def _battle_push(self, b: dict, users) -> list[Outbound]:
        if self.exp_ai:                                   # W6-1：不在島上、或在島上但沒接回這一場的人不收
            users = [u for u in users if u in self.players and (self.players[u].current or {}).get("battle") is b]
        pub = self._battle_public(b)
        return [Outbound(to_user(u), server_message("EXP_BATTLE", {"encounter_id": b["encounter_id"], "battle": pub}))
                for u in users]

    def _battle_round(self, p, cur, verdict, level, result) -> list[Outbound]:
        """一位參戰者答完（_apply 已經算好燈火與體力）。所有在場的人都答完才結算這一回合。"""
        b = cur["battle"]
        if level == 3:
            p.counts.setdefault("boss_bet3", []).append(verdict == "ok")
        damage = (2 if level == 3 else 1) if verdict == "ok" else 0
        b["answered"][p.user] = {"user": p.user, "verdict": verdict, "level": level, "damage": damage}
        if p.hp <= 0 and p.user in b["alive"]:          # 體力歸零：退出這場戰鬥（_apply 之後會送回入口）
            b["alive"].remove(p.user)
        if self._boss_waiting(b):
            due = self._boss_wait_now(b)                 # W6-2：只剩離線者 → 開始扣額度（額度 0 → 立刻記未作答）
            result["battle"] = self._battle_public(b)
            if due:
                return due
            return self._battle_push(b, [u for u in b["alive"] if u != p.user])
        return self._battle_resolve(b, me=p.user, result=result)

    def _battle_resolve(self, b: dict, me: str | None = None, result: dict | None = None) -> list[Outbound]:
        """這一回合大家都答完了：扣關主體力，然後勝利、撤退或出下一題。"""
        self.boss_waited_events(b)                       # W6-2：本回合隊友多等的時間（不評量）
        b["last"] = list(b["answered"].values())
        b["hp"] = max(0, b["hp"] - sum(a["damage"] for a in b["last"]))
        b["answered"] = {}
        b["round"] += 1
        enc = self.world.encounters[b["encounter_id"]]
        end: dict = {}
        if b["hp"] <= 0:
            end = {"won": True}
            if enc.zone >= 0:
                end["gate_opened"] = self.world.zones[enc.zone].gate
        elif b["round"] >= BOSS_MAX_ROUNDS or not b["alive"]:
            end = {"retreat": True}
        else:
            if self._boss_modes_on() and not self._boss_w6():
                self.boss_drop_disconnected(b)            # G08：方式回合中離線、還沒回來的人照離線規則退出（W6-2 起不用）
            if not b["alive"]:
                end = {"retreat": True}
            elif not self._battle_questions(b):          # G.3 安全網：教材不足 → 撤退（reason 給客戶端）
                end = {"retreat": True, "reason": "material_shortage"}
        pub = {**self._battle_public(b), **{k: True for k in ("won", "retreat") if k in end},
               **({"reason": end["reason"]} if "reason" in end else {})}
        # 結束時通知所有還在島上、沒有自己離開的參戰者（含被擊倒的人）；還沒結束時通知還在場的人
        notify = ([u for u in b["members"] if u not in b["left"] and u in self.players] if end
                  else [u for u in b["alive"] if u in self.players       # W6-1：還原後還沒回來、或沒接回的人
                        and (self.players[u].current or {}).get("battle") is b])
        out: list[Outbound] = []
        for u in notify:
            msg: dict = {"battle": pub}
            if "gate_opened" in end:
                msg["gate_opened"] = end["gate_opened"]
            if not end and (b.get("modes") or u in (b.get("out") or ())):
                msg.update(self.boss_owner_fields(u, b))         # G08：mode_offer 取代題目（只在本人副本）
            elif not end:
                msg["next_question"] = self.players[u].current["question"]
                if self.players[u].current.get("pick_reason"):          # 只在本人的副本
                    msg["pick_reason"] = self.players[u].current["pick_reason"]
            if u == me:
                result.update(msg)
                if end.get("won"):
                    result["completed"] = True
            else:
                out.append(Outbound(to_user(u), server_message("EXP_BATTLE", {"encounter_id": b["encounter_id"], **msg})))
        out += self._battle_flush_shared(b)                 # 排在本回合 EXP_BATTLE 之後（AC-SYNC-32）
        if end.get("won"):
            out += self._battle_win(b, enc)
        elif end:
            out += self._battle_end(b)
        return out

    def _battle_end(self, b: dict) -> list[Outbound]:
        """戰鬥結束（勝利、撤退或沒人了）：放開每一位還在戰鬥裡的人。"""
        b["over"] = True
        pending = self._battle_flush_shared(b)
        self.battles.pop(b["encounter_id"], None)
        for u in b["members"]:
            q = self.players.get(u)
            if q is not None and q.current and q.current.get("battle") is b:
                q.current = None
        self.busy.pop(b["encounter_id"], None)
        return pending + [Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": b["encounter_id"], "busy_by": None}))]

    def _battle_win(self, b: dict, enc) -> list[Outbound]:
        out = self._battle_end(b)
        self.opened.add(enc.encounter_id)
        out.append(Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": enc.encounter_id, "completed": True})))
        for u in b["members"]:                          # 參戰者（含被擊倒的人，不含自己離開的人）都記上這位關主
            q = self.players.get(u)
            if q is None or u in b["left"]:
                continue
            q.bosses.add(enc.encounter_id)
            self._saves.append((u, q.save()))
            if enc.encounter_id == "summit-boss":
                out += self._clear(q)
        return out + [self._state_msg(self.players[u]) for u in self.online()]   # 關卡全隊共用：大家的進度都變了

    def _battle_leave(self, user: str, b: dict) -> list[Outbound]:
        """參戰者自己離開（按離開、離線）：退出這場戰鬥；剩下的人都答完了就結算。"""
        if b["over"] or user not in b["alive"]:
            return []
        b["alive"].remove(user)
        b["left"].append(user)
        b["answered"].pop(user, None)
        (b.get("modes") or {}).pop(user, None)          # G08：離開的人不留倒數、不補未作答
        if not b["alive"]:
            return self._battle_end(b)
        if b["answered"] and not self._boss_waiting(b):
            return self._battle_resolve(b)
        if self._boss_w6() and self._boss_stalled(b):    # W6-2：剩下的人都沒有題目 → 現在出題
            return self._boss_reissue(b)
        self._boss_wait_sync(b)
        return self._battle_push(b, b["alive"])

    # ------------------------------------------------------------------ 拼圖遺跡

    def _ruin_interact(self, p, enc) -> tuple[dict, list[Outbound]]:
        if enc.encounter_id in self.jigsaws:
            raise ProtocolError(ErrorCode.BUSY, "the ruin is being repaired")
        if enc.encounter_id in p.done and enc.encounter_id not in self.rallies:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already completed")
        return self._rally_join(p, enc)

    def _jigsaw_start(self, enc, members: list[str], requester: str | None) -> list[Outbound]:
        attempt = max(self.players[u].attempts.get(enc.encounter_id, 0) for u in members)
        q, key = make_question(self.pack, "chain", enc.concept_id, enc.ref, attempt, self.rng)
        cards = {c["card_id"]: {"card_id": c["card_id"], "text": c["text"], "owner": members[i % len(members)]}
                 for i, c in enumerate(q["cards"])}
        j = {"encounter_id": enc.encounter_id, "key": key, "cards": cards, "slots": [None] * len(cards),
             "agreed": {}, "members": list(members), "over": False}
        self.jigsaws[enc.encounter_id] = j
        self.busy[enc.encounter_id] = members[0]
        for u in members:
            pl = self.players[u]
            pl.current = {"encounter_id": enc.encounter_id, "kind": "cliff", "jigsaw": j, "qtype": "chain",
                          "key": key, "question": q, "hint_used": False, "helper": enc.encounter_id in pl.done,
                          "public": {**enc.public(), "line": "", "question": None}}
            self.mark_shown(pl, key)                     # W5v：拼圖遺跡的每位成員都看到這一題
        out = [Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": enc.encounter_id, "busy_by": members[0]}))]
        return out + self._jigsaw_push(j, skip=requester, start=True)

    def _jigsaw_view(self, j: dict, user: str) -> dict:
        placed = {cid for cid in j["slots"] if cid is not None}
        return {"encounter_id": j["encounter_id"], "prompt": JIGSAW_PROMPT, "members": list(j["members"]),
                "slots": [None if cid is None else dict(j["cards"][cid]) for cid in j["slots"]],
                "hand": [{"card_id": c["card_id"], "text": c["text"]} for c in j["cards"].values()
                         if c["owner"] == user and c["card_id"] not in placed],
                "agreed": sorted(j["agreed"]), "full": all(s is not None for s in j["slots"])}

    def _jigsaw_push(self, j: dict, skip: str | None = None, start: bool = False) -> list[Outbound]:
        extra = {"start": True} if start else {}
        return [Outbound(to_user(u), server_message("EXP_JIGSAW", {**self._jigsaw_view(j, u), **extra}))
                for u in j["members"] if u != skip]

    def _jigsaw_of(self, user: str, enc_id: str) -> dict:
        j = self.jigsaws.get(enc_id)
        if j is None or user not in j["members"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not repairing this ruin")
        return j

    def _on_exp_jigsaw_place(self, user, pl) -> tuple[dict, list[Outbound]]:
        """放（slot ≥ 0）或拿回（slot = −1）自己的一塊石塊；放到自己另一塊上面就互換。"""
        j = self._jigsaw_of(user, pl.encounter_id)
        card = j["cards"].get(pl.card_id)
        if card is None or card["owner"] != user:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "not your stone")
        slots = j["slots"]
        if pl.slot >= len(slots):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no such slot")
        old = slots.index(pl.card_id) if pl.card_id in slots else -1
        if pl.slot < 0:
            if old >= 0:
                slots[old] = None
        elif slots[pl.slot] != pl.card_id:
            target = slots[pl.slot]
            if target is not None and j["cards"][target]["owner"] != user:
                raise ProtocolError(ErrorCode.BUSY, f"{j['cards'][target]['owner']}'s stone is there")
            if old >= 0:
                slots[old] = target
            slots[pl.slot] = pl.card_id
        j["agreed"] = {}                                # 任何移動都要重新同意
        self.first_action_buffered(self.players[user], "cliff")   # SPEC-EVENT：遺跡的有效操作
        return {"jigsaw": self._jigsaw_view(j, user)}, self._jigsaw_push(j, skip=user)

    def _on_exp_jigsaw_agree(self, user, pl) -> tuple[dict, list[Outbound]]:
        j = self._jigsaw_of(user, pl.encounter_id)
        if any(s is None for s in j["slots"]):
            raise ProtocolError(ErrorCode.WRONG_STEP, "fill every slot first")
        j["agreed"][user] = pl.level
        self.first_action_buffered(self.players[user], "cliff")
        if len(j["agreed"]) < len(j["members"]):
            return {"jigsaw": self._jigsaw_view(j, user)}, self._jigsaw_push(j, skip=user)
        return self._jigsaw_finish(j, user)

    def _jigsaw_finish(self, j: dict, me: str) -> tuple[dict, list[Outbound]]:
        """全部同意：判定一次，每個人用自己的信心各自計分（§4.1）。"""
        verdict, detail = grade("chain", j["key"], list(j["slots"]))
        j["over"] = True
        self.jigsaws.pop(j["encounter_id"], None)
        text = " → ".join(j["cards"][c]["text"] for c in j["slots"])
        views = {u: self._jigsaw_view(j, u) for u in j["members"]}
        out: list[Outbound] = []
        reply: dict = {}
        for u in j["members"]:
            q = self.players[u]
            cur = q.current
            cur.update(level=j["agreed"][u], use_charm=False, answer_text=text)
            res, o = self._apply(q, cur, verdict, detail)
            out += o
            if u == me:
                reply = {"jigsaw": {**views[u], "result": res}}
            else:
                out.append(Outbound(to_user(u), server_message("EXP_JIGSAW", {**views[u], "result": res})))
        if self.busy.pop(j["encounter_id"], None) is not None:
            out.append(Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": j["encounter_id"], "busy_by": None})))
        return reply, out

    def _jigsaw_leave(self, user: str, j: dict) -> list[Outbound]:
        if j["over"] or user not in j["members"]:
            return []
        j["members"].remove(user)
        j["agreed"] = {}
        if len(j["members"]) < JIGSAW_MIN:
            return self._jigsaw_cancel(j)
        mine = [c for c in j["cards"].values() if c["owner"] == user]
        for i, c in enumerate(mine):                   # 離開的人的石塊（含已放上去的）分給留下的人
            c["owner"] = j["members"][i % len(j["members"])]
        return self._jigsaw_push(j)

    def _jigsaw_cancel(self, j: dict) -> list[Outbound]:
        j["over"] = True
        self.jigsaws.pop(j["encounter_id"], None)
        out = []
        for u in j["members"]:
            q = self.players.get(u)
            if q is not None and q.current and q.current.get("jigsaw") is j:
                q.current = None
            out.append(Outbound(to_user(u), server_message("EXP_JIGSAW", {"encounter_id": j["encounter_id"], "cancelled": True})))
        if self.busy.pop(j["encounter_id"], None) is not None:
            out.append(Outbound(ALL, server_message("EXP_ENCOUNTER_UPDATE", {"encounter_id": j["encounter_id"], "busy_by": None})))
        return out

    # ------------------------------------------------------------------ 離開（_release 會呼叫）

    @staticmethod
    def is_coop(cur: dict | None) -> bool:
        return bool(cur) and bool(cur.get("rally") or "battle" in cur or "jigsaw" in cur)

    def _coop_detach(self, user: str, cur: dict) -> list[Outbound]:
        if cur.get("rally"):
            return self._rally_leave(user, cur["encounter_id"])
        if "battle" in cur:
            return self._battle_leave(user, cur["battle"])
        if "jigsaw" in cur:
            return self._jigsaw_leave(user, cur["jigsaw"])
        return []
