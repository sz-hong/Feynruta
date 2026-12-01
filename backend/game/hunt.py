"""抓冒牌句（單人；specs/interfaces.md §6.5；規則 v8 §5、§7.3）。

每一輪是一段迷霧講法，玩家找出冒牌的錯句並說明原因；每輪立即揭曉。
"""
from __future__ import annotations

import random
from typing import Literal, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import FogSegment, Pack
from .base import ALL, BaseGame, Outbound, to_user

MAX_ROUNDS = 5


class HuntGame(BaseGame):
    mode = "hunt"
    ALLOWED = {Step.HUNT: {"HUNT"}}

    def __init__(self, pack: Pack, concept_ids: list[str], player: str,
                 difficulty: Literal["easy", "normal", "hard"] = "normal",
                 rng: Optional[random.Random] = None, grace_sec: float = 60) -> None:
        super().__init__({"A": [player], "B": []}, player, (), rng, grace_sec, "manual")
        self.pack = pack
        self.player = player
        self.difficulty = difficulty
        self.concept_ids = list(concept_ids)
        pool: list[tuple[str, FogSegment]] = []
        for cid in self.concept_ids:
            c = pack.concept(cid)
            novice = [f for f in c.fog if f.stage == "novice"]
            expert = [f for f in c.fog if f.stage == "expert"]
            chosen = (expert or novice) if difficulty == "hard" else (novice or c.fog)
            pool += [(cid, f) for f in chosen]
        self.rng.shuffle(pool)
        self.rounds = pool[:MAX_ROUNDS]
        self.current = 0               # 目前輪次的索引（0 起）
        self.results: list[dict] = []
        self.hits = 0
        self.step = Step.HUNT

    @property
    def concept_id(self) -> Optional[str]:
        if self.step == Step.HUNT and self.current < len(self.rounds):
            return self.rounds[self.current][0]
        return None

    def start(self) -> list[Outbound]:
        out = [Outbound(ALL, server_message("GAME_START", {
            "mode": self.mode,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title,
                          "point_count": len(self.pack.concept(cid).points)} for cid in self.concept_ids],
            "teams": self.teams,
        }))]
        if not self.rounds:
            return out + self._summary()
        out.append(self._step_msg())
        return out + [self._round_msg()]

    def _round_msg(self) -> Outbound:
        cid, seg = self.rounds[self.current]
        error = next((s.id for s in seg.sentences if s.is_error), None)
        return Outbound(to_user(self.player), server_message("HUNT_ROUND", {
            "round": self.current + 1, "total": len(self.rounds), "concept_id": cid,
            "difficulty": self.difficulty,
            "sentences": [{"sentence_id": s.id, "text": s.text} for s in seg.sentences],
            "marked_sentence_id": error if self.difficulty == "easy" else None,
            "reason_choices": [] if self.difficulty == "hard" else list(seg.reason_choices),
        }))

    def _on_hunt(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.round != self.current + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current round")
        cid, seg = self.rounds[self.current]
        ids = {s.id for s in seg.sentences}
        picked = list(dict.fromkeys(p.sentence_ids))
        if any(sid not in ids for sid in picked):
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown sentence")
        if self.difficulty == "normal" and len(picked) > 1:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "pick at most one sentence")
        errors = [s.id for s in seg.sentences if s.is_error]
        reason = p.reason
        choice_ok = reason is not None and reason.choice is not None and reason.choice == seg.correct_choice
        text_ok = reason is not None and bool((reason.text or "").strip())
        points, hits = 0, 0
        if self.difficulty == "easy":
            if choice_ok:
                points, hits = 2, 1
        elif self.difficulty == "normal":
            if picked:
                if picked[0] in errors:
                    points += 1
                    if choice_ok or text_ok:
                        points += 1
                        hits = 1
                else:
                    points -= 1
        else:
            for sid in picked:
                if sid in errors:
                    points += 2
                    hits += 1
                else:
                    points -= 1
            if not picked and not errors:
                points += 1
        self.hits += hits
        self._xp(self.player, "hunt", points)
        concept = self.pack.concept(cid)
        corrections = []
        for s in seg.sentences:
            if s.is_error:
                m = next((m for m in concept.misconceptions if m.id == s.misconception), None)
                corrections.append({"sentence_id": s.id, "correct": m.correct if m else None})
        payload = {"round": self.current + 1, "error_sentence_ids": errors, "corrections": corrections,
                   "correct_choice": seg.correct_choice, "points": points}
        self.results.append({"round": self.current + 1, "concept_id": cid,
                             "sentences": [{"sentence_id": s.id, "text": s.text, "is_error": s.is_error}
                                           for s in seg.sentences],
                             "picked": picked, "points": points})
        out = [Outbound(to_user(self.player), server_message("HUNT_RESULT", payload))]
        self.current += 1
        if self.current >= len(self.rounds):
            out += self._summary()
        else:
            out.append(self._round_msg())
        return payload, out

    def _force_advance(self) -> list[Outbound]:
        return self._summary() if not self.finished else []

    def _summary(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        self.finished = True
        xp = self.final_xp()[self.player]
        self.score_public = {"rounds": len(self.rounds), "hits": self.hits}
        return [self._step_msg(), Outbound(to_user(self.player), server_message("SCORE_REPORT", {
            "xp": xp, "rounds": len(self.rounds), "hits": self.hits}))]

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        snap["hunt_round"] = self._round_msg().message["payload"] if not self.finished and self.rounds else None
        snap["hunt_results"] = {r["round"]: r for r in self.results}
        return snap

    def learning_report(self) -> dict[str, dict]:
        return {self.player: {"mode": self.mode, "stars": 0, "xp": self.final_xp()[self.player], "concepts": [],
                              "calibration": [], "flags": [], "counts": {"fog_hits": self.hits},
                              "hunt": {"difficulty": self.difficulty, "rounds": len(self.rounds), "hits": self.hits}}}

    def replay_data(self) -> dict:
        return {"mode": self.mode, "rounds": list(self.results)}
