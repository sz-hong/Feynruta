"""寶藏競速島（2–6 人、各自為戰；specs/race.md）。

一座圓形的小島，每隔幾秒在隨機的位置冒出一個寶箱。走到寶箱旁打開，回答箱子上的題目並選信心 1–3：
- 第一個答對的人拿走寶箱：寶箱分數 + 信心分數（LIGHTS_OK）。
- 答錯依信心扣分（LIGHTS_WRONG，同探險的燈火）並且不能再開這個寶箱；部分正確拿 LIGHTS_PARTIAL，也不能再開。
- 別人先答對：你這題作廢（不加不扣）。
10 分鐘後依分數排名。題目全部是 Server 自動判定的封閉題型（快問、應用、迷霧、因果），不需要 AI。

時間由 clock（秒）決定；Hub 每秒呼叫 tick() 讓寶箱冒出、過期，並在時間到時結束。
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from shared.protocol import ErrorCode, ProtocolError, Step, server_message

from ..packs.schema import Pack
from .base import ALL, BaseGame, Outbound, to_user
from .expedition.game import LIGHTS_OK, LIGHTS_PARTIAL, LIGHTS_WRONG
from .expedition.questions import auto_quiz, chain_steps, grade, make_question
from .scoring import calibration_points

DURATION = 600.0          # 一場 10 分鐘
SPAWN_EVERY = 6.0         # 每 6 秒冒一個寶箱（場上未滿時）
FIRST_CHESTS = 3          # 開場就有的寶箱數
CHEST_LIFE = 60.0         # 沒人打開的寶箱 60 秒後沉回地底
ANSWER_SEC = 30.0         # 打開後 30 秒內要作答
REACH = 3.0               # 離寶箱多近才能打開
RADIUS = 26.0             # 可以走的範圍（島的半徑）
CHEST_RADIUS = 22.0       # 寶箱冒出的範圍
MIN_GAP = 6.0             # 寶箱之間的最小距離
SPEED_MAX = 10.0          # 每秒最多移動的距離（防止瞬移）
MOVE_INTERVAL = 0.05
MAX_PLAYERS = 6
# (等級, 寶箱分數, 機率, 題型)
TIERS = (
    ("wood", 1, 0.6, ("quiz",)),
    ("silver", 2, 0.3, ("scenario", "quiz")),
    ("gold", 3, 0.1, ("fog", "chain", "scenario")),
)


def max_chests(n_players: int) -> int:
    return min(6, 2 + n_players)


def race_points(value: int, level: int, verdict: str) -> int:
    """寶箱的得分：答對＝寶箱分數＋信心分數；部分正確＝LIGHTS_PARTIAL；答錯＝−LIGHTS_WRONG。"""
    if verdict == "ok":
        return value + LIGHTS_OK[level]
    if verdict == "partial":
        return LIGHTS_PARTIAL[level]
    return -LIGHTS_WRONG[level]


@dataclass
class Chest:
    chest_id: str
    x: float
    z: float
    tier: str
    value: int
    qtype: str
    public: dict
    key: dict
    born: float
    openers: dict[str, float] = field(default_factory=dict)    # user -> 打開的時間
    locked: set[str] = field(default_factory=set)              # 答過（或放棄）的人不能再開

    def public_view(self) -> dict:
        return {"chest_id": self.chest_id, "x": round(self.x, 2), "z": round(self.z, 2), "tier": self.tier,
                "value": self.value, "opened_by": sorted(self.openers)}


@dataclass
class Racer:
    user: str
    x: float
    z: float
    heading: float = 0.0
    last_move: float = -1.0
    score: int = 0
    chests: int = 0
    current: Optional[str] = None
    answers: list[dict] = field(default_factory=list)

    def public(self, online: bool) -> dict:
        return {"user": self.user, "x": round(self.x, 2), "z": round(self.z, 2), "heading": round(self.heading, 3),
                "score": self.score, "chests": self.chests, "online": online}


class RaceGame(BaseGame):
    mode = "race"
    ALLOWED = {Step.RACE: {"RACE_MOVE", "RACE_OPEN", "RACE_ANSWER", "RACE_CLOSE"}}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60,
                 clock: Optional[Callable[[], float]] = None, duration: float = DURATION) -> None:
        super().__init__(teams, creator, rng, grace_sec, "manual")
        self.pack = pack
        self.clock = clock or time.monotonic
        self.duration = duration
        self.concept_ids = list(concept_ids) or [c.concept_id for c in pack.concepts]
        self.chapter_of = {c.concept_id: c.chapter_id for c in pack.concepts}
        self.seed = self.rng.randrange(1 << 30)
        n = len(self.humans)
        self.racers: dict[str, Racer] = {}
        for i, u in enumerate(self.humans):
            a = 2 * math.pi * i / max(1, n)
            self.racers[u] = Racer(u, round(4 * math.cos(a), 2), round(4 * math.sin(a), 2), heading=a + math.pi)
        self.chests: dict[str, Chest] = {}
        self._chest_seq = 0
        self._q_seq: dict[tuple[str, str], int] = {}
        self.started_at: Optional[float] = None
        self.last_spawn = 0.0
        self.history: list[dict] = []           # 每個寶箱的結果（重播用）
        self.step = Step.RACE

    # ------------------------------------------------------------------ helpers

    def online(self) -> list[str]:
        return [u for u in self.humans if u in self.active and u not in self.disconnected]

    def recipients(self, outbound: Outbound) -> set[str]:
        a = outbound.audience
        online = set(self.online())
        if a.kind == "all":
            return online
        return {a.key} & online

    def remaining(self) -> float:
        if self.started_at is None:
            return self.duration
        return max(0.0, self.duration - (self.clock() - self.started_at))

    def _racer(self, user: str) -> Racer:
        return self.racers[user]

    def _players_public(self) -> list[dict]:
        return [self.racers[u].public(u in self.active and u not in self.disconnected) for u in self.humans
                if u in self.active]

    def _scores_msg(self) -> Outbound:
        return Outbound(ALL, server_message("RACE_SCORES", {"players": self._players_public()}))

    def _welcome(self, user: str) -> Outbound:
        return Outbound(to_user(user), server_message("RACE_START", {
            "me": user, "seed": self.seed, "radius": RADIUS, "duration": self.duration,
            "remaining": round(self.remaining(), 1), "reach": REACH, "answer_sec": ANSWER_SEC,
            "pack_title": self.pack.title,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title} for cid in self.concept_ids],
            "players": self._players_public(),
            "chests": [c.public_view() for c in self.chests.values()],
            "current": self._open_view(self.racers[user]) if user in self.racers else None,
        }))

    def _open_view(self, r: Racer) -> Optional[dict]:
        c = self.chests.get(r.current or "")
        if c is None or r.user not in c.openers:
            return None
        left = ANSWER_SEC - (self.clock() - c.openers[r.user])
        return {"chest_id": c.chest_id, "tier": c.tier, "value": c.value, "question": c.public,
                "seconds": round(max(0.0, left), 1)}

    # ------------------------------------------------------------------ 出題

    def _qtypes_for(self, cid: str, wanted: tuple[str, ...]) -> list[str]:
        c = self.pack.concept(cid)
        ok = []
        for t in wanted:
            if t == "fog" and not [f for f in c.fog if sum(s.is_error for s in f.sentences) == 1]:
                continue
            if t == "chain" and not chain_steps(c):
                continue
            if t == "scenario" and not c.scenarios:
                continue
            if t == "quiz" and not auto_quiz(c):
                continue
            ok.append(t)
        return ok

    def _question(self, tier: tuple) -> tuple[str, dict, dict]:
        cids = self.concept_ids[:]
        self.rng.shuffle(cids)
        for wanted in (tier[3], ("quiz",)):
            for cid in cids:
                types = self._qtypes_for(cid, wanted)
                if types:
                    qtype = self.rng.choice(types)
                    k = (cid, qtype)
                    n = self._q_seq.get(k, self.rng.randrange(97))
                    self._q_seq[k] = n + 1
                    public, key = make_question(self.pack, qtype, cid, {}, n, self.rng)
                    return qtype, public, key
        raise ValueError("pack has no closed questions")

    def _spot(self) -> tuple[float, float]:
        best, best_d = (0.0, 0.0), -1.0
        for _ in range(30):
            r = CHEST_RADIUS * math.sqrt(self.rng.uniform(0.08, 1.0))
            a = self.rng.uniform(0, 2 * math.pi)
            x, z = r * math.cos(a), r * math.sin(a)
            d = min([math.hypot(x - c.x, z - c.z) for c in self.chests.values()] + [99.0])
            if d >= MIN_GAP:
                return x, z
            if d > best_d:
                best, best_d = (x, z), d
        return best

    def _spawn(self, now: float) -> Outbound:
        roll, tier = self.rng.random(), TIERS[0]
        acc = 0.0
        for t in TIERS:
            acc += t[2]
            if roll < acc:
                tier = t
                break
        qtype, public, key = self._question(tier)
        self._chest_seq += 1
        x, z = self._spot()
        c = Chest(f"k{self._chest_seq}", x, z, tier[0], tier[1], qtype, public, key, now)
        self.chests[c.chest_id] = c
        self.last_spawn = now
        return Outbound(ALL, server_message("RACE_CHEST", {"chest": c.public_view()}))

    # ------------------------------------------------------------------ flow

    def start(self) -> list[Outbound]:
        now = self.clock()
        self.started_at = now
        for r in self.racers.values():
            r.last_move = now
        for _ in range(min(FIRST_CHESTS, max_chests(len(self.humans)))):
            self._spawn(now)         # 開場的寶箱包含在 RACE_START 裡，不另外送 RACE_CHEST
        return [self._welcome(u) for u in self.humans]

    def tick(self) -> list[Outbound]:
        """Hub 每秒呼叫：作答逾時、寶箱過期、冒出新寶箱、時間到結束。"""
        if self.finished or self.started_at is None:
            return []
        now = self.clock()
        out: list[Outbound] = []
        for c in list(self.chests.values()):
            for user, t0 in list(c.openers.items()):
                if now - t0 > ANSWER_SEC + 1.0:          # 給網路延遲一點寬限
                    out += self._drop_opener(c, user, "timeout")
        if self.remaining() <= 0:
            return out + self._end()
        for c in list(self.chests.values()):
            if not c.openers and now - c.born >= CHEST_LIFE:
                del self.chests[c.chest_id]
                self.history.append({"chest_id": c.chest_id, "tier": c.tier, "qtype": c.qtype, "by": None})
                out.append(Outbound(ALL, server_message("RACE_CHEST_GONE", {"chest_id": c.chest_id, "by": None})))
        if len(self.chests) < max_chests(len(self.online())) and now - self.last_spawn >= SPAWN_EVERY:
            out.append(self._spawn(now))
        return out

    def _drop_opener(self, c: Chest, user: str, verdict: str) -> list[Outbound]:
        """這個人不能再答這個寶箱（逾時、放棄、或被搶走）；不加不扣分。"""
        c.openers.pop(user, None)
        r = self.racers.get(user)
        if r is not None and r.current == c.chest_id:
            r.current = None
        if verdict != "taken":
            c.locked.add(user)
        out = [Outbound(to_user(user), server_message("RACE_RESULT", {
            "chest_id": c.chest_id, "verdict": verdict, "points": 0, "score": r.score if r else 0,
            "detail": {}, "correction": c.key.get("correction") if verdict != "closed" else None,
            "source": c.key.get("source", "") if verdict != "closed" else ""}))]
        if c.chest_id in self.chests:
            out.append(Outbound(ALL, server_message("RACE_CHEST", {"chest": c.public_view()})))
        return out

    # ------------------------------------------------------------------ 動作

    def _on_race_move(self, user, pl) -> tuple[dict, list[Outbound]]:
        r = self._racer(user)
        now = self.clock()
        if r.current is not None or now - r.last_move < MOVE_INTERVAL:
            return {}, []
        dt = now - r.last_move
        x, z = pl.x, pl.z
        d = math.hypot(x - r.x, z - r.z)
        limit = SPEED_MAX * min(dt, 1.0) + 1.5
        if d > limit:                                     # 太快：只往那個方向走允許的距離
            x, z = r.x + (x - r.x) * limit / d, r.z + (z - r.z) * limit / d
        rr = math.hypot(x, z)
        if rr > RADIUS:
            x, z = x * RADIUS / rr, z * RADIUS / rr
        r.x, r.z, r.heading, r.last_move = x, z, math.remainder(pl.heading, 2 * math.pi), now
        return {}, [Outbound(ALL, server_message("RACE_POS", {
            "user": user, "x": round(x, 2), "z": round(z, 2), "heading": round(r.heading, 3)}))]

    def _on_race_open(self, user, pl) -> tuple[dict, list[Outbound]]:
        r = self._racer(user)
        c = self.chests.get(pl.chest_id)
        if c is None:
            raise ProtocolError(ErrorCode.WRONG_STEP, "chest gone")
        if r.current is not None:
            raise ProtocolError(ErrorCode.BUSY, "already answering")
        if user in c.locked:
            raise ProtocolError(ErrorCode.LOCKED, "already tried this chest")
        if math.hypot(r.x - c.x, r.z - c.z) > REACH + 0.5:
            raise ProtocolError(ErrorCode.TOO_FAR)
        c.openers[user] = self.clock()
        r.current = c.chest_id
        return self._open_view(r), [Outbound(ALL, server_message("RACE_CHEST", {"chest": c.public_view()}))]

    def _on_race_close(self, user, pl) -> tuple[dict, list[Outbound]]:
        c = self.chests.get(pl.chest_id)
        r = self._racer(user)
        if c is None or user not in c.openers:
            if r.current == pl.chest_id:
                r.current = None
            return {}, []
        return {}, self._drop_opener(c, user, "closed")

    def _on_race_answer(self, user, pl) -> tuple[dict, list[Outbound]]:
        r = self._racer(user)
        c = self.chests.get(pl.chest_id)
        if c is None or user not in c.openers:
            raise ProtocolError(ErrorCode.WRONG_STEP, "chest not open")
        answer = pl.answer.model_dump() if hasattr(pl.answer, "model_dump") else pl.answer
        verdict, detail = grade(c.qtype, c.key, answer)
        level = pl.level
        points = race_points(c.value, level, verdict)
        r.score += points
        r.current = None
        c.openers.pop(user, None)
        key = c.key
        entry = {"chest_id": c.chest_id, "tier": c.tier, "qtype": c.qtype, "concept_id": key.get("concept_id"),
                 "point_id": key.get("point_id"), "prompt": _prompt_text(c), "level": level, "verdict": verdict,
                 "points": points, "correction": key.get("correction"), "source": key.get("source", ""),
                 "calibration": calibration_points(level, verdict == "ok")}
        r.answers.append(entry)
        out: list[Outbound] = []
        result = {"chest_id": c.chest_id, "verdict": verdict, "points": points, "score": r.score, "detail": detail,
                  "correction": key.get("correction"), "source": key.get("source", "")}
        if verdict == "ok":
            r.chests += 1
            del self.chests[c.chest_id]
            self.history.append({"chest_id": c.chest_id, "tier": c.tier, "qtype": c.qtype, "by": user,
                                 "prompt": entry["prompt"], "correction": entry["correction"]})
            out.append(Outbound(to_user(user), server_message("RACE_RESULT", result)))
            out.append(Outbound(ALL, server_message("RACE_CHEST_GONE", {"chest_id": c.chest_id, "by": user,
                                                                          "tier": c.tier, "points": points})))
            for other in list(c.openers):
                out += self._drop_opener(c, other, "taken")
        else:
            c.locked.add(user)
            out.append(Outbound(to_user(user), server_message("RACE_RESULT", result)))
            out.append(Outbound(ALL, server_message("RACE_CHEST", {"chest": c.public_view()})))
        out.append(self._scores_msg())
        return {}, out

    # ------------------------------------------------------------------ 結束

    def leaderboard(self) -> list[dict]:
        rows = []
        for u in self.humans:
            r = self.racers[u]
            n = len(r.answers)
            right = sum(1 for a in r.answers if a["verdict"] == "ok")
            cal = sum(a["calibration"] for a in r.answers) / n if n else 0.0
            rows.append({"user": u, "score": r.score, "chests": r.chests, "answers": n, "correct": right,
                         "calibration": round(cal, 2), "left": u not in self.active})
        rows.sort(key=lambda x: (-x["score"], -x["chests"], -x["correct"], x["user"]))
        rank, prev = 0, None
        for i, row in enumerate(rows, 1):
            if (row["score"], row["chests"], row["correct"]) != prev:
                rank, prev = i, (row["score"], row["chests"], row["correct"])
            row["rank"] = rank
        return rows

    def _end(self) -> list[Outbound]:
        if self.finished:
            return []
        for c in self.chests.values():
            for u in list(c.openers):
                if u in self.racers:
                    self.racers[u].current = None
            c.openers.clear()
        board = self.leaderboard()
        self.finished = True
        self.step = Step.SUMMARY
        self.score_public = {"leaderboard": board}
        for row in board:
            self._xp(row["user"], "race", max(0, row["score"]))
            if row["rank"] == 1 and len(board) > 1 and row["score"] > 0:
                self._xp(row["user"], "race_win", 3)
        out = []
        for u in self.humans:
            r = self.racers[u]
            mistakes = [{k: a[k] for k in ("prompt", "level", "verdict", "correction", "source")}
                        for a in r.answers if a["verdict"] != "ok"]
            out.append(Outbound(to_user(u), server_message("RACE_END", {
                "leaderboard": board, "me": u, "xp": self.final_xp()[u], "mistakes": mistakes[-20:],
                "feedback": self.feedback(r)})))
        return out

    def feedback(self, r: Racer) -> list[str]:
        """說明性回饋（同探險 §9）：信心和結果對不對得上，不評價人。"""
        if not r.answers:
            return ["這一場沒有打開寶箱。下次先走向離你最近的木箱試試看。"]
        lines = []
        bold_wrong = sum(1 for a in r.answers if a["level"] == 3 and a["verdict"] == "wrong")
        shy_right = sum(1 for a in r.answers if a["level"] == 1 and a["verdict"] == "ok")
        right = sum(1 for a in r.answers if a["verdict"] == "ok")
        lines.append(f"你答了 {len(r.answers)} 題，答對 {right} 題，拿到 {r.chests} 個寶箱。")
        if bold_wrong:
            lines.append(f"有 {bold_wrong} 題押了信心 3 卻答錯：下次不確定時押 1–2，扣分比較少。")
        if shy_right >= 2:
            lines.append(f"有 {shy_right} 題押信心 1 但答對了：你其實比自己以為的更懂，可以押高一點。")
        if not bold_wrong and shy_right < 2:
            lines.append("你的信心和結果大致對得上，這樣押分最划算。")
        return lines

    # ------------------------------------------------------------------ presence：不暫停（比賽時間照走）

    def on_disconnect(self, user: str) -> list[Outbound]:
        if self.finished or user not in self.active or user not in self.racers:
            return []
        self.disconnected.add(user)
        out: list[Outbound] = []
        r = self.racers[user]
        c = self.chests.get(r.current or "")
        if c is not None:
            out += self._drop_opener(c, user, "closed")
        return out + [self._scores_msg()]

    def on_reconnect(self, user: str) -> list[Outbound]:
        if user not in self.racers or user not in self.active:
            return []
        self.disconnected.discard(user)
        if self.finished:
            return [o for o in self._final_for(user)]
        return [self._welcome(user), self._scores_msg()]

    def _final_for(self, user: str) -> list[Outbound]:
        board = (self.score_public or {}).get("leaderboard", [])
        return [Outbound(to_user(user), server_message("RACE_END", {
            "leaderboard": board, "me": user, "xp": self.final_xp()[user], "mistakes": [], "feedback": []}))]

    def on_grace_expired(self, user: str) -> list[Outbound]:
        if user not in self.disconnected:
            return []
        return self._remove(user)

    def on_leave(self, user: str) -> list[Outbound]:
        if self.finished or user not in self.active:
            return []
        return self._remove(user)

    def _remove(self, user: str) -> list[Outbound]:
        self.disconnected.discard(user)
        r = self.racers.get(user)
        c = self.chests.get(r.current or "") if r else None
        if c is not None:
            c.openers.pop(user, None)
            r.current = None
        self.active.discard(user)
        if not self.active_humans():
            self.finished = True           # 沒有人了：不計分（score_public 維持 None）
            return []
        return [self._scores_msg()]

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        snap["race"] = {"remaining": round(self.remaining(), 1), "players": self._players_public()}
        return snap

    # ------------------------------------------------------------------ learning

    def learning_report(self) -> dict[str, dict]:
        xp = self.final_xp()
        board = {row["user"]: row for row in self.leaderboard()}
        out = {}
        for u in self.humans:
            r = self.racers[u]
            by_concept: dict[str, list] = {}
            for a in r.answers:      # 押 2–3 卻沒答對：進錯題本（對應到最接近的重點）
                if a["verdict"] != "ok" and a["level"] >= 2 and a.get("concept_id"):
                    by_concept.setdefault(a["concept_id"], []).append({
                        "point_id": a["point_id"], "bet": a["level"], "success": False,
                        "wrong_text": a["prompt"][:120], "correction": a["correction"]})
            concepts = [{"concept_id": cid, "chapter_id": self.chapter_of.get(cid, ""), "points": pts}
                        for cid, pts in by_concept.items()]
            row = board[u]
            out[u] = {"mode": self.mode, "stars": 0, "xp": xp[u], "concepts": concepts,
                      "calibration": [a["calibration"] for a in r.answers], "flags": [],
                      "counts": {"race_chests": r.chests, "race_answers": len(r.answers),
                                 "race_wins": int(row["rank"] == 1 and len(board) > 1 and r.score > 0)},
                      "race": {"rank": row["rank"], "players": len(board), "score": r.score, "chests": r.chests,
                               "answers": len(r.answers), "correct": row["correct"],
                               "feedback": self.feedback(r)}}
        return out

    def replay_data(self) -> dict:
        return {"mode": self.mode, "leaderboard": (self.score_public or {}).get("leaderboard", []),
                "chests": list(self.history)}


def _prompt_text(c: Chest) -> str:
    p = c.public
    if c.qtype == "fog":
        return "找出錯句：" + " ".join(s["text"] for s in p.get("sentences", []))[:160]
    if c.qtype == "chain":
        return p.get("prompt", "排出因果順序")
    return p.get("prompt", "")
