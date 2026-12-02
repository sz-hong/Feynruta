"""三種狀態機共用的部分（specs/interfaces.md §6.2）：分送對象、斷線與暫停、AI 請求的排隊與套用。

狀態機是純邏輯、不碰網路：每個操作回傳 Outbound 清單，由傳輸層依 audience 分送。
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, Literal, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

TEAMS = ("A", "B")


@dataclass(frozen=True)
class Audience:
    kind: Literal["all", "team", "user"]
    key: Optional[str] = None


ALL = Audience("all")


def to_team(team: str) -> Audience:
    return Audience("team", team)


def to_user(user: str) -> Audience:
    return Audience("user", user)


@dataclass(frozen=True)
class Outbound:
    audience: Audience
    message: dict


@dataclass(frozen=True)
class AIRequest:
    request_id: str
    kind: str
    data: dict


class BaseGame:
    mode: str = ""
    ALLOWED: dict[Step, set[str]] = {}
    ALLOWED_WHEN_FINISHED: set[str] = set()

    def __init__(self, teams: dict[str, list[str]], creator: str, apprentices: Iterable[str] = (),
                 rng: Optional[random.Random] = None, grace_sec: float = 60,
                 judge: Literal["manual", "ai"] = "manual") -> None:
        self.teams = {t: list(teams.get(t, [])) for t in TEAMS}
        self.creator = creator
        self.rng = rng or random.Random()
        self.grace_sec = grace_sec
        self.judge = judge
        self.members = [u for t in TEAMS for u in self.teams[t]]
        self.apprentices: set[str] = set(apprentices)
        self.humans = [u for u in self.members if u not in self.apprentices]
        self.team_of = {u: t for t in TEAMS for u in self.teams[t]}
        self.active: set[str] = set(self.members)
        self.disconnected: set[str] = set()
        self.paused = False
        self.finished = False
        self.step: Step = Step.BET
        self.done: set[str] = set()
        self.score_public: Optional[dict] = None
        self.xp_items: dict[str, list[tuple[str, int]]] = {u: [] for u in self.humans}
        self._ai_seq = 0
        self._ai_queue: list[AIRequest] = []
        self._ai_open: dict[str, tuple[str, dict]] = {}     # request_id -> (kind, meta)
        self._deferred: list[tuple[str, Optional[dict]]] = []

    # ------------------------------------------------------------------ helpers

    @property
    def concept_id(self) -> Optional[str]:
        return None

    def active_humans(self) -> list[str]:
        return [u for u in self.humans if u in self.active]

    def actors(self) -> list[str]:
        if self.step in (Step.AI_PENDING, Step.SUMMARY):
            return []
        return self.active_humans()

    def opponent(self, team: str) -> str:
        return "B" if team == "A" else "A"

    def recipients(self, outbound: Outbound) -> set[str]:
        a = outbound.audience
        if a.kind == "all":
            return set(self.humans)
        if a.kind == "team":
            return {u for u in self.teams.get(a.key or "", []) if u not in self.apprentices}
        return {a.key} if a.key in self.humans else set()

    def _step_msg(self) -> Outbound:
        return Outbound(ALL, server_message("STEP", {
            "step": self.step.value, "concept_id": self.concept_id, "actors": self.actors()}))

    def _xp(self, user: str, reason: str, amount: int) -> None:
        if user in self.xp_items:
            self.xp_items[user].append((reason, amount))

    def final_xp(self) -> dict[str, int]:
        return {u: max(0, sum(a for _, a in self.xp_items[u])) for u in self.humans}

    # ------------------------------------------------------------------ dispatch

    def handle(self, user: str, msg_type: str, payload) -> tuple[dict, list[Outbound]]:
        if self.finished and msg_type not in self.ALLOWED_WHEN_FINISHED:
            raise ProtocolError(ErrorCode.WRONG_STEP, "game finished")
        if self.paused:
            raise ProtocolError(ErrorCode.SESSION_PAUSED)
        if user not in self.humans or user not in self.active:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        if msg_type == "ADVANCE":
            if user != self.creator:
                raise ProtocolError(ErrorCode.NOT_CREATOR)
            return {}, self._force_advance()
        special = self._special(user, msg_type, payload)
        if special is not None:
            return special
        if msg_type not in self.ALLOWED.get(self.step, set()):
            raise ProtocolError(ErrorCode.WRONG_STEP)
        cid = getattr(payload, "concept_id", None)
        if cid is not None and cid != self.concept_id:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current concept")
        return getattr(self, "_on_" + msg_type.lower())(user, payload)

    def _special(self, user, msg_type, payload):
        """子類別可處理不受步驟限制的訊息（例如申訴）；回傳 None 表示照一般規則。"""
        return None

    def _maybe_complete(self) -> list[Outbound]:
        return []

    def _force_advance(self) -> list[Outbound]:
        return []

    # ------------------------------------------------------------------ AI（interfaces §4.3）

    def take_ai_requests(self) -> list[AIRequest]:
        out, self._ai_queue = self._ai_queue, []
        return out

    def _request(self, kind: str, data: dict, meta: Optional[dict] = None) -> str:
        self._ai_seq += 1
        rid = f"ai{self._ai_seq}"
        self._ai_open[rid] = (kind, meta or {})
        self._ai_queue.append(AIRequest(rid, kind, data))
        return rid

    def _ai_status(self, rid: str, kind: str, attempt: int, state: str) -> Outbound:
        return Outbound(ALL, server_message("AI_STATUS", {
            "request_id": rid, "kind": kind, "attempt": attempt, "state": state}))

    def on_ai_retry(self, request_id: str, attempt: int) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        return [self._ai_status(request_id, self._ai_open[request_id][0], attempt, "retrying")]

    def on_ai_result(self, request_id: str, result: dict) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        if self.paused:
            self._deferred.append((request_id, result))
            return []
        kind, meta = self._ai_open[request_id]
        try:
            out = self._apply_ai(request_id, kind, meta, result)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            out = None
        if out is None:
            return self._fail(request_id)
        self._ai_open.pop(request_id, None)
        return out

    def on_ai_failed(self, request_id: str) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        if self.paused:
            self._deferred.append((request_id, None))
            return []
        return self._fail(request_id)

    def _fail(self, request_id: str) -> list[Outbound]:
        kind, meta = self._ai_open.pop(request_id)
        return [self._ai_status(request_id, kind, 0, "fallback")] + self._ai_fallback(request_id, kind, meta)

    def _apply_ai(self, rid: str, kind: str, meta: dict, result: dict) -> Optional[list[Outbound]]:
        """套用 AI 結果；回傳 None 表示格式不合（視同失敗）。"""
        return None

    def _ai_fallback(self, rid: str, kind: str, meta: dict) -> list[Outbound]:
        return []

    def _apply_deferred(self) -> list[Outbound]:
        out: list[Outbound] = []
        deferred, self._deferred = self._deferred, []
        for rid, res in deferred:
            out += self.on_ai_failed(rid) if res is None else self.on_ai_result(rid, res)
        return out

    # ------------------------------------------------------------------ presence（interfaces §2.7 第 4 點）

    def on_disconnect(self, user: str) -> list[Outbound]:
        if self.finished or user not in self.active or user not in self.humans:
            return []
        self.disconnected.add(user)
        self.paused = True
        return [Outbound(ALL, server_message("PEER_DISCONNECTED", {"user": user})),
                Outbound(ALL, server_message("SESSION_PAUSED", {"user": user, "grace_sec": self.grace_sec}))]

    def on_reconnect(self, user: str) -> list[Outbound]:
        out: list[Outbound] = []
        if user in self.disconnected:
            self.disconnected.discard(user)
            out.append(Outbound(ALL, server_message("PEER_RECONNECTED", {"user": user})))
            if not self.disconnected:
                self.paused = False
                out.append(Outbound(ALL, server_message("SESSION_RESUMED", {})))
        out.append(Outbound(to_user(user), server_message("SESSION_SYNC", self.snapshot_for(user))))
        if not self.paused:
            out += self._apply_deferred()
        return out

    def on_leave(self, user: str) -> list[Outbound]:
        """玩家主動離開（LEAVE_ROOM）：不暫停場次，直接把人移出；剩下的人看到 PEER_DISCONNECTED。
        沒有真人留下時場次以 ABANDONED 結束。回傳的訊息由 Hub 送給其他人，不送給離開的人。"""
        if self.finished or user not in self.active or user not in self.humans:
            return []
        was_paused = self.paused
        self.disconnected.add(user)
        out = self.on_grace_expired(user)
        if not was_paused:   # 本來就沒有暫停，不需要「恢復」
            out = [o for o in out if o.message["type"] != "SESSION_RESUMED"]
        if self.finished:
            return out
        return [Outbound(ALL, server_message("PEER_DISCONNECTED", {"user": user}))] + out

    def on_grace_expired(self, user: str) -> list[Outbound]:
        if user not in self.disconnected:
            return []
        self.disconnected.discard(user)
        self.active.discard(user)
        if not self.active_humans():
            self.finished = True
            self.paused = False
            return [Outbound(ALL, server_message("SESSION_END", {"reason": "ABANDONED"}))]
        out: list[Outbound] = []
        if not self.disconnected:
            self.paused = False
            out.append(Outbound(ALL, server_message("SESSION_RESUMED", {})))
            out += self._apply_deferred()
        return out + self._maybe_complete()

    def snapshot_for(self, user: str) -> dict:
        return {"mode": self.mode, "step": self.step.value, "concept_id": self.concept_id,
                "actors": self.actors(), "teams": self.teams, "paused": self.paused, "score": self.score_public}

    # ------------------------------------------------------------------ learning

    def learning_report(self) -> dict[str, dict]:
        return {}

    def replay_data(self) -> dict:
        return {}
