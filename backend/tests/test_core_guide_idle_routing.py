"""G01 W4b：EXP_GUIDE、EXP_IDLE 的 Hub 路由與限次（protocol「EAI P1-A」→「Hub 路由與限次」）。

狀態機端（lab-engine）尚未實作時以替身驗：ALLOWED 加兩個型別、_on_exp_guide／_on_exp_idle 回 (data, outbound)。"""
from __future__ import annotations

import pytest

from backend.game.base import ALL, Outbound, to_user
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock
from shared.protocol import server_message

main = pytest.importorskip("backend.main")
GUIDE = {"turn_id": 1, "mode": "follow", "memory": [], "line": None}


class GuideStub(TimedExpedition):
    ALLOWED = {k: v | {"EXP_GUIDE", "EXP_IDLE"} for k, v in TimedExpedition.ALLOWED.items()}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.seen = []
        self.idle_reply = {"landmark": {"landmark_id": "lm1", "zone": 0}}
        self.guide_reply = {"guide": dict(GUIDE)}
        self.guide_out = None
        self.log_reply = {"log": [], "recap": {"facts": [{"fact_id": "f1", "text": "排對了順序。"}], "source": "rule"}}
        self.talk_reply = {"talk_result": {"stage": "followup", "verdict": "wrong",
                                           "correction": {"correction": "竿影越短太陽越高", "source": "課本"}}}

    def _on_exp_guide(self, user, pl):
        self.seen.append(("EXP_GUIDE", user, pl.action))
        out = self.guide_out(user) if self.guide_out else [Outbound(to_user(user), server_message("EXP_GUIDE", GUIDE))]
        return self.guide_reply, out

    def _on_exp_talk(self, user, pl):                    # W4c I-12：talk_result 送出前驗證
        return self.talk_reply, []

    def _on_exp_log(self, user, pl):                     # W5：EXP_LOG 的 RESULT 可帶 recap
        return self.log_reply, []

    def _on_exp_idle(self, user, pl):
        self.seen.append(("EXP_IDLE", user))
        return self.idle_reply, []


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    made = []

    async def build(exp_ai=True, **kw):
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return GuideStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", 60))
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


async def test_guide_reaches_the_game_and_replies_privately(make):
    h = await make()
    n_bob = len(h.sent("bob"))
    r = await h.send("alice", "EXP_GUIDE", {"action": "muted"})
    assert r["type"] == "RESULT" and r["payload"] == {"guide": GUIDE}
    assert h.room("alice").game.seen == [("EXP_GUIDE", "alice", "muted")]
    assert h.types("alice")[-1] == "EXP_GUIDE"
    assert h.sent("bob")[n_bob:] == []


async def test_idle_reaches_the_game(make):
    h = await make()
    r = await h.send("alice", "EXP_IDLE", {})
    assert r["type"] == "RESULT" and r["payload"] == {"landmark": {"landmark_id": "lm1", "zone": 0}}


@pytest.mark.parametrize("msg_type,payload", [("EXP_GUIDE", {"action": "help"}), ("EXP_IDLE", {})])
async def test_only_in_extension_rooms(make, msg_type, payload):
    h = await make(exp_ai=False)
    r = await h.send("alice", msg_type, payload)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert h.room("alice").game.seen == []


async def test_idle_is_limited_per_connection(make):
    h = await make()
    assert (await h.send("alice", "EXP_IDLE", {}))["type"] == "RESULT"
    r = await h.send("alice", "EXP_IDLE", {})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "RATE_LIMITED"
    assert (await h.send("bob", "EXP_IDLE", {}))["type"] == "RESULT"        # 別人的連線不受影響
    await h.clock.advance(9.9)
    assert (await h.send("alice", "EXP_IDLE", {}))["payload"].get("code") == "RATE_LIMITED"
    await h.clock.advance(0.2)
    assert (await h.send("alice", "EXP_IDLE", {}))["type"] == "RESULT"
    assert [s for s in h.room("alice").game.seen if s[1] == "alice"] == [("EXP_IDLE", "alice")] * 2


async def test_guide_and_idle_count_in_the_session_cap(make):
    h = await make(session_actions_per_sec=2)
    assert (await h.send("alice", "EXP_GUIDE", {"action": "follow"}))["type"] == "RESULT"
    assert (await h.send("alice", "EXP_GUIDE", {"action": "follow"}))["type"] == "RESULT"
    r = await h.send("alice", "EXP_GUIDE", {"action": "follow"})
    assert r["payload"]["code"] == "RATE_LIMITED"


@pytest.mark.parametrize("bad", [{"landmark": {"landmark_id": "lm1", "zone": 0, "answer": "x"}}, {"secret": 1}, {}])
async def test_idle_result_is_validated(make, caplog, bad):
    h = await make()
    h.room("alice").game.idle_reply = bad
    r = await h.send("alice", "EXP_IDLE", {})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert "answer" not in str(r) and "secret" not in str(r)
    assert any(rec.levelname == "ERROR" for rec in caplog.records)


async def test_guide_result_is_validated(make):
    h = await make()
    h.room("alice").game.guide_reply = {"guide": {**GUIDE, "peer": "bob"}}
    r = await h.send("alice", "EXP_GUIDE", {"action": "follow"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


async def test_guide_push_to_all_is_dropped(make):
    h = await make()
    n_bob = len(h.sent("bob"))
    h.room("alice").game.guide_out = lambda user: [Outbound(ALL, server_message("EXP_GUIDE", GUIDE))]
    await h.send("alice", "EXP_GUIDE", {"action": "follow"})
    assert "EXP_GUIDE" not in [m["type"] for m in h.sent("bob")[n_bob:]]


@pytest.mark.parametrize("correction,ok", [({"correction": "竿影越短太陽越高", "source": "課本"}, True),
                                           ({"correction": "x", "source": "s", "answer_card": "CANARY"}, False),
                                           ({"correction": ""}, False)])
async def test_talk_result_correction_is_validated(make, caplog, correction, ok):
    """I-12：talk_result.correction = {correction, source}；不符 → 記 ERROR、WRONG_STEP，不送內容。"""
    h = await make()
    h.room("alice").game.talk_reply = {"talk_result": {"stage": "followup", "verdict": "wrong", "correction": correction}}
    r = await h.send("alice", "EXP_TALK", {"encounter_id": "z1-v1", "stage": "followup", "choice_id": "c1"})
    if ok:
        assert r["type"] == "RESULT" and r["payload"]["talk_result"]["correction"] == correction, r
    else:
        assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP" and "CANARY" not in str(r), r
        assert any(rec.levelname == "ERROR" for rec in caplog.records)


@pytest.mark.parametrize("recap,ok", [({"facts": [{"fact_id": "f1", "text": "排對了順序。"}], "source": "rule"}, True),
                                      (None, True),
                                      ({"facts": [{"fact_id": "f1", "text": "x", "user": "bob"}], "source": "rule"}, False),
                                      ({"facts": [], "source": "rule"}, True),          # 本趟沒有可說的事實
                                      ({"facts": [], "source": "teacher"}, False)])
async def test_log_result_recap_is_validated(make, caplog, recap, ok):
    """W5：EXP_LOG 的 RESULT.recap = Recap | null；不符 → 記 ERROR、WRONG_STEP，不送內容。"""
    h = await make()
    h.room("alice").game.log_reply = {"log": [], "recap": recap}
    r = await h.send("alice", "EXP_LOG", {})
    if ok:
        assert r["type"] == "RESULT" and r["payload"]["recap"] == recap, r
    else:
        assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP" and "bob" not in str(r), r
