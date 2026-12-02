"""真假大考驗（2–6 人；specs/interfaces.md §7；規則 v8 §5.5、§7.3.1）。設計參考 Fibbage。

每一輪：每人寫一個以假亂真的說法 → 和真正的重點混在一起 → 大家投票找真的 → 公布正確說法與出處。
"""
from __future__ import annotations

import difflib
import random
import unicodedata
from typing import Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound, to_user

DEFAULT_ROUNDS = 3
SIMILAR = 0.8


def _normalize(text: str) -> str:
    """去掉空白、標點與符號（Unicode 類別 Z*、P*、S*）。"""
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "ZPS")


def too_close(fake: str, truth: str) -> bool:
    a, b = _normalize(fake), _normalize(truth)
    if not a or not b:
        return a == b
    return a == b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR


class FibGame(BaseGame):
    mode = "fib"
    ALLOWED = {Step.FIB_WRITE: {"FIB_WRITE"}, Step.FIB_VOTE: {"FIB_VOTE"}}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60, rounds: int = DEFAULT_ROUNDS) -> None:
        super().__init__(teams, creator, (), rng, grace_sec, "manual")
        self.pack = pack
        self.concept_ids = list(concept_ids)
        pool = [(cid, p) for cid in self.concept_ids for p in pack.concept(cid).points]
        self.rng.shuffle(pool)
        self.questions = pool[:rounds]
        self.current = 0
        self.fakes: dict[str, str] = {}                 # 本輪：user -> 假說法
        self.options: list[dict] = []                   # 本輪：{option_id, text, is_truth, authors}
        self.votes: dict[str, str] = {}                 # 本輪：user -> option_id
        self.truth_hits = {u: 0 for u in self.humans}
        self.fooled = {u: 0 for u in self.humans}
        self.history: list[dict] = []
        self.step = Step.FIB_WRITE

    # ------------------------------------------------------------------ helpers

    @property
    def concept_id(self) -> Optional[str]:
        if self.step in (Step.FIB_WRITE, Step.FIB_VOTE) and self.current < len(self.questions):
            return self.questions[self.current][0]
        return None

    def _round_payload(self) -> dict:
        cid, point = self.questions[self.current]
        return {"round": self.current + 1, "total": len(self.questions), "concept_id": cid,
                "point_id": point.point_id, "prompt": f"關於「{point.name}」，哪一個說法是對的？"}

    def _options_for(self, user: str) -> dict:
        return {"round": self.current + 1,
                "options": [{"option_id": o["option_id"], "text": o["text"], "mine": user in o["authors"]}
                            for o in self.options]}

    # ------------------------------------------------------------------ flow

    def start(self) -> list[Outbound]:
        out = [Outbound(ALL, server_message("GAME_START", {
            "mode": self.mode,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title,
                          "point_count": len(self.pack.concept(cid).points)} for cid in self.concept_ids],
            "teams": self.teams,
        }))]
        if not self.questions:
            return out + self._summary()
        return out + self._enter_write()

    def _enter_write(self) -> list[Outbound]:
        self.step = Step.FIB_WRITE
        self.fakes, self.options, self.votes = {}, [], {}
        return [self._step_msg(), Outbound(ALL, server_message("FIB_ROUND", self._round_payload()))]

    def _on_fib_write(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.round != self.current + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current round")
        if user in self.fakes:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        truth = self.questions[self.current][1].content
        text = p.text.strip()
        if too_close(text, truth):
            raise ProtocolError(ErrorCode.TOO_CLOSE, "too close to the real answer")
        self.fakes[user] = text
        return {}, self._maybe_complete()

    def _enter_vote(self) -> list[Outbound]:
        point = self.questions[self.current][1]
        merged: dict[str, list[str]] = {}
        for user, text in self.fakes.items():
            merged.setdefault(text, []).append(user)
        options = [{"text": t, "is_truth": False, "authors": a} for t, a in merged.items()]
        options.append({"text": point.content, "is_truth": True, "authors": []})
        self.rng.shuffle(options)
        for i, o in enumerate(options, 1):
            o["option_id"] = f"o{i}"
        self.options = options
        self.step = Step.FIB_VOTE
        out = [self._step_msg()]
        for user in self.humans:
            out.append(Outbound(to_user(user), server_message("FIB_OPTIONS", self._options_for(user))))
        return out

    def _on_fib_vote(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.round != self.current + 1:
            raise ProtocolError(ErrorCode.WRONG_STEP, "not the current round")
        if user in self.votes:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        option = next((o for o in self.options if o["option_id"] == p.option_id), None)
        if option is None or user in option["authors"]:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown option or your own")
        self.votes[user] = p.option_id
        return {}, self._maybe_complete()

    def _maybe_complete(self) -> list[Outbound]:
        if self.finished or self.paused:
            return []
        waiting = self.active_humans()
        if self.step == Step.FIB_WRITE and all(u in self.fakes for u in waiting):
            return self._enter_vote()
        if self.step == Step.FIB_VOTE and all(u in self.votes for u in waiting):
            return self._reveal()
        return []

    def _force_advance(self) -> list[Outbound]:
        if self.finished:
            return []
        if self.step == Step.FIB_WRITE:
            return self._enter_vote()
        if self.step == Step.FIB_VOTE:
            return self._reveal()
        return []

    def _reveal(self) -> list[Outbound]:
        cid, point = self.questions[self.current]
        by_id = {o["option_id"]: o for o in self.options}
        counts = {o["option_id"]: 0 for o in self.options}
        for voter, oid in self.votes.items():
            counts[oid] += 1
            option = by_id[oid]
            if option["is_truth"]:
                self.truth_hits[voter] += 1
                self._xp(voter, "fib_truth", 2)
            else:
                for author in option["authors"]:
                    if author != voter:
                        self.fooled[author] += 1
                        self._xp(author, "fib_fool", 1)
        truth_id = next(o["option_id"] for o in self.options if o["is_truth"])
        public = [{"option_id": o["option_id"], "text": o["text"], "is_truth": o["is_truth"],
                   "votes": counts[o["option_id"]]} for o in self.options]
        correction = {"name": point.name, "content": point.content, "source": point.source}
        self.history.append({"round": self.current + 1, "point_id": point.point_id,
                             "prompt": self._round_payload()["prompt"], "correction": correction, "options": public})
        out = []
        for user in self.humans:
            mine = {o["option_id"] for o in self.options if user in o["authors"]}
            fooled = sum(1 for voter, oid in self.votes.items() if oid in mine and voter != user)
            points = (2 if self.votes.get(user) == truth_id else 0) + fooled
            out.append(Outbound(to_user(user), server_message("FIB_RESULT", {
                "round": self.current + 1, "truth_option_id": truth_id, "options": public, "correction": correction,
                "my_vote": self.votes.get(user), "fooled": fooled, "points": points})))
        self.current += 1
        if self.current < len(self.questions):
            return out + self._enter_write()
        return out + self._summary()

    def _summary(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        self.finished = True
        self.score_public = {"rounds": len(self.questions)}
        xp = self.final_xp()
        out = [self._step_msg()]
        for user in self.humans:
            out.append(Outbound(to_user(user), server_message("SCORE_REPORT", {
                "xp": xp[user], "rounds": len(self.questions), "truth_hits": self.truth_hits[user],
                "fooled": self.fooled[user]})))
        return out

    # ------------------------------------------------------------------ sync & learning

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        active = not self.finished and self.current < len(self.questions)
        snap["fib_round"] = self._round_payload() if active else None
        snap["fib_options"] = self._options_for(user) if active and self.step == Step.FIB_VOTE else None
        snap["concepts"] = [{"concept_id": cid, "title": self.pack.concept(cid).title} for cid in self.concept_ids]
        return snap

    def learning_report(self) -> dict[str, dict]:
        xp = self.final_xp()
        return {u: {"mode": self.mode, "stars": 0, "xp": xp[u], "concepts": [], "calibration": [], "flags": [],
                    "counts": {"fog_hits": self.truth_hits[u], "fib_fooled": self.fooled[u]},
                    "fib": {"rounds": len(self.questions), "truth_hits": self.truth_hits[u], "fooled": self.fooled[u]}}
                for u in self.humans}

    def replay_data(self) -> dict:
        return {"mode": self.mode, "rounds": list(self.history)}
