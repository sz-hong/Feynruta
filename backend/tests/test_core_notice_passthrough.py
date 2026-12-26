"""G01 W4c：PM-3 虛構練習標示（practice_notice）經 Hub 送到 Client（G02 的請求）。

港口包（content/packs/dev，evidence_cards）帶 practice_notice。模型的 view()／public_item() 加上 notice；
Hub 與協定（LabView.notice）原樣放行：EXP_STATE.private.item.notice 與 EXP_LAB.lab.view.notice。
lab-engine 把 "notice" 加進 LAB_VIEW_KEYS 之前，view 的那一半以 monkeypatch 模擬。"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.game.expedition import lab as lab_mod
from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
DEV = Path(__file__).resolve().parents[2] / "content" / "packs" / "dev"
NOTICE = {"label": "虛構練習"}


@pytest.fixture
async def harbor(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_mod, "LAB_VIEW_KEYS", tuple(lab_mod.LAB_VIEW_KEYS) + ("notice",))
    clock = FakeClock()
    hub = main.Hub(settings(tmp_path, DEV, exp_ai_enabled=True, allow_pending_packs=True), mono_clock=clock, sleep_until=clock.sleep_until)
    await hub.db.init()
    h = Harness(hub, clock)
    await h.connect("alice")
    r = await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "harbor-history", "team_size": 4,
                                              "exp_ai_v1": True})
    assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 1, r
    yield h
    await hub.shutdown()


def find(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            yield obj[key]
        for v in obj.values():
            yield from find(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from find(v, key)


async def test_notice_reaches_the_client_in_lab_view_and_state(harbor):
    h = harbor
    g = h.room("alice").game
    enc_id = next(iter(g.world.activities))
    enc = g.world.encounters[enc_id]
    g.players["alice"].x, g.players["alice"].z = enc.x, enc.z + 1
    r = await h.send("alice", "EXP_INTERACT", {"encounter_id": enc_id, "path": "solo_lab"})
    assert r["type"] == "RESULT", r
    await h.disconnect("alice")                                   # 重連快照：EXP_WORLD → EXP_LAB → EXP_STATE
    n = len(h.sent("alice"))
    await h.hub.on_authenticated(h.conns["alice"])
    pushed = [m for m in h.sent("alice")[n:] if m["type"] == "EXP_LAB"]
    assert pushed and all("view" in m["payload"]["lab"] for m in pushed), [m["type"] for m in h.sent("alice")[n:]]
    pack_notice = h.hub.packs["harbor-history"].practice_notice
    want = {"label": pack_notice.label, "text": pack_notice.text}
    views = [m["payload"]["lab"]["view"] for m in h.sent("alice") if m["type"] == "EXP_LAB" and "view" in m["payload"].get("lab", {})]
    views += list(find(r["payload"], "view"))
    assert views and all(v.get("notice") == want for v in views), views
    assert all(m["payload"]["lab"]["view"]["notice"] == want for m in pushed)
    items = [i for m in h.sent("alice") if m["type"] == "EXP_STATE" for i in find(m["payload"], "item") if isinstance(i, dict)]
    items += [i for i in find(r["payload"], "item") if isinstance(i, dict)]
    assert items and all(i.get("notice") == want for i in items), items
