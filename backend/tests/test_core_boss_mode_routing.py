"""G01 W5 G08 第二階段：EXP_BOSS_MODE 的 Hub 路由、限次與 RESULT／推送驗證（protocol「EAI W5（G08）」）。

lab-engine 的回合狀態機尚未實作，以替身驗：ALLOWED 加 EXP_BOSS_MODE、_on_exp_boss_mode 回 (data, outbound)。"""
from __future__ import annotations

import pytest

from backend.game.base import ALL, Outbound, to_user
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import server_message

main = pytest.importorskip("backend.main")
OFFER = {"round": 1, "options": ["free", "compose"], "can_skip": True, "left_s": 30}
COMPOSE = {"qtype": "talk", "mode": "compose", "point_id": "p1", "point_name": "地軸傾斜", "prompt": "排出季節的成因。",
           "evidence": [{"evidence_id": "ev_a", "text": "地軸傾斜。"}, {"evidence_id": "ev_b", "text": "太陽高度角。"}],
           "slots": 2}
BATTLE = {"hp": 6, "hp_max": 6, "round": 1, "max_rounds": 8, "members": [], "waiting": [], "last": [], "last_damage": 0}
PAY = {"encounter_id": "z0-boss", "round": 1, "mode": "ready"}


class ModeStub(TimedExpedition):
    ALLOWED = {k: v | {"EXP_BOSS_MODE"} for k, v in TimedExpedition.ALLOWED.items()}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.seen = []
        self.reply = {"mode_offer": dict(OFFER)}
        self.out = None

    def _on_exp_boss_mode(self, user, pl):
        self.seen.append((user, pl.encounter_id, pl.round, pl.mode))
        return self.reply, (self.out(user) if self.out else [])


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    made = []

    async def build(exp_ai=True, **kw):
        kw.setdefault("boss_explain_modes", True)
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return ModeStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
            return real(pack, room, judge=judge, items=items, **mkw)
        monkeypatch.setattr(main, "default_machine", machine)
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, **kw), mono_clock=clock,
                       sleep_until=clock.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: exp_ai)
        await hub.db.init()
        h = Harness(hub, clock)
        for u in ("alice", "bob"):
            await h.connect(u)
        code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                     "exp_ai_v1": True}))["payload"]["code"]
        await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
        made.append(hub)
        return h
    yield build
    for hub in made:
        await hub.shutdown()


async def test_boss_mode_reaches_the_game_and_replies_to_the_sender(make):
    h = await make()
    n_bob = len(h.sent("bob"))
    r = await h.send("alice", "EXP_BOSS_MODE", PAY)
    assert r["type"] == "RESULT" and r["payload"] == {"mode_offer": OFFER}
    assert h.room("alice").game.seen == [("alice", "z0-boss", 1, "ready")]
    assert "mode_offer" not in str(h.sent("bob")[n_bob:])


@pytest.mark.parametrize("exp_ai,flag", [(False, True), (True, False)])
async def test_wrong_step_in_general_rooms_and_with_the_flag_off(make, exp_ai, flag):
    h = await make(exp_ai=exp_ai, boss_explain_modes=flag)
    r = await h.send("alice", "EXP_BOSS_MODE", {**PAY, "mode": "free"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert h.room("alice").game.seen == []                          # 不交給狀態機


async def test_boss_mode_counts_in_the_session_cap(make):
    h = await make(session_actions_per_sec=2)
    assert (await h.send("alice", "EXP_BOSS_MODE", PAY))["type"] == "RESULT"
    assert (await h.send("alice", "EXP_BOSS_MODE", PAY))["type"] == "RESULT"
    r = await h.send("alice", "EXP_BOSS_MODE", PAY)
    assert r["payload"]["code"] == "RATE_LIMITED" and len(h.room("alice").game.seen) == 2


@pytest.mark.parametrize("bad", [
    {"mode_offer": {**OFFER, "point_id": "p1"}},                    # 透露重點
    {"my_mode": "compose", "next_question": {**COMPOSE, "answers": [["ev_a", "ev_b"]]}},   # 組句帶答案
    {"mode_offer": OFFER, "my_mode": "free"},
    {},
])
async def test_boss_mode_result_is_validated(make, caplog, bad):
    h = await make()
    h.room("alice").game.reply = bad
    r = await h.send("alice", "EXP_BOSS_MODE", PAY)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert "answers" not in str(r) and "p1" not in str(r)
    assert any(rec.levelname == "ERROR" for rec in caplog.records)


async def test_compose_result_is_sent(make):
    h = await make()
    h.room("alice").game.reply = {"my_mode": "compose", "next_question": COMPOSE}
    r = await h.send("alice", "EXP_BOSS_MODE", {**PAY, "mode": "compose"})
    assert r["type"] == "RESULT" and r["payload"]["next_question"] == COMPOSE


async def test_owner_battle_fields_to_all_are_dropped(make):
    h = await make()
    n_bob = len(h.sent("bob"))
    g = h.room("alice").game
    g.out = lambda user: [Outbound(ALL, server_message("EXP_BATTLE", {"battle": BATTLE, "mode_offer": OFFER})),
                          Outbound(to_user(user), server_message("EXP_BATTLE", {"battle": BATTLE, "my_mode": "free"}))]
    await h.send("alice", "EXP_BOSS_MODE", PAY)
    assert "mode_offer" not in str(h.sent("bob")[n_bob:])
    assert any(m["type"] == "EXP_BATTLE" and m["payload"].get("my_mode") == "free" for m in h.sent("alice"))



@pytest.mark.parametrize("mtype", ["EXP_INTERACT", "EXP_RALLY_START"])
async def test_entry_result_with_pick_reason_before_the_choice_is_not_sent(make, caplog, mtype):
    """pick_reason 帶 point_id：和 mode_offer 同一則 RESULT 會在選方式前洩題目重點 → 不送、記錯、回 WRONG_STEP。"""
    h = await make()
    g = h.room("alice").game
    reply = {"encounter": {"encounter_id": "z0-boss"}, "mode_offer": dict(OFFER),
             "pick_reason": {"reason_key": "weakest_point", "point_id": "p1"}}
    g.handle = lambda user, t, pl: (dict(reply), [])
    r = await h.send("alice", mtype, {"encounter_id": "z0-boss"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert "point_id" not in str(h.sent("alice")[-1:]) and "result from the game is invalid" in caplog.text
    del reply["pick_reason"]
    r = await h.send("alice", mtype, {"encounter_id": "z0-boss"})
    assert r["type"] == "RESULT" and r["payload"]["mode_offer"] == OFFER
