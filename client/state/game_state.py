"""Client 端的狀態（純 Python，specs/interfaces.md §3.2、§6.9）。Server 訊息是唯一的狀態來源。"""
from __future__ import annotations

from typing import Any, Optional

from client.rules.validate import ValidationContext

_CONCEPT_SCOPED = ("bridges", "questions", "answer_card", "reveal")
_SYNC_FIELDS = (
    "mode", "step", "concept_id", "actors", "concepts", "teams", "assignment", "assignment_meta", "bridges",
    "questions", "chat", "answer_card", "reveal", "repair_todo", "score", "paused", "challenged",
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
        self.assignment: dict[str, list[dict]] = {}
        self.step: Optional[str] = None
        self.concept_id: Optional[str] = None
        self.actors: list[str] = []
        self.bridges: Optional[dict] = None
        self.questions: dict[str, dict] = {}
        self.mode: Optional[str] = None
        self.chat: list[dict] = []
        self.answer_card: Optional[dict] = None
        self.reveal: Optional[dict] = None
        self.repair_todo: Optional[dict] = None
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
        self.assignment_meta: dict[str, dict] = {}     # concept_id -> stage, bet_mode, sampled, primer
        self.learning_update: Optional[dict] = None
        self.ended: Optional[str] = None
        self.kicked = False
        # 本機紀錄（供合法性檢查）
        self.submitted_steps: set[str] = set()
        self.hints_left = 2
        self.hinted_points: set[str] = set()
        self.challenged = False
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

    def _on_assignment(self, p):
        self.assignment[p.get("concept_id")] = p.get("points", [])
        self.assignment_meta[p.get("concept_id")] = {
            "stage": p.get("stage", "novice"), "bet_mode": p.get("bet_mode", "per_point"),
            "sampled": p.get("sampled"), "primer": p.get("primer")}
        return {"assignment"}

    def _on_learning_update(self, p):
        self.learning_update = p
        return {"learning_update"}

    @property
    def meta(self) -> dict:
        return self.assignment_meta.get(self.concept_id or "", {})

    def _set_concept(self, cid) -> set[str]:
        if cid != self.concept_id and cid is not None:
            changed = set(_CONCEPT_SCOPED)
            self.bridges, self.questions, self.answer_card, self.reveal = None, {}, None, None
            self.submitted_steps = set()
            self.challenged = False
            self.concept_id = cid
            return changed | {"concept_id"}
        if cid is None and self.concept_id is not None:
            self.concept_id = None
            return {"concept_id"}
        return set()

    def _on_step(self, p):
        changed = self._set_concept(p.get("concept_id"))
        self.step = p.get("step")
        self.actors = list(p.get("actors", []))
        if self.step != "AI_PENDING" and self.ai_status is not None:
            self.ai_status = None
            changed.add("ai_status")
        return changed | {"step", "actors"}

    def _on_ai_status(self, p):
        self.ai_status = p
        return {"ai_status"}

    def _on_stones_revealed(self, p):
        self.bridges = p.get("bridges")
        return {"bridges"}

    def _on_question_posted(self, p):
        qid = p.get("question_id")
        self.questions[qid] = {**p, "answer": self.questions.get(qid, {}).get("answer")}
        return {"questions"}

    def _on_answer_posted(self, p):
        qid = p.get("question_id")
        q = self.questions.setdefault(qid, {"question_id": qid})
        q["answer"] = p.get("text")
        return {"questions"}


    def _on_chat(self, p):
        self.chat.append(p)
        return {"chat"}

    def _on_mark_request(self, p):
        self.answer_card = p.get("answer_card")
        return {"answer_card"}

    def _on_reveal(self, p):
        self.reveal = p
        return {"reveal"}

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

    def _on_repair_todo(self, p):
        self.repair_todo = p
        return {"repair_todo"}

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
        if p.get("submitted_step"):          # 重連前已經送出的步驟（protocol §6 SESSION_SYNC）
            self.submitted_steps.add(p["submitted_step"])
            changed.add("local")
        for key in _SYNC_FIELDS:
            if key in p:
                value = p[key]
                if key == "questions" and value is None:
                    value = {}
                if key == "chat" and value is None:
                    value = []
                if key in ("hunt_results", "daily_results", "assignment_meta") and value is None:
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
            assignment=self.assignment, assignment_meta=self.assignment_meta,
            my_team=self.my_team, meta=self.meta, hints_left=self.hints_left,
            hinted_points=sorted(p for p in self.hinted_points if p is not None),
            submitted_steps=sorted(self.submitted_steps), challenged=self.challenged,
            hunt_results={str(k): v for k, v in self.hunt_results.items()}, recall_checks=self.recall_checks,
            fib_results={str(k): v for k, v in self.fib_results.items()},
        )
        return d

    def note_sent(self, action: str, payload: dict) -> None:
        """送出成功後更新本機紀錄（由網路層在收到 RESULT 時呼叫）。"""
        if action == "SUBMIT_STONES":
            self.submitted_steps.add("EXPLAIN")
        elif action == "BET" and self.step:
            self.submitted_steps.add(self.step)
        elif action == "USE_HINT":
            self.hints_left -= 1
            self.hinted_points.add(payload.get("point_id"))
        elif action == "CHALLENGE":
            self.challenged = True
        elif action == "SELF_MARK":
            self.submitted_steps.add("MARK")
        elif action == "REPAIR":
            self.submitted_steps.add("REPAIR")

    def to_validation_context(self) -> ValidationContext:
        points = self.assignment.get(self.concept_id, []) if self.concept_id else []
        concept = next((c for c in self.concepts if c.get("concept_id") == self.concept_id), {})
        stone_teams: dict[str, str] = {}
        for team, stones in (self.bridges or {}).items():
            for s in stones:
                stone_teams[s["stone_id"]] = team
        return ValidationContext(
            me=self.user or "",
            my_team=self.my_team or "",
            step=self.step,
            actors=list(self.actors),
            paused=self.paused,
            connected=self.connected,
            assigned_points=[p["point_id"] for p in points],
            point_count=int(concept.get("point_count", len(points))),
            submitted_steps=set(self.submitted_steps),
            hints_left=self.hints_left,
            hinted_points=set(self.hinted_points),
            stone_teams=stone_teams,
            challenged=self.challenged,
            single_bet=self.meta.get("bet_mode") == "single",
        )
