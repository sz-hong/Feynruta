"""每日一橋（單人；specs/interfaces.md §6.6；規則 v8 §6、§7.4）。

題目由 learning.service.daily_items 產生：到期的錯題、到期的概念、不足時補練習題。
每題閉卷寫 1–2 句；有 AI 時由 AI 判定，否則顯示答案卡讓玩家自評。
"""
from __future__ import annotations

import random
from typing import Literal, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound, to_user

POINTS = {"ok": 2, "partial": 1, "wrong": 0}
SQUARES = {"ok": "🟩", "partial": "🟨", "wrong": "🟥"}
RECALL = "verify_repair"


class DailyGame(BaseGame):
    mode = "daily"
    ALLOWED = {Step.DAILY: {"RECALL", "RECALL_MARK"}}

    def __init__(self, pack: Pack, player: str, items: list[dict],
                 judge: Literal["manual", "ai"] = "manual", rng: Optional[random.Random] = None,
                 grace_sec: float = 60) -> None:
        super().__init__({"A": [player], "B": []}, player, (), rng, grace_sec, judge)
        self.pack = pack
        self.player = player
        self.items = [dict(it) for it in items]
        self.by_id = {it["item_id"]: it for it in self.items}
        self.answers: dict[str, str] = {}
        self.pending_check: set[str] = set()
        self.results: dict[str, dict] = {}
        self.step = Step.DAILY

    def _point(self, item: dict):
        return self.pack.concept(item["concept_id"]).point(item["point_id"])

    def start(self) -> list[Outbound]:
        concepts = list(dict.fromkeys(it["concept_id"] for it in self.items))
        out = [Outbound(ALL, server_message("GAME_START", {
            "mode": self.mode,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title,
                          "point_count": len(self.pack.concept(cid).points)} for cid in concepts],
            "teams": self.teams,
        }))]
        if not self.items:
            return out + self._summary()
        out.append(self._step_msg())
        out.append(Outbound(to_user(self.player), server_message("DAILY_ITEMS", {"items": self._public_items()})))
        return out

    def _public_items(self) -> list[dict]:
        return [{"item_id": it["item_id"], "kind": it["kind"], "concept_id": it["concept_id"],
                 "point_id": it["point_id"], "prompt": f"用 1–2 句講清楚「{self._point(it).name}」。"}
                for it in self.items]

    def _check_msg(self, item_id: str) -> Outbound:
        pt = self._point(self.by_id[item_id])
        self.pending_check.add(item_id)
        return Outbound(to_user(self.player), server_message("RECALL_CHECK", {
            "item_id": item_id, "answer": {"name": pt.name, "content": pt.content, "source": pt.source}}))

    def _on_recall(self, user, p) -> tuple[dict, list[Outbound]]:
        item = self.by_id.get(p.item_id)
        if item is None:
            raise ProtocolError(ErrorCode.INVALID_MESSAGE, "unknown item")
        if p.item_id in self.answers:
            raise ProtocolError(ErrorCode.ALREADY_SUBMITTED)
        self.answers[p.item_id] = p.text
        if self.judge == "ai":
            pt = self._point(item)
            self._request(RECALL, {"items": [{
                "key": p.item_id, "concept_id": item["concept_id"], "point_id": item["point_id"], "chain": False,
                "text": p.text, "why_wrong": None, "original": None, "point_content": pt.content}]},
                {"item_id": p.item_id})
            return {}, []
        return {}, [self._check_msg(p.item_id)]

    def _on_recall_mark(self, user, p) -> tuple[dict, list[Outbound]]:
        if p.item_id not in self.pending_check:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no self-check pending for this item")
        self.pending_check.discard(p.item_id)
        return {}, self._result(p.item_id, p.verdict)

    def _result(self, item_id: str, verdict: str) -> list[Outbound]:
        item = self.by_id[item_id]
        points = POINTS[verdict]
        self._xp(self.player, "daily", points)
        payload = {"item_id": item_id, "verdict": verdict,
                   "correction": None if verdict == "ok" else self._point(item).content, "points": points}
        self.results[item_id] = payload
        out = [Outbound(to_user(self.player), server_message("RECALL_RESULT", payload))]
        if len(self.results) == len(self.items):
            out += self._summary()
        return out

    def _apply_ai(self, rid, kind, meta, result):
        item_id = meta["item_id"]
        entry = next(it for it in result["items"] if it.get("key") == item_id)
        verdict = entry.get("verdict")
        verdict = verdict if verdict in ("ok", "partial") else "wrong"
        if item_id in self.results:
            return []
        return self._result(item_id, verdict)

    def _ai_fallback(self, rid, kind, meta):
        item_id = meta.get("item_id")
        if item_id is None or item_id in self.results:
            return []
        return [self._check_msg(item_id)]

    def grid(self) -> str:
        return "".join(SQUARES[self.results[it["item_id"]]["verdict"]] for it in self.items
                       if it["item_id"] in self.results)

    def _force_advance(self) -> list[Outbound]:
        return self._summary() if not self.finished else []

    def _summary(self) -> list[Outbound]:
        self.step = Step.SUMMARY
        self.finished = True
        self.score_public = {"grid": self.grid()}
        return [self._step_msg(), Outbound(to_user(self.player), server_message("SCORE_REPORT", {
            "xp": self.final_xp()[self.player], "grid": self.grid()}))]

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        snap["daily_items"] = self._public_items()
        snap["daily_results"] = dict(self.results)
        return snap

    def learning_report(self) -> dict[str, dict]:
        items = [{"item_id": it["item_id"], "kind": it["kind"], "concept_id": it["concept_id"],
                  "point_id": it["point_id"], "lesson_id": it.get("lesson_id"),
                  "verdict": self.results.get(it["item_id"], {}).get("verdict")} for it in self.items]
        ok = sum(1 for it in items if it["verdict"] == "ok")
        return {self.player: {"mode": self.mode, "stars": 0, "xp": self.final_xp()[self.player], "concepts": [],
                              "calibration": [], "flags": [], "counts": {"recall_ok": ok},
                              "daily": {"items": items, "grid": self.grid()}}}

    def replay_data(self) -> dict:
        return {"mode": self.mode, "items": [{**it, "prompt": p["prompt"], "answer": self.answers.get(it["item_id"]),
                                              "result": self.results.get(it["item_id"])}
                                             for it, p in zip(self.items, self._public_items())]}
