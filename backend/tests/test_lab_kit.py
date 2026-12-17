"""同島實驗（lab-engine，W2 G04）的遊戲層測試工具：真實主題包 jh-science-seasons、固定種子、注入時鐘與 id。

不經 Hub：handle() 回傳的 LabPlan 由 `run()` 依 ADR-0001 的順序執行 writes(tx) → apply() → outbound()，
tx 是記錄用的假交易（evidence 列以 learning 的 event_to_row 驗過，同一 event_id 寫兩次視為交易失敗）。
"""
from __future__ import annotations

import itertools
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.game.base import ALL
from backend.game.expedition.game import ExpeditionGame
from backend.game.plan import LabPlan
from backend.packs.loader import load_packs
from shared.protocol import EmptyPayload, ExpInteractPayload, ExpLabPayload, ProtocolError

ROOT = Path(__file__).resolve().parents[2]
PACK = load_packs(str(ROOT / "content" / "packs"))["jh-science-seasons"]
EV_OK = ["std@a30", "std@a60", "c_sun_higher", "c_shadow_shorter"]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class FakeTx:
    def __init__(self) -> None:
        self.saves: list[tuple[str, dict]] = []
        self.evidence: list[dict] = []
        self.other: list = []

    def save_expedition(self, user, pack_id, state):
        self.saves.append((user, state))

    def add_evidence(self, row):
        if any((r["username"], r["event_id"]) == (row["username"], row["event_id"]) for r in self.evidence):  # PK
            raise AssertionError(f"duplicate event_id {row['event_id']}")
        self.evidence.append(row)

    def __getattr__(self, name):
        def rec(*a, **kw):
            self.other.append((name, a, kw))
        return rec


class Box:
    """一場測試：遊戲、時鐘、所有交易與送出的訊息。"""

    def __init__(self, users=("alice",), seed: int = 0, session_id=7, judge: str = "manual", pack=None,
                 registry=None) -> None:
        self.clock = Clock()
        self.g = ExpeditionGame(pack or PACK, users[0], judge=judge, rng=random.Random(seed), clock=self.clock)
        self.g.exp_ai = 1
        if registry is not None:                     # W4 步驟 3：測試模型（registry.Registry）
            self.g.registry = registry
        self.g.session_id = session_id
        base = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
        self.g.wall_clock = lambda: base + timedelta(seconds=self.clock.t - 1000.0)
        counter = itertools.count(1)
        self.g.id_factory = lambda prefix: f"{prefix}_{next(counter):032x}"
        self.g.opened |= {"z0-boss", "z1-boss"}
        self.enc_id, self.item = next(iter(self.g.world.activities.items()))
        self.enc = self.g.world.encounters[self.enc_id]
        self.txs: list[FakeTx] = []
        self.sent: list = []             # (recipient, message)
        self._aid = itertools.count(1)
        for u in users:
            self.add(u)

    # ---------------------------------------------------------------- 執行

    def deliver(self, outs) -> None:
        for ob in outs:
            for u in sorted(self.g.recipients(ob)):
                self.sent.append((u, ob.message))

    def run(self, plan) -> dict:
        assert isinstance(plan, LabPlan), plan
        if plan.is_noop:
            return {}
        tx = FakeTx()
        plan.writes(tx)
        self.txs.append(tx)
        plan.apply()
        self.deliver(plan.outbound())
        return plan.reply

    def add(self, user, save=None):
        self.deliver(self.g.add_player(user, save))
        self.near(user)

    def near(self, user, d: float = 1.0):
        p = self.g.players[user]
        p.x, p.z = self.enc.x, self.enc.z + d

    def interact(self, user, path="solo_lab"):
        res = self.g.handle(user, "EXP_INTERACT", ExpInteractPayload(encounter_id=self.enc_id, path=path))
        if isinstance(res, LabPlan):
            return self.run(res)
        reply, outs = res
        self.deliver(outs)
        return reply

    def lab(self, user, action, lab_id=None, action_id=None, **kw):
        lab_id = lab_id or self.lab_id(user)
        pl = ExpLabPayload(lab_id=lab_id, action_id=action_id or f"a{next(self._aid)}", action=action, **kw)
        return self.run(self.g.handle(user, "EXP_LAB", pl))

    def leave(self, user):
        res = self.g.handle(user, "EXP_LEAVE_ENCOUNTER", EmptyPayload())
        if isinstance(res, LabPlan):
            return self.run(res)
        reply, outs = res
        self.deliver(outs)
        return reply

    def tick(self, seconds: float = 0.0):
        self.clock.advance(seconds)
        for _ in range(10):
            nd = self.g.next_deadline()
            if nd is None or nd > self.clock.t:
                return
            for it in self.g.on_timer(self.clock.t):
                if isinstance(it, LabPlan):
                    self.run(it)
                else:
                    self.deliver([it])
        raise AssertionError("next_deadline stays due")

    def lab_id(self, user) -> str:
        cur = self.g.players[user].current
        assert cur and cur.get("lab"), cur
        return cur["lab"]

    def rev(self, user) -> int:
        return self.g.labs[self.lab_id(user)].rev

    def move(self, user, value_id):
        return self.lab(user, "move", control_id="sun", value_id=value_id, rev=self.rev(user))

    def noon(self, user):
        """依模型路徑一格一格轉到正午（a45 → a60）。"""
        out = None
        for v in ("a45", "a60"):
            out = self.move(user, v)
        return out

    def err(self, fn, *a, **kw) -> ProtocolError:
        with pytest.raises(ProtocolError) as ei:
            fn(*a, **kw)
        return ei.value

    # ---------------------------------------------------------------- 觀察

    def p(self, user):
        return self.g.players[user]

    def rec(self, user) -> dict:
        p = self.g.players.get(user) or self.g._gone[user]
        return self.g._rec_ro(p, self.g._pkey(), self.item)

    def private(self, user) -> dict:
        return self.g.private_of(self.p(user))

    def got(self, user, mtype=None) -> list[dict]:
        return [m for u, m in self.sent if u == user and (mtype is None or m["type"] == mtype)]

    def events(self, verb=None) -> list[dict]:
        """寫入的 evidence 列，detail 攤平回事件欄位。"""
        rows = [{**{k: v for k, v in r.items() if k != "detail"}, **r.get("detail", {})} for tx in self.txs for r in tx.evidence]
        return [r for r in rows if verb is None or r["verb"] == verb]

    def clear_sent(self):
        self.sent.clear()


def test_kit_builds_an_extension_island_with_the_flagpole_activity():
    """SPEC-PACK §1.9：擴充房的島掛上 sa-p2-flagpole；一般房沒有。"""
    b = Box()
    assert b.item == "sa-p2-flagpole"
    plain = ExpeditionGame(PACK, "x", rng=random.Random(0))
    assert plain.world.activities == {}
    assert ALL.kind == "all"
