"""遊戲狀態機（純邏輯，specs/interfaces.md §2.7）。

M1：所有玩家為新手階段；判定採對照模式（作者自評、對手可質疑）。
M2（interfaces §4.3–4.6）：judge="ai" 時產生 AIRequest 交給傳輸層呼叫 AI；AI 學徒補位；申訴。
M3（interfaces §5.2–5.3）：速橋單人模式、新手／過渡／熟練、單一押注與抽查、學習紀錄。
狀態機不碰網路：每個操作回傳 Outbound 清單，由傳輸層依 audience 分送。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Iterable, Literal, Optional

from shared.protocol import (
    MAX_CODE_CHARS,
    MAX_STONE_CHARS,
    DEEP_CARDS,
    Card,
    ErrorCode,
    ProtocolError,
    Step,
    Verdict,
    server_message,
)

from ..packs.schema import Concept, FogSegment, FogSentence, Pack
from . import scoring
from .scoring import PointStatus

TEAMS = ("A", "B")

ALLOWED: dict[Step, set[str]] = {
    Step.BET: {"BET"},
    Step.EXPLAIN: {"SUBMIT_STONES", "USE_HINT"},
    Step.QA: {"ASK", "ANSWER", "USE_HINT"},
    Step.REBET: {"BET"},
    Step.FLAG: {"PLACE_FLAGS"},
    Step.DISCUSS: {"PLACE_FLAGS", "CHAT"},
    Step.MARK: {"SELF_MARK", "DISPUTE"},
    Step.INTERLEAVE: {"INTERLEAVE_ANSWER"},
    Step.REPAIR: {"REPAIR"},
    Step.SUMMARY: {"COMPARE"},
}

CONCEPT_STEPS = [Step.BET, Step.EXPLAIN, Step.QA, Step.REBET, Step.FLAG, Step.DISCUSS, Step.MARK]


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


CONFIDENCE_MIN = 0.6
REPAIR_PENDING = "verify_repair"
BRIDGE_PENDING = "verify_bridge"


@dataclass
class Stone:
    stone_id: str
    team: str
    author: str
    kind: str
    text: str
    is_chain: bool
    pasted: bool

    def public(self, with_author: bool) -> dict:
        d = {"stone_id": self.stone_id, "kind": self.kind, "text": self.text, "chain": self.is_chain}
        if with_author:
            d["author"] = self.author
        return d


@dataclass
class Question:
    question_id: str
    asker: str
    target_stone_id: str
    target_team: str
    card: Card
    text: str
    line: Optional[int]
    answer: Optional[str] = None
    answerer: Optional[str] = None
    judgement: Optional[dict] = None      # AI：{"targeted", "deep"}


@dataclass
class ConceptPlay:
    concept: Concept
    assignments: dict[str, list[str]] = field(default_factory=dict)
    bets: dict[tuple[str, str], dict[str, int]] = field(default_factory=dict)
    stones: dict[str, Stone] = field(default_factory=dict)
    order: dict[str, list[str]] = field(default_factory=lambda: {"A": [], "B": []})
    hinted: dict[str, set[str]] = field(default_factory=dict)
    questions: dict[str, Question] = field(default_factory=dict)
    must_done: dict[str, bool] = field(default_factory=lambda: {"A": False, "B": False})
    own_done: set[str] = field(default_factory=set)
    fog: dict[str, FogSegment] = field(default_factory=dict)
    flags_initial: dict[str, dict] = field(default_factory=dict)
    flags_final: dict[str, dict] = field(default_factory=dict)
    marks: dict[str, tuple[Optional[str], Verdict]] = field(default_factory=dict)
    disputed: set[str] = field(default_factory=set)
    verdicts: dict[str, tuple[Optional[str], Verdict]] = field(default_factory=dict)
    revealed: bool = False
    reveal_public: dict = field(default_factory=dict)
    reveal_private: dict[str, dict] = field(default_factory=dict)
    point_status: dict[tuple[str, str], PointStatus] = field(default_factory=dict)  # (team, point) -> status
    user_point_ok: dict[tuple[str, str], bool] = field(default_factory=dict)  # (user, point) -> success
    sampled: dict[str, list[str]] = field(default_factory=dict)   # user -> 抽查重點（單一押注）
    user_success: dict[tuple[str, str], bool] = field(default_factory=dict)
    fog_hit: dict[str, bool] = field(default_factory=dict)
    ai_verdicts: Optional[dict[str, dict]] = None   # stone_id -> AI 判定（已正規化）
    ai_state: Optional[str] = None                  # None / "waiting" / "done" / "failed"


class GameMachine:
    def __init__(
        self,
        pack: Pack,
        concept_ids: list[str],
        teams: dict[str, list[str]],
        creator: str,
        rng: Optional[random.Random] = None,
        grace_sec: float = 60,
        hints_per_game: int = 2,
        judge: Literal["manual", "ai"] = "manual",
        apprentices: Iterable[str] = (),
        appeals_per_game: int = 2,
        mode: Literal["group", "solo"] = "group",
        stages: Optional[dict[str, str]] = None,
        primers: Iterable[str] = (),
        probe: bool = False,
    ) -> None:
        self.pack = pack
        self.concept_ids = list(concept_ids)
        self.teams = {t: list(teams.get(t, [])) for t in TEAMS}
        self.creator = creator
        self.rng = rng or random.Random()
        self.grace_sec = grace_sec
        self.hints_per_game = hints_per_game
        self.members = [u for t in TEAMS for u in self.teams[t]]
        self.apprentices: set[str] = set(apprentices)
        self.humans = [u for u in self.members if u not in self.apprentices]
        self.judge = judge
        self.appeals_per_game = appeals_per_game
        self.appeals: dict[str, set[str]] = {u: set() for u in self.members}
        self._appeal_seq = 0
        self._ai_seq = 0
        self._ai_queue: list[AIRequest] = []
        self._ai_open: dict[str, tuple[str, int]] = {}   # request_id -> (kind, concept_index)
        self._waiting: Optional[str] = None              # AI_PENDING 等待中的請求
        self._waiting_kind: Optional[str] = None
        self._deferred: list[tuple[str, Optional[dict]]] = []
        self.ai_fog: dict[str, FogSegment] = {}
        self.repair_submissions: dict[str, list] = {}
        self._question_rid: dict[str, str] = {}
        self.mode = mode
        self.probe = probe
        self.stages = dict(stages or {})
        self.primers = set(primers)
        self.calibration_events: dict[str, list[int]] = {u: [] for u in self.members}
        self.flag_events: dict[str, list[bool]] = {u: [] for u in self.members}
        self.repaired: dict[tuple[str, str, str], PointStatus] = {}
        self.team_of = {u: t for t in TEAMS for u in self.teams[t]}
        self.active: set[str] = set(self.members)
        self.disconnected: set[str] = set()
        self.paused = False
        self.finished = False
        self.step: Step = Step.BET
        self.concept_index = 0
        self.plays: list[ConceptPlay] = [ConceptPlay(pack.concept(cid)) for cid in self.concept_ids]
        self.done: set[str] = set()
        self.hints_used: dict[str, int] = {u: 0 for u in self.members}
        self.chat: list[dict] = []
        self.interleave_items: dict[str, dict] = {}
        self.repair_todo: dict[str, dict] = {}
        self.brightness = 0.0
        self.xp_items: dict[str, list[tuple[str, int]]] = {u: [] for u in self.members}
        self.calibration: dict[str, int] = {u: 0 for u in self.members}
        self.needs_help: dict[str, int] = {u: 0 for u in self.members}
        self.score_public: Optional[dict] = None
        self._qseq = 0

    # ------------------------------------------------------------------ helpers

    @property
    def concept_id(self) -> Optional[str]:
        if self.step in CONCEPT_STEPS or (self.step == Step.AI_PENDING and self._waiting_kind == BRIDGE_PENDING):
            return self.concept_ids[self.concept_index]
        return None

    @property
    def play(self) -> ConceptPlay:
        return self.plays[self.concept_index]

    def actors(self) -> list[str]:
        if self.step == Step.AI_PENDING:
            return []
        return [u for u in self.humans if u in self.active]

    def stage_of(self, user: str) -> str:
        if self.probe:
            return "expert"
        return self.stages.get(user, "novice")

    def bet_mode(self, user: str) -> str:
        return "single" if self.mode == "solo" or self.stage_of(user) == "expert" else "per_point"

    def _bet_level(self, play: "ConceptPlay", user: str, stage: str, pid: str) -> Optional[int]:
        bets = play.bets.get((user, stage), {})
        if self.bet_mode(user) == "single":
            return bets.get("*") if pid in play.sampled.get(user, []) else None
        return bets.get(pid)

    def active_humans(self) -> list[str]:
        return [u for u in self.humans if u in self.active]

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
            "step": self.step.value,
            "concept_id": self.concept_id,
            "actors": self.actors(),
        }))

    def _xp(self, user: str, reason: str, amount: int) -> None:
        self.xp_items[user].append((reason, amount))

    # ------------------------------------------------------------------ start

    def start(self) -> list[Outbound]:
        out = [Outbound(ALL, server_message("GAME_START", {
            "concepts": [
                {"concept_id": p.concept.concept_id, "title": p.concept.title, "point_count": len(p.concept.points)}
                for p in self.plays
            ],
            "teams": self.teams,
            "order": self.concept_ids,
        }))]
        if self.judge == "ai":
            for i, play in enumerate(self.plays):
                c = play.concept
                self._request("generate_fog", {
                    "concept_id": c.concept_id,
                    "answer_card": self._answer_card(play),
                    "misconceptions": [{"id": m.id, "wrong": m.wrong, "correct": m.correct} for m in c.misconceptions],
                    "stage": "novice",
                }, i)
        out += self._enter_concept()
        return out

    def _enter_concept(self) -> list[Outbound]:
        play = self.play
        points = [p.point_id for p in play.concept.points]
        out: list[Outbound] = []
        for team in TEAMS:
            members = self.teams[team]
            if not members:
                continue
            for i, pid in enumerate(points):
                user = members[i % len(members)]
                play.assignments.setdefault(user, []).append(pid)
        for user in self.humans:
            pts = play.assignments.get(user, [])
            stage = self.stage_of(user)
            single = self.bet_mode(user) == "single"
            if single:
                play.sampled[user] = sorted(self.rng.sample(pts, min(2, len(pts))),
                                            key=lambda pid: pts.index(pid))
            out.append(Outbound(to_user(user), server_message("ASSIGNMENT", {
                "concept_id": play.concept.concept_id,
                "stage": stage,
                "bet_mode": "single" if single else "per_point",
                "sampled": play.sampled.get(user) if single and stage != "expert" else None,
                "primer": play.concept.primer if play.concept.concept_id in self.primers else None,
                "points": [{"point_id": pid, "name": None if stage == "expert" else play.concept.point(pid).name}
                           for pid in pts],
            })))
        self.step = Step.BET
        self.done = set()
        out.append(self._step_msg())
        return out

    # ------------------------------------------------------------------ dispatch

    def handle(self, user: str, msg_type: str, payload) -> tuple[dict, list[Outbound]]:
        if self.finished and msg_type not in ("COMPARE", "APPEAL"):
            raise ProtocolError(ErrorCode.WRONG_STEP, "game finished")
        if self.paused:
            raise ProtocolError(ErrorCode.SESSION_PAUSED)
        if user not in self.members or user not in self.active:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        if msg_type == "ADVANCE":
            if user != self.creator:
                raise ProtocolError(ErrorCode.NOT_CREATOR)
            if self.step == Step.AI_PENDING and self._waiting is not None:
                return {}, self._fail(self._waiting)
            return {}, self._advance()
        if msg_type == "APPEAL":
            return self._on_appeal(user, payload)
        if msg_type not in ALLOWED.get(self.step, set()):
            raise ProtocolError(ErrorCode.WRONG_STEP)
        cid = getattr(payload, "concept_id", None)
        if cid is not None and cid != self.concept_id:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current concept")
        handler = getattr(self, "_on_" + msg_type.lower())
        return handler(user, payload)

    def _check_once(self, user: str) -> None:
        if user in self.done:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)

    def _maybe_complete(self) -> list[Outbound]:
        if self.finished:
            return []
        if self.step == Step.QA:
            if self._qa_complete():
                return self._advance()
            return []
        if self.step in (Step.SUMMARY, Step.AI_PENDING):
            return []
        if set(self.actors()) <= self.done:
            return self._advance()
        return []

    # ------------------------------------------------------------------ BET

    def _on_bet(self, user, p) -> tuple[dict, list[Outbound]]:
        expected = "pre" if self.step == Step.BET else "post"
        if p.stage != expected:
            raise ProtocolError(ErrorCode.WRONG_STEP, "wrong bet stage")
        self._check_once(user)
        if self.bet_mode(user) == "single":
            if len(p.bets) != 1 or p.bets[0].point_id != "*":
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "single bet: exactly one bet on '*'")
            self.play.bets[(user, p.stage)] = {"*": p.bets[0].level}
            self.done.add(user)
            return {}, self._maybe_complete()
        assigned = list(self.play.assignments.get(user, []))
        if self.step == Step.REBET:
            assigned = [pid for pid in assigned if pid not in self.play.hinted.get(user, set())]
        bets = {b.point_id: b.level for b in p.bets}
        if set(bets) != set(assigned) or len(bets) != len(p.bets):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "bets must cover exactly your assigned points")
        self.play.bets[(user, p.stage)] = bets
        self.done.add(user)
        return {}, self._maybe_complete()

    # ------------------------------------------------------------------ EXPLAIN

    def _on_submit_stones(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        n_points = len(self.play.concept.points)
        limit = max(5, n_points + 1)
        if not (2 <= len(p.stones) <= limit):
            raise ProtocolError(ErrorCode.TOO_MANY_STONES)
        for s in p.stones:
            cap = MAX_STONE_CHARS if s.kind == "text" else MAX_CODE_CHARS
            if len(s.text) > cap:
                raise ProtocolError(ErrorCode.STONE_TOO_LONG)
        if len(p.chain) > MAX_STONE_CHARS:
            raise ProtocolError(ErrorCode.STONE_TOO_LONG)
        pasted = set(p.input.pasted_stones)
        entries = [(s.kind, s.text, False, i in pasted) for i, s in enumerate(p.stones)]
        entries.append(("text", p.chain, True, -1 in pasted))
        ids = self._add_stones(user, entries)
        self.done.add(user)
        return {"stone_ids": ids}, self._maybe_complete()

    def _add_stones(self, user: str, entries) -> list[str]:
        team = self.team_of[user]
        ids = []
        for kind, text, is_chain, was_pasted in entries:
            sid = f"{self.play.concept.concept_id}-{team}-{len(self.play.order[team]) + 1}"
            self.play.stones[sid] = Stone(sid, team, user, kind, text, is_chain, was_pasted)
            self.play.order[team].append(sid)
            ids.append(sid)
        return ids

    def _reveal_stones(self) -> list[Outbound]:
        out = []
        for team in TEAMS:
            bridges = {
                t: [self.play.stones[sid].public(with_author=(t == team)) for sid in self.play.order[t]]
                for t in TEAMS
            }
            out.append(Outbound(to_team(team), server_message("STONES_REVEALED", {
                "concept_id": self.play.concept.concept_id, "bridges": bridges,
            })))
        return out

    def _on_use_hint(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.point_id not in self.play.assignments.get(user, []):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "not your assigned point")
        hinted = self.play.hinted.setdefault(user, set())
        if self.hints_used[user] >= self.hints_per_game or p.point_id in hinted:
            raise ProtocolError(ErrorCode.HINT_LIMIT)
        hinted.add(p.point_id)
        self.hints_used[user] += 1
        point = self.play.concept.point(p.point_id)
        hint = point.hint or f"想想「{point.name}」和這個概念的關係。"
        keyword_hit = p.predicted_keyword.strip() != "" and p.predicted_keyword.strip() in point.content
        return {"hint": hint, "keyword_hit": keyword_hit}, []

    # ------------------------------------------------------------------ QA

    def _on_ask(self, user, p) -> tuple[dict, list[Outbound]]:
        stone = self.play.stones.get(p.target_stone_id)
        my_team = self.team_of[user]
        if stone is None or stone.team == my_team:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "target must be an opponent stone")
        if p.card == Card.MUST:
            if self.play.must_done[stone.team]:
                raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
            self.play.must_done[stone.team] = True
        else:
            if user in self.play.own_done:
                raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
            self.play.own_done.add(user)
        out = self._post_question(user, stone, p.card, p.text, p.line)
        return {"question_id": out[0].message["payload"]["question_id"]}, out + self._maybe_complete()

    def _post_question(self, user: str, stone: Stone, card: Card, text: str, line) -> list[Outbound]:
        self._qseq += 1
        qid = f"q{self._qseq}"
        q = Question(qid, user, stone.stone_id, stone.team, card, text, line)
        self.play.questions[qid] = q
        out = [Outbound(ALL, server_message("QUESTION_POSTED", {
            "question_id": qid, "target_stone_id": stone.stone_id, "card": card.value,
            "text": text, "from_team": self.team_of[user], "line": line,
        }))]
        if self.judge == "ai" and user not in self.apprentices:
            self._question_rid[qid] = self._request("judge_question", {
                "question_id": qid, "card": card.value, "text": text, "target_text": stone.text,
            })
        if stone.author in self.apprentices:
            q.answer, q.answerer = f"我的意思是：{stone.text}", stone.author
            out.append(Outbound(ALL, server_message("ANSWER_POSTED", {"question_id": qid, "text": q.answer})))
        return out

    def _on_answer(self, user, p) -> tuple[dict, list[Outbound]]:
        q = self.play.questions.get(p.question_id)
        if q is None or q.target_team != self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        if q.answer is not None:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        q.answer, q.answerer = p.text, user
        out = [Outbound(ALL, server_message("ANSWER_POSTED", {"question_id": q.question_id, "text": p.text}))]
        return {}, out + self._maybe_complete()

    def _qa_complete(self) -> bool:
        for team in TEAMS:
            if not self.play.order[team]:
                continue
            askers = [u for u in self.teams[self.opponent(team)] if u in self.active
                      and (self.mode != "solo" or u in self.apprentices)]
            if not askers:
                continue
            if not self.play.must_done[team]:
                return False
            if any(u not in self.play.own_done for u in askers):
                return False
        return all(q.answer is not None for q in self.play.questions.values())

    # ------------------------------------------------------------------ FLAG / DISCUSS

    def _deal_fog(self) -> list[Outbound]:
        out = []
        fog = self.play.concept.fog
        segments = [f for f in fog if f.stage == "novice"] or fog
        expert_pool = [f for f in fog if f.stage == "expert"] or segments
        ai_seg = self.ai_fog.get(self.play.concept.concept_id)
        by_stage: dict[str, list[FogSegment]] = {}
        for user in self.humans:
            stage = self.stage_of(user)
            if stage == "expert":
                pool = expert_pool
            elif ai_seg is not None:
                pool = [ai_seg]
            else:
                pool = segments
            # 不同階段盡量拿不同段落（game-rules §10.3）
            others = {f.fog_id for st, used in by_stage.items() if st != stage for f in used}
            fresh = [f for f in pool if f.fog_id not in others] or pool
            seg = self.rng.choice(fresh)
            by_stage.setdefault(stage, []).append(seg)
            self.play.fog[user] = seg
            err = next((s.id for s in seg.sentences if s.is_error), None)
            out.append(Outbound(to_user(user), server_message("FOG", {
                "concept_id": self.play.concept.concept_id,
                "stage": stage,
                "sentences": [{"sentence_id": s.id, "text": s.text} for s in seg.sentences],
                "marked_sentence_id": err if stage == "novice" else None,
                "reason_choices": [] if stage == "expert" else seg.reason_choices,
            })))
        return out

    def _validate_flags(self, user, p) -> dict:
        if p.opponent_stone_id is not None:
            stone = self.play.stones.get(p.opponent_stone_id)
            if stone is None or stone.team == self.team_of[user]:
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "flag must target an opponent stone")
        reason = p.fog_reason.model_dump() if p.fog_reason else None
        return {"opponent_stone_id": p.opponent_stone_id, "fog_sentence_id": p.fog_sentence_id, "fog_reason": reason}

    def _on_place_flags(self, user, p) -> tuple[dict, list[Outbound]]:
        if self.step == Step.FLAG:
            if p.final:
                raise ProtocolError(ErrorCode.WRONG_STEP, "final move happens in DISCUSS")
            self._check_once(user)
            self.play.flags_initial[user] = self._validate_flags(user, p)
            self.done.add(user)
            return {}, self._maybe_complete()
        # DISCUSS
        if not p.final:
            raise ProtocolError(ErrorCode.WRONG_STEP, "use final=true during discussion")
        if user in self.play.flags_final:
            raise ProtocolError(ErrorCode.ALREADY_MOVED)
        self.play.flags_final[user] = self._validate_flags(user, p)
        self.done.add(user)
        return {}, self._maybe_complete()

    def _on_chat(self, user, p) -> tuple[dict, list[Outbound]]:
        entry = {"from": user, "text": p.text}
        self.chat.append(entry)
        return {}, [Outbound(ALL, server_message("CHAT", entry))]

    def on_discuss_timeout(self) -> list[Outbound]:
        if self.step != Step.DISCUSS or self.paused or self.finished:
            return []
        return self._advance()

    # ------------------------------------------------------------------ MARK

    def _answer_card(self, play: Optional[ConceptPlay] = None) -> dict:
        c = (play or self.play).concept
        return {
            "concept_id": c.concept_id,
            "points": [{"point_id": p.point_id, "name": p.name, "content": p.content, "source": p.source} for p in c.points],
            "acceptable": c.acceptable,
        }

    def _on_self_mark(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        valid_points = {pt.point_id for pt in self.play.concept.points}
        marks = {}
        for m in p.marks:
            stone = self.play.stones.get(m.stone_id)
            if stone is None or stone.author != user:
                raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only mark your own stones")
            if m.point_id is not None and m.point_id not in valid_points:
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown point")
            marks[m.stone_id] = (m.point_id, Verdict(m.verdict))
        self.play.marks.update(marks)
        self.done.add(user)
        return {}, self._maybe_complete()

    def _on_dispute(self, user, p) -> tuple[dict, list[Outbound]]:
        stone = self.play.stones.get(p.stone_id)
        if stone is None or stone.team == self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only dispute opponent stones")
        self.play.disputed.add(p.stone_id)
        return {}, []

    # ------------------------------------------------------------------ REVEAL & scoring

    def _final_flags(self, user) -> Optional[dict]:
        return self.play.flags_final.get(user) or self.play.flags_initial.get(user)

    def _reveal(self) -> list[Outbound]:
        play = self.play
        concept = play.concept
        for sid, stone in play.stones.items():
            if play.ai_state == "done":
                v = (play.ai_verdicts or {}).get(sid)
                play.verdicts[sid] = (v["point_id"], v["verdict"]) if v else (None, Verdict.PENDING)
            elif sid in play.disputed:
                play.verdicts[sid] = (play.marks.get(sid, (None, Verdict.PENDING))[0], Verdict.PENDING)
            elif sid in play.marks:
                play.verdicts[sid] = play.marks[sid]
            else:
                play.verdicts[sid] = (None, Verdict.PENDING)

        flag_counts: dict[str, int] = {}
        for user in self.humans:
            f = self._final_flags(user)
            if f and f.get("opponent_stone_id"):
                flag_counts[f["opponent_stone_id"]] = flag_counts.get(f["opponent_stone_id"], 0) + 1

        # team point status (brightness)
        for team in TEAMS:
            if not self.teams[team]:
                continue
            human_points = {pid for u in self.teams[team] if u not in self.apprentices
                            for pid in play.assignments.get(u, [])}
            for pt in concept.points:
                if pt.point_id not in human_points:
                    continue
                status = PointStatus.NONE
                for sid in play.order[team]:
                    stone = play.stones[sid]
                    pid, v = play.verdicts[sid]
                    if stone.author in self.apprentices:
                        continue
                    if stone.is_chain or stone.pasted or pid != pt.point_id or v != Verdict.OK:
                        continue
                    hinted = pt.point_id in play.hinted.get(stone.author, set())
                    candidate = PointStatus.HINT_OK if hinted else PointStatus.INITIAL_OK
                    if status == PointStatus.NONE or candidate == PointStatus.INITIAL_OK:
                        status = candidate
                play.point_status[(team, pt.point_id)] = status
                self.brightness += scoring.point_brightness(status)

        # per user: own points, bets, chain, flags, fog, questions
        for user in self.humans:
            team = self.team_of[user]
            own = [play.stones[sid] for sid in play.order[team] if play.stones[sid].author == user]
            hinted = play.hinted.get(user, set())
            for pid in play.assignments.get(user, []):
                ok = any(not s.is_chain and not s.pasted and play.verdicts[s.stone_id] == (pid, Verdict.OK) for s in own)
                wrong = any(not s.is_chain and play.verdicts[s.stone_id] == (pid, Verdict.WRONG) for s in own)
                success = ok and not wrong and pid not in hinted
                play.user_point_ok[(user, pid)] = ok and not wrong
                play.user_success[(user, pid)] = success
                if pid in hinted:
                    self.needs_help[user] += 1
                    if ok and not wrong:
                        self._xp(user, "point_hint_ok", 2)
                elif success:
                    self._xp(user, "point_ok", 3)
            # 校準依時間順序：先全部的 pre，再全部的 post（interfaces §5.3）
            for stage in ("pre", "post"):
                for pid in play.assignments.get(user, []):
                    level = self._bet_level(play, user, stage, pid)
                    if level is not None:
                        points = scoring.calibration_points(level, play.user_success.get((user, pid), False))
                        self.calibration[user] += points
                        self.calibration_events[user].append(points)
            for s in own:
                if s.is_chain:
                    v = play.verdicts[s.stone_id][1]
                    self.brightness += scoring.chain_brightness(v)
                    if scoring.chain_xp(v):
                        self._xp(user, "chain", scoring.chain_xp(v))
            f = self._final_flags(user)
            if f and f.get("opponent_stone_id"):
                v = play.verdicts[f["opponent_stone_id"]][1]
                self.brightness += scoring.flag_brightness(v)
                if scoring.flag_xp(v):
                    self._xp(user, "flag", scoring.flag_xp(v))
                if v != Verdict.PENDING:
                    self.flag_events[user].append(v == Verdict.WRONG)
            self._score_fog(play, user, f)
        for q in play.questions.values():
            if q.asker in self.apprentices:
                continue
            deep_ok = None
            if q.judgement is not None:
                if not q.judgement.get("targeted", True):
                    continue
                deep_ok = bool(q.judgement.get("deep"))
            amount = scoring.question_xp(q.card, q.answer is not None, deep_ok)
            if amount:
                self._xp(q.asker, "question", amount)

        # messages
        def stone_order(sids):
            return sorted(sids, key=lambda sid: flag_counts.get(sid, 0) > 0)

        order = stone_order(play.order["A"] + play.order["B"])
        corrections = {m.wrong: m for m in concept.misconceptions}
        verdicts = []
        for sid in order:
            pid, v = play.verdicts[sid]
            ai = (play.ai_verdicts or {}).get(sid) if play.ai_state == "done" else None
            correction = ai["correction"] if ai else None
            if correction is None and v in (Verdict.WRONG, Verdict.PARTIAL) and pid:
                correction = concept.point(pid).content
            verdicts.append({
                "stone_id": sid, "team": play.stones[sid].team, "verdict": v.value, "point_id": pid,
                "note": ai["note"] if ai else "", "correction": correction, "flag_count": flag_counts.get(sid, 0),
                "pasted": play.stones[sid].pasted,
            })
        play.reveal_public = {"concept_id": concept.concept_id, "order": order, "verdicts": verdicts}
        out = []
        for user in self.humans:
            seg = play.fog.get(user)
            fog = None
            if seg:
                fog = {"sentences": [
                    {"sentence_id": s.id, "is_error": s.is_error,
                     "correction": next((m.correct for m in concept.misconceptions if m.id == s.misconception), None)}
                    for s in seg.sentences
                ], "correct_choice": seg.correct_choice}
            answered_points = []
            private = {"fog": fog, "unwritten_answers": answered_points,
                       "sampled": play.sampled.get(user) if self.bet_mode(user) == "single" else None}
            play.reveal_private[user] = private
            out.append(Outbound(to_user(user), server_message("REVEAL", {**play.reveal_public, **private})))
        play.revealed = True
        del corrections
        return out

    # ------------------------------------------------------------------ INTERLEAVE / REPAIR / SUMMARY

    def _deal_interleave(self) -> list[Outbound]:
        played = set(self.concept_ids)
        pool = [(c.concept_id, it) for c in self.pack.concepts if c.concept_id not in played for it in c.interleave]
        if not pool:
            pool = [(p.concept.concept_id, it) for p in self.plays for it in p.concept.interleave]
        out = []
        for user in self.humans:
            cid, item = self.rng.choice(pool)
            payload = {"item_id": f"{cid}:{item.item_id}", "prompt": item.prompt}
            self.interleave_items[user] = payload
            out.append(Outbound(to_user(user), server_message("INTERLEAVE_ITEM", payload)))
        return out

    def _on_interleave_answer(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        if self.interleave_items.get(user, {}).get("item_id") != p.item_id:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown interleave item")
        self.done.add(user)
        return {}, self._maybe_complete()

    def _deal_repair(self) -> list[Outbound]:
        out = []
        for user in self.humans:
            team = self.team_of[user]
            items, flags_on_me = [], []
            for play in self.plays:
                own = [play.stones[sid] for sid in play.order[team] if play.stones[sid].author == user]
                for pid in play.assignments.get(user, []):
                    if play.user_point_ok.get((user, pid)):
                        continue
                    wrong = [s for s in own if not s.is_chain and play.verdicts.get(s.stone_id, (None, None)) == (pid, Verdict.WRONG)]
                    items.append({
                        "concept_id": play.concept.concept_id, "point_id": pid, "chain": False,
                        "original": wrong[0].text if wrong else None, "needs_why": bool(wrong),
                    })
                for s in own:
                    if s.is_chain and play.verdicts.get(s.stone_id, (None, Verdict.PENDING))[1] != Verdict.OK:
                        items.append({"concept_id": play.concept.concept_id, "point_id": None, "chain": True,
                                      "original": s.text, "needs_why": False})
                for flagger in self.humans:
                    f = play.flags_final.get(flagger) or play.flags_initial.get(flagger)
                    if f and f.get("opponent_stone_id") and play.stones[f["opponent_stone_id"]].author == user:
                        flags_on_me.append({"flag_id": f"{play.concept.concept_id}:{flagger}", "stone_id": f["opponent_stone_id"]})
            todo = {"items": items, "flags_on_me": flags_on_me}
            self.repair_todo[user] = todo
            out.append(Outbound(to_user(user), server_message("REPAIR_TODO", todo)))
        return out

    def _on_repair(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        todo = self.repair_todo.get(user, {"items": []})
        matched = []
        for item in p.items:
            match = next((t for t in todo["items"] if not t.get("_done")
                          and ((item.chain and t["chain"]) or (not item.chain and t["point_id"] == item.point_id))), None)
            if match is None:
                continue
            match["_done"] = True
            key = f"{user}|{match['concept_id']}|{match['point_id'] or 'chain'}"
            matched.append({"key": key, "user": user, "todo": match, "text": item.text,
                            "why_wrong": item.why_wrong})
        self.repair_submissions[user] = matched
        self.done.add(user)
        return {}, self._maybe_complete()

    def _repair_entries(self) -> list[dict]:
        return [e for u in self.humans for e in self.repair_submissions.get(u, [])]

    def _apply_repairs(self, judgements: Optional[dict[str, dict]]) -> None:
        for e in self._repair_entries():
            match = e["todo"]
            if match["chain"]:
                continue
            user = e["user"]
            with_why = match["needs_why"] and bool((e["why_wrong"] or "").strip())
            j = (judgements or {}).get(e["key"])
            if j is not None:
                if j.get("verdict") != "ok" or j.get("too_similar"):
                    continue
                with_why = with_why and bool(j.get("why_ok"))
            status = PointStatus.REPAIRED_WITH_WHY if with_why else PointStatus.REPAIRED
            self._xp(user, "repair", scoring.point_brightness(status))
            self.repaired[(user, match["concept_id"], match["point_id"])] = status
            play = next(pl for pl in self.plays if pl.concept.concept_id == match["concept_id"])
            key = (self.team_of[user], match["point_id"])
            if play.point_status.get(key, PointStatus.NONE) == PointStatus.NONE:
                play.point_status[key] = status
                self.brightness += scoring.point_brightness(status)

    def _on_compare(self, user, p) -> tuple[dict, list[Outbound]]:
        return {}, []

    def brightness_max(self) -> int:
        bridges = []
        for p in self.plays:
            for t in TEAMS:
                humans = [u for u in self.teams[t] if u not in self.apprentices]
                if humans:
                    bridges.append(len({pid for u in humans for pid in p.assignments.get(u, [])})
                                   if p.assignments else len(p.concept.points))
        return scoring.brightness_max(bridges, len(self.humans) * len(self.plays))

    def final_xp(self) -> dict[str, int]:
        return {u: scoring.clamp_total_xp([a for _, a in self.xp_items[u]]) for u in self.humans}

    def _summary(self) -> list[Outbound]:
        maximum = self.brightness_max()
        bright = min(self.brightness, maximum)
        self.score_public = {"brightness": bright, "max": maximum, "stars": scoring.stars(bright, maximum)}
        out = [Outbound(ALL, server_message("SCORE_REPORT", dict(self.score_public)))]
        xp = self.final_xp()
        for user in self.humans:
            out.append(Outbound(to_user(user), server_message("SCORE_REPORT", {
                "xp": xp[user],
                "xp_items": [{"reason": r, "amount": a} for r, a in self.xp_items[user]],
                "calibration": self.calibration[user],
                "needs_help_count": self.needs_help[user],
            })))
        self.finished = True
        return out

    # ------------------------------------------------------------------ advancing

    def _advance(self) -> list[Outbound]:
        out: list[Outbound] = []
        self.done = set()
        s = self.step
        if s == Step.BET:
            self.step = Step.EXPLAIN
            self._apprentices_write()
        elif s == Step.EXPLAIN:
            out += self._reveal_stones()
            if self.judge == "ai":
                self.play.ai_state = "waiting"
                self.play.ai_verdicts = None
                self._request(BRIDGE_PENDING, {
                    "concept_id": self.play.concept.concept_id,
                    "answer_card": self._answer_card(),
                    "stones": [{"stone_id": sid, "kind": self.play.stones[sid].kind,
                                "text": self.play.stones[sid].text, "chain": self.play.stones[sid].is_chain}
                               for t in TEAMS for sid in self.play.order[t]],
                })
            self.step = Step.QA
            out.append(self._step_msg())
            out += self._apprentices_ask()
            return out + self._maybe_complete()
        elif s == Step.QA:
            self.step = Step.REBET
        elif s == Step.REBET:
            self.step = Step.FLAG
            out.append(self._step_msg())
            out += self._deal_fog()
            return out
        elif s == Step.FLAG:
            out.append(Outbound(ALL, server_message("FLAGS_LOCKED", {"concept_id": self.concept_id})))
            self.step = Step.DISCUSS
        elif s == Step.DISCUSS:
            if self.judge == "ai" and self.play.ai_state == "done":
                return self._finish_concept()
            if self.judge == "ai" and self.play.ai_state == "waiting":
                rid = next((r for r, (k, ci) in self._ai_open.items()
                            if k == BRIDGE_PENDING and ci == self.concept_index), None)
                if rid is not None:
                    return self._wait_for(rid, BRIDGE_PENDING)
            return self._enter_mark()
        elif s == Step.MARK:
            return self._finish_concept()
        elif s == Step.INTERLEAVE:
            self.step = Step.REPAIR
            out.append(self._step_msg())
            out += self._deal_repair()
            return out
        elif s == Step.REPAIR:
            entries = self._repair_entries()
            if self.judge == "ai" and entries:
                c_points = {(p.concept.concept_id, pt.point_id): pt.content for p in self.plays for pt in p.concept.points}
                rid = self._request(REPAIR_PENDING, {"items": [{
                    "key": e["key"], "concept_id": e["todo"]["concept_id"], "point_id": e["todo"]["point_id"],
                    "chain": e["todo"]["chain"], "text": e["text"], "why_wrong": e["why_wrong"],
                    "original": e["todo"]["original"],
                    "point_content": c_points.get((e["todo"]["concept_id"], e["todo"]["point_id"])),
                } for e in entries]})
                return self._wait_for(rid, REPAIR_PENDING)
            self._apply_repairs(None)
            return self._enter_summary()
        elif s == Step.AI_PENDING:
            if self._waiting is not None:
                return self._fail(self._waiting)
            return out
        else:
            return out
        out.append(self._step_msg())
        return out

    # ------------------------------------------------------------------ 迷霧計分（interfaces §5.2）

    def _score_fog(self, play: "ConceptPlay", user: str, final_flags: Optional[dict]) -> None:
        seg = play.fog.get(user)
        play.fog_hit[user] = False
        if seg is None:
            return
        stage = self.stage_of(user)
        errors = {s.id for s in seg.sentences if s.is_error}
        if stage == "expert":
            f = play.flags_initial.get(user) or {}     # 熟練以討論前的暗插計分
        else:
            f = final_flags or {}
        reason = f.get("fog_reason") or {}
        sid = f.get("fog_sentence_id")
        if stage == "novice":
            if reason.get("choice") is not None and reason["choice"] == seg.correct_choice:
                self._fog_hit(play, user)
            return
        if stage == "transition":
            if sid is None:
                return
            if sid in errors:
                why = (reason.get("choice") is not None and reason["choice"] == seg.correct_choice) \
                    or bool((reason.get("text") or "").strip())
                if why:
                    self._fog_hit(play, user)
            else:
                self.brightness -= 1
                self._xp(user, "fog", -1)
            return
        # expert
        if sid is not None and sid in errors:
            self._fog_hit(play, user)
        elif sid is not None:
            self.brightness -= 1
            self._xp(user, "fog", -1)
        elif not errors:
            self._xp(user, "fog_clear", 1)

    def _fog_hit(self, play: "ConceptPlay", user: str) -> None:
        play.fog_hit[user] = True
        self.brightness += 1
        self._xp(user, "fog", 2)

    # ------------------------------------------------------------------ 學習紀錄（interfaces §5.3、§5.6）

    def learning_report(self) -> dict[str, dict]:
        out = {}
        stars = (self.score_public or {}).get("stars", 0)
        xp = self.final_xp()
        for user in self.humans:
            team = self.team_of[user]
            concepts = []
            counts = {"points_first_ok": 0, "chain_ok": 0, "deep_questions": 0, "flag_hits": 0,
                      "fog_hits_with_why": 0, "repairs_ok": 0}
            for play in self.plays:
                if not play.revealed:
                    continue
                c = play.concept
                own = [play.stones[sid] for sid in play.order[team] if play.stones[sid].author == user]
                points = []
                for pid in play.assignments.get(user, []):
                    wrong = next((st for st in own if not st.is_chain
                                  and play.verdicts.get(st.stone_id) == (pid, Verdict.WRONG)), None)
                    success = play.user_success.get((user, pid), False)
                    repaired = (user, c.concept_id, pid) in self.repaired
                    counts["points_first_ok"] += int(success)
                    counts["repairs_ok"] += int(repaired)
                    points.append({
                        "point_id": pid,
                        "bet_pre": self._bet_level(play, user, "pre", pid),
                        "bet_post": self._bet_level(play, user, "post", pid),
                        "sampled": pid in play.sampled.get(user, []),
                        "success": success,
                        "hinted": pid in play.hinted.get(user, set()),
                        "wrong_text": wrong.text if wrong else None,
                        "correction": c.point(pid).content if not success else None,
                        "repaired": repaired,
                    })
                chain_ok = any(st.is_chain and play.verdicts.get(st.stone_id, (None, None))[1] == Verdict.OK
                               for st in own)
                counts["chain_ok"] += int(chain_ok)
                counts["fog_hits_with_why"] += int(play.fog_hit.get(user, False))
                for q in play.questions.values():
                    if q.asker == user and q.answer is not None and q.card in DEEP_CARDS:
                        if q.judgement is None or (q.judgement.get("targeted", True) and q.judgement.get("deep")):
                            counts["deep_questions"] += 1
                concepts.append({"concept_id": c.concept_id, "chapter_id": c.chapter_id,
                                 "stage": self.stage_of(user), "points": points, "chain_ok": chain_ok})
            counts["flag_hits"] = sum(1 for x in self.flag_events[user] if x)
            out[user] = {"mode": self.mode, "probe": self.probe, "stars": stars, "xp": xp[user],
                         "concepts": concepts, "calibration": list(self.calibration_events[user]),
                         "flags": list(self.flag_events[user]), "counts": counts}
        return out

    def replay_data(self) -> dict:
        concepts = []
        for play in self.plays:
            if not play.revealed:
                continue
            concepts.append({
                "concept_id": play.concept.concept_id,
                "title": play.concept.title,
                "bridges": {t: [play.stones[sid].public(with_author=True) for sid in play.order[t]] for t in TEAMS},
                "verdicts": list(play.reveal_public.get("verdicts", [])),
                "questions": [{"question_id": q.question_id, "target_stone_id": q.target_stone_id,
                               "card": q.card.value, "text": q.text, "answer": q.answer}
                              for q in play.questions.values()],
            })
        return {"teams": self.teams, "concepts": concepts, "score": dict(self.score_public or {})}

    # ------------------------------------------------------------------ step helpers

    def _enter_mark(self) -> list[Outbound]:
        self.step = Step.MARK
        return [self._step_msg(),
                Outbound(ALL, server_message("MARK_REQUEST", {"answer_card": self._answer_card()}))]

    def _finish_concept(self) -> list[Outbound]:
        out = self._reveal()
        if self.concept_index + 1 < len(self.plays):
            self.concept_index += 1
            return out + self._enter_concept()
        self.step = Step.INTERLEAVE
        out.append(self._step_msg())
        out += self._deal_interleave()
        return out

    def _enter_summary(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        return [self._step_msg()] + self._summary()

    # ------------------------------------------------------------------ AI（interfaces §4.3）

    def take_ai_requests(self) -> list[AIRequest]:
        out, self._ai_queue = self._ai_queue, []
        return out

    def _request(self, kind: str, data: dict, concept_index: Optional[int] = None) -> str:
        self._ai_seq += 1
        rid = f"ai{self._ai_seq}"
        ci = self.concept_index if concept_index is None else concept_index
        self._ai_open[rid] = (kind, ci)
        self._ai_queue.append(AIRequest(rid, kind, data))
        return rid

    def _status(self, rid: str, kind: str, attempt: int, state: str) -> Outbound:
        return Outbound(ALL, server_message("AI_STATUS", {
            "request_id": rid, "kind": kind, "attempt": attempt, "state": state}))

    def _wait_for(self, rid: str, kind: str) -> list[Outbound]:
        self.step = Step.AI_PENDING
        self._waiting, self._waiting_kind = rid, kind
        return [self._step_msg(), self._status(rid, kind, 1, "working")]

    def on_ai_retry(self, request_id: str, attempt: int) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        kind, _ = self._ai_open[request_id]
        return [self._status(request_id, kind, attempt, "retrying")]

    def on_ai_result(self, request_id: str, result: dict) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        if self.paused:
            self._deferred.append((request_id, result))
            return []
        kind, ci = self._ai_open[request_id]
        try:
            ok = self._apply_result(kind, ci, request_id, result)
        except (KeyError, TypeError, ValueError, AttributeError):
            ok = False
        if not ok:
            return self._fail(request_id)
        self._ai_open.pop(request_id, None)
        if self._waiting == request_id:
            return self._resume_after(kind, None)
        return []

    def on_ai_failed(self, request_id: str) -> list[Outbound]:
        if request_id not in self._ai_open or self.finished:
            return []
        if self.paused:
            self._deferred.append((request_id, None))
            return []
        return self._fail(request_id)

    def _fail(self, request_id: str) -> list[Outbound]:
        kind, ci = self._ai_open.pop(request_id)
        out = [self._status(request_id, kind, 0, "fallback")]
        if kind == BRIDGE_PENDING:
            self.plays[ci].ai_state = "failed"
        if self._waiting == request_id:
            out += self._resume_after(kind, "failed")
        return out

    def _resume_after(self, kind: str, failure: Optional[str]) -> list[Outbound]:
        self._waiting = self._waiting_kind = None
        self.done = set()
        if kind == BRIDGE_PENDING:
            if failure:
                return self._enter_mark()
            return self._finish_concept()
        # verify_repair：成功時已在 _apply_result 套用
        if failure:
            self._apply_repairs(None)
        return self._enter_summary()

    def _apply_deferred(self) -> list[Outbound]:
        out: list[Outbound] = []
        deferred, self._deferred = self._deferred, []
        for rid, result in deferred:
            out += self.on_ai_failed(rid) if result is None else self.on_ai_result(rid, result)
        return out

    def _apply_result(self, kind: str, ci: int, rid: str, result: dict) -> bool:
        play = self.plays[ci]
        if kind == BRIDGE_PENDING:
            valid_points = {p.point_id for p in play.concept.points}
            verdicts: dict[str, dict] = {}
            for item in result["stones"]:
                sid = item.get("stone_id")
                if sid not in play.stones:
                    continue
                pid = item.get("point_id")
                if pid not in valid_points:
                    pid = None
                try:
                    v = Verdict(item.get("verdict"))
                except ValueError:
                    v = Verdict.PENDING
                conf = item.get("confidence")
                if not isinstance(conf, (int, float)) or conf < CONFIDENCE_MIN:
                    v = Verdict.PENDING
                verdicts[sid] = {"point_id": pid, "verdict": v, "note": item.get("note") or "",
                                 "correction": item.get("correction")}
            play.ai_verdicts = verdicts
            play.ai_state = "done"
            return True
        if kind == REPAIR_PENDING:
            judgements = {it["key"]: it for it in result["items"] if isinstance(it, dict) and "key" in it}
            self._apply_repairs(judgements)
            return True
        if kind == "judge_question":
            judgement = {"targeted": bool(result["targeted"]), "deep": bool(result["deep"])}
            for pl in self.plays:
                for q in pl.questions.values():
                    if self._question_rid.get(q.question_id) == rid:
                        q.judgement = judgement
            return True
        if kind == "generate_fog":
            sentences = result["sentences"]
            choices = result["reason_choices"]
            correct = result["correct_choice"]
            if not (3 <= len(sentences) <= 4) or sum(1 for x in sentences if x["is_error"]) != 1:
                return False
            if len(choices) != 3 or not isinstance(correct, int) or not 0 <= correct < 3:
                return False
            known = {m.id for m in play.concept.misconceptions}
            seg = FogSegment(
                fog_id=f"{play.concept.concept_id}-ai",
                stage="novice",
                sentences=[FogSentence(id=f"ai{i + 1}", text=str(x["text"]), is_error=bool(x["is_error"]),
                                       misconception=x.get("misconception") if x.get("misconception") in known else None)
                           for i, x in enumerate(sentences)],
                reason_choices=[str(c) for c in choices],
                correct_choice=correct,
            )
            self.ai_fog[play.concept.concept_id] = seg
            return True
        return False

    # ------------------------------------------------------------------ AI 學徒（interfaces §4.5）

    def _apprentices_write(self) -> None:
        play = self.play
        for user in self.members:
            if user not in self.apprentices:
                continue
            pids = play.assignments.get(user, [])
            if not pids:
                continue
            names = [play.concept.point(pid).name for pid in pids]
            entries = [("text", play.concept.point(pid).content[:MAX_STONE_CHARS], False, False) for pid in pids]
            chain = (f"因為{names[0]}，所以{names[-1]}" if len(names) > 1 else f"因為{names[0]}，所以{play.concept.title}")
            entries.append(("text", chain[:MAX_STONE_CHARS], True, False))
            ids = self._add_stones(user, entries)
            for sid, pid in zip(ids, pids + [None]):
                play.marks[sid] = (pid, Verdict.OK)

    def _apprentices_ask(self) -> list[Outbound]:
        out: list[Outbound] = []
        play = self.play
        for user in self.members:
            if user not in self.apprentices or user in play.own_done:
                continue
            play.own_done.add(user)
            opp = self.opponent(self.team_of[user])
            candidates = [play.stones[sid] for sid in play.order[opp] if not play.stones[sid].is_chain]
            target = next((st for st in candidates if st.author not in self.apprentices),
                          candidates[0] if candidates else None)
            if target is None:
                continue
            if self.mode == "solo" and not play.must_done[opp]:
                play.must_done[opp] = True
                must = f"請說明「{target.text[:20]}」這一句為什麼成立？"
                out += self._post_question(user, target, Card.MUST, must, None)
            text = f"可以用自己的話再說一次「{target.text[:20]}」是什麼意思嗎？"
            out += self._post_question(user, target, Card.REPHRASE, text, None)
        return out

    # ------------------------------------------------------------------ 申訴（interfaces §4.6）

    def _on_appeal(self, user, p) -> tuple[dict, list[Outbound]]:
        play = next((pl for pl in self.plays if p.stone_id in pl.stones), None)
        if play is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown stone")
        if not play.revealed:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not revealed yet")
        if play.stones[p.stone_id].team != self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only appeal your own team's stones")
        mine = self.appeals[user]
        if p.stone_id in mine:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        if len(mine) >= self.appeals_per_game:
            raise ProtocolError(ErrorCode.APPEAL_LIMIT)
        mine.add(p.stone_id)
        self._appeal_seq += 1
        pid = play.verdicts.get(p.stone_id, (None, None))[0]
        point = play.concept.point(pid) if pid else None
        return {"appeal_id": f"a{self._appeal_seq}",
                "correction": point.content if point else None,
                "source": point.source if point else None}, []

    # ------------------------------------------------------------------ presence

    def on_disconnect(self, user: str) -> list[Outbound]:
        if self.finished or user not in self.active:
            return []
        self.disconnected.add(user)
        self.paused = True
        return [
            Outbound(ALL, server_message("PEER_DISCONNECTED", {"user": user})),
            Outbound(ALL, server_message("SESSION_PAUSED", {"user": user, "grace_sec": self.grace_sec})),
        ]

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

    def on_grace_expired(self, user: str) -> list[Outbound]:
        if user not in self.disconnected:
            return []
        self.disconnected.discard(user)
        self.active.discard(user)
        out: list[Outbound] = []
        if not self.active_humans():
            self.finished = True
            self.paused = False
            return [Outbound(ALL, server_message("SESSION_END", {"reason": "ABANDONED"}))]
        if not self.disconnected:
            self.paused = False
            out.append(Outbound(ALL, server_message("SESSION_RESUMED", {})))
            out += self._apply_deferred()
        out += self._maybe_complete()
        return out

    def snapshot_for(self, user: str) -> dict:
        team = self.team_of.get(user)
        play = self.plays[self.concept_index]
        bridges = None
        if self.step not in (Step.BET, Step.EXPLAIN) or play.revealed:
            bridges = {t: [play.stones[sid].public(with_author=(t == team)) for sid in play.order[t]] for t in TEAMS}
        seg = play.fog.get(user)
        return {
            "step": self.step.value,
            "concept_id": self.concept_id,
            "actors": self.actors(),
            "concepts": [{"concept_id": p.concept.concept_id, "title": p.concept.title} for p in self.plays],
            "teams": self.teams,
            "assignment": {p.concept.concept_id: [
                {"point_id": pid, "name": p.concept.point(pid).name} for pid in p.assignments.get(user, [])
            ] for p in self.plays},
            "bridges": bridges,
            "questions": {qid: {"question_id": qid, "target_stone_id": q.target_stone_id, "card": q.card.value,
                                "text": q.text, "answer": q.answer} for qid, q in play.questions.items()},
            "fog": None if seg is None else {
                "sentences": [{"sentence_id": s.id, "text": s.text} for s in seg.sentences],
                "marked_sentence_id": next((s.id for s in seg.sentences if s.is_error), None),
                "reason_choices": seg.reason_choices,
            },
            "chat": list(self.chat),
            "answer_card": self._answer_card() if self.step == Step.MARK else None,
            "reveal": {**play.reveal_public, **play.reveal_private.get(user, {})} if play.revealed else None,
            "interleave_item": self.interleave_items.get(user),
            "repair_todo": self.repair_todo.get(user),
            "score": self.score_public,
            "paused": self.paused,
        }
