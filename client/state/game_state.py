"""Client 端的狀態（純 Python，specs/interfaces.md §3.2、§6.9）。Server 訊息是唯一的狀態來源。"""
from __future__ import annotations

from typing import Any, Optional

from client.rules.validate import ValidationContext

_SYNC_FIELDS = (
    "mode", "step", "concept_id", "actors", "concepts", "teams", "score", "paused",
    "hunt_round", "hunt_results", "daily_items", "daily_results", "fib_round", "fib_options",
)


class GameState:
    def __init__(self, user: Optional[str] = None) -> None:
        self.user = user
        self.connected = True
        self.reset()

    def reset(self) -> None:
        self.lobby: Optional[dict] = None
        self.concepts: list[dict] = []
        self.teams: dict[str, list[str]] = {}
        self.step: Optional[str] = None
        self.concept_id: Optional[str] = None
        self.actors: list[str] = []
        self.mode: Optional[str] = None
        self.hunt_round: Optional[dict] = None
        self.hunt_results: dict[int, dict] = {}
        self.daily_items: Optional[list[dict]] = None
        self.daily_results: dict[str, dict] = {}
        self.recall_checks: dict[str, dict] = {}
        self.fib_round: Optional[dict] = None
        self.fib_options: Optional[dict] = None
        self.fib_results: dict[int, dict] = {}
        self.score: Optional[dict] = None
        self.paused = False
        self.pause: Optional[dict] = None              # SESSION_PAUSED 的 payload（誰離線、寬限秒數）
        self.ai_status: Optional[dict] = None
        self.learning_update: Optional[dict] = None
        self.ended: Optional[str] = None
        self.kicked = False
        self.left_room = False                         # 剛按「離開」：舊場次之後的訊息不再套用

    # ------------------------------------------------------------------ apply

    # 只屬於某一場的訊息：主動離開場次後（left_room）忽略，避免舊場次的訊息殘留到下一場
    _ROOM_SCOPED = {"SESSION_PAUSED", "SESSION_RESUMED", "PEER_DISCONNECTED", "PEER_RECONNECTED", "SESSION_END"}

    def apply(self, msg: dict) -> set[str]:
        t = msg.get("type")
        p: dict[str, Any] = msg.get("payload") or {}
        if t in ("LOBBY_STATUS", "GAME_START", "SESSION_SYNC"):
            self.left_room = False                 # 進了新的場次
        elif t in self._ROOM_SCOPED and self.left_room:
            return set()
        handler = getattr(self, "_on_" + str(t).lower(), None)
        if handler is None:
            return set()
        return handler(p) or set()

    def _on_result(self, p):
        user = p.get("user")
        if isinstance(user, dict) and user.get("username"):
            self.user = user["username"]
            return {"user"}
        return set()

    def _on_lobby_status(self, p):
        self.lobby = p
        return {"lobby"}

    def _on_game_start(self, p):
        self.paused = False          # 新的一場：不沿用上一場的暫停狀態
        self.pause = None
        self.mode = p.get("mode")
        self.concepts = p.get("concepts", [])
        self.teams = p.get("teams", {})
        self.ended = None
        self.score = None
        return {"mode", "concepts", "teams"}

    def _on_learning_update(self, p):
        self.learning_update = p
        return {"learning_update"}

    def _on_step(self, p):
        changed = {"concept_id"} if p.get("concept_id") != self.concept_id else set()
        self.concept_id = p.get("concept_id")
        self.step = p.get("step")
        self.actors = list(p.get("actors", []))
        if self.step != "AI_PENDING" and self.ai_status is not None:
            self.ai_status = None
            changed.add("ai_status")
        return changed | {"step", "actors"}

    def _on_ai_status(self, p):
        self.ai_status = p
        return {"ai_status"}

    def _on_hunt_round(self, p):
        self.hunt_round = p
        return {"hunt_round"}

    def _on_hunt_result(self, p):
        self.hunt_results[p.get("round")] = p
        return {"hunt_results"}

    def _on_fib_round(self, p):
        self.fib_round = p
        self.fib_options = None
        return {"fib_round", "fib_options"}

    def _on_fib_options(self, p):
        self.fib_options = p
        return {"fib_options"}

    def _on_fib_result(self, p):
        self.fib_results[p.get("round")] = p
        return {"fib_results"}

    def _on_daily_items(self, p):
        self.daily_items = p.get("items", [])
        return {"daily_items"}

    def _on_recall_check(self, p):
        self.recall_checks[p.get("item_id")] = p.get("answer")
        return {"recall_checks"}

    def _on_recall_result(self, p):
        self.daily_results[p.get("item_id")] = p
        self.recall_checks.pop(p.get("item_id"), None)
        return {"daily_results", "recall_checks"}

    def _on_score_report(self, p):
        self.score = {**(self.score or {}), **p}
        return {"score"}

    def _on_session_paused(self, p):
        self.paused = True
        self.pause = p
        return {"paused", "pause"}

    def _on_session_resumed(self, p):
        self.paused = False
        self.pause = None
        return {"paused", "pause"}

    def _on_session_end(self, p):
        self.ended = p.get("reason", "NORMAL")
        return {"ended"}

    def _on_kicked(self, p):
        self.kicked = True
        return {"kicked"}

    def _on_session_sync(self, p):
        changed = set()
        for key in _SYNC_FIELDS:
            if key in p:
                value = p[key]
                if key in ("hunt_results", "daily_results") and value is None:
                    value = {}
                if key == "hunt_results":
                    value = {int(k): v for k, v in value.items()}
                setattr(self, key, value)
                changed.add(key)
        return changed

    # ------------------------------------------------------------------ helpers

    @property
    def my_team(self) -> Optional[str]:
        for team, members in (self.teams or {}).items():
            if self.user in members:
                return team
        return None

    def to_dict(self) -> dict[str, Any]:
        """可直接 json.dumps 的完整快照，交給 3D 畫面（interfaces §3.3）。"""
        d: dict[str, Any] = {key: getattr(self, key) for key in _SYNC_FIELDS}
        d.update(
            user=self.user, connected=self.connected, lobby=self.lobby, ai_status=self.ai_status,
            learning_update=self.learning_update, ended=self.ended, kicked=self.kicked, pause=self.pause,
            my_team=self.my_team,
            hunt_results={str(k): v for k, v in self.hunt_results.items()}, recall_checks=self.recall_checks,
            fib_results={str(k): v for k, v in self.fib_results.items()},
        )
        return d

    def to_validation_context(self) -> ValidationContext:
        return ValidationContext(me=self.user or "", step=self.step, actors=list(self.actors),
                                 paused=self.paused, connected=self.connected)
