"""G01 W5（G10）端到端：真的 ExpeditionGame＋真主題包經 Hub。玩 → 離島 → 收卡 → 接受 → 再登島 → landing_goal →
重連看到同一個目標（AC-JNY-07）。§3.5 的「下一步」以假的 history_view 注入（規則由 G03 驗）。"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock
from backend.tests.test_lab_port_card import FakeHistory

main = pytest.importorskip("backend.main")
PACKS = Path(__file__).resolve().parents[2] / "content" / "packs"


@pytest.fixture
async def h(tmp_path, monkeypatch):
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(PACKS / "jh-science-seasons.json", d)
    clock = FakeClock()
    hub = main.Hub(settings(tmp_path, d, exp_ai_enabled=True, port_cards=True, grace_sec=60),
                   mono_clock=clock, sleep_until=clock.sleep_until)
    real = hub._load_learning_ctx

    async def ctx(user, pack_id):
        out = await real(user, pack_id)
        out["history_view"] = FakeHistory({"seasons-cause": ("next.supported", "p2")})
        return out
    monkeypatch.setattr(hub, "_load_learning_ctx", ctx)
    await hub.db.init()
    harness = Harness(hub, clock)
    for u in ("amy", "ben"):
        await harness.connect(u)
    yield harness
    await hub.shutdown()


def goal_of(h, user, since=0):
    states = [m["payload"] for m in h.sent(user)[since:] if m["type"] == "EXP_STATE"]
    return ((states[-1].get("private") or {}).get("landing_goal")) if states else "no EXP_STATE"


async def land(h, user):
    r = await h.send(user, "CREATE_ROOM", {"mode": "expedition", "pack_id": "jh-science-seasons", "team_size": 4,
                                           "exp_ai_v1": True})
    assert r["type"] == "RESULT", r
    return r["payload"]["code"]


async def test_play_leave_card_accept_reland_goal_and_reconnect(h):
    code = await land(h, "amy")
    assert type(h.room("amy").game).__name__ == "ExpeditionGame"
    await h.send("ben", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    await h.hub.handle(h.conns["amy"], {"type": "EXP_MOVE", "req_id": 9000,               # 在島上走動（玩；不回覆）
                                        "payload": {"x": 1.0, "z": 2.0, "heading": 0.0}})
    assert (await h.send("amy", "EXP_LOG"))["type"] == "RESULT"
    assert goal_of(h, "amy") is None                                                    # 第一趟沒有目標
    n, n_ben = len(h.sent("amy")), len(h.sent("ben"))
    assert (await h.send("amy", "LEAVE_ROOM"))["type"] == "RESULT"
    cards = [m["payload"] for m in h.sent("amy")[n:] if m["type"] == "EXP_PORT_CARD"]
    assert len(cards) == 1 and cards[0]["kind"] == "supported_retry" and cards[0]["pack_id"] == "jh-science-seasons"
    assert cards[0]["card_id"] not in str(h.sent("ben")[n_ben:])                       # 隊友收不到
    r = await h.send("amy", "EXP_PORT_CHOICE", {"card_id": cards[0]["card_id"], "action": "accept"})
    assert r["payload"] == {"card_id": cards[0]["card_id"], "state": "chosen"}

    await h.send("ben", "LEAVE_ROOM")
    n = len(h.sent("amy"))
    await land(h, "amy")                                                               # 再登島（新島）
    goal = goal_of(h, "amy", n)
    assert goal and goal["from_card"] is True and goal["kind"] == "supported_retry", goal
    assert goal["encounter_id"] == "z0-villager-1" and goal["zone"] == 0
    await h.disconnect("amy")                                                          # 寬限期內重連
    await h.connect("amy")                                                             # 新連線：on_reconnect 補快照
    assert goal_of(h, "amy") == goal                                                   # 同趟凍結：同一個目標
