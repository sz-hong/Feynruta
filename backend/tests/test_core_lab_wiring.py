"""G01 W2b：lab-engine 要求的 Hub 接線（SPEC-EXP-SYNC §1、§2.6、§8、§13；ADR-0001 §5.3、§10）。

R1 建立場次後設 game.session_id；R2 lab_cfg 取自設定；R3 game.wall_clock 用 Hub 的日期時鐘；
R4 登島前（房鎖外）載入 learning_ctx；R5 最後一人離開時跑一次 on_timer 並提交 LabPlan；
R6 LabPlan 的 writes 撞 Conflict → 先 await game.reload_learning(user) 再重規劃一次。時間一律注入。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.game.expedition.lab import LAB_DEFAULTS
from backend.game.plan import LabPlan
from backend.learning import analysis as learning_analysis
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from backend.tests.test_core_lab_path import LabStub, lab, predict  # noqa: F401  (lab 是 fixture)

main = pytest.importorskip("backend.main")
PACKS = Path(__file__).resolve().parents[2] / "content" / "packs"
DATE = datetime(2026, 3, 1, 9, 30, tzinfo=timezone.utc)


class DateClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
async def real_lab(tmp_path):
    """真的 ExpeditionGame（擴充房）＋真的主題包；不手動設 session_id（由 Hub 接線）。"""
    made = []

    async def make(**kw):
        clock = FakeClock()
        date = DateClock(DATE)
        hub = main.Hub(settings(tmp_path, PACKS, exp_ai_enabled=True, **kw), clock=date,
                       mono_clock=clock, sleep_until=clock.sleep_until)
        await hub.db.init()
        h = Harness(hub, clock)
        h.date = date
        made.append(hub)
        return h
    yield make
    for hub in made:
        await hub.shutdown()


async def island(h, users=("alice", "bob")):
    for u in users:
        await h.connect(u)
    r = await h.send(users[0], "CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons",
                                               "team_size": 4, "exp_ai_v1": True})
    assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 1, r
    for u in users[1:]:
        await h.send(u, "JOIN_ROOM", {"code": r["payload"]["code"], "team": "A", "exp_ai_v1": True})
    room = h.room(users[0])
    g = room.game
    g.opened |= {"z0-boss", "z1-boss"}
    enc_id = next(iter(g.world.activities))
    enc = g.world.encounters[enc_id]
    for u in users:
        g.players[u].x, g.players[u].z = enc.x, enc.z + 1
    return room, g, enc_id


async def group_to_predict(h, enc_id):
    r = await h.send("alice", "EXP_INTERACT", {"encounter_id": enc_id, "path": "group_lab"})
    lab_id = r["payload"]["lab"]["lab_id"]
    await h.send("bob", "EXP_LAB", {"lab_id": lab_id, "action_id": "j1", "action": "join"})
    await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "s1", "action": "start"})
    return lab_id


async def settle(h, lab_id):
    """兩人都預測、轉到正午 → 揭曉（第一次結算）。"""
    for u, choice in (("alice", "inside"), ("bob", "outside")):
        r = await h.send(u, "EXP_LAB", {"lab_id": lab_id, "action_id": f"p-{u}", "action": "predict",
                                        "choice_id": choice, "level": 2})
        assert r["type"] == "RESULT", r
    for i, v in enumerate(("a45", "a60")):
        r = await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": f"m{i}", "action": "move",
                                              "control_id": "sun", "value_id": v, "rev": i})
        assert r["type"] == "RESULT", r
    assert r["payload"]["lab"]["phase"] == "revealed"


async def rows(h, sql, *args):
    return await h.hub.db._run(lambda c: c.execute(sql, args).fetchall())


# ---------------------------------------------------------------- R1、R3

async def test_r1_session_id_is_wired_so_first_settlement_writes_evidence_rows(real_lab):
    h = await real_lab()
    room, g, enc_id = await island(h)
    assert room.session_id is not None and g.session_id == room.session_id
    await settle(h, await group_to_predict(h, enc_id))
    got = await rows(h, "SELECT username, session_id FROM expedition_evidence WHERE verb='predicted' ORDER BY username")
    assert [tuple(x) for x in got] == [("alice", room.session_id), ("bob", room.session_id)]


async def test_r3_events_use_the_hubs_injected_date_clock(real_lab):
    h = await real_lab()
    room, g, enc_id = await island(h)
    assert g.wall_clock is h.hub.clock
    await settle(h, await group_to_predict(h, enc_id))
    got = await rows(h, "SELECT occurred_at FROM expedition_evidence WHERE verb='predicted'")
    assert got and all(str(x[0]).startswith("2026-03-01T09:30") for x in got)


# ---------------------------------------------------------------- R2

async def test_r2_lab_cfg_comes_from_settings_and_non_default_takes_effect(real_lab):
    h = await real_lab(lab_predict_window_s=5)
    room, g, enc_id = await island(h)
    assert set(g.lab_cfg) == set(LAB_DEFAULTS) | {"boss_mode_timeout_s", "boss_mode_ready_grace_s", "boss_offline_wait_s"}   # G08 計時
    assert g.lab_cfg["lab_predict_window_s"] == 5
    assert all(g.lab_cfg[k] == getattr(h.hub.settings, k) for k in LAB_DEFAULTS)
    lab_id = await group_to_predict(h, enc_id)
    await h.send("alice", "EXP_LAB", {"lab_id": lab_id, "action_id": "p1", "action": "predict",
                                      "choice_id": "inside", "level": 1})
    await h.clock.advance(4)
    assert g.labs[lab_id].phase == "predict"
    await h.clock.advance(1)
    assert g.labs[lab_id].phase == "operate"            # 預設 30 秒；這裡 5 秒就到期


# ---------------------------------------------------------------- R4

class _OwnedLock(asyncio.Lock):
    """記下目前持有者（asyncio.Lock 本身不記）：用來判斷「這條呼叫路徑」是否持有房鎖。"""

    owner = None
    before_acquire = None                               # 測試掛鉤：要排隊拿鎖之前呼叫

    async def acquire(self):
        if self.before_acquire is not None:
            self.before_acquire()
        await super().acquire()
        self.owner = asyncio.current_task()
        return True

    def release(self):
        self.owner = None
        super().release()


def _owned_room_lock(room):
    lock = getattr(room, "_lock", None)
    if lock is None:
        lock = room._lock = _OwnedLock()
    return lock


async def test_r4_learning_ctx_is_loaded_before_add_player_outside_the_room_lock(real_lab, monkeypatch):
    h = await real_lab()
    pack = h.hub.packs["jh-science-seasons"]
    c = pack.concepts[0]
    pid = c.points[0].point_id
    created = DATE - timedelta(days=8)                  # 第 7 天已到期
    lid = await h.hub.db.add_lesson("alice", pack.pack_id, c.concept_id, pid, "q", "c", 3, created,
                                    created + timedelta(days=1), created + timedelta(days=7))
    fresh = DATE - timedelta(hours=1)                   # 剛建立：還沒到期（在 lessons、不在 due_points）
    lid2 = await h.hub.db.add_lesson("alice", pack.pack_id, c.concept_id, c.points[1].point_id, "q", "c", 3, fresh,
                                     fresh + timedelta(days=1), fresh + timedelta(days=7))
    await h.hub.db.add_lesson("alice", "other-pack", "x", "y", "q", "c", 3, created,
                              created + timedelta(days=1), created + timedelta(days=7))
    seen = {}
    real = h.hub.learning_history.handle
    # 「房鎖外」= 這條呼叫路徑沒有持有房鎖。只看 lock.locked() 會把別的 task（例如房間截止時間 task 正在
    # flush 甲的 visit_started）同時持有房鎖也算進來；機器忙時偶發失敗（W3 flake 追查）。所以記下持有者。
    monkeypatch.setattr(main.Hub, "_room_lock", staticmethod(_owned_room_lock))
    other_holds, release = asyncio.Event(), asyncio.Event()

    async def spy(db, user):
        room = h.hub.lobby.room_of(user)
        lock = getattr(room, "_lock", None) if room is not None else None
        seen[user] = {"holds_lock": lock is not None and lock.owner is asyncio.current_task(),
                      "in_game": room is not None and room.game is not None and user in room.game.players}
        if user == "bob":
            seen["other_held"] = other_holds.is_set() and lock is not None and lock.locked()
            release.set()
        return await real(db, user)
    monkeypatch.setattr(h.hub.learning_history, "handle", spy)       # DEFECT-6：history_view 取代 load_history

    join = h.hub._expedition_join

    async def join_while_other_task_holds_lock(room, user, fresh=False, pos_batch=False):
        """乙登島時讓另一個 task 先拿著房鎖（決定性地重現「機器忙、截止時間 task 正在跑」）。"""
        if user != "bob":
            return await join(room, user, fresh, pos_batch)

        me = asyncio.current_task()
        lock = h.hub._room_lock(room)

        def joiner_wants_lock():
            # 若實作在房鎖內讀資料，乙會先來拿鎖：放手，讓測試以斷言失敗而不是卡死
            if asyncio.current_task() is me:
                release.set()
        lock.before_acquire = joiner_wants_lock

        async def holder():
            async with lock:
                other_holds.set()
                await release.wait()                    # 乙讀完資料（或要拿鎖）就放
        t = asyncio.create_task(holder())
        await other_holds.wait()
        try:
            await join(room, user, fresh, pos_batch)
        finally:
            lock.before_acquire = None
            await t
    monkeypatch.setattr(h.hub, "_expedition_join", join_while_other_task_holds_lock)
    room, g, enc_id = await island(h)
    assert seen["alice"] == {"holds_lock": False, "in_game": False}
    assert seen["bob"] == {"holds_lock": False, "in_game": False}
    assert seen["other_held"]                           # 前提：乙讀資料時房鎖確實被別的 task 拿著
    ctx = g.learning_ctx["alice"]
    assert set(ctx) == {"history_view", "due_points", "lessons", "attempts_by_lesson", "ai_group"}   # W5-7 分組
    from backend.learning.aggregate import UserHistory
    assert isinstance(ctx["history_view"], UserHistory)
    assert ctx["due_points"] == {(c.concept_id, pid)}
    assert [e["id"] for e in ctx["lessons"]] == [lid, lid2]    # 只含這個主題包、未結案的錯題
    assert ctx["attempts_by_lesson"] == {lid: [], lid2: []}
    assert g.learning_ctx["bob"]["lessons"] == []


async def test_r4_regular_room_loads_no_learning_ctx(lab, monkeypatch):     # noqa: F811
    called = []
    monkeypatch.setattr(learning_analysis, "load_history", lambda *a: called.append(a))
    monkeypatch.setattr(lab.hub.learning_history, "handle", lambda *a: called.append(a))
    room = await lab.island(exp_ai=False)
    assert called == [] and room.game.learning_ctx == {}


# ---------------------------------------------------------------- R5

class PendingClose(LabStub):
    """最後一人離開時 on_timer 交出一筆待關組的 LabPlan（寫 expedition_saves 的一列）。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.timer_calls = 0
        self.closed = False

    def on_timer(self, now):
        self.timer_calls += 1
        if not self.finished or self.closed:
            return []

        def writes(tx):
            tx.save_expedition("ghost", self.pack.pack_id, {"closed_group": True})

        def apply():
            self.closed = True
        return [LabPlan(reply={}, writes=writes, apply=apply, outbound=lambda: [])]


@pytest.fixture
async def closing(tmp_path, packs_dir, monkeypatch):
    clock = FakeClock()
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return PendingClose(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
        return real(pack, room, judge=judge, items=items, **mkw)
    monkeypatch.setattr(main, "default_machine", machine)
    hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, storage_retry_s=2),
                   mono_clock=clock, sleep_until=clock.sleep_until)
    monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: True)
    await hub.db.init()
    h = Harness(hub, clock)
    yield h
    await hub.shutdown()


async def _solo_island(h):
    await h.connect("alice")
    await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                          "exp_ai_v1": True})
    return h.room("alice")


async def ghost_saves(h):
    return await rows(h, "SELECT COUNT(*) FROM expedition_saves WHERE username='ghost'")


async def test_r5_last_leave_runs_on_timer_once_and_commits_pending_close(closing):
    room = await _solo_island(closing)
    g = room.game
    before = g.timer_calls
    await closing.send("alice", "LEAVE_ROOM")
    assert g.finished and g.closed
    assert g.timer_calls == before + 1
    assert (await ghost_saves(closing))[0][0] == 1


async def test_r5_failed_final_commit_is_retried(closing):
    room = await _solo_island(closing)
    g = room.game
    closing.hub.db.inject_fault(1)
    await closing.send("alice", "LEAVE_ROOM")
    assert g.finished and not g.closed and (await ghost_saves(closing))[0][0] == 0
    await closing.clock.advance(2)
    assert g.closed and (await ghost_saves(closing))[0][0] == 1


# ---------------------------------------------------------------- R6

class Reloading(LabStub):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reloads: list[tuple[str, int]] = []

    async def reload_learning(self, user):
        self.reloads.append((user, self.handled))


@pytest.fixture
def reloading(lab, monkeypatch):     # noqa: F811
    real = main.default_machine

    def machine(pack, room, judge="manual", items=None, **mkw):
        if room.mode == "expedition":
            return Reloading(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
        return real(pack, room, judge=judge, items=items, **mkw)
    monkeypatch.setattr(main, "default_machine", machine)
    return lab


async def test_r6_conflict_reloads_learning_then_replans_once(reloading):
    room = await reloading.island()
    g = room.game
    g.conflicts = 1
    r = await reloading.send("alice", "EXP_LAB", predict())
    assert r["type"] == "RESULT"
    assert g.reloads == [("alice", 1)]                  # 第一次規劃之後、重新規劃之前
    assert g.handled == 2


async def test_r6_second_conflict_is_storage_retry(reloading):
    room = await reloading.island()
    g = room.game
    g.conflicts = 2
    r = await reloading.send("alice", "EXP_LAB", predict())
    assert r["type"] == "ERROR" and r["payload"]["code"] == "STORAGE_RETRY"
    assert r["payload"]["action_id"] == "a1"
    assert g.reloads == [("alice", 1)] and g.handled == 2 and g.locked == {}
