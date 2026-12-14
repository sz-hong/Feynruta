"""G01：版本協商（SPEC-EXP-SYNC §5、protocol「EAI 草案」）與被踢下線（§6.2）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.tests.core_hub import Harness, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    made = []

    async def build(enabled=True, lab_pack=True, **kw):
        clock = FakeClock()
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=enabled, **kw), mono_clock=clock,
                       sleep_until=clock.sleep_until)
        if lab_pack is not None:
            monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: lab_pack)
        await hub.db.init()
        h = Harness(hub, clock)
        made.append(h)
        return h

    yield build
    for h in made:
        await h.hub.shutdown()


def payloads(h, user, t):
    return [m["payload"] for m in h.sent(user) if m["type"] == t]


async def create(h, user, mode="expedition", flag=True, **extra):
    body = {"mode": mode, "pack_id": "test-pack", "team_size": 4 if mode == "expedition" else 1, **extra}
    if flag:
        body["exp_ai_v1"] = True
    return await h.send(user, "CREATE_ROOM", body)


# ---------------------------------------------------------------- AUTH features

async def test_auth_advertises_feature_only_when_enabled(make):
    h = await make(enabled=True)
    await h.connect("alice")
    assert (await h.send("alice", "AUTH", {"token": "x"}))["payload"]["features"] == ["exp_ai_v1"]
    h2 = await make(enabled=False)
    await h2.connect("bob")
    assert "features" not in (await h2.send("bob", "AUTH", {"token": "x"}))["payload"]


def test_ws_auth_reply_carries_features(tmp_path, packs_dir):
    from fastapi.testclient import TestClient
    app = main.create_app(settings(tmp_path, packs_dir, exp_ai_enabled=True))
    with TestClient(app) as c:
        c.post("/auth/register", json={"username": "alice", "password": "password1"})
        token = c.post("/auth/login", json={"username": "alice", "password": "password1"}).json()["token"]
        with c.websocket_connect("/ws") as ws:
            ws.send_json({"type": "AUTH", "req_id": 1, "payload": {"token": token}})
            assert ws.receive_json()["payload"]["features"] == ["exp_ai_v1"]


# ---------------------------------------------------------------- 房間版本

async def test_ac_sync_21_disabled_server_makes_regular_rooms(make):
    """AC-SYNC-21：exp_ai_enabled = false → AUTH 沒有 features；建探險房帶 exp_ai_v1 → exp_ai = 0。"""
    h = await make(enabled=False)
    await h.connect("alice")
    assert "features" not in (await h.send("alice", "AUTH", {"token": "x"}))["payload"]
    r = await create(h, "alice")
    assert r["payload"]["exp_ai"] == 0 and h.room("alice").exp_ai == 0 and h.room("alice").game.exp_ai == 0


async def test_ac_sync_20_pack_without_activity_downgrades(make):
    """AC-SYNC-20：主題包沒有活動 → RESULT {code, exp_ai: 0}；清單中該房 exp_ai = 0。"""
    h = await make(lab_pack=None)                    # 用真的 pack_supports_lab；測試包沒有 activities
    await h.connect("alice")
    await h.connect("bob")
    r = await create(h, "alice")
    assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 0 and r["payload"]["code"]
    rooms = (await h.send("bob", "LIST_ROOMS"))["payload"]["rooms"]
    assert [x["exp_ai"] for x in rooms if x["code"] == r["payload"]["code"]] == [0]


async def test_extension_room_when_all_conditions_hold(make):
    h = await make()
    await h.connect("alice")
    await h.connect("bob")
    r = await create(h, "alice")
    assert r["payload"]["exp_ai"] == 1 and h.room("alice").game.exp_ai == 1
    rooms = (await h.send("bob", "LIST_ROOMS"))["payload"]["rooms"]
    assert [x["exp_ai"] for x in rooms if x["code"] == r["payload"]["code"]] == [1]
    assert payloads(h, "alice", "EXP_WORLD")[-1]["exp_ai"] == 1


async def test_without_client_flag_room_is_regular(make):
    h = await make()
    await h.connect("alice")
    r = await create(h, "alice", flag=False)
    assert r["payload"]["exp_ai"] == 0
    assert payloads(h, "alice", "EXP_WORLD")[-1]["exp_ai"] == 0


@pytest.mark.parametrize("mode,extra", [("daily", {}), ("fib", {"concept_ids": ["c1"]})])
async def test_other_modes_ignore_flag(make, mode, extra):
    """§5：daily、fib、naval 帶 exp_ai_v1: true 時忽略，房間一律 exp_ai = 0。"""
    h = await make()
    await h.connect("alice")
    r = await create(h, "alice", mode=mode, **extra)
    assert r["type"] == "RESULT" and r["payload"]["exp_ai"] == 0


async def test_ac_sync_19_old_client_cannot_join_extension_room(make):
    """AC-SYNC-19：擴充房 R1；丙在港口、存檔 3 燈火；JOIN_ROOM {fresh: true} 不帶 exp_ai_v1 →
    CLIENT_OUTDATED；存檔仍在；丙仍在港口；R1 人數不變。"""
    h = await make()
    await h.connect("alice")
    await h.connect("carol")
    code = (await create(h, "alice"))["payload"]["code"]
    await h.hub.db.save_expedition("carol", "test-pack", {"lights": 3})
    await h.send("carol", "HARBOR_ENTER")
    r = await h.send("carol", "JOIN_ROOM", {"code": code, "team": "A", "fresh": True})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "CLIENT_OUTDATED" and "exp_ai_v1" in r["payload"]["message"]
    assert await h.hub.db.get_expedition_save("carol", "test-pack") == {"lights": 3}
    assert "carol" in h.hub.harbor.boats and h.room("carol") is None
    assert len(h.hub.lobby.rooms[code].members()) == 1
    r = await h.send("carol", "JOIN_ROOM", {"code": code.lower(), "team": "A", "exp_ai_v1": True})
    assert r["type"] == "RESULT" and h.room("carol").code == code


async def test_new_client_joins_regular_room_normally(make):
    h = await make()
    await h.connect("alice")
    await h.connect("bob")
    code = (await create(h, "alice", flag=False))["payload"]["code"]
    assert (await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True}))["type"] == "RESULT"
    assert (await h.send("alice", "LEAVE_ROOM"))["type"] == "RESULT"


def test_pack_supports_lab_reads_concept_activities(tmp_path, packs_dir):
    hub = main.Hub(settings(tmp_path, packs_dir))
    lab = SimpleNamespace(model="solar_shadow")
    assert hub.pack_supports_lab(SimpleNamespace(concepts=[SimpleNamespace(activities=[lab])]))
    assert hub.pack_supports_lab(SimpleNamespace(concepts=[SimpleNamespace(activities=[{"model": "solar_shadow"}])]))
    assert not hub.pack_supports_lab(SimpleNamespace(concepts=[SimpleNamespace(activities=[])]))
    assert not hub.pack_supports_lab(SimpleNamespace(concepts=[SimpleNamespace()]))
    assert not hub.pack_supports_lab(None)


# ---------------------------------------------------------------- 被踢下線（§6.2）

async def island(h, *users):
    for u in users:
        await h.connect(u)
    code = (await create(h, users[0]))["payload"]["code"]
    for u in users[1:]:
        await h.send(u, "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
    return h.room(users[0])


@pytest.mark.parametrize("enabled", [True, False])
async def test_ac_sync_24_rest_kick_counts_as_disconnect_in_expedition(make, enabled):
    """AC-SYNC-24（Hub 部分）：REST 登入踢掉甲 → 舊連線收到 KICKED；乙收到 EXP_PLAYER_LEFT；grace_sec 後甲離島、存檔仍在。"""
    h = await make(enabled=enabled)
    room = await island(h, "alice", "bob")
    old = h.conns["alice"]
    await h.hub.kick("alice")
    assert old.ws.sent[-1]["type"] == "KICKED" and old.ws.closed == 4000
    assert any(m["type"] == "EXP_PLAYER_LEFT" and m["payload"]["user"] == "alice" for m in h.sent("bob"))
    assert "alice" in room.game.disconnected and "alice" in h.hub.grace_deadline
    await h.clock.advance(h.hub.settings.grace_sec + 1)
    assert h.room("alice") is None and "alice" not in room.game.players
    assert await h.hub.db.get_expedition_save("alice", "test-pack") is not None


async def test_rest_kick_then_auth_within_grace_reconnects(make):
    h = await make()
    room = await island(h, "alice", "bob")
    await h.hub.kick("alice")
    await h.clock.advance(10)
    await h.connect("alice")
    assert "alice" not in h.hub.grace_deadline and "alice" not in room.game.disconnected
    assert "EXP_WORLD" in h.types("alice")
    await h.clock.advance(120)
    assert h.room("alice") is room


async def test_ac_sync_23_ws_replacement_is_not_a_disconnect(make):
    """AC-SYNC-23（Hub 部分）：甲從另一條 WebSocket 以同一 token AUTH → 乙沒有收到 EXP_PLAYER_LEFT；沒有寬限。"""
    h = await make()
    room = await island(h, "alice", "bob")
    before = len(h.sent("bob"))
    await h.connect("alice")
    assert not any(m["type"] == "EXP_PLAYER_LEFT" for m in h.sent("bob")[before:])
    assert "alice" not in h.hub.grace_deadline and "alice" not in room.game.disconnected


async def test_rest_kick_in_other_modes_does_not_pause(make):
    """protocol §8.7：其他模式被踢不算離線、不暫停。"""
    h = await make()
    await h.connect("alice")
    await h.send("alice", "CREATE_ROOM", {"mode": "daily", "pack_id": "test-pack"})
    room = h.room("alice")
    await h.hub.kick("alice")
    assert not room.game.paused and "alice" not in h.hub.grace_deadline


def test_pack_supports_lab_with_real_content_packs(tmp_path, packs_dir):
    """§5：真正的主題包（content/packs 的 jh-science-seasons）有 solar_shadow → True；
    概念沒有 solar_shadow 活動的主題包 → False（測試包、以及把真包的活動拿掉）。"""
    from backend.packs.loader import load_packs
    real = load_packs("content/packs")["jh-science-seasons"]
    hub = main.Hub(settings(tmp_path, packs_dir))
    assert hub.pack_supports_lab(real) is True
    assert hub.pack_supports_lab(hub.packs["test-pack"]) is False
    stripped = real.model_copy(deep=True)
    for c in stripped.concepts:
        c.activities = []
    assert hub.pack_supports_lab(stripped) is False
    other = SimpleNamespace(concepts=[SimpleNamespace(activities=[SimpleNamespace(model="evidence_cards")])])
    assert hub.pack_supports_lab(other) is False
