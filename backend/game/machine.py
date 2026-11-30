"""遊戲狀態機（純邏輯，specs/interfaces.md §2.7）。

M1：所有玩家為新手階段；判定採對照模式（作者自評、對手可質疑）。
狀態機不碰網路：每個操作回傳 Outbound 清單，由傳輸層依 audience 分送。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Literal, Optional

from shared.protocol import (
    MAX_CODE_CHARS,
    MAX_STONE_CHARS,
    Card,
    ErrorCode,
    ProtocolError,
    Step,
    Verdict,
    server_message,
)

from ..packs.schema import Concept, FogSegment, Pack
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
    ) -> None:
        self.pack = pack
        self.concept_ids = list(concept_ids)
        self.teams = {t: list(teams.get(t, [])) for t in TEAMS}
        self.creator = creator
        self.rng = rng or random.Random()
        self.grace_sec = grace_sec
        self.hints_per_game = hints_per_game
        self.members = [u for t in TEAMS for u in self.teams[t]]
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
        if self.step in CONCEPT_STEPS:
            return self.concept_ids[self.concept_index]
        return None

    @property
    def play(self) -> ConceptPlay:
        return self.plays[self.concept_index]

    def actors(self) -> list[str]:
        return [u for u in self.members if u in self.active]

    def opponent(self, team: str) -> str:
        return "B" if team == "A" else "A"

    def recipients(self, outbound: Outbound) -> set[str]:
        a = outbound.audience
        if a.kind == "all":
            return set(self.members)
        if a.kind == "team":
            return set(self.teams.get(a.key or "", []))
        return {a.key} if a.key in self.members else set()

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
        for user in self.members:
            pts = play.assignments.get(user, [])
            out.append(Outbound(to_user(user), server_message("ASSIGNMENT", {
                "concept_id": play.concept.concept_id,
                "stage": "novice",
                "points": [{"point_id": pid, "name": play.concept.point(pid).name} for pid in pts],
            })))
        self.step = Step.BET
        self.done = set()
        out.append(self._step_msg())
        return out

    # ------------------------------------------------------------------ dispatch

    def handle(self, user: str, msg_type: str, payload) -> tuple[dict, list[Outbound]]:
        if self.finished and msg_type != "COMPARE":
            raise ProtocolError(ErrorCode.WRONG_STEP, "game finished")
        if self.paused:
            raise ProtocolError(ErrorCode.SESSION_PAUSED)
        if user not in self.members or user not in self.active:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        if msg_type == "ADVANCE":
            if user != self.creator:
                raise ProtocolError(ErrorCode.NOT_CREATOR)
            return {}, self._advance()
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
        team = self.team_of[user]
        pasted = set(p.input.pasted_stones)
        ids = []
        entries = [(s.kind, s.text, False, i in pasted) for i, s in enumerate(p.stones)]
        entries.append(("text", p.chain, True, -1 in pasted))
        for kind, text, is_chain, was_pasted in entries:
            sid = f"{self.play.concept.concept_id}-{team}-{len(self.play.order[team]) + 1}"
            self.play.stones[sid] = Stone(sid, team, user, kind, text, is_chain, was_pasted)
            self.play.order[team].append(sid)
            ids.append(sid)
        self.done.add(user)
        return {"stone_ids": ids}, self._maybe_complete()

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
        self._qseq += 1
        qid = f"q{self._qseq}"
        self.play.questions[qid] = Question(qid, user, stone.stone_id, stone.team, p.card, p.text, p.line)
        out = [Outbound(ALL, server_message("QUESTION_POSTED", {
            "question_id": qid, "target_stone_id": stone.stone_id, "card": p.card.value,
            "text": p.text, "from_team": my_team, "line": p.line,
        }))]
        return {"question_id": qid}, out + self._maybe_complete()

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
            askers = [u for u in self.teams[self.opponent(team)] if u in self.active]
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
        segments = [f for f in self.play.concept.fog if f.stage == "novice"] or self.play.concept.fog
        for user in self.members:
            seg = self.rng.choice(segments)
            self.play.fog[user] = seg
            err = next((s.id for s in seg.sentences if s.is_error), None)
            out.append(Outbound(to_user(user), server_message("FOG", {
                "concept_id": self.play.concept.concept_id,
                "stage": "novice",
                "sentences": [{"sentence_id": s.id, "text": s.text} for s in seg.sentences],
                "marked_sentence_id": err,
                "reason_choices": seg.reason_choices,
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

    def _answer_card(self) -> dict:
        c = self.play.concept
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
            if sid in play.disputed:
                play.verdicts[sid] = (play.marks.get(sid, (None, Verdict.PENDING))[0], Verdict.PENDING)
            elif sid in play.marks:
                play.verdicts[sid] = play.marks[sid]
            else:
                play.verdicts[sid] = (None, Verdict.PENDING)

        flag_counts: dict[str, int] = {}
        for user in self.members:
            f = self._final_flags(user)
            if f and f.get("opponent_stone_id"):
                flag_counts[f["opponent_stone_id"]] = flag_counts.get(f["opponent_stone_id"], 0) + 1

        # team point status (brightness)
        for team in TEAMS:
            if not self.teams[team]:
                continue
            for pt in concept.points:
                status = PointStatus.NONE
                for sid in play.order[team]:
                    stone = play.stones[sid]
                    pid, v = play.verdicts[sid]
                    if stone.is_chain or stone.pasted or pid != pt.point_id or v != Verdict.OK:
                        continue
                    hinted = pt.point_id in play.hinted.get(stone.author, set())
                    candidate = PointStatus.HINT_OK if hinted else PointStatus.INITIAL_OK
                    if status == PointStatus.NONE or candidate == PointStatus.INITIAL_OK:
                        status = candidate
                play.point_status[(team, pt.point_id)] = status
                self.brightness += scoring.point_brightness(status)

        # per user: own points, bets, chain, flags, fog, questions
        for user in self.members:
            team = self.team_of[user]
            own = [play.stones[sid] for sid in play.order[team] if play.stones[sid].author == user]
            hinted = play.hinted.get(user, set())
            for pid in play.assignments.get(user, []):
                ok = any(not s.is_chain and not s.pasted and play.verdicts[s.stone_id] == (pid, Verdict.OK) for s in own)
                wrong = any(not s.is_chain and play.verdicts[s.stone_id] == (pid, Verdict.WRONG) for s in own)
                success = ok and not wrong and pid not in hinted
                play.user_point_ok[(user, pid)] = ok and not wrong
                if pid in hinted:
                    self.needs_help[user] += 1
                    if ok and not wrong:
                        self._xp(user, "point_hint_ok", 2)
                elif success:
                    self._xp(user, "point_ok", 3)
                for stage in ("pre", "post"):
                    level = play.bets.get((user, stage), {}).get(pid)
                    if level is not None:
                        self.calibration[user] += scoring.calibration_points(level, success)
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
            seg = play.fog.get(user)
            fog_hit = False
            if f and seg and f.get("fog_reason") and f["fog_reason"].get("choice") is not None:
                fog_hit = f["fog_reason"]["choice"] == seg.correct_choice
            if fog_hit:
                self.brightness += 1
                self._xp(user, "fog", 2)
        for q in play.questions.values():
            amount = scoring.question_xp(q.card, q.answer is not None, None)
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
            correction = None
            if v in (Verdict.WRONG, Verdict.PARTIAL) and pid:
                correction = concept.point(pid).content
            verdicts.append({
                "stone_id": sid, "team": play.stones[sid].team, "verdict": v.value, "point_id": pid,
                "note": "", "correction": correction, "flag_count": flag_counts.get(sid, 0),
                "pasted": play.stones[sid].pasted,
            })
        play.reveal_public = {"concept_id": concept.concept_id, "order": order, "verdicts": verdicts}
        out = []
        for user in self.members:
            seg = play.fog.get(user)
            fog = None
            if seg:
                fog = {"sentences": [
                    {"sentence_id": s.id, "is_error": s.is_error,
                     "correction": next((m.correct for m in concept.misconceptions if m.id == s.misconception), None)}
                    for s in seg.sentences
                ], "correct_choice": seg.correct_choice}
            answered_points = []
            private = {"fog": fog, "unwritten_answers": answered_points}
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
        for user in self.members:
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
        for user in self.members:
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
                for flagger in self.members:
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
        team = self.team_of[user]
        for item in p.items:
            match = next((t for t in todo["items"]
                          if (item.chain and t["chain"]) or (not item.chain and t["point_id"] == item.point_id)), None)
            if match is None or match.get("_done"):
                continue
            match["_done"] = True
            if match["chain"]:
                continue
            play = next(pl for pl in self.plays if pl.concept.concept_id == match["concept_id"])
            with_why = match["needs_why"] and bool((item.why_wrong or "").strip())
            status = PointStatus.REPAIRED_WITH_WHY if with_why else PointStatus.REPAIRED
            self._xp(user, "repair", scoring.point_brightness(status))
            key = (team, match["point_id"])
            if play.point_status.get(key, PointStatus.NONE) == PointStatus.NONE:
                play.point_status[key] = status
                self.brightness += scoring.point_brightness(status)
        self.done.add(user)
        return {}, self._maybe_complete()

    def _on_compare(self, user, p) -> tuple[dict, list[Outbound]]:
        return {}, []

    def brightness_max(self) -> int:
        bridges = [len(p.concept.points) for p in self.plays for t in TEAMS if self.teams[t]]
        return scoring.brightness_max(bridges, len(self.members) * len(self.plays))

    def final_xp(self) -> dict[str, int]:
        return {u: scoring.clamp_total_xp([a for _, a in self.xp_items[u]]) for u in self.members}

    def _summary(self) -> list[Outbound]:
        maximum = self.brightness_max()
        bright = min(self.brightness, maximum)
        self.score_public = {"brightness": bright, "max": maximum, "stars": scoring.stars(bright, maximum)}
        out = [Outbound(ALL, server_message("SCORE_REPORT", dict(self.score_public)))]
        xp = self.final_xp()
        for user in self.members:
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
        elif s == Step.EXPLAIN:
            out += self._reveal_stones()
            self.step = Step.QA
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
            self.step = Step.MARK
            out.append(self._step_msg())
            out.append(Outbound(ALL, server_message("MARK_REQUEST", {"answer_card": self._answer_card()})))
            return out
        elif s == Step.MARK:
            out += self._reveal()
            if self.concept_index + 1 < len(self.plays):
                self.concept_index += 1
                return out + self._enter_concept()
            self.step = Step.INTERLEAVE
            out.append(self._step_msg())
            out += self._deal_interleave()
            return out
        elif s == Step.INTERLEAVE:
            self.step = Step.REPAIR
            out.append(self._step_msg())
            out += self._deal_repair()
            return out
        elif s == Step.REPAIR:
            self.step = Step.SUMMARY
            out.append(self._step_msg())
            out += self._summary()
            return out
        else:
            return out
        out.append(self._step_msg())
        return out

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
        return out

    def on_grace_expired(self, user: str) -> list[Outbound]:
        if user not in self.disconnected:
            return []
        self.disconnected.discard(user)
        self.active.discard(user)
        out: list[Outbound] = []
        if not self.active:
            self.finished = True
            self.paused = False
            return [Outbound(ALL, server_message("SESSION_END", {"reason": "ABANDONED"}))]
        if not self.disconnected:
            self.paused = False
            out.append(Outbound(ALL, server_message("SESSION_RESUMED", {})))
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
