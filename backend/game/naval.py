"""海上砲戰（2–6 人、兩隊各一艘船；specs/naval.md）。

兩艘帆船在一片海上對戰。每隊有一位船長開船（可以換人掌舵），每個人（含船長）都是砲手：
- 選「開砲」或「修船」，拿一題，作答並選信心 1–3。
- 開砲答對：砲彈裝填（威力＝信心 1／2／3）；敵船在射程內、在船的側面時自動開火。
- 修船答對：補自己的船 1／1／2。
- 答錯：炸膛，自己的船受 0／1／3 傷害（同探險燈火的 LIGHTS_WRONG，照實選信心最划算）。部分正確或逾時是啞彈。
- 同一隊所有在線的人 5 秒內都開火：齊射，最後一發 +2。
先打沉對方獲勝；8 分鐘到時比剩下的血量比例。題目全部是 Server 自動判定的封閉題型，不需要 AI。

時間由 clock（秒）決定；Hub 每秒呼叫 tick()（作答逾時、自動開火、時間到）。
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
from .expedition.game import LIGHTS_WRONG
from .expedition.questions import auto_quiz, chain_steps, grade, make_question
from .scoring import calibration_points

TEAMS = ("A", "B")
DURATION = 480.0          # 一場最多 8 分鐘
ARENA = 45.0              # 海域半徑
START_GAP = 20.0          # 開場兩艘船各離中心 20（相距 40，超出射程）
SHIP_GAP = 8.0            # 兩艘船最近的距離（不能相撞）
SPEED_MAX = 10.0          # 每秒最多移動的距離（防止瞬移；Client 的船最快約 8）
MOVE_INTERVAL = 0.05
RANGE = 30.0              # 射程
ARC = 40.0                # 側舷射界：與船身垂直方向相差 40° 以內
ANSWER_SEC = 30.0         # 拿到題目後 30 秒內作答
RELOAD = 3.0              # 每次作答後 3 秒才能拿下一題
HP_PER_ENEMY = 10         # 船的血量＝10 × 對方人數
VOLLEY_WINDOW = 5.0       # 齊射：同一隊所有在線的人 5 秒內都開火
VOLLEY_BONUS = 2
MAX_TEAM = 3
SHOT_DAMAGE = {1: 1, 2: 2, 3: 3}
REPAIR = {1: 1, 2: 1, 3: 2}
MISFIRE = LIGHTS_WRONG    # {1: 0, 2: 1, 3: 3}
QTYPES = (("quiz", 0.45), ("scenario", 0.3), ("fog", 0.15), ("chain", 0.1))


def in_arc(x: float, z: float, heading: float, tx: float, tz: float) -> bool:
    """目標是否在船的側舷射界與射程內。船頭方向是 (cos h, −sin h)（同港口的船）。"""
    dx, dz = tx - x, tz - z
    d = math.hypot(dx, dz)
    if d > RANGE or d < 1e-6:
        return False
    cos_t = (math.cos(heading) * dx - math.sin(heading) * dz) / d
    return abs(cos_t) <= math.sin(math.radians(ARC))


@dataclass
class Ship:
    team: str
    x: float
    z: float
    heading: float
    hp: int
    max_hp: int
    captain: Optional[str] = None
    last_move: float = -1.0                 # 上一次廣播的時間
    anchor: Optional[tuple[float, float]] = None     # 速度上限的起點：位置
    anchor_at: float = -1.0                 # 速度上限的起點：時間（每 MOVE_INTERVAL 最多更新一次）
    fired: list[tuple[str, float]] = field(default_factory=list)    # 齊射用：(user, 開火時間)

    def public(self) -> dict:
        return {"team": self.team, "x": round(self.x, 2), "z": round(self.z, 2), "heading": round(self.heading, 3),
                "hp": self.hp, "max_hp": self.max_hp, "captain": self.captain}


@dataclass
class Question:
    qid: str
    action: str           # fire／repair
    qtype: str
    public: dict
    key: dict
    opened: float


@dataclass
class Gunner:
    user: str
    team: str
    current: Optional[Question] = None
    loaded: Optional[int] = None          # 裝填的砲彈威力（信心）
    ready_at: float = 0.0
    damage: int = 0                       # 打到敵船的傷害
    healed: int = 0
    self_damage: int = 0
    shots: int = 0
    answers: list[dict] = field(default_factory=list)
    # AC-SYNC-06d：每一筆已判定作答 (concept_id, point_id, success, 作答時刻)；只給 learning_report 的 lesson_checks
    checks: list[tuple] = field(default_factory=list)
    # W6-4：本人已收到更正與出處的 (concept_id, point_id)（自己的結果或逾時）；之後同重點的作答是看過答案的練習
    shown: set = field(default_factory=set)

    @property
    def score(self) -> int:
        return self.damage + self.healed - self.self_damage


class NavalGame(BaseGame):
    mode = "naval"
    ALLOWED = {Step.NAVAL: {"SEA_STEER", "SEA_HELM", "SEA_DRAW", "SEA_ANSWER", "SEA_CANCEL"}}

    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str,
                 rng: Optional[random.Random] = None, grace_sec: float = 60,
                 clock: Optional[Callable[[], float]] = None, duration: float = DURATION) -> None:
        super().__init__(teams, creator, rng, grace_sec, "manual")
        self.pack = pack
        self.clock = clock or time.monotonic
        self.move_due: dict[str, float] = {}      # 船位已更新、廣播被節流：team → 最晚送出時間
        self.duration = duration
        self.concept_ids = list(concept_ids) or [c.concept_id for c in pack.concepts]
        self.chapter_of = {c.concept_id: c.chapter_id for c in pack.concepts}
        self.seed = self.rng.randrange(1 << 30)
        self.gunners = {u: Gunner(u, t) for t in TEAMS for u in self.teams[t]}
        self.ships: dict[str, Ship] = {}
        for t, z, h in (("A", START_GAP, 0.0), ("B", -START_GAP, math.pi)):
            hp = HP_PER_ENEMY * max(1, len(self.teams[self.opponent(t)]))
            self.ships[t] = Ship(t, 0.0, z, h, hp, hp, captain=(self.teams[t] or [None])[0])
        self._q_seq: dict[tuple[str, str], int] = {}
        self._qid = 0
        self.started_at: Optional[float] = None
        self.winner: Optional[str] = None
        self.reason: Optional[str] = None
        self.log: list[dict] = []              # 每一次開火、修船、炸膛（重播用）
        self.step = Step.NAVAL

    # ------------------------------------------------------------------ helpers

    def online(self) -> list[str]:
        return [u for u in self.humans if u in self.active and u not in self.disconnected]

    def team_online(self, team: str) -> list[str]:
        return [u for u in self.teams[team] if u in self.active and u not in self.disconnected]

    def recipients(self, outbound: Outbound) -> set[str]:
        a = outbound.audience
        online = set(self.online())
        if a.kind == "all":
            return online
        if a.kind == "team":
            return set(self.teams.get(a.key or "", [])) & online
        return {a.key} & online

    def remaining(self) -> float:
        if self.started_at is None:
            return self.duration
        return max(0.0, self.duration - (self.clock() - self.started_at))

    def _status(self, g: Gunner, now: float) -> str:
        if g.current is not None:
            return "answering"
        if g.loaded is not None:
            return "loaded"
        if now < g.ready_at:
            return "reload"
        return "ready"

    def _crew(self, team: str) -> dict:
        now = self.clock()
        crew = []
        for u in self.teams[team]:
            if u not in self.active:
                continue
            g = self.gunners[u]
            crew.append({"user": u, "status": self._status(g, now), "action": g.current.action if g.current else None,
                         "loaded": g.loaded, "online": u not in self.disconnected,
                         "reload": round(max(0.0, g.ready_at - now), 1)})
        return {"team": team, "captain": self.ships[team].captain, "crew": crew}

    def _crew_msg(self, team: str) -> Outbound:
        return Outbound(ALL, server_message("SEA_CREW", self._crew(team)))

    def _hp(self) -> dict:
        return {t: self.ships[t].hp for t in TEAMS}

    def _question_view(self, g: Gunner) -> Optional[dict]:
        q = g.current
        if q is None:
            return None
        left = ANSWER_SEC - (self.clock() - q.opened)
        return {"qid": q.qid, "action": q.action, "question": q.public, "seconds": round(max(0.0, left), 1)}

    def _welcome(self, user: str) -> Outbound:
        g = self.gunners[user]
        return Outbound(to_user(user), server_message("SEA_START", {
            "me": user, "team": g.team, "seed": self.seed, "arena": ARENA, "duration": self.duration,
            "remaining": round(self.remaining(), 1), "range": RANGE, "arc": ARC, "answer_sec": ANSWER_SEC,
            "reload_sec": RELOAD, "pack_title": self.pack.title,
            "concepts": [{"concept_id": cid, "title": self.pack.concept(cid).title} for cid in self.concept_ids],
            "ships": {t: self.ships[t].public() for t in TEAMS},
            "crews": {t: self._crew(t) for t in TEAMS},
            "current": self._question_view(g), "loaded": g.loaded,
        }))

    # ------------------------------------------------------------------ 出題

    def _qtypes_for(self, cid: str) -> list[tuple[str, float]]:
        c = self.pack.concept(cid)
        ok = []
        for t, w in QTYPES:
            if t == "fog" and not [f for f in c.fog if sum(s.is_error for s in f.sentences) == 1]:
                continue
            if t == "chain" and not chain_steps(c):
                continue
            if t == "quiz" and not auto_quiz(c):
                continue
            if t == "scenario" and not c.scenarios:
                continue
            ok.append((t, w))
        return ok

    def _make_question(self) -> tuple[str, dict, dict]:
        cids = self.concept_ids[:]
        self.rng.shuffle(cids)
        for cid in cids:
            types = self._qtypes_for(cid)
            if not types:
                continue
            roll, acc, qtype = self.rng.random() * sum(w for _, w in types), 0.0, types[-1][0]
            for t, w in types:
                acc += w
                if roll < acc:
                    qtype = t
                    break
            k = (cid, qtype)
            n = self._q_seq.get(k, self.rng.randrange(97))
            self._q_seq[k] = n + 1
            public, key = make_question(self.pack, qtype, cid, {}, n, self.rng)
            return qtype, public, key
        raise ValueError("pack has no closed questions")

    # ------------------------------------------------------------------ flow

    def start(self) -> list[Outbound]:
        now = self.clock()
        self.started_at = now
        for s in self.ships.values():
            s.last_move = s.anchor_at = now
            s.anchor = (s.x, s.z)
        return [self._welcome(u) for u in self.humans]

    def tick(self) -> list[Outbound]:
        """Hub 每秒呼叫：作答逾時、自動開火、時間到結束。"""
        if self.finished or self.started_at is None:
            return []
        now = self.clock()
        out: list[Outbound] = []
        for g in self.gunners.values():
            if g.current is not None and now - g.current.opened > ANSWER_SEC + 1.0:     # 給網路延遲一點寬限
                out += self._dud(g, "timeout", now)
        if self.finished:
            return out
        if self.remaining() <= 0:
            return out + self._end_by_time()
        out += self._fire_ready(now)
        return out

    def _dud(self, g: Gunner, verdict: str, now: float) -> list[Outbound]:
        q = g.current
        g.current = None
        if q is not None and verdict != "closed":         # 逾時也送出更正（W6-4：之後同重點不是獨立作答）
            g.shown.add((q.key.get("concept_id"), q.key.get("point_id")))
        g.ready_at = now + RELOAD
        out = [Outbound(to_user(g.user), server_message("SEA_RESULT", {
            "qid": q.qid if q else None, "action": q.action if q else None, "verdict": verdict, "effect": "dud",
            "amount": 0, "detail": {}, "correction": q.key.get("correction") if q and verdict != "closed" else None,
            "source": q.key.get("source", "") if q and verdict != "closed" else "", "hp": self._hp()}))]
        return out + [self._crew_msg(g.team)]

    def _fire_ready(self, now: float) -> list[Outbound]:
        """在射界內的裝填砲彈全部開火（兩艘船都檢查）。"""
        out: list[Outbound] = []
        for t in TEAMS:
            if self.finished:
                break
            ship, enemy = self.ships[t], self.ships[self.opponent(t)]
            loaded = [self.gunners[u] for u in self.teams[t]
                      if u in self.active and self.gunners[u].loaded is not None]
            if not loaded or not in_arc(ship.x, ship.z, ship.heading, enemy.x, enemy.z):
                continue
            for g in loaded:
                out += self._shoot(g, ship, enemy, now)
                if self.finished:
                    break
            if not self.finished:
                out.append(self._crew_msg(t))
        return out

    def _shoot(self, g: Gunner, ship: Ship, enemy: Ship, now: float) -> list[Outbound]:
        level = g.loaded or 1
        g.loaded = None
        g.ready_at = max(g.ready_at, now + RELOAD)
        damage = SHOT_DAMAGE[level]
        ship.fired = [(u, t0) for u, t0 in ship.fired if now - t0 <= VOLLEY_WINDOW and u != g.user]
        ship.fired.append((g.user, now))
        crew = self.team_online(ship.team)
        volley = len(crew) >= 2 and set(crew) <= {u for u, _ in ship.fired}
        if volley:
            damage += VOLLEY_BONUS
            ship.fired = []
        dealt = min(damage, enemy.hp)
        enemy.hp -= dealt
        g.damage += dealt
        g.shots += 1
        self.log.append({"kind": "shot", "team": ship.team, "user": g.user, "amount": dealt, "volley": volley})
        out = [Outbound(ALL, server_message("SEA_EVENT", {
            "kind": "shot", "team": ship.team, "user": g.user, "level": level, "amount": dealt, "volley": volley,
            "hp": self._hp()}))]
        if enemy.hp <= 0:
            out += self._end(ship.team, "sunk")
        return out

    # ------------------------------------------------------------------ 動作

    def _gunner(self, user: str) -> Gunner:
        return self.gunners[user]

    MOVE_TIMER = True                                       # Hub：為節流後待送的船位排計時器（W5k）

    def _on_sea_steer(self, user, pl) -> tuple[dict, list[Outbound]]:
        """船位一律立即套用；MOVE_INTERVAL 只限廣播（間隔內標記待送，間隔到或本人下一個動作之前送最新船位）。
        速度上限從起點（anchor、anchor_at）量起；起點每 MOVE_INTERVAL 最多更新一次，補送船位與換手掌舵都不能提早更新，
        所以間隔內連送幾則、夾雜什麼動作，都只在同一個範圍內，不會累加寬限。"""
        g = self._gunner(user)
        ship = self.ships[g.team]
        now = self.clock()
        if ship.captain != user:
            return {}, []
        dt = now - ship.anchor_at
        ax, az = ship.anchor or (ship.x, ship.z)
        x, z = pl.x, pl.z
        d = math.hypot(x - ax, z - az)
        limit = SPEED_MAX * min(dt, 1.0) + 1.5
        if d > limit:                                     # 太快：只往那個方向走允許的距離
            x, z = ax + (x - ax) * limit / d, az + (z - az) * limit / d
        rr = math.hypot(x, z)
        if rr > ARENA:
            x, z = x * ARENA / rr, z * ARENA / rr
        enemy = self.ships[self.opponent(g.team)]
        if math.hypot(x - enemy.x, z - enemy.z) < SHIP_GAP:     # 不能撞上敵船：留在原地，只轉向
            x, z = ship.x, ship.z
        ship.x, ship.z, ship.heading = x, z, math.remainder(pl.heading, 2 * math.pi)
        if dt >= MOVE_INTERVAL:
            ship.anchor, ship.anchor_at = (x, z), now
        if now - ship.last_move < MOVE_INTERVAL:
            self.move_due.setdefault(ship.team, ship.last_move + MOVE_INTERVAL)
            return {}, self._fire_ready(now)              # 射界用最新船位
        self.move_due.pop(ship.team, None)
        ship.last_move = now
        return {}, [self._ship_msg(ship)] + self._fire_ready(now)

    def _ship_msg(self, ship: Ship) -> Outbound:
        return Outbound(ALL, server_message("SEA_SHIP", {
            "team": ship.team, "x": round(ship.x, 2), "z": round(ship.z, 2), "heading": round(ship.heading, 3)}))

    def move_deadline(self) -> Optional[float]:
        return min(self.move_due.values()) if self.move_due and not self.finished else None

    def flush_moves(self, now: float, team: Optional[str] = None) -> list[Outbound]:
        out = []
        for t in sorted(self.move_due):
            if (team is not None and t != team) or (team is None and self.move_due[t] > now):
                continue
            self.move_due.pop(t)
            if self.finished:
                continue
            ship = self.ships[t]
            ship.last_move = now                              # 只更新廣播時間；速度起點不動
            msg = self._ship_msg(ship).message                # 同一般轉舵：不回送給掌舵的人
            out += [Outbound(to_user(u), msg) for u in self.online() if u != ship.captain]
        return out

    def next_deadline(self) -> Optional[float]:
        return self.move_deadline()

    def on_timer(self, now: float) -> list:
        return self.flush_moves(now)

    def handle(self, user: str, msg_type: str, payload):
        g = self.gunners.get(user)
        team = g.team if g is not None else None
        res = super().handle(user, msg_type, payload)
        if msg_type == "SEA_STEER" or team not in self.move_due:
            return res
        reply, out = res                                  # 本人下一個動作之前先送船位（失敗就留給計時器）
        return reply, self.flush_moves(self.clock(), team) + list(out)

    def _on_sea_helm(self, user, pl) -> tuple[dict, list[Outbound]]:
        g = self._gunner(user)
        ship = self.ships[g.team]
        if pl.take:
            if ship.captain == user:
                return {}, []
            if ship.captain is not None and ship.captain in self.team_online(g.team):
                raise ProtocolError(ErrorCode.BUSY, "someone is at the helm")
            ship.captain = user
            now = self.clock()
            if now - ship.anchor_at >= MOVE_INTERVAL:      # 沒人掌舵的時間不算進速度；間隔內換手不重算
                ship.anchor, ship.anchor_at = (ship.x, ship.z), now
        elif ship.captain == user:
            ship.captain = None
        else:
            return {}, []
        out = [self._crew_msg(g.team)]
        if ship.team in self.move_due:                     # 換手時還有待送的船位：全員都要，包括新船長
            self.move_due.pop(ship.team)
            ship.last_move = self.clock()
            out.insert(0, self._ship_msg(ship))
        return {"captain": ship.captain}, out

    def _on_sea_draw(self, user, pl) -> tuple[dict, list[Outbound]]:
        g = self._gunner(user)
        now = self.clock()
        if g.current is not None:
            raise ProtocolError(ErrorCode.BUSY, "already answering")
        if now < g.ready_at - 0.2:
            raise ProtocolError(ErrorCode.BUSY, "reloading")
        if pl.action == "fire" and g.loaded is not None:
            raise ProtocolError(ErrorCode.BUSY, "cannon already loaded")
        qtype, public, key = self._make_question()
        self._qid += 1
        g.current = Question(f"q{self._qid}", pl.action, qtype, public, key, now)
        return self._question_view(g), [self._crew_msg(g.team)]

    def _on_sea_cancel(self, user, pl) -> tuple[dict, list[Outbound]]:
        g = self._gunner(user)
        if g.current is None or g.current.qid != pl.qid:
            return {}, []
        return {}, self._dud(g, "closed", self.clock())

    def _on_sea_answer(self, user, pl) -> tuple[dict, list[Outbound]]:
        g = self._gunner(user)
        q = g.current
        if q is None or q.qid != pl.qid:
            raise ProtocolError(ErrorCode.WRONG_STEP, "no such question")
        now = self.clock()
        answer = pl.answer.model_dump() if hasattr(pl.answer, "model_dump") else pl.answer
        verdict, detail = grade(q.qtype, q.key, answer)
        level = pl.level
        g.current = None
        g.ready_at = now + RELOAD
        ship = self.ships[g.team]
        effect, amount = "dud", 0
        if verdict == "ok" and q.action == "fire":
            g.loaded = level
            effect, amount = "loaded", SHOT_DAMAGE[level]
        elif verdict == "ok":
            amount = min(REPAIR[level], ship.max_hp - ship.hp)
            ship.hp += amount
            g.healed += amount
            effect = "repaired"
        elif verdict == "wrong":
            amount = min(MISFIRE[level], ship.hp)
            ship.hp -= amount
            g.self_damage += amount
            effect = "misfire"
        key = q.key
        entry = {"qid": q.qid, "action": q.action, "qtype": q.qtype, "concept_id": key.get("concept_id"),
                 "point_id": key.get("point_id"), "prompt": _prompt_text(q), "level": level, "verdict": verdict,
                 "effect": effect, "amount": amount, "correction": key.get("correction"),
                 "source": key.get("source", ""), "calibration": calibration_points(level, verdict == "ok")}
        g.answers.append(entry)
        # W6-4（PM 2026-12-26）：只列本人有效、獨立的作答——ok 或 wrong；部分正確不是答錯也不是答對；
        # 本人已看過這個重點的更正（自己的結果、逾時）之後的作答是練習。隊友的結果只送隊友，不影響本人。
        pt = (key.get("concept_id"), key.get("point_id"))
        if (pt[0] and pt[1] and key.get("origin") != "ai" and verdict in ("ok", "wrong")
                and pt not in g.shown):
            g.checks.append((pt[0], pt[1], verdict == "ok", now))
        g.shown.add(pt)
        out = [Outbound(to_user(user), server_message("SEA_RESULT", {
            "qid": q.qid, "action": q.action, "verdict": verdict, "effect": effect, "amount": amount, "level": level,
            "detail": detail, "correction": key.get("correction"), "source": key.get("source", ""),
            "hp": self._hp()}))]
        if effect in ("repaired", "misfire"):
            self.log.append({"kind": "repair" if effect == "repaired" else "misfire", "team": g.team, "user": user,
                             "amount": amount})
            out.append(Outbound(ALL, server_message("SEA_EVENT", {
                "kind": "repair" if effect == "repaired" else "misfire", "team": g.team, "user": user,
                "level": level, "amount": amount, "volley": False, "hp": self._hp()})))
            if ship.hp <= 0:
                return {}, out + self._end(self.opponent(g.team), "sunk")
        out.append(self._crew_msg(g.team))
        out += self._fire_ready(now)
        return {}, out

    # ------------------------------------------------------------------ 結束

    def leaderboard(self) -> list[dict]:
        rows = []
        for u in self.humans:
            g = self.gunners[u]
            n = len(g.answers)
            right = sum(1 for a in g.answers if a["verdict"] == "ok")
            cal = sum(a["calibration"] for a in g.answers) / n if n else 0.0
            rows.append({"user": u, "team": g.team, "score": g.score, "damage": g.damage, "healed": g.healed,
                         "self_damage": g.self_damage, "shots": g.shots, "answers": n, "correct": right,
                         "calibration": round(cal, 2), "left": u not in self.active})
        rows.sort(key=lambda r: (r["team"], -r["score"], -r["correct"], r["user"]))
        return rows

    def _end_by_time(self) -> list[Outbound]:
        ra, rb = (self.ships[t].hp / self.ships[t].max_hp for t in TEAMS)
        winner = "A" if ra > rb + 1e-9 else "B" if rb > ra + 1e-9 else None
        return self._end(winner, "time")

    def _end(self, winner: Optional[str], reason: str) -> list[Outbound]:
        if self.finished:
            return []
        for g in self.gunners.values():
            g.current = None
            g.loaded = None
        self.winner, self.reason = winner, reason
        board = self.leaderboard()
        self.finished = True
        self.step = Step.SUMMARY
        ships = {t: self.ships[t].public() for t in TEAMS}
        self.score_public = {"winner": winner, "reason": reason, "ships": ships, "leaderboard": board}
        for row in board:
            self._xp(row["user"], "naval", max(0, row["score"]))
            if winner is not None and row["team"] == winner and not row["left"]:
                self._xp(row["user"], "naval_win", 3)
        out = []
        for u in self.humans:
            g = self.gunners[u]
            mistakes = [{k: a[k] for k in ("prompt", "level", "verdict", "correction", "source")}
                        for a in g.answers if a["verdict"] != "ok"]
            out.append(Outbound(to_user(u), server_message("SEA_END", {
                "winner": winner, "reason": reason, "ships": ships, "leaderboard": board, "me": u, "team": g.team,
                "xp": self.final_xp()[u], "mistakes": mistakes[-20:], "feedback": self.feedback(g)})))
        return out

    def feedback(self, g: Gunner) -> list[str]:
        """說明性回饋（同探險 §9）：信心和結果對不對得上，不評價人。"""
        if not g.answers:
            return ["這一場沒有作答。下次先選「開砲」拿一題試試看。"]
        lines = []
        bold_wrong = sum(1 for a in g.answers if a["level"] == 3 and a["verdict"] == "wrong")
        shy_right = sum(1 for a in g.answers if a["level"] == 1 and a["verdict"] == "ok")
        right = sum(1 for a in g.answers if a["verdict"] == "ok")
        lines.append(f"你答了 {len(g.answers)} 題，答對 {right} 題；打到敵船 {g.damage} 點、修船 {g.healed} 點。")
        if bold_wrong:
            lines.append(f"有 {bold_wrong} 題押了信心 3 卻答錯（炸膛）：下次不確定時押 1–2，傷到自己的船比較少。")
        if shy_right >= 2:
            lines.append(f"有 {shy_right} 題押信心 1 但答對了：你其實比自己以為的更懂，可以押高一點，砲彈更重。")
        if not bold_wrong and shy_right < 2:
            lines.append("你的信心和結果大致對得上，這樣押最划算。")
        return lines

    # ------------------------------------------------------------------ presence：不暫停（比賽時間照走）

    def on_disconnect(self, user: str) -> list[Outbound]:
        if self.finished or user not in self.active or user not in self.gunners:
            return []
        self.disconnected.add(user)
        g = self.gunners[user]
        g.current = None
        ship = self.ships[g.team]
        if ship.captain == user:
            ship.captain = None
        return [self._crew_msg(g.team)]

    def on_reconnect(self, user: str) -> list[Outbound]:
        if user not in self.gunners or user not in self.active:
            return []
        self.disconnected.discard(user)
        if self.finished:
            return self._final_for(user)
        return [self._welcome(user), self._crew_msg(self.gunners[user].team)]

    def _final_for(self, user: str) -> list[Outbound]:
        sp = self.score_public or {}
        g = self.gunners[user]
        return [Outbound(to_user(user), server_message("SEA_END", {
            "winner": sp.get("winner"), "reason": sp.get("reason"), "ships": sp.get("ships", {}),
            "leaderboard": sp.get("leaderboard", []), "me": user, "team": g.team, "xp": self.final_xp()[user],
            "mistakes": [], "feedback": []}))]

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
        g = self.gunners.get(user)
        if g is not None:
            g.current = None
            g.loaded = None
        self.active.discard(user)
        if not self.active_humans():
            self.finished = True           # 沒有人了：不計分（score_public 維持 None）
            return []
        team = g.team if g else self.team_of.get(user, "A")
        if self.ships[team].captain == user:
            self.ships[team].captain = None
        if not [u for u in self.teams[team] if u in self.active]:
            return self._end(self.opponent(team), "forfeit")          # 整隊都離開：對方獲勝
        return [self._crew_msg(team)]

    def snapshot_for(self, user: str) -> dict:
        snap = super().snapshot_for(user)
        snap["naval"] = {"remaining": round(self.remaining(), 1), "ships": {t: self.ships[t].public() for t in TEAMS}}
        return snap

    # ------------------------------------------------------------------ learning

    def learning_report(self) -> dict[str, dict]:
        xp = self.final_xp()
        out = {}
        end = self.clock()
        for u in self.humans:
            g = self.gunners[u]
            by_concept: dict[str, list] = {}
            for a in g.answers:      # 押 2–3 卻沒答對：進錯題本（對應到最接近的重點）
                if a["verdict"] != "ok" and a["level"] >= 2 and a.get("concept_id"):
                    by_concept.setdefault(a["concept_id"], []).append({
                        "point_id": a["point_id"], "bet": a["level"], "success": False,
                        "wrong_text": a["prompt"][:120], "correction": a["correction"]})
            concepts = [{"concept_id": cid, "chapter_id": self.chapter_of.get(cid, ""), "points": pts}
                        for cid, pts in by_concept.items()]
            won = int(self.winner is not None and g.team == self.winner and u in self.active)
            right = sum(1 for a in g.answers if a["verdict"] == "ok")
            out[u] = {"mode": self.mode, "stars": 0, "xp": xp[u], "concepts": concepts,
                      "calibration": [a["calibration"] for a in g.answers], "flags": [],
                      "lesson_checks": [{"concept_id": c, "point_id": p, "success": ok, "ago_s": max(0.0, end - t)}
                                        for c, p, ok, t in g.checks],
                      "counts": {"naval_damage": g.damage, "naval_answers": len(g.answers), "naval_wins": won},
                      "naval": {"team": g.team, "winner": self.winner, "reason": self.reason, "won": bool(won),
                                "score": g.score, "damage": g.damage, "healed": g.healed,
                                "self_damage": g.self_damage, "answers": len(g.answers), "correct": right,
                                "feedback": self.feedback(g)}}
        return out

    def replay_data(self) -> dict:
        sp = self.score_public or {}
        return {"mode": self.mode, "winner": sp.get("winner"), "reason": sp.get("reason"),
                "ships": sp.get("ships", {}), "leaderboard": sp.get("leaderboard", []), "events": list(self.log)}


def _prompt_text(q: Question) -> str:
    p = q.public
    if q.qtype == "fog":
        return "找出錯句：" + " ".join(s["text"] for s in p.get("sentences", []))[:160]
    if q.qtype == "chain":
        return p.get("prompt", "排出因果順序")
    return p.get("prompt", "")
