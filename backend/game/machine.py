"""築橋對戰與速橋的狀態機（純邏輯；specs/interfaces.md §6.3、§6.4；規則 v8 §3、§7）。

5 步：押 → 講 → 挑戰 → 揭曉（AI 或對照模式）→ 修復，然後結算。每場 1 個概念。
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, Literal, Optional

from shared.protocol import (
    DEEP_CARDS,
    MAX_CODE_CHARS,
    MAX_STONE_CHARS,
    Card,
    ErrorCode,
    ProtocolError,
    Step,
    Verdict,
    server_message,
)

from ..packs.schema import Pack
from . import scoring
from .base import ALL, TEAMS, AIRequest, Audience, BaseGame, Outbound, to_team, to_user
from .scoring import PointStatus

__all__ = ["GameMachine", "Outbound", "Audience", "AIRequest", "ALL", "to_team", "to_user", "TEAMS"]

CONFIDENCE_MIN = 0.6
BRIDGE = "verify_bridge"
REPAIR = "verify_repair"
QUESTION = "judge_question"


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
    answer: Optional[str] = None
    answerer: Optional[str] = None
    judgement: Optional[dict] = None


class GameMachine(BaseGame):
    ALLOWED = {
        Step.BET: {"BET"},
        Step.EXPLAIN: {"SUBMIT_STONES", "USE_HINT"},
        Step.CHALLENGE: {"CHALLENGE", "ANSWER", "CHAT"},
        Step.MARK: {"SELF_MARK", "DISPUTE", "CHAT"},
        Step.REPAIR: {"REPAIR"},
    }
    ALLOWED_WHEN_FINISHED = {"APPEAL"}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60, hints_per_game: int = 2,
                 judge: Literal["manual", "ai"] = "manual", apprentices: Iterable[str] = (),
                 appeals_per_game: int = 2, mode: Literal["bridge", "solo"] = "bridge",
                 stages: Optional[dict[str, str]] = None, primers: Iterable[str] = ()) -> None:
        super().__init__(teams, creator, apprentices, rng, grace_sec, judge)
        self.pack = pack
        self.mode = mode
        self.concept = pack.concept(concept_ids[0])
        self.hints_per_game = hints_per_game
        self.appeals_per_game = appeals_per_game
        self.stages = dict(stages or {})
        self.primers = set(primers)
        self.assignments: dict[str, list[str]] = {}
        self.sampled: dict[str, list[str]] = {}
        self.bets: dict[str, dict[str, int]] = {}
        self.stones: dict[str, Stone] = {}
        self.order: dict[str, list[str]] = {"A": [], "B": []}
        self.hinted: dict[str, set[str]] = {u: set() for u in self.members}
        self.hints_used: dict[str, int] = {u: 0 for u in self.members}
        self.questions: dict[str, Question] = {}
        self.challenged: set[str] = set()
        self.flags: dict[str, Optional[str]] = {}
        self.marks: dict[str, tuple[Optional[str], Verdict]] = {}
        self.disputed: set[str] = set()
        self.verdicts: dict[str, tuple[Optional[str], Verdict]] = {}
        self.ai_verdicts: Optional[dict[str, dict]] = None
        self.ai_state: Optional[str] = None            # None / waiting / done / failed
        self.revealed = False
        self.reveal_public: dict = {}
        self.reveal_private: dict[str, dict] = {}
        self.point_status: dict[tuple[str, str], PointStatus] = {}
        self.success: dict[tuple[str, str], bool] = {}
        self.point_ok: dict[tuple[str, str], bool] = {}
        self.calibration_events: dict[str, list[int]] = {u: [] for u in self.humans}
        self.flag_events: dict[str, list[bool]] = {u: [] for u in self.humans}
        self.repair_todo: dict[str, dict] = {}
        self.repair_submissions: dict[str, list[dict]] = {}
        self.repaired: dict[tuple[str, str], PointStatus] = {}
        self.chat: list[dict] = []
        self.appeals: dict[str, set[str]] = {u: set() for u in self.humans}
        self.brightness = 0
        self._qseq = 0
        self._appeal_seq = 0
        self._question_rid: dict[str, str] = {}
        self._waiting: Optional[str] = None
        self._waiting_kind: Optional[str] = None

    # ------------------------------------------------------------------ helpers

    @property
    def concept_id(self) -> Optional[str]:
        return self.concept.concept_id

    def actors(self) -> list[str]:
        if self.step == Step.REPAIR:
            return [u for u in self.active_humans() if self.repair_todo.get(u, {}).get("items")]
        return super().actors()

    def stage_of(self, user: str) -> str:
        return "expert" if self.stages.get(user) == "expert" else "novice"

    def bet_mode(self, user: str) -> str:
        return "single" if self.stage_of(user) == "expert" else "per_point"

    def _bet_level(self, user: str, pid: str) -> Optional[int]:
        bets = self.bets.get(user, {})
        if self.bet_mode(user) == "single":
            return bets.get("*") if pid in self.sampled.get(user, []) else None
        return bets.get(pid)

    def _answer_card(self) -> dict:
        c = self.concept
        return {"concept_id": c.concept_id,
                "points": [{"point_id": p.point_id, "name": p.name, "content": p.content, "source": p.source}
                           for p in c.points],
                "acceptable": c.acceptable}

    def _check_once(self, user: str) -> None:
        if user in self.done:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)

    # ------------------------------------------------------------------ start

    def start(self) -> list[Outbound]:
        c = self.concept
        out = [Outbound(ALL, server_message("GAME_START", {
            "mode": self.mode,
            "concepts": [{"concept_id": c.concept_id, "title": c.title, "point_count": len(c.points)}],
            "teams": self.teams,
        }))]
        points = [p.point_id for p in c.points]
        for team in TEAMS:
            members = self.teams[team]
            for i, pid in enumerate(points if members else []):
                self.assignments.setdefault(members[i % len(members)], []).append(pid)
        for user in self.humans:
            pts = self.assignments.get(user, [])
            expert = self.stage_of(user) == "expert"
            if expert:
                picked = self.rng.sample(pts, min(2, len(pts)))
                self.sampled[user] = [pid for pid in pts if pid in picked]
            out.append(Outbound(to_user(user), server_message("ASSIGNMENT", {
                "concept_id": c.concept_id,
                "stage": self.stage_of(user),
                "bet_mode": self.bet_mode(user),
                "sampled": None,
                "primer": c.primer if c.concept_id in self.primers else None,
                "points": [{"point_id": pid, "name": None if expert else c.point(pid).name} for pid in pts],
            })))
        self.step = Step.BET
        self.done = set()
        out.append(self._step_msg())
        return out

    # ------------------------------------------------------------------ completion & advancing

    def _maybe_complete(self) -> list[Outbound]:
        if self.finished or self.paused:
            return []
        if self.step == Step.CHALLENGE:
            return self._after_challenge() if self._challenge_complete() else []
        if self.step in (Step.BET, Step.EXPLAIN, Step.MARK, Step.REPAIR):
            if set(self.actors()) <= self.done:
                return self._next()
        return []

    def _force_advance(self) -> list[Outbound]:
        if self.finished:
            return []
        if self.step == Step.AI_PENDING and self._waiting is not None:
            return self._fail(self._waiting)
        if self.step == Step.CHALLENGE:
            return self._after_challenge()
        return self._next()

    def _next(self) -> list[Outbound]:
        s = self.step
        self.done = set()
        if s == Step.BET:
            self.step = Step.EXPLAIN
            self._apprentices_write()
            return [self._step_msg()]
        if s == Step.EXPLAIN:
            return self._enter_challenge()
        if s == Step.MARK:
            return self._reveal_and_repair()
        if s == Step.REPAIR:
            return self._after_repair()
        return []

    # ------------------------------------------------------------------ 押

    def _on_bet(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        if self.bet_mode(user) == "single":
            if len(p.bets) != 1 or p.bets[0].point_id != "*":
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "single bet: exactly one bet on '*'")
            self.bets[user] = {"*": p.bets[0].level}
        else:
            bets = {b.point_id: b.level for b in p.bets}
            if set(bets) != set(self.assignments.get(user, [])) or len(bets) != len(p.bets):
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "bets must cover exactly your assigned points")
            self.bets[user] = bets
        self.done.add(user)
        return {}, self._maybe_complete()

    # ------------------------------------------------------------------ 講

    def _add_stones(self, user: str, entries) -> list[str]:
        team = self.team_of[user]
        ids = []
        for kind, text, is_chain, pasted in entries:
            sid = f"{self.concept.concept_id}-{team}-{len(self.order[team]) + 1}"
            self.stones[sid] = Stone(sid, team, user, kind, text, is_chain, pasted)
            self.order[team].append(sid)
            ids.append(sid)
        return ids

    def _on_submit_stones(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        limit = max(5, len(self.concept.points) + 1)
        if not (2 <= len(p.stones) <= limit):
            raise ProtocolError(ErrorCode.TOO_MANY_STONES)
        for s in p.stones:
            if len(s.text) > (MAX_STONE_CHARS if s.kind == "text" else MAX_CODE_CHARS):
                raise ProtocolError(ErrorCode.STONE_TOO_LONG)
        if len(p.chain) > MAX_STONE_CHARS:
            raise ProtocolError(ErrorCode.STONE_TOO_LONG)
        pasted = set(p.input.pasted_stones)
        entries = [(s.kind, s.text, False, i in pasted) for i, s in enumerate(p.stones)]
        entries.append(("text", p.chain, True, -1 in pasted))
        ids = self._add_stones(user, entries)
        self.done.add(user)
        return {"stone_ids": ids}, self._maybe_complete()

    def _on_use_hint(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.point_id not in self.assignments.get(user, []):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "not your assigned point")
        if self.hints_used[user] >= self.hints_per_game or p.point_id in self.hinted[user]:
            raise ProtocolError(ErrorCode.HINT_LIMIT)
        self.hinted[user].add(p.point_id)
        self.hints_used[user] += 1
        point = self.concept.point(p.point_id)
        return {"hint": point.hint or f"想想「{point.name}」和這個概念的關係。"}, []

    def _apprentices_write(self) -> None:
        c = self.concept
        for user in self.members:
            if user not in self.apprentices:
                continue
            pids = self.assignments.get(user, [])
            if not pids:
                continue
            names = [c.point(pid).name for pid in pids]
            texts = [c.point(pid).content[:MAX_STONE_CHARS] for pid in pids]
            verdicts = [Verdict.OK] * len(pids)
            if self.mode == "solo" and c.misconceptions:
                texts[0] = c.misconceptions[0].wrong[:MAX_STONE_CHARS]   # 速橋：學徒的橋藏 1 句錯
                verdicts[0] = Verdict.WRONG
            chain = f"因為{names[0]}，所以{names[-1]}" if len(names) > 1 else f"因為{names[0]}，所以{c.title}"
            entries = [("text", t, False, False) for t in texts] + [("text", chain[:MAX_STONE_CHARS], True, False)]
            ids = self._add_stones(user, entries)
            for sid, pid, v in zip(ids, pids + [None], verdicts + [Verdict.OK]):
                self.marks[sid] = (pid, v)

    # ------------------------------------------------------------------ 挑戰

    def _enter_challenge(self) -> list[Outbound]:
        out = []
        for team in TEAMS:
            bridges = {t: [self.stones[sid].public(with_author=(t == team)) for sid in self.order[t]] for t in TEAMS}
            out.append(Outbound(to_team(team), server_message("STONES_REVEALED", {
                "concept_id": self.concept_id, "bridges": bridges})))
        if self.judge == "ai":
            self.ai_state = "waiting"
            human_stones = [sid for t in TEAMS for sid in self.order[t]
                            if self.stones[sid].author not in self.apprentices]
            self._request(BRIDGE, {
                "concept_id": self.concept_id, "answer_card": self._answer_card(),
                "stones": [{"stone_id": sid, "kind": self.stones[sid].kind, "text": self.stones[sid].text,
                            "chain": self.stones[sid].is_chain} for sid in human_stones],
            })
        self.step = Step.CHALLENGE
        out.append(self._step_msg())
        for user in self.members:
            if user not in self.apprentices:
                continue
            opp = self.opponent(self.team_of[user])
            candidates = [self.stones[sid] for sid in self.order[opp] if not self.stones[sid].is_chain]
            target = next((st for st in candidates if st.author not in self.apprentices),
                          candidates[0] if candidates else None)
            if target is not None:
                out += self._post_question(user, target, Card.WHY,
                                           f"為什麼「{target.text[:20]}」會成立？可以說明原因嗎？")
        return out + self._maybe_complete()

    def _post_question(self, user: str, stone: Stone, card: Card, text: str) -> list[Outbound]:
        self._qseq += 1
        qid = f"q{self._qseq}"
        q = Question(qid, user, stone.stone_id, stone.team, card, text)
        self.questions[qid] = q
        out = [Outbound(ALL, server_message("QUESTION_POSTED", {
            "question_id": qid, "target_stone_id": stone.stone_id, "card": card.value,
            "text": text, "from_team": self.team_of[user]}))]
        if self.judge == "ai" and user not in self.apprentices:
            self._question_rid[qid] = self._request(QUESTION, {
                "question_id": qid, "card": card.value, "text": text, "target_text": stone.text})
        if stone.author in self.apprentices:
            q.answer, q.answerer = f"我的意思是：{stone.text}", stone.author
            out.append(Outbound(ALL, server_message("ANSWER_POSTED", {"question_id": qid, "text": q.answer})))
        return out

    def _on_challenge(self, user, p) -> tuple[dict, list[Outbound]]:
        if user in self.challenged:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        my_team = self.team_of[user]
        target = self.stones.get(p.target_stone_id)
        if target is None or target.team == my_team:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "target must be an opponent stone")
        if p.flag_stone_id is not None:
            flag = self.stones.get(p.flag_stone_id)
            if flag is None or flag.team == my_team:
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "flag must be on an opponent stone")
        self.challenged.add(user)
        self.flags[user] = p.flag_stone_id
        out = self._post_question(user, target, p.card, p.text)
        qid = out[0].message["payload"]["question_id"]
        return {"question_id": qid}, out + self._maybe_complete()

    def _on_answer(self, user, p) -> tuple[dict, list[Outbound]]:
        q = self.questions.get(p.question_id)
        if q is None or q.target_team != self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        if q.answer is not None:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        q.answer, q.answerer = p.text, user
        out = [Outbound(ALL, server_message("ANSWER_POSTED", {"question_id": q.question_id, "text": p.text}))]
        return {}, out + self._maybe_complete()

    def _on_chat(self, user, p) -> tuple[dict, list[Outbound]]:
        entry = {"from": user, "text": p.text}
        self.chat.append(entry)
        return {}, [Outbound(ALL, server_message("CHAT", entry))]

    def _challenge_complete(self) -> bool:
        if any(u not in self.challenged for u in self.active_humans()):
            return False
        return all(q.answer is not None for q in self.questions.values())

    def _after_challenge(self) -> list[Outbound]:
        self.done = set()
        if self.judge == "ai" and self.ai_state == "done":
            return self._reveal_and_repair()
        if self.judge == "ai" and self.ai_state == "waiting":
            rid = next((r for r, (k, _) in self._ai_open.items() if k == BRIDGE), None)
            if rid is not None:
                self.step = Step.AI_PENDING
                self._waiting, self._waiting_kind = rid, BRIDGE
                return [self._step_msg(), self._ai_status(rid, BRIDGE, 1, "working")]
        return self._enter_mark()

    # ------------------------------------------------------------------ 揭曉（對照模式）

    def _enter_mark(self) -> list[Outbound]:
        self.step = Step.MARK
        self.done = set()
        return [self._step_msg(), Outbound(ALL, server_message("MARK_REQUEST", {"answer_card": self._answer_card()}))]

    def _on_self_mark(self, user, p) -> tuple[dict, list[Outbound]]:
        self._check_once(user)
        valid = {pt.point_id for pt in self.concept.points}
        marks = {}
        for m in p.marks:
            stone = self.stones.get(m.stone_id)
            if stone is None or stone.author != user:
                raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only mark your own stones")
            if m.point_id is not None and m.point_id not in valid:
                raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown point")
            marks[m.stone_id] = (m.point_id, Verdict(m.verdict))
        self.marks.update(marks)
        self.done.add(user)
        return {}, self._maybe_complete()

    def _on_dispute(self, user, p) -> tuple[dict, list[Outbound]]:
        stone = self.stones.get(p.stone_id)
        if stone is None or stone.team == self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only dispute opponent stones")
        self.disputed.add(p.stone_id)
        return {}, []

    # ------------------------------------------------------------------ 揭曉與計分（§6.4）

    def _verdict_for(self, sid: str) -> tuple[Optional[str], Verdict]:
        stone = self.stones[sid]
        if sid in self.disputed:
            return (self.marks.get(sid, (None, None))[0], Verdict.PENDING)
        if stone.author in self.apprentices:
            return self.marks.get(sid, (None, Verdict.OK))
        if self.ai_state == "done":
            v = (self.ai_verdicts or {}).get(sid)
            return (v["point_id"], v["verdict"]) if v else (None, Verdict.PENDING)
        return self.marks.get(sid, (None, Verdict.PENDING))

    def _reveal_and_repair(self) -> list[Outbound]:
        out = self._reveal()
        return out + self._enter_repair()

    def _reveal(self) -> list[Outbound]:
        c = self.concept
        for sid in self.stones:
            self.verdicts[sid] = self._verdict_for(sid)
        flag_counts: dict[str, int] = {}
        for user in self.humans:
            sid = self.flags.get(user)
            if sid:
                flag_counts[sid] = flag_counts.get(sid, 0) + 1
        # 每位真人：重點、押注、因果鏈、紅旗
        for user in self.humans:
            team = self.team_of[user]
            own = [self.stones[sid] for sid in self.order[team] if self.stones[sid].author == user]
            for pid in self.assignments.get(user, []):
                ok = any(not s.is_chain and not s.pasted and self.verdicts[s.stone_id] == (pid, Verdict.OK) for s in own)
                wrong = any(not s.is_chain and self.verdicts[s.stone_id] == (pid, Verdict.WRONG) for s in own)
                hinted = pid in self.hinted[user]
                good = ok and not wrong
                self.point_ok[(user, pid)] = good
                self.success[(user, pid)] = good and not hinted
                if good:
                    self._xp(user, "point_hint_ok" if hinted else "point_ok", 2 if hinted else 3)
            for pid in self.assignments.get(user, []):
                level = self._bet_level(user, pid)
                if level is not None:
                    pts = scoring.calibration_points(level, self.success[(user, pid)])
                    self.calibration_events[user].append(pts)
                    self._xp(user, "bet", pts)
            for s in own:
                if s.is_chain:
                    v = self.verdicts[s.stone_id][1]
                    if scoring.chain_xp(v):
                        self._xp(user, "chain", scoring.chain_xp(v))
            flag = self.flags.get(user)
            if flag:
                v = self.verdicts[flag][1]
                amount = {Verdict.WRONG: 2, Verdict.PARTIAL: 0, Verdict.OK: -1, Verdict.IRRELEVANT: -1}.get(v, 0)
                if amount:
                    self._xp(user, "flag", amount)
                if v != Verdict.PENDING:
                    self.flag_events[user].append(v == Verdict.WRONG)
        for q in self.questions.values():
            if q.asker in self.apprentices or q.answer is None:
                continue
            j = q.judgement
            if j is not None and not j.get("targeted", True):
                continue
            amount = 2 if (q.card in DEEP_CARDS and j is not None and j.get("deep")) else 1
            self._xp(q.asker, "question", amount)
        self._recompute_brightness()
        # 訊息：未插旗的句子先揭曉，被插旗的最後
        order = sorted(self.order["A"] + self.order["B"], key=lambda sid: flag_counts.get(sid, 0) > 0)
        verdicts = []
        for sid in order:
            pid, v = self.verdicts[sid]
            ai = (self.ai_verdicts or {}).get(sid) if self.ai_state == "done" else None
            correction = ai.get("correction") if ai else None
            if correction is None and v in (Verdict.WRONG, Verdict.PARTIAL) and pid:
                correction = c.point(pid).content
            verdicts.append({"stone_id": sid, "team": self.stones[sid].team, "verdict": v.value, "point_id": pid,
                             "note": (ai.get("note") or "") if ai else "", "correction": correction,
                             "flag_count": flag_counts.get(sid, 0), "pasted": self.stones[sid].pasted})
        self.reveal_public = {"concept_id": c.concept_id, "order": order, "verdicts": verdicts}
        out = []
        for user in self.humans:
            private = {"sampled": self.sampled.get(user) if self.bet_mode(user) == "single" else None}
            self.reveal_private[user] = private
            out.append(Outbound(to_user(user), server_message("REVEAL", {**self.reveal_public, **private})))
        self.revealed = True
        return out

    def _human_points(self, team: str) -> list[str]:
        return [pid for u in self.teams[team] if u not in self.apprentices for pid in self.assignments.get(u, [])]

    def _recompute_brightness(self) -> None:
        total = 0
        for team in TEAMS:
            for pid in self._human_points(team):
                author = next(u for u in self.teams[team] if pid in self.assignments.get(u, []))
                status = PointStatus.NONE
                if self.point_ok.get((author, pid)):
                    status = PointStatus.HINT_OK if pid in self.hinted[author] else PointStatus.INITIAL_OK
                elif (author, pid) in self.repaired:
                    status = self.repaired[(author, pid)]
                self.point_status[(team, pid)] = status
                total += scoring.point_brightness(status)
        for user in self.humans:
            team = self.team_of[user]
            if any(self.stones[sid].is_chain and self.stones[sid].author == user
                   and self.verdicts.get(sid, (None, None))[1] == Verdict.OK for sid in self.order[team]):
                total += 1
        self.brightness = total

    def brightness_max(self) -> int:
        bridges = [len(self._human_points(t)) for t in TEAMS if self._human_points(t)]
        return scoring.brightness_max(bridges, len(self.humans))

    # ------------------------------------------------------------------ 修復

    def _enter_repair(self) -> list[Outbound]:
        out = []
        for user in self.humans:
            team = self.team_of[user]
            own = [self.stones[sid] for sid in self.order[team] if self.stones[sid].author == user]
            items = []
            for pid in self.assignments.get(user, []):
                if self.point_ok.get((user, pid)):
                    continue
                wrong = [s for s in own if not s.is_chain and self.verdicts.get(s.stone_id) == (pid, Verdict.WRONG)]
                items.append({"concept_id": self.concept_id, "point_id": pid, "chain": False,
                              "original": wrong[0].text if wrong else None, "needs_why": bool(wrong)})
            for s in own:
                if s.is_chain and self.verdicts.get(s.stone_id, (None, Verdict.PENDING))[1] != Verdict.OK:
                    items.append({"concept_id": self.concept_id, "point_id": None, "chain": True,
                                  "original": s.text, "needs_why": False})
            self.repair_todo[user] = {"items": items}
        self.step = Step.REPAIR
        self.done = set()
        if not self.actors():
            return self._summary_out()
        out.append(self._step_msg())
        for user in self.humans:
            if self.repair_todo[user]["items"]:
                out.append(Outbound(to_user(user), server_message("REPAIR_TODO", self.repair_todo[user])))
        return out

    def _on_repair(self, user, p) -> tuple[dict, list[Outbound]]:
        if user not in self.actors():
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN)
        self._check_once(user)
        todo = self.repair_todo.get(user, {"items": []})["items"]
        matched = []
        used: set[int] = set()
        for item in p.items:
            idx = next((i for i, t in enumerate(todo) if i not in used and
                        ((item.chain and t["chain"]) or (not item.chain and not t["chain"]
                                                         and t["point_id"] == item.point_id))), None)
            if idx is None:
                continue
            used.add(idx)
            t = todo[idx]
            matched.append({"key": f"{user}|{t['point_id'] or 'chain'}", "user": user, "todo": t,
                            "text": item.text, "why_wrong": item.why_wrong})
        self.repair_submissions[user] = matched
        self.done.add(user)
        return {}, self._maybe_complete()

    def _repair_entries(self) -> list[dict]:
        return [e for u in self.humans for e in self.repair_submissions.get(u, [])]

    def _after_repair(self) -> list[Outbound]:
        entries = self._repair_entries()
        if self.judge == "ai" and entries:
            points = {pt.point_id: pt.content for pt in self.concept.points}
            rid = self._request(REPAIR, {"items": [{
                "key": e["key"], "concept_id": self.concept_id, "point_id": e["todo"]["point_id"],
                "chain": e["todo"]["chain"], "text": e["text"], "why_wrong": e["why_wrong"],
                "original": e["todo"]["original"], "point_content": points.get(e["todo"]["point_id"]),
            } for e in entries]})
            self.step = Step.AI_PENDING
            self._waiting, self._waiting_kind = rid, REPAIR
            return [self._step_msg(), self._ai_status(rid, REPAIR, 1, "working")]
        self._apply_repairs(None)
        return self._summary_out()

    def _apply_repairs(self, judgements: Optional[dict[str, dict]]) -> None:
        for e in self._repair_entries():
            t = e["todo"]
            if t["chain"]:
                continue
            with_why = t["needs_why"] and bool((e["why_wrong"] or "").strip())
            j = (judgements or {}).get(e["key"])
            if j is not None:
                if j.get("verdict") != "ok" or j.get("too_similar"):
                    continue
                with_why = with_why and bool(j.get("why_ok"))
            status = PointStatus.REPAIRED_WITH_WHY if with_why else PointStatus.REPAIRED
            self.repaired[(e["user"], t["point_id"])] = status
            self._xp(e["user"], "repair", scoring.point_brightness(status))
        self._recompute_brightness()

    # ------------------------------------------------------------------ 結算

    def _summary_out(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        maximum = self.brightness_max()
        bright = min(self.brightness, maximum)
        self.score_public = {"brightness": bright, "max": maximum, "stars": scoring.stars(bright, maximum)}
        out = [self._step_msg(), Outbound(ALL, server_message("SCORE_REPORT", dict(self.score_public)))]
        xp = self.final_xp()
        for user in self.humans:
            out.append(Outbound(to_user(user), server_message("SCORE_REPORT", {
                "xp": xp[user], "xp_items": [{"reason": r, "amount": a} for r, a in self.xp_items[user]]})))
        self.finished = True
        return out

    # ------------------------------------------------------------------ AI（§4.3）

    def _apply_ai(self, rid: str, kind: str, meta: dict, result: dict) -> Optional[list[Outbound]]:
        if kind == BRIDGE:
            valid = {p.point_id for p in self.concept.points}
            verdicts: dict[str, dict] = {}
            for item in result["stones"]:
                sid = item.get("stone_id")
                if sid not in self.stones:
                    continue
                pid = item.get("point_id")
                pid = pid if pid in valid else None
                try:
                    v = Verdict(item.get("verdict"))
                except ValueError:
                    v = Verdict.PENDING
                conf = item.get("confidence")
                if not isinstance(conf, (int, float)) or conf < CONFIDENCE_MIN:
                    v = Verdict.PENDING
                verdicts[sid] = {"point_id": pid, "verdict": v, "note": item.get("note") or "",
                                 "correction": item.get("correction")}
            self.ai_verdicts = verdicts
            self.ai_state = "done"
            if self._waiting == rid:
                self._waiting = self._waiting_kind = None
                self.done = set()
                return self._reveal_and_repair()
            return []
        if kind == REPAIR:
            judgements = {it["key"]: it for it in result["items"] if isinstance(it, dict) and "key" in it}
            self._apply_repairs(judgements)
            if self._waiting == rid:
                self._waiting = self._waiting_kind = None
                return self._summary_out()
            return []
        if kind == QUESTION:
            judgement = {"targeted": bool(result["targeted"]), "deep": bool(result["deep"])}
            for q in self.questions.values():
                if self._question_rid.get(q.question_id) == rid:
                    q.judgement = judgement
            return []
        return None

    def _ai_fallback(self, rid: str, kind: str, meta: dict) -> list[Outbound]:
        if kind == BRIDGE:
            self.ai_state = "failed"
        if self._waiting != rid:
            return []
        self._waiting = self._waiting_kind = None
        self.done = set()
        if kind == BRIDGE:
            return self._enter_mark()
        self._apply_repairs(None)
        return self._summary_out()

    # ------------------------------------------------------------------ 申訴（§4.6）

    def _special(self, user, msg_type, payload):
        if msg_type != "APPEAL":
            return None
        if payload.stone_id not in self.stones:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown stone")
        if not self.revealed:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not revealed yet")
        if self.stones[payload.stone_id].team != self.team_of[user]:
            raise ProtocolError(ErrorCode.NOT_YOUR_TURN, "you can only appeal your own team's stones")
        mine = self.appeals[user]
        if payload.stone_id in mine:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        if len(mine) >= self.appeals_per_game:
            raise ProtocolError(ErrorCode.APPEAL_LIMIT)
        mine.add(payload.stone_id)
        self._appeal_seq += 1
        pid = self.verdicts.get(payload.stone_id, (None, None))[0]
        point = self.concept.point(pid) if pid else None
        return {"appeal_id": f"a{self._appeal_seq}", "correction": point.content if point else None,
                "source": point.source if point else None}, []

    # ------------------------------------------------------------------ 重連

    def snapshot_for(self, user: str) -> dict:
        team = self.team_of.get(user)
        c = self.concept
        bridges = None
        if self.step not in (Step.BET, Step.EXPLAIN):
            bridges = {t: [self.stones[sid].public(with_author=(t == team)) for sid in self.order[t]] for t in TEAMS}
        expert = self.stage_of(user) == "expert"
        return {
            **super().snapshot_for(user),
            "concepts": [{"concept_id": c.concept_id, "title": c.title, "point_count": len(c.points)}],
            "assignment": {c.concept_id: [{"point_id": pid, "name": None if expert else c.point(pid).name}
                                          for pid in self.assignments.get(user, [])]},
            "assignment_meta": {c.concept_id: {"stage": self.stage_of(user), "bet_mode": self.bet_mode(user),
                                               "sampled": None, "primer": None}},
            "bridges": bridges,
            "questions": {qid: {"question_id": qid, "target_stone_id": q.target_stone_id, "card": q.card.value,
                                "text": q.text, "answer": q.answer} for qid, q in self.questions.items()},
            "chat": list(self.chat),
            "answer_card": self._answer_card() if self.step == Step.MARK else None,
            "reveal": {**self.reveal_public, **self.reveal_private.get(user, {})} if self.revealed else None,
            "repair_todo": self.repair_todo.get(user),
            "challenged": user in self.challenged,
            # 本人在目前步驟已經送出（押、講、自評、修復）：重連後畫面顯示「已送出」而不是再問一次
            "submitted_step": self.step.value if user in self.done else None,
        }

    # ------------------------------------------------------------------ 學習紀錄（§6.4）

    def learning_report(self) -> dict[str, dict]:
        stars = (self.score_public or {}).get("stars", 0)
        xp = self.final_xp()
        out = {}
        c = self.concept
        for user in self.humans:
            team = self.team_of[user]
            own = [self.stones[sid] for sid in self.order[team] if self.stones[sid].author == user]
            points = []
            counts = {"points_first_ok": 0, "chain_ok": 0, "deep_questions": 0, "flag_hits": 0, "repairs_ok": 0}
            concepts = []
            if self.revealed:
                for pid in self.assignments.get(user, []):
                    wrong = next((s for s in own if not s.is_chain
                                  and self.verdicts.get(s.stone_id) == (pid, Verdict.WRONG)), None)
                    success = self.success.get((user, pid), False)
                    repaired = (user, pid) in self.repaired
                    counts["points_first_ok"] += int(success)
                    counts["repairs_ok"] += int(repaired)
                    points.append({"point_id": pid, "bet": self._bet_level(user, pid),
                                   "sampled": pid in self.sampled.get(user, []), "success": success,
                                   "hinted": pid in self.hinted[user],
                                   "wrong_text": wrong.text if wrong else None,
                                   "correction": c.point(pid).content if not success else None,
                                   "repaired": repaired})
                chain_ok = any(s.is_chain and self.verdicts.get(s.stone_id, (None, None))[1] == Verdict.OK for s in own)
                counts["chain_ok"] = int(chain_ok)
                concepts.append({"concept_id": c.concept_id, "chapter_id": c.chapter_id, "stage": self.stage_of(user),
                                 "points": points, "chain_ok": chain_ok})
            for q in self.questions.values():
                if q.asker == user and q.answer is not None and q.card in DEEP_CARDS:
                    j = q.judgement
                    if j is None or (j.get("targeted", True) and j.get("deep")):
                        counts["deep_questions"] += 1
            counts["flag_hits"] = sum(1 for x in self.flag_events[user] if x)
            out[user] = {"mode": self.mode, "stars": stars, "xp": xp[user], "concepts": concepts,
                         "calibration": list(self.calibration_events[user]), "flags": list(self.flag_events[user]),
                         "counts": counts}
        return out

    def replay_data(self) -> dict:
        concepts = []
        if self.revealed:
            concepts.append({
                "concept_id": self.concept_id, "title": self.concept.title,
                "bridges": {t: [self.stones[sid].public(with_author=True) for sid in self.order[t]] for t in TEAMS},
                "verdicts": list(self.reveal_public.get("verdicts", [])),
                "questions": [{"question_id": q.question_id, "target_stone_id": q.target_stone_id,
                               "card": q.card.value, "text": q.text, "answer": q.answer}
                              for q in self.questions.values()],
            })
        return {"mode": self.mode, "teams": self.teams, "concepts": concepts, "score": dict(self.score_public or {})}
