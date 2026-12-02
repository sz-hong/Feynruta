"""互問（specs/expedition.md §7）：島上的兩位玩家互相出題、作答、評分。

流程（每一步都推送 EXP_PEER 給兩人，內容是「這個人看到的整個互問」）：
  1. A 走到 B 旁邊送 EXP_PEER_INVITE；B 收到邀請，EXP_PEER_REPLY 接受或拒絕。
  2. 兩人各用這一區的概念出一題（EXP_PEER_ASK：選一個重點、問題卡、至少 8 字）。
  3. 拿到對方的題目後，各自選信心並作答（EXP_PEER_ANSWER）。
  4. 出題的人看著答案卡（自己選的重點）評分（EXP_PEER_GRADE）：套用到答題者的燈火與體力（§5）；
     出題者另得 +1 燈火，選了「為什麼」卡且對方答對再 +1。
  5. 兩人都評完分就結束。同一對玩家每一區只能互問一次；任何一方可以取消（EXP_PEER_CANCEL），
     離線或離開島也會取消。取消時還沒評分的部分不計分，不扣任何人的體力。

互問進行中不能移動，也不能開始遭遇；遭遇進行中也不能邀請或接受互問。
"""
from __future__ import annotations

import math
from typing import Optional

from shared.protocol import ErrorCode, ProtocolError, server_message

from ..base import Outbound, to_user
from ..scoring import calibration_points

PEER_REACH = 4.0            # 邀請的距離（比遭遇稍遠，兩個人都在走動）
CARD_NAMES = {"explain": "說明", "why": "為什麼", "example": "舉例"}
OPEN = ("invited", "active")


class PeerMixin:
    """ExpeditionGame 的互問部分。需要：players、world、pack、disconnected、_state_msg、_knock_out、_saves。"""

    def _peer_init(self) -> None:
        self.peers: dict[str, dict] = {}         # peer_id → 互問
        self.peer_of: dict[str, str] = {}        # 玩家 → 進行中（邀請中或互問中）的 peer_id
        self._peer_seq = 0

    # ------------------------------------------------------------------ 查詢

    def in_peer(self, user: str, active_only: bool = False) -> bool:
        pid = self.peer_of.get(user)
        if pid is None:
            return False
        return not active_only or self.peers[pid]["status"] == "active"

    def _peer(self, user: str, peer_id: str) -> dict:
        s = self.peers.get(peer_id)
        if s is None or user not in (s["a"], s["b"]):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown peer session")
        return s

    @staticmethod
    def _partner(s: dict, user: str) -> str:
        return s["b"] if user == s["a"] else s["a"]

    def _peer_zone(self, p) -> int:
        return min(self.world.zone_of_z(p.z), len(self.world.zones) - 1)

    def _peer_view(self, s: dict, user: str) -> dict:
        v = self._partner(s, user)
        c = self.pack.concept(s["concept_id"])
        mine_q, their_q = s["q"].get(user), s["q"].get(v)
        their_ans = s["ans"].get(v)
        to_grade = None
        if their_ans is not None and mine_q is not None:
            pt = c.point(mine_q["point_id"])
            to_grade = {"text": their_ans["text"], "level": their_ans["level"],
                        "question": mine_q["text"], "card": mine_q["card"],
                        "answer_card": {"name": pt.name, "content": pt.content, "source": pt.source}}
        question = None
        if their_q is not None:
            question = {"card": their_q["card"], "text": their_q["text"], "point_name": c.point(their_q["point_id"]).name}
        return {
            "peer_id": s["id"], "partner": v, "role": "inviter" if user == s["a"] else "invitee",
            "status": s["status"], "zone": s["zone"], "by": s.get("by"),
            "concept": {"concept_id": c.concept_id, "title": c.title,
                        "points": [{"point_id": p.point_id, "name": p.name} for p in c.points]},
            "asked": mine_q is not None, "question": question,
            "answered": user in s["ans"], "to_grade": to_grade, "graded": user in s["graded"],
            "result": s["res"].get(user), "bonus": s["bonus"].get(user),
        }

    def _peer_msgs(self, s: dict) -> list[Outbound]:
        out = []
        for u in (s["a"], s["b"]):
            if u in self.players and u not in self.disconnected:
                out.append(Outbound(to_user(u), server_message("EXP_PEER", self._peer_view(s, u))))
        return out

    def _peer_close(self, s: dict, status: str, by: Optional[str] = None) -> list[Outbound]:
        s["status"] = status
        if by:
            s["by"] = by
        for u in (s["a"], s["b"]):
            if self.peer_of.get(u) == s["id"]:
                del self.peer_of[u]
        return self._peer_msgs(s)

    def _peer_cancel_for(self, user: str) -> list[Outbound]:
        """離線或離開島：取消這個人的互問（還沒評分的部分不計分）。"""
        pid = self.peer_of.get(user)
        if pid is None:
            return []
        return self._peer_close(self.peers[pid], "cancelled", by=user)

    # ------------------------------------------------------------------ 訊息

    def _on_exp_peer_invite(self, user, pl) -> tuple[dict, list[Outbound]]:
        p = self._player(user)
        target = pl.user
        q = self.players.get(target)
        if target == user or q is None or target in self.disconnected:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "no such player on the island")
        if p.current is not None or q.current is not None or self.in_peer(user) or self.in_peer(target):
            raise ProtocolError(ErrorCode.BUSY, "someone is busy")
        if math.hypot(p.x - q.x, p.z - q.z) > PEER_REACH:
            raise ProtocolError(ErrorCode.TOO_FAR)
        zone = self._peer_zone(p)
        if target in p.peer_done.get(zone, []) or user in q.peer_done.get(zone, []):
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED, "already asked each other in this zone")
        self._peer_seq += 1
        pid = f"peer{self._peer_seq}"
        s = {"id": pid, "a": user, "b": target, "status": "invited", "zone": zone,
             "concept_id": self.world.zones[zone].concept_id,
             "q": {}, "ans": {}, "graded": {}, "res": {}, "bonus": {}}
        self.peers[pid] = s
        self.peer_of[user] = self.peer_of[target] = pid
        return {"peer_id": pid}, self._peer_msgs(s)

    def _on_exp_peer_reply(self, user, pl) -> tuple[dict, list[Outbound]]:
        s = self._peer(user, pl.peer_id)
        if s["status"] != "invited" or user != s["b"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not an open invitation")
        if not pl.accept:
            return {}, self._peer_close(s, "declined", by=user)
        if self.players[user].current is not None or self.players[s["a"]].current is not None:
            raise ProtocolError(ErrorCode.BUSY, "finish the encounter first")
        s["status"] = "active"
        return {}, self._peer_msgs(s)

    def _active(self, user: str, peer_id: str) -> dict:
        s = self._peer(user, peer_id)
        if s["status"] != "active":
            raise ProtocolError(ErrorCode.WRONG_STEP, "this peer session is not active")
        return s

    def _on_exp_peer_ask(self, user, pl) -> tuple[dict, list[Outbound]]:
        s = self._active(user, pl.peer_id)
        if user in s["q"]:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        c = self.pack.concept(s["concept_id"])
        if pl.point_id not in {p.point_id for p in c.points}:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown point")
        s["q"][user] = {"point_id": pl.point_id, "card": pl.card, "text": pl.text.strip()}
        p = self.players[user]
        p.counts["peer_asks"] = p.counts.get("peer_asks", 0) + 1
        return {}, self._peer_msgs(s)

    def _on_exp_peer_answer(self, user, pl) -> tuple[dict, list[Outbound]]:
        s = self._active(user, pl.peer_id)
        if self._partner(s, user) not in s["q"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no question yet")
        if user in s["ans"]:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        s["ans"][user] = {"level": pl.level, "text": pl.text.strip()}
        return {}, self._peer_msgs(s)

    def _on_exp_peer_grade(self, user, pl) -> tuple[dict, list[Outbound]]:
        s = self._active(user, pl.peer_id)
        v = self._partner(s, user)
        if v not in s["ans"] or user not in s["q"]:
            raise ProtocolError(ErrorCode.WRONG_STEP, "nothing to grade yet")
        if user in s["graded"]:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        s["graded"][user] = pl.verdict
        out: list[Outbound] = []
        # 答題者：依信心計燈火與體力（§5）
        result, more = self._peer_apply_answer(self.players[v], s, user, pl.verdict)
        s["res"][v] = result
        out += more
        # 出題者：+1，選「為什麼」卡且對方答對再 +1
        bonus = 1 + int(s["q"][user]["card"] == "why" and pl.verdict == "ok")
        s["bonus"][user] = bonus
        if bonus == 2:                               # 獎章「深掘者」：出「為什麼」題而且對方答對（§13）
            asker = self.players[user]
            asker.counts["deep_questions"] = asker.counts.get("deep_questions", 0) + 1
        out += self._peer_bonus(self.players[user], s, bonus)
        if len(s["graded"]) == 2:
            for a, b in ((s["a"], s["b"]), (s["b"], s["a"])):
                self.players[a].peer_done.setdefault(s["zone"], [])
                if b not in self.players[a].peer_done[s["zone"]]:
                    self.players[a].peer_done[s["zone"]].append(b)
                self._saves.append((a, self.players[a].save()))
            out += self._peer_close(s, "done")
        else:
            out += self._peer_msgs(s)
        return {}, out

    def _on_exp_peer_cancel(self, user, pl) -> tuple[dict, list[Outbound]]:
        s = self._peer(user, pl.peer_id)
        if s["status"] not in OPEN:
            return {}, []
        return {}, self._peer_close(s, "cancelled", by=user)

    # ------------------------------------------------------------------ 計分

    def _peer_apply_answer(self, p, s: dict, grader: str, verdict: str) -> tuple[dict, list[Outbound]]:
        from .game import HP_LOSS, LIGHTS_OK, LIGHTS_PARTIAL, add_mistake   # 避免循環匯入

        ans, q = s["ans"][p.user], s["q"][grader]
        c = self.pack.concept(s["concept_id"])
        pt = c.point(q["point_id"])
        level = ans["level"]
        gained = LIGHTS_OK[level] if verdict == "ok" else LIGHTS_PARTIAL[level] if verdict == "partial" else 0
        hp_loss = HP_LOSS[level] if verdict == "wrong" else 0
        level_before = p.level
        p.lights += gained
        p.visit_lights += gained
        p.zone_lights[s["zone"]] = p.zone_lights.get(s["zone"], 0) + gained
        p.hp = max(0, p.hp - hp_loss)
        entry = {"encounter_id": f"peer:{grader}", "kind": "peer", "qtype": "peer", "concept_id": c.concept_id,
                 "point_id": pt.point_id, "prompt": q["text"], "answer": ans["text"], "level": level,
                 "verdict": verdict, "lights": gained, "hp_loss": hp_loss, "correction": pt.content,
                 "source": pt.source, "graded_by": grader}
        p.log.append(entry)
        p.visit.append({**entry, "calibration": calibration_points(level, verdict == "ok")})
        if verdict == "wrong" and level >= 2:
            add_mistake(p, {"concept_id": c.concept_id, "point_id": pt.point_id, "prompt": q["text"], "wrong": ans["text"],
                            "correction": pt.content, "source": pt.source, "level": level})
        result = {"verdict": verdict, "lights": gained, "hp_loss": hp_loss, "correction": pt.content,
                  "source": pt.source, "graded_by": grader}
        if p.level > level_before:
            p.hp = min(p.hp_max, p.hp + 1)
            result["level_up"] = p.level
        out: list[Outbound] = []
        if p.hp <= 0:
            out += self._knock_out(p, result)
        out.append(self._state_msg(p))
        self._saves.append((p.user, p.save()))
        return result, out

    def _peer_bonus(self, p, s: dict, bonus: int) -> list[Outbound]:
        level_before = p.level
        p.lights += bonus
        p.visit_lights += bonus
        p.zone_lights[s["zone"]] = p.zone_lights.get(s["zone"], 0) + bonus
        if p.level > level_before:
            p.hp = min(p.hp_max, p.hp + 1)
        self._saves.append((p.user, p.save()))
        return [self._state_msg(p)]
