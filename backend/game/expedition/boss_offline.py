"""W6-2（裁定 W6-R7、W6-R8；SPEC-EXP-SYNC §9.4.1）：擴充房關主戰的斷線保留與隊友多等上限。

擴充房（與 G08 旗標無關）：離線的參戰者留在戰鬥裡直到島上的斷線寬限期滿。每回合全隊合計一份
`boss_offline_wait_s` 額度：本回合有題、還沒定的人只剩離線者、且有人在線時開始扣；有人回來停表，再離線接著扣。
用完 → 離線者記 unanswered／disconnected（不算錯、不扣血燈），照常結算。出題時仍離線的人這一回合不出題（`out`）。
沒有人在線：不扣、不推進，寬限期滿各自退出。一般房完全不經過這裡。

回合狀態（`b`）新增：`out`（本回合不出題的人）、`wait_left`（剩餘額度秒數）、`wait_since`（開始扣的時刻或 None）。
"""
from __future__ import annotations

import math

from shared.protocol import ErrorCode, ProtocolError, server_message

from ..base import Outbound, to_user

WAIT_DEFAULT = 10.0


class _None:
    current = None


_NONE = _None()


class BossOfflineMixin:
    def _boss_w6(self) -> bool:
        return bool(self.exp_ai)

    def _boss_wait_cfg(self) -> float:
        return float(self.lab_cfg.get("boss_offline_wait_s", WAIT_DEFAULT))

    def _boss_is_offline(self, u: str, b: dict | None = None) -> bool:
        """離線：斷線中、不在島上，或在島上但沒有接回這一場（W6-1：還原後用「重新開始」登島的人）。"""
        if u in self.disconnected or u not in self.players:
            return True
        if b is None:
            return False
        cur = self.players[u].current
        return not (cur and cur.get("battle") is b)

    def _boss_waiting(self, b: dict) -> list[str]:
        """W：還在場、本回合有題、還沒定的人。"""
        out = b.get("out") or ()
        return [u for u in b["alive"] if u not in b["answered"] and u not in out]

    def _boss_anyone_online(self, b: dict) -> bool:
        return any(not self._boss_is_offline(u, b) for u in b["alive"])

    def _boss_round_reset(self, b: dict, active: list[str]) -> None:
        """出題時：本回合的出題名單與額度。不出題的人清掉上一回合的題目（不能再答、不能用提示）。"""
        b["out"] = [u for u in b["alive"] if u not in active]
        b["wait_left"] = self._boss_wait_cfg()
        b["wait_since"] = None
        b["waiters"] = []
        for u in b["out"]:
            cur = (self.players.get(u) or _NONE).current
            if not cur or cur.get("battle") is not b:
                continue
            for k in ("key", "pick_reason", "free_question", "compose_question", "compose_answers", "boss_mode",
                      "answer_kind", "answered_at", "input_mode", "compose_meta", "compose_exposed", "compose_reveal",
                      "compose_ids", "compose_flags"):
                cur.pop(k, None)
            cur.update(question=None, awaiting=None, hint_used=False)
            cur["public"]["question"] = None

    def boss_sitting_out(self, p, cur: dict) -> None:
        """這一回合不出題給他：作答、提示、選方式都拒絕。"""
        b = cur.get("battle") if cur else None
        if b is not None and self._boss_w6() and p.user in (b.get("out") or ()):
            raise ProtocolError(ErrorCode.WRONG_STEP, "sitting out this round")

    def _boss_stalled(self, b: dict) -> bool:
        """這一回合沒有人能作答、也沒有人答過，但有在場的人在線 → 該現在出題。"""
        return (not b["over"] and bool(b["alive"]) and not self._boss_waiting(b) and not b["answered"]
                and self._boss_anyone_online(b))

    def _boss_reissue(self, b: dict) -> list[Outbound]:
        """同一回合重新出題給在線的人（held、只剩不出題的人）；教材不足 → 跟結算時一樣撤退。"""
        if not self._battle_questions(b):
            pub = {**self._battle_public(b), "retreat": True, "reason": "material_shortage"}
            out = [Outbound(to_user(u), server_message("EXP_BATTLE", {"encounter_id": b["encounter_id"], "battle": pub}))
                   for u in b["members"] if u not in b["left"] and u in self.players]
            return out + self._battle_end(b)
        pub = self._battle_public(b)
        return [Outbound(to_user(u), server_message("EXP_BATTLE", {
            "encounter_id": b["encounter_id"], "battle": pub, **self.boss_owner_fields(u, b)}))
            for u in b["alive"] if not self._boss_is_offline(u, b)]

    def _boss_wait_should_run(self, b: dict) -> bool:
        w = self._boss_waiting(b)
        return (not b["over"] and bool(w) and all(self._boss_is_offline(u, b) for u in w)
                and self._boss_anyone_online(b))                     # 額度已用完（0）也照跑：截止就是現在

    def _boss_wait_sync(self, b: dict) -> bool:
        """依目前狀態開始或停止扣額度；回傳是否切換。"""
        if not self._boss_w6() or "wait_left" not in b:
            return False
        run = self._boss_wait_should_run(b)
        now = self.clock()
        if run and b.get("wait_since") is None:
            b["wait_since"] = now
            b["waiters"] = sorted(set(b.get("waiters") or ()) |               # 在等的人：開始扣時在線的參戰者
                                  {u for u in b["alive"] if not self._boss_is_offline(u, b)})
            return True
        if not run and b.get("wait_since") is not None:
            b["wait_left"] = max(0.0, b["wait_left"] - (now - b["wait_since"]))
            b["wait_since"] = None
            return True
        return False

    def _boss_wait_deadline(self, b: dict) -> float | None:
        if b.get("wait_since") is None or b["over"]:
            return None
        return b["wait_since"] + b["wait_left"]

    def _boss_wait_left_s(self, b: dict) -> int:
        left = b.get("wait_left", 0.0)
        if b.get("wait_since") is not None:
            left = max(0.0, left - (self.clock() - b["wait_since"]))
        return max(0, math.ceil(left - 1e-9))

    def _boss_wait_spent_ms(self, b: dict) -> int:
        return round((self._boss_wait_cfg() - b.get("wait_left", self._boss_wait_cfg())) * 1000)

    def boss_offline_public(self, b: dict, pub: dict) -> None:
        """_battle_public（擴充房）：誰離線、額度狀態（共用，不含任何人的題目或作答）。"""
        off = [u for u in b["alive"] if self._boss_is_offline(u, b)]
        for m in pub["members"]:
            if m["user"] in off:
                m["offline"] = True
        pub["waiting"] = self._boss_waiting(b)
        users = [u for u in self._boss_waiting(b) if u in off]
        if users:                                        # 沒有要等的人（都已定、或這回合不出題）就不送
            pub["offline_wait"] = {"users": users,
                                   "left_s": self._boss_wait_left_s(b), "running": b.get("wait_since") is not None}

    def _boss_wait_now(self, b: dict) -> list[Outbound]:
        """同步額度；已到期（額度用完或設定為 0）就立刻記未作答。"""
        out = self._boss_wait_expire(b, self.clock())          # 先記已經到期的（截止早於這次變化）
        self._boss_wait_sync(b)
        return out + self._boss_wait_expire(b, self.clock())

    def _boss_wait_expire(self, b: dict, now: float) -> list[Outbound]:
        dl = self._boss_wait_deadline(b)
        if dl is None or now < dl:
            return []
        b["wait_left"], b["wait_since"] = 0.0, None
        out: list[Outbound] = []
        for u in [u for u in self._boss_waiting(b) if self._boss_is_offline(u, b)]:
            if b["over"] or u not in self._boss_waiting(b):
                continue
            out += self._boss_unanswered(u, b, "disconnected")
        return out

    def boss_offline_next_deadline(self) -> float | None:
        if not self._boss_w6():
            return None
        ds = [self._boss_wait_deadline(b) for b in self.battles.values()]
        ds = [d for d in ds if d is not None]
        return min(ds) if ds else None

    def boss_offline_on_timer(self, now: float) -> list[Outbound]:
        if not self._boss_w6():
            return []
        out: list[Outbound] = []
        for b in list(self.battles.values()):
            out += self._boss_wait_expire(b, now)
        return out

    def boss_waited_events(self, b: dict) -> None:
        """回合結算：額度用掉 > 0 → 每位在線、在等的參戰者一筆 boss_waited（不評量）。"""
        if not self._boss_w6() or "wait_left" not in b:
            return
        self._boss_wait_sync(b)
        spent = self._boss_wait_spent_ms(b)
        if spent <= 0:
            return
        cid = b["concept_ids"][b["round"] % len(b["concept_ids"])]
        for u in b["alive"]:
            p = self.players.get(u)
            if p is None or self._boss_is_offline(u, b) or u not in (b.get("waiters") or ()):
                continue
            self._buffer_event(p, "boss_waited", encounter_id=b["encounter_id"], concept_id=cid,
                               round=min(99, b["round"] + 1), offline_wait_ms=spent)

    # ------------------------------------------------------------------ 斷線、重連

    def boss_on_disconnect(self, p) -> list[Outbound]:
        """擴充房：留在戰鬥裡（任何題型）；更新額度並通知在線的參戰者。"""
        cur = p.current
        b = cur.get("battle") if cur else None
        if b is None or b["over"]:
            return []
        out = self._boss_wait_now(b)
        if b["over"] or out:
            return out
        return self._battle_push(b, [u for u in b["alive"] if not self._boss_is_offline(u, b)])

    def boss_before_back(self, user: str) -> list[Outbound]:
        """回來的請求與截止同時到：還算離線時先記用完（截止含等號）。"""
        p = self.players.get(user)
        b = (p.current or {}).get("battle") if p is not None else None
        if not self._boss_w6() or b is None or b["over"]:
            return []
        return self._boss_wait_expire(b, self.clock())

    def boss_back(self, p) -> list[Outbound]:
        """回來（重連、重載本人）之後：停表；這一回合沒有人能作答就現在出題。"""
        cur = p.current
        b = cur.get("battle") if cur else None
        out: list[Outbound] = []
        if b is None or b["over"] or p.user not in b["alive"]:
            return out
        if self._boss_stalled(b):                                # held／只剩不出題的人：現在出題
            out = [o for o in self._boss_reissue(b) if o.audience != to_user(p.user)]
            if b["over"]:
                return out
        if self._boss_wait_sync(b):
            out += self._battle_push(b, [u for u in b["alive"] if u != p.user and not self._boss_is_offline(u, b)])
        if self._boss_wait_deadline(b) is not None and self.clock() >= self._boss_wait_deadline(b):
            out += self._boss_wait_expire(b, self.clock())
        return out
