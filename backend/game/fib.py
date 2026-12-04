"""真假大考驗＝海盜酒館吹牛大會（1–6 人；specs/interfaces.md §7、§10；規則 v8 §5.5、§7.3.1）。設計參考 Fibbage。

每一輪：每人寫一個以假亂真的說法 → 和真正的重點混在一起 → 大家投票找真的 → 公布正確說法與出處。
人數不足時，空位由 AI 船長補上（v11）：AI 船長也吹牛、也押注，但不寫學習紀錄、不拿經驗值。
"""
from __future__ import annotations

import difflib
import random
import re
import unicodedata
from typing import Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound, to_user

DEFAULT_ROUNDS = 3
SIMILAR = 0.8
BOT_NAMES = ("獨眼傑克", "紅鬍子安妮", "鐵鉤老皮", "鸚鵡莉莉", "醉帆比爾", "海霧阿德")
BOT_TRUTH_RATE = 0.5          # AI 船長押中真話的機率；其餘押在別人的吹牛上（偏向真人寫的）
BLUFF_MAX = 80
# 把重點改成「似是而非」的說法：一次只換一組相反詞（specs/interfaces.md §10.2）
SWAPS = (("越大", "越小"), ("越多", "越少"), ("越高", "越低"), ("越強", "越弱"), ("越快", "越慢"),
         ("越長", "越短"), ("增加", "減少"), ("上升", "下降"), ("升高", "降低"), ("較遠", "較近"),
         ("變長", "變短"), ("變大", "變小"), ("保持不變", "不斷改變"), ("固定", "會改變"), ("相同", "相反"),
         ("吸收", "放出"), ("直射", "斜射"), ("正比", "反比"), ("關係不大", "關係很大"), ("無關", "有關"),
         ("較多", "較少"), ("較高", "較低"), ("較大", "較小"), ("北半球", "南半球"), ("白天", "晚上"))


def _normalize(text: str) -> str:
    """去掉空白、標點與符號（Unicode 類別 Z*、P*、S*）。"""
    return "".join(ch for ch in text if unicodedata.category(ch)[0] not in "ZPS")


def too_close(fake: str, truth: str) -> bool:
    a, b = _normalize(fake), _normalize(truth)
    if not a or not b:
        return a == b
    return a == b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR


def _mutations(truth: str) -> list[str]:
    out = []
    for a, b in SWAPS:
        if a in truth and b not in truth:
            out.append(truth.replace(a, b, 1))
        elif b in truth and a not in truth:
            out.append(truth.replace(b, a, 1))
    m = re.search(r"\d+(?:\.\d+)?", truth)
    if m:
        n = float(m.group())
        alt = n * 2 if n < 10 else n + 10 if n < 60 else n / 2
        txt = f"{alt:g}"
        out.append(truth[:m.start()] + txt + truth[m.end():])
    return out


def _relevance(text: str, point) -> int:
    return len(set(_normalize(text)) & set(_normalize(point.name + point.content)))


def bluff_pool(concept, point, rng: random.Random) -> list[str]:
    """AI 船長的備用吹牛（沒有 AI 或 AI 失敗時）：重點換一組相反詞或數字、這個概念的常見迷思與迷霧錯句。

    依和這個重點的相關程度排序；去掉和真話太像（相同或包含真話）以及彼此重複的。"""
    truth = point.content
    muts = _mutations(truth)
    rng.shuffle(muts)
    others = [m.wrong for m in concept.misconceptions]
    others += [s.text for f in concept.fog for s in f.sentences if s.is_error]
    rng.shuffle(others)
    others.sort(key=lambda t: -_relevance(t, point))
    out: list[str] = []
    for text in muts[:1] + others + muts[1:]:
        text = text.strip()[:BLUFF_MAX]
        a, b = _normalize(text), _normalize(truth)
        if not a or a == b or b in a:
            continue
        if any(too_close(text, o) for o in out):
            continue
        out.append(text)
    return out


class FibGame(BaseGame):
    mode = "fib"
    ALLOWED = {Step.FIB_WRITE: {"FIB_WRITE"}, Step.FIB_VOTE: {"FIB_VOTE"}}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60, rounds: int = DEFAULT_ROUNDS,
                 ai_seats: int = 0, team_size: int = 3) -> None:
        teams = {t: list(teams.get(t, [])) for t in ("A", "B")}
        taken = set(teams["A"] + teams["B"])
        bots = [n for n in BOT_NAMES if n not in taken][:max(0, ai_seats)]
        for name in bots:                               # 空位由 AI 船長補上：先補人少的那張長桌
            side = min(("A", "B"), key=lambda t: (len(teams[t]) >= team_size, len(teams[t])))
            teams[side].append(name)
        super().__init__(teams, creator, rng, grace_sec, "manual")
        self.bots = bots
        self.humans = [u for u in self.members if u not in bots]
        self.xp_items = {u: [] for u in self.humans}
        self.pack = pack
        self.concept_ids = list(concept_ids)
        pool = [(cid, p) for cid in self.concept_ids for p in pack.concept(cid).points]
        self.rng.shuffle(pool)
        self.questions = pool[:rounds]
        self.current = 0
        self.fakes: dict[str, str] = {}                 # 本輪：user -> 假說法
        self.options: list[dict] = []                   # 本輪：{option_id, text, is_truth, authors}
        self.votes: dict[str, str] = {}                 # 本輪：user -> option_id
        self.truth_hits = {u: 0 for u in self.members}
        self.fooled = {u: 0 for u in self.members}
        self._bluff_rid: Optional[str] = None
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
            "bots": self.bots,
        }))]
        if not self.questions:
            return out + self._summary()
        return out + self._enter_write()

    def _enter_write(self) -> list[Outbound]:
        self.step = Step.FIB_WRITE
        self.fakes, self.options, self.votes = {}, [], {}
        if self.bots:
            self._bots_write()
        return [self._step_msg(), Outbound(ALL, server_message("FIB_ROUND", self._round_payload()))]

    # ------------------------------------------------------------------ AI 船長（v11）

    def _bots_write(self) -> None:
        """先用主題包裡的材料替 AI 船長吹牛；有 AI 時再請 AI 依這個重點重寫（結果在投票前回來才採用）。"""
        cid, point = self.questions[self.current]
        concept = self.pack.concept(cid)
        pool = bluff_pool(concept, point, self.rng)
        if pool:
            for i, bot in enumerate(self.bots):
                self.fakes[bot] = pool[i % len(pool)]
        self._bluff_rid = self._request("fib_bluff", {
            "answer_card": {"concept": concept.title,
                            "points": [{"name": p.name, "content": p.content} for p in concept.points]},
            "point": {"name": point.name, "content": point.content},
            "misconceptions": [{"wrong": m.wrong, "correct": m.correct} for m in concept.misconceptions],
            "count": len(self.bots),
        }, {"round": self.current})

    def _apply_ai(self, rid, kind, meta, result):
        if kind != "fib_bluff":
            return None
        if meta.get("round") != self.current or self.step != Step.FIB_WRITE:
            return []                                   # 太晚回來：這一輪已經在押注了，沿用備用吹牛
        truth = self.questions[self.current][1].content
        bluffs: list[str] = []
        for text in result["bluffs"]:
            text = str(text).strip()
            if 1 <= len(text) <= BLUFF_MAX and not too_close(text, truth) and not any(too_close(text, b) for b in bluffs):
                bluffs.append(text)
        if not bluffs:
            return None
        for i, bot in enumerate(self.bots):
            self.fakes[bot] = bluffs[i % len(bluffs)]
        return []

    def _fail(self, request_id):
        self._ai_open.pop(request_id, None)             # AI 船長改用備用吹牛，不用告訴玩家
        return []

    def on_ai_retry(self, request_id, attempt):
        return []

    def _bots_vote(self) -> None:
        for bot in self.bots:
            choices = [o for o in self.options if bot not in o["authors"]]
            truth = next(o for o in choices if o["is_truth"])
            fakes = [o for o in choices if not o["is_truth"]]
            if not fakes or self.rng.random() < BOT_TRUTH_RATE:
                pick = truth
            else:
                weights = [3 if any(a in self.humans for a in o["authors"]) else 1 for o in fakes]
                pick = self.rng.choices(fakes, weights)[0]
            self.votes[bot] = pick["option_id"]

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
        self._bots_vote()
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
        # 心理安全（game-rules §5.5）：不公開哪個真人寫了哪一句、誰押了哪一句；只標出 AI 船長吹的
        public = [{"option_id": o["option_id"], "text": o["text"], "is_truth": o["is_truth"],
                   "votes": counts[o["option_id"]], "ai_authors": [a for a in o["authors"] if a in self.bots]}
                  for o in self.options]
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
            # 排行只列自己和 AI 船長（不公開其他真人的成績，game-rules §5.5）
            ranking = sorted(({"name": u, "bot": u in self.bots, "me": u == user, "truth_hits": self.truth_hits[u],
                               "fooled": self.fooled[u], "points": 2 * self.truth_hits[u] + self.fooled[u]}
                              for u in [user, *self.bots]), key=lambda r: (-r["points"], r["bot"]))
            out.append(Outbound(to_user(user), server_message("SCORE_REPORT", {
                "xp": xp[user], "rounds": len(self.questions), "truth_hits": self.truth_hits[user],
                "fooled": self.fooled[user], "ranking": ranking})))
        return out

    # ------------------------------------------------------------------ sync & learning

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        active = not self.finished and self.current < len(self.questions)
        snap["fib_round"] = self._round_payload() if active else None
        snap["fib_options"] = self._options_for(user) if active and self.step == Step.FIB_VOTE else None
        snap["bots"] = list(self.bots)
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
