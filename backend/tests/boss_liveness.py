"""W5t：關主戰的活性（liveness）隨機狀態機測試的共用驅動（真的 Hub、假連線、注入時鐘；SPEC-EXP-SYNC §9.4）。

一個 seed 一場：1–4 人、隨機的合法與不合法動作，加上故障（同內容重送、改內容重送、錯回合、斷線重連、
重新登入踢掉、選前重連、離開、截止那一刻的選擇、儲存失敗與提交後通知遺失），旗標 boss_explain_modes 必開，
boss_phases、fog_followups 與「每回合都講」隨 seed。每一步之後檢查：

- I1 有進展：戰鬥進行中，等待名單不空；名單上每個人不是「Server 有截止時間會處理他」（多人房的選方式倒數、
  離線寬限），就是「連線中、而且有一個會被接受、會讓他離開等待名單的動作」。已到期的截止時間不會懸著
  （除非在儲存重試的退避中，且退避本身排了計時器）。
- I2 有上限：任何時候所有人都離線，戰鬥在 grace_sec（加儲存重試退避）內結束；所有人都照最少的合法動作走
  （選方式回合按跳過、其他回合作答），戰鬥在 BOSS_MAX_ROUNDS 回合內結束。
- I3 沒有人被關在外面：等待名單上連線中的人送出「最少的合法動作」，Server 不會拒絕後還讓他留在名單上、又沒有
  會處理他的截止時間。
- I4（W6-2，SPEC-EXP-SYNC §9.4.1，取代 W5u）：離線的參戰者留在戰鬥裡直到寬限期滿（任何題型）；每回合全隊多等的
  時間不超過 `boss_offline_wait_s`；只剩離線者在等、有人在線時，額度一定在扣、而且排了截止時間；全員離線時不推進；
  每人每回合最多一筆未作答，離線未答只記 disconnected；勝利時參戰者（不含自己離開的人）各記一次關主。
"""
from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from backend.game.expedition import coop as coop_mod
from backend.game.expedition import game as game_mod
from backend.game.expedition.coop import BOSS_MAX_ROUNDS
from backend.packs.schema import Compose
from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / "content" / "packs"
PACK = "jh-science-seasons"
BOSS = "z0-boss"
NAMES = ("amy", "ben", "cat", "dan")
_TEST_PACK = json.loads((ROOT / "content/packs/test/compose-test.json").read_text(encoding="utf-8"))
COMPOSE = Compose.model_validate(_TEST_PACK["concepts"][0]["points"][0]["compose"])


class Violation(AssertionError):
    pass


class _FailingAI:
    """每次都失敗。fatal：照 AI 後端的約定拋 FatalAIError（AIRunner 改走備案）；crash：拋約定以外的例外
    （後端的 bug，例如解析輸出時的 KeyError）。兩種都必須讓等判定的人拿到備案判定，不能一直等。"""

    def __init__(self, crash: bool) -> None:
        self.crash = crash

    async def call(self, kind: str, data: dict, timeout: float = 0) -> dict:
        if self.crash:
            raise KeyError("parsed_output")
        from backend.ai.client import FatalAIError
        raise FatalAIError("injected")


@dataclass
class Run:
    seed: int
    n: int
    log: list = field(default_factory=list)
    covered: set = field(default_factory=set)
    steps: int = 0


def _answer(cur: dict, correct: bool):
    """本人目前題目的答案（對或錯）。"""
    if cur.get("boss_mode") == "compose":
        a = cur["compose_answers"][0]
        return list(a) if correct else list(reversed(a))
    key, qt = cur["key"], cur["qtype"]
    if qt in ("quiz", "scenario"):
        return key["answer"] if correct else (key["answer"] + 1) % 2
    if qt == "fog":
        return {"sentence_id": key["error_id"], "choice": key["correct_choice"]} if correct else \
            {"sentence_id": "nope", "choice": None}
    if qt == "chain":
        return key["order"] if correct else list(reversed(key["order"]))
    return key["answer_card"]["content"] if correct else "不知道"


class BossFuzz:
    def __init__(self, tmp_path: Path, seed: int, monkeypatch) -> None:
        self.rng = random.Random(seed)
        self.tmp, self.mp = tmp_path, monkeypatch
        self.run = Run(seed, self.rng.randint(1, 4))
        self.cfg = dict(grace_sec=self.rng.choice([10, 60]), boss_mode_timeout_s=self.rng.choice([3, 30]),
                        boss_mode_ready_grace_s=self.rng.choice([1, 5]), storage_retry_s=1, storage_retry_max=3,
                        boss_invite_timeout_s=30)
        self.flags = dict(boss_explain_modes=True, boss_phases=self.rng.random() < 0.5,
                          fog_followups=self.rng.random() < 0.5)
        self.all_talk = self.rng.random() < 0.4
        self.ai = self.rng.choice(["off", "off", "ok", "fatal", "crash"])   # 自由講解的判定：沒有 AI、立即回、失敗、後端 bug
        self.connected: set[str] = set()
        self.talk_rounds: set[int] = set()                         # 有選方式的回合（「講」）
        self.last: dict[str, tuple] = {}
        self.kept: dict[str, int] = {}                             # W5u：已定了才離線、留在戰鬥裡的人 → 那一回合

    # ------------------------------------------------------------------ 開場
    async def setup(self) -> None:
        from backend import main
        seed = self.run.seed
        self.mp.setattr(game_mod, "new_seed", lambda rng=None: 1000 + seed % 7)
        if self.all_talk:
            self.mp.setattr(coop_mod, "boss_round_type",
                            lambda pack, cids, r, last, rng, exclude=None: (cids[0], "talk"))
        self.clock = FakeClock()
        backend = None
        if self.ai == "ok":
            from backend.ai.fake import FakeAI
            backend = FakeAI()
        elif self.ai in ("fatal", "crash"):
            backend = _FailingAI(crash=self.ai == "crash")
        self.hub = main.Hub(settings(self.tmp, PACKS, exp_ai_enabled=True, **self.cfg, **self.flags),
                            mono_clock=self.clock, sleep_until=self.clock.sleep_until, ai_backend=backend)
        await self.hub.db.init()
        self.h = Harness(self.hub, self.clock)
        for c in self.hub.packs[PACK].concepts:
            for pt in c.points:
                object.__setattr__(pt, "compose", COMPOSE)
        self.users = list(NAMES[:self.run.n])
        for u in self.users:
            await self.h.connect(u)
            self.connected.add(u)
        r = await self.h.send(self.users[0], "CREATE_ROOM", {"mode": "expedition", "pack_id": PACK, "team_size": 4,
                                                             "exp_ai_v1": True})
        assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 1, r
        for u in self.users[1:]:
            j = await self.h.send(u, "JOIN_ROOM", {"code": r["payload"]["code"], "team": "A", "exp_ai_v1": True})
            assert j["type"] == "RESULT", j
        self.room = self.h.room(self.users[0])
        self.g = self.room.game
        self.g.rng = random.Random(seed)
        zone0 = [e.encounter_id for e in self.g.world.zone_encounters(0) if e.kind not in ("boss", "scholar")][:3]
        enc = self.g.world.encounters[BOSS]
        for u in self.users:
            p = self.g.players[u]
            p.done |= set(zone0)
            p.x, p.z = enc.x, enc.z + 1
        for u in self.users:
            r = await self.h.send(u, "EXP_INTERACT", {"encounter_id": BOSS})
            assert r["type"] == "RESULT", (u, r)
        await self.settle()
        assert BOSS in self.g.battles, "battle did not start"
        self.battle = self.g.battles[BOSS]
        self.run.covered.add(f"players:{self.run.n}")
        self.run.covered.add(f"ai:{self.ai}")

    async def close(self) -> None:
        await self.hub.shutdown()

    async def settle(self) -> None:
        await self.clock.advance(0)
        for _ in range(20):                                       # AI 背景任務（真的 asyncio，不看時鐘）
            if not any(not t.done() for t in self.hub.ai_tasks):
                break
            await asyncio.sleep(0)
        await self.clock.advance(0)

    # ------------------------------------------------------------------ 觀察
    @property
    def active(self) -> bool:
        b = self.battle
        return not b["over"] and self.g.battles.get(BOSS) is b

    def waiting(self) -> list[str]:
        return self.g._boss_waiting(self.battle)

    def mode_of(self, u: str) -> Optional[dict]:
        return (self.battle.get("modes") or {}).get(u)

    def deadline_of(self, u: str) -> Optional[float]:
        m = self.mode_of(u)
        return self.g._boss_deadline(self.battle, m) if m is not None else None

    def note(self, *ev) -> None:
        self.run.log.append((round(self.clock() - 1000.0, 3), *ev))

    def fail(self, msg: str) -> None:
        b = self.battle
        state = {"ai": self.ai, "flags": self.flags, "all_talk": self.all_talk, "round": b["round"], "alive": list(b["alive"]), "answered": sorted(b["answered"]),
                 "modes": {u: {k: m[k] for k in ("state", "sent_at", "ready_at")} for u, m in (b.get("modes") or {}).items()},
                 "disconnected": sorted(self.g.disconnected), "connected": sorted(self.hub.connections),
                 "grace": dict(self.hub.grace_deadline), "now": self.clock(),
                 "room_deadline": self.hub._room_deadline(self.room)}
        raise Violation(f"seed {self.run.seed}: {msg}\nstate={state}\nlast events={self.run.log[-25:]}")

    # ------------------------------------------------------------------ 不變式
    def check(self) -> None:
        for u in self.g.players:                                  # 連線狀態一致：連線中的人不算離線，離線的人有寬限
            if u in self.hub.connections and u in self.g.disconnected:
                self.fail(f"I1: {u} is connected but the game counts them offline")
            if u in self.g.disconnected and u not in self.hub.grace_deadline:
                self.fail(f"I1: {u} is offline without a grace deadline")
        if hasattr(self.g, "boss_dirty_missed"):                  # W6-P1：明確標記沒有漏掉任何改變（含 static 快取）
            _ = self.g.boss_dirty                                 # 讀一次（同 Hub）：標記過的才算指紋
            missed = self.g.boss_dirty_missed()
            if missed:
                self.fail(f"I5: boss state changed without a mark: {missed}")
            self.run.covered.add("w6p1:marks")
        self.check_w5u()
        if not self.active:
            if BOSS in self.g.battles and self.g.battles[BOSS] is self.battle:
                self.fail("battle over but still registered")
            for u, p in self.g.players.items():
                if p.current and p.current.get("battle") is self.battle:
                    self.fail(f"{u} still points at the ended battle")
            return
        b, now = self.battle, self.clock()
        if b.get("modes"):
            self.talk_rounds.add(b["round"])
        w = self.waiting()
        if not w and (b["answered"] or any(not self.g._boss_is_offline(u, b) for u in b["alive"])):
            self.fail("I1: active battle with nobody to wait for")      # 唯一例外：沒有人答過、在場的人全離線（held，W6-2）
        if not w:
            self.run.covered.add("w6:held")
        if b.get("out"):
            self.run.covered.add("w6:sitting_out")
        rt = self.hub._timer(self.room)
        rd = self.hub._room_deadline(self.room)
        if rd is not None and not rt.busy and self.hub.room_timer_task(self.room) is None:
            self.fail(f"I1: room deadline {rd} without a timer task")
        if rd is not None and rd <= now and (rt.retry_at is None or rt.retry_at <= now) and rt.idle_at is None:
            self.fail(f"I1: deadline {rd} is due at {now} and was not processed")
        for u in w:
            p = self.g.players.get(u)
            if p is None or not p.current or p.current.get("battle") is not b:
                self.fail(f"I3: {u} is waited for but not in the battle")
            m = self.mode_of(u)
            dl = self.deadline_of(u)
            if u in self.g.disconnected:
                if u not in self.hub.grace_deadline and dl is None:
                    self.fail(f"I1: {u} offline with neither grace nor a mode deadline")
                self.run.covered.add("wait:offline:" + (m["state"] if m else "question"))
                continue
            if u not in self.hub.connections:
                self.fail(f"I1: {u} online in the game but has no connection")
            if m is not None and m["state"] == "offered":
                if dl is not None and dl <= now and (rt.retry_at is None or rt.retry_at <= now):
                    self.fail(f"I1: {u}'s mode deadline {dl} passed at {now} without a timeout")
                self.run.covered.add("wait:offered:" + ("timed" if dl is not None else "solo"))
                continue
            cur = p.current
            if cur.get("question") is None:
                self.fail(f"I3: {u} is waited for with no question and no mode offer")
            if cur.get("awaiting"):
                if getattr(self.room, "_boss_retry_at", None) is not None:
                    self.run.covered.add("w6:ai_held")       # §9.6：寫入失敗，AI 請求等重試成功才送出
                elif not any(not t.done() for t in self.hub.ai_tasks):
                    self.fail(f"I1: {u} awaits an AI verdict but no AI task is running")
                self.run.covered.add("wait:ai")
                continue
            self.run.covered.add("wait:answer:" + (m["state"] if m else cur.get("qtype", "?")))

    def check_w5u(self) -> None:
        """I4（W6-2）：見檔頭。"""
        b = self.battle
        log = [(r["user"], r["round"]) for r in b.get("unanswered_log", [])]
        if len(log) != len(set(log)):
            self.fail(f"I4: an unanswered row recorded twice: {log}")
        if not self.active:
            if b["over"] and BOSS in self.g.opened:
                for u in b["members"]:
                    p = self.g.players.get(u)
                    if p is not None and (BOSS in p.bosses) != (u not in b["left"]):
                        self.fail(f"I4: win: {u} boss record {BOSS in p.bosses}, left={u in b['left']}")
                self.run.covered.add("w5u:won")
            return
        wait = float(self.g.lab_cfg.get("boss_offline_wait_s", 10))
        if not (-1e-9 <= b.get("wait_left", wait) <= wait + 1e-9):
            self.fail(f"I4: offline budget out of range: {b.get('wait_left')}")
        w = self.waiting()
        online = [u for u in b["alive"] if u not in self.g.disconnected]
        should = bool(w) and all(u in self.g.disconnected for u in w) and bool(online) and b.get("wait_left", 0) > 0
        if should and b.get("wait_since") is None:
            self.fail("I4: only offline players are waited for, someone is online, and the budget is not running")
        if not should and b.get("wait_since") is not None:
            self.fail("I4: the budget is running but the team is not waiting only for offline players")
        if b.get("wait_since") is not None:
            self.run.covered.add("w6:budget_running")
            dl = b["wait_since"] + b["wait_left"]
            rd = self.hub._room_deadline(self.room)
            if rd is None or rd > dl + 1e-9:
                self.fail(f"I4: budget deadline {dl} not scheduled (room deadline {rd})")
        for u in b["alive"]:
            if u in self.g.disconnected:
                self.run.covered.add("w6:offline_in_battle")
        for r in b.get("unanswered_log", []):
            if r["reason"] == "disconnected":
                self.run.covered.add("w6:unanswered_disconnected")

    def after_drop(self, u: str, before: Optional[tuple]) -> None:
        """斷線（含被踢）之後：還在寬限內，一定還在戰鬥裡（W6-2，任何題型）。"""
        if before is None or not self.active or u not in self.g.disconnected:
            return
        b = self.battle
        if u not in b["alive"] or (self.g.players[u].current or {}).get("battle") is not b:
            self.fail(f"I4: {u} left the battle on disconnect")
        self.run.covered.add("w6:kept_on_disconnect")

    def before_drop(self, u: str) -> Optional[tuple]:
        b = self.battle
        if not self.active or u not in b["alive"]:
            return None
        return u in b["answered"], u in (b.get("modes") or {}), b["round"]

    # ------------------------------------------------------------------ 動作
    async def send(self, u: str, t: str, payload: dict) -> dict:
        self.last[u] = (t, payload)
        r = await self.h.send(u, t, payload)
        self.note(u, t, payload.get("mode") or ("ans" if t == "EXP_ANSWER" else ""), r["type"],
                  r["payload"].get("code") if r["type"] == "ERROR" else "")
        return r

    def storage_retry(self, r: dict) -> bool:
        """W6-1（SYNC §9.6）：關主戰的寫入失敗 → STORAGE_RETRY，房間計時器會在 storage_retry_s 後重試（不是卡住）。"""
        if r["type"] != "ERROR" or r["payload"].get("code") != "STORAGE_RETRY":
            return False
        if getattr(self.room, "_boss_retry_at", None) is None:
            self.fail("I3: STORAGE_RETRY on a boss action with no retry scheduled")
        self.run.covered.add("w6:storage_retry")
        return True

    async def minimal(self, u: str, valid_mix: bool) -> None:
        """等待名單上連線中的人：一個會被接受、會讓他離開名單的動作（I3）。"""
        b, p = self.battle, self.g.players[u]
        rnd = b["round"] + 1
        m = self.mode_of(u)
        before = (b["round"], u in b["answered"])
        if m is not None and m["state"] == "offered":
            choice = self.rng.choice(["skip", "free", "compose", "ready"]) if valid_mix else "skip"
            r = await self.send(u, "EXP_BOSS_MODE", {"encounter_id": BOSS, "round": rnd, "mode": choice})
            self.run.covered.add(f"act:mode:{choice}:{r['type']}")
            if r["type"] == "ERROR":
                dl = self.deadline_of(u)
                if self.storage_retry(r):
                    return
                if not (dl is not None and self.clock() >= dl):      # 截止那一刻之後才到：計時器會記逾時
                    self.fail(f"I3: {u}'s {choice} was refused ({r['payload']}) with no deadline to settle it")
                self.run.covered.add("edge:choice_at_deadline")
            if choice in ("ready", "free", "compose") or r["type"] == "ERROR":
                return
        cur = p.current
        if cur is None or cur.get("battle") is not b or cur.get("question") is None or cur.get("awaiting"):
            return
        correct = self.rng.random() < 0.5 if valid_mix else False
        r = await self.send(u, "EXP_ANSWER", {"encounter_id": BOSS, "level": self.rng.randint(1, 3),
                                             "answer": _answer(cur, correct)})
        self.run.covered.add(f"act:answer:{cur.get('qtype')}:{r['type']}")
        if r["type"] == "ERROR" and self.active and before == (b["round"], u in b["answered"]) \
                and u in self.waiting() and not self.storage_retry(r):
            self.fail(f"I3: {u}'s answer was refused ({r['payload']}) and {u} is still waited for")

    async def invalid(self, u: str) -> None:
        b = self.battle
        rnd = b["round"] + 1
        kind = self.rng.choice(["wrong_round", "garbage", "dup_same", "dup_changed", "answer_first", "mode_bad"])
        self.run.covered.add(f"fault:{kind}")
        if kind == "wrong_round":
            await self.send(u, "EXP_BOSS_MODE", {"encounter_id": BOSS, "round": rnd + self.rng.choice([-1, 1, 5]),
                                                 "mode": "free"})
        elif kind == "garbage":
            await self.send(u, "EXP_ANSWER", {"encounter_id": BOSS, "level": 2, "answer": {"x": [1, 2]}})
        elif kind == "dup_same" and u in self.last:
            await self.send(u, *self.last[u])
        elif kind == "dup_changed" and u in self.last:
            t, pl = self.last[u]
            pl = dict(pl)
            if t == "EXP_BOSS_MODE":
                pl["mode"] = self.rng.choice(["free", "compose", "skip"])
            else:
                pl["level"] = 1 + (pl.get("level", 1) % 3)
            await self.send(u, t, pl)
        elif kind == "answer_first":
            await self.send(u, "EXP_ANSWER", {"encounter_id": BOSS, "level": 2, "answer": "不知道"})
        else:
            await self.send(u, "EXP_BOSS_MODE", {"encounter_id": "z1-boss", "round": rnd, "mode": "skip"})

    async def disconnect(self, u: str) -> None:
        before = self.before_drop(u)
        await self.h.disconnect(u)
        self.after_drop(u, before)
        self.connected.discard(u)
        self.note(u, "disconnect")
        self.run.covered.add("fault:disconnect" + (":in_round" if self.active and u in self.waiting() else ""))

    async def reconnect(self, u: str) -> None:
        await self.h.connect(u)
        self.connected.add(u)
        self.note(u, "reconnect")
        self.run.covered.add("fault:reconnect" + (":" + self.mode_of(u)["state"] if self.active and self.mode_of(u) else ""))
        if self.rng.random() < 0.3 and u in self.g.players:       # 重新宣告能力（resync）
            await self.send(u, "JOIN_ROOM", {"code": self.room.code, "team": "A", "exp_ai_v1": True})

    async def racy_reconnect(self, u: str) -> None:
        """舊連線的關閉與新連線的 AUTH 交錯（兩種先後）：Server 不能把連線中的人當成離線（或反過來）。"""
        old = self.h.conns[u]
        first_close = self.rng.random() < 0.5
        t = asyncio.ensure_future(self.hub.on_disconnected(old)) if first_close else None
        await self.h.connect(u)
        if t is None:
            await self.hub.on_disconnected(old)
        else:
            await t
        self.connected.add(u)
        self.note(u, "racy_reconnect", first_close)
        self.run.covered.add(f"fault:racy_reconnect:{'close_first' if first_close else 'auth_first'}")

    async def kick(self, u: str) -> None:
        before = self.before_drop(u)
        await self.hub.kick(u)                                   # REST 重新登入踢掉舊連線
        self.after_drop(u, before)
        self.connected.discard(u)
        self.note(u, "kicked")
        self.run.covered.add("fault:kick")
        if self.rng.random() < 0.7:
            await self.reconnect(u)

    async def advance(self) -> None:
        rt = self.hub._timer(self.room)
        x = self.rng.random()
        now = self.clock()
        if x < 0.25 and rt.at is not None and rt.at > now:
            target = rt.at + self.rng.choice([-1e-6, 0.0, 1e-6])  # 截止那一刻前後
            self.run.covered.add("clock:deadline_edge")
            await self.clock.advance(max(0.0, target - now))
        elif x < 0.6:
            await self.clock.advance(self.rng.uniform(0, 2))
        elif x < 0.8:
            await self.clock.advance(self.rng.uniform(2, 40))
        else:
            await self.settle()

    async def step(self) -> None:
        self.run.steps += 1
        u = self.rng.choice(self.users)
        x = self.rng.random()
        if u in self.connected and u not in self.g.players:     # 已離開（或寬限期滿）：不再參與
            await self.advance()
            self.check()
            return
        if self.rng.random() < 0.1:
            # 計時器晚到（房鎖被占著、CPU 不夠）：時間已過截止，但計時器還沒跑，下一個動作先到
            self.clock.t += self.rng.uniform(0, 8)
            self.run.covered.add("clock:late_timer")
        if u not in self.connected:
            if x < 0.5 and u in self.g.players:
                await self.reconnect(u)
        elif x < 0.03:
            self.hub.db.inject_fault(self.rng.randint(1, 4))
            self.run.covered.add("fault:storage")
        elif x < 0.05:
            self.hub.db.inject_lost_notice(1)
            self.run.covered.add("fault:lost_notice")
        elif x < 0.12:
            await self.disconnect(u)
        elif x < 0.15:
            await self.kick(u)
        elif x < 0.16 or (x < 0.20 and self.active and (self.battle.get("out") or ()) and u in self.battle["alive"]):
            if self.active and u in self.battle["alive"] and set(self.battle.get("out") or ()) - {u}:
                self.run.covered.add("w6:leave_while_out")              # W6-2：別人坐在場邊時離開
            await self.send(u, "LEAVE_ROOM", {})
            self.run.covered.add("fault:leave")
        elif x < 0.26:
            if self.active and u in self.g.players:
                await self.invalid(u)
        elif x < 0.70:
            if self.active and u in self.waiting() and u in self.connected:
                await self.minimal(u, valid_mix=True)
        elif x < 0.70 + 0.04 * 0.5 and u in self.g.players:
            await self.racy_reconnect(u)
        elif x < 0.74:
            if u in self.g.players and self.rng.random() < 0.3:
                await self.send(u, "EXP_LEAVE_ENCOUNTER", {"encounter_id": BOSS})
                self.run.covered.add("fault:leave_encounter")
            elif u in self.g.players:
                r = await self.send(u, "EXP_INTERACT", {"encounter_id": BOSS})
                self.run.covered.add(f"fault:reinteract:{r['type']}")
        await self.advance()
        self.check()

    # ------------------------------------------------------------------ 結尾：上限
    async def end_offline(self) -> None:
        """I2：所有人離線 → grace_sec（加儲存重試退避）內結束。"""
        for u in list(self.connected):
            await self.disconnect(u)
        bound = self.cfg["grace_sec"] + self.cfg["storage_retry_s"] * (self.cfg["storage_retry_max"] + 2) + 1
        t0 = self.clock()
        while self.active and self.clock() - t0 <= bound:
            await self.clock.advance(0.5)
            self.check()
        if self.active:
            self.fail(f"I2: everyone offline but the battle did not end within {bound}s")
        self.run.covered.add("end:offline")

    async def end_minimal(self) -> None:
        """I2：大家回來、照最少的合法動作走 → BOSS_MAX_ROUNDS 回合內結束。"""
        for u in self.users:
            if u not in self.connected and u in self.g.players:
                await self.reconnect(u)
        await self.settle()
        start_round = self.battle["round"]
        for _ in range((BOSS_MAX_ROUNDS + 1) * 4 * 3):
            if not self.active:
                break
            for u in self.waiting():
                if u in self.connected and self.active:
                    await self.minimal(u, valid_mix=False)
            await self.clock.advance(0.1)
            self.check()
        if self.active:
            self.fail(f"I2: minimal play from round {start_round} did not end the battle")
        self.run.covered.add("end:minimal")


async def fuzz_one(tmp_path: Path, seed: int, monkeypatch, steps: Optional[int] = None) -> Run:
    f = BossFuzz(tmp_path, seed, monkeypatch)
    await f.setup()
    try:
        f.check()
        for _ in range(steps if steps is not None else f.rng.randint(0, 80)):
            if not f.active:
                break
            await f.step()
        if f.active:
            await (f.end_offline() if f.rng.random() < 0.4 else f.end_minimal())
        f.run.covered.add("ended")
        return f.run
    finally:
        await f.close()
