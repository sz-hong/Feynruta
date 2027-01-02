"""G01 W5.15：LIST_ROOMS 的房間清單編碼一次、大廳變了才重編（QA W5.14：50 房時 LIST_ROOMS 佔 3.7–6.4 % CPU）。

快取鍵是清單上看得到的每個欄位（房號、模式、主題包與標題、人數、容量、狀態、目前步驟、exp_ai），每次請求比一次鍵
（50 房約 8 µs；重建＋編碼約 70 µs），所以不論大廳是哪條路徑改的都不會送出舊清單。req_id 每則請求各自的，不進快取；
清單本身沒有任何依使用者不同的部分。"""
from __future__ import annotations

import pytest

from backend import main
from backend.config import Settings
from backend.game.base import Step
from shared.protocol import CreateRoomPayload, JoinRoomPayload, parse_client_message, result


class Conn:
    def __init__(self, user):
        self.user, self.sent, self.replied = user, [], None

    async def send(self, message):
        if message.get("type") in ("RESULT", "ERROR"):
            self.replied = message.get("req_id")
        self.sent.append(main.encode(message))

    async def send_text(self, text):
        self.sent.append(text)


def expected(hub, req_id):
    rooms = hub.lobby.list_rooms()
    for r in rooms:
        r["exp_ai"] = hub.exp_ai_of(hub.lobby.rooms.get(r["code"]))
    return main.encode(result(req_id, {"rooms": rooms}))


@pytest.fixture
def hub(tmp_path):
    return main.Hub(Settings(db_path=str(tmp_path / "lr.db")))


async def ask(hub, user, req_id):
    conn = Conn(user)
    await hub._lobby(conn, parse_client_message({"type": "LIST_ROOMS", "req_id": req_id, "payload": {}}))
    assert conn.replied == req_id                         # 算是回覆了這則請求（protocol「未預期的例外」）
    return conn.sent[-1]


def _pack(hub):
    return next(iter(hub.packs))


async def test_the_list_is_built_once_until_the_lobby_changes(hub, monkeypatch):
    for i in range(5):
        hub.lobby.create_room(f"u{i}", CreateRoomPayload(mode="expedition", pack_id=_pack(hub), team_size=4))
    calls = []
    real = hub.lobby.list_rooms
    monkeypatch.setattr(hub.lobby, "list_rooms", lambda: calls.append(1) or real())
    got = [await ask(hub, "a", k) for k in range(1, 12)]
    assert len(calls) == 1                                # 只建過一次
    monkeypatch.undo()
    assert got == [expected(hub, k) for k in range(1, 12)]


async def test_each_change_shows_up_in_the_next_list(hub):
    p = _pack(hub)
    seen = []

    async def check(tag):
        got = await ask(hub, "watcher", len(seen) + 1)
        assert got == expected(hub, len(seen) + 1), tag
        assert got not in seen, f"{tag}: the list did not change"
        seen.append(got)

    await check("empty")
    room, _ = hub.lobby.create_room("a", CreateRoomPayload(mode="fib", pack_id=p, concept_ids=[
        hub.packs[p].concepts[0].concept_id], team_size=2))
    await check("create")
    hub.lobby.join_room("b", JoinRoomPayload(code=room.code, team="B"))
    await check("join")
    hub.lobby.leave_room("b")
    await check("leave")
    hub.lobby.join_room("b", JoinRoomPayload(code=room.code, team="B"))
    await check("join again")
    hub.lobby.start_game("a")
    await check("start")
    steps = [s for s in Step if s != room.game.step]
    room.game.step = steps[0]
    await check("step")
    room.team_size = 3
    await check("settings: capacity")
    room.status = "FINISHED"
    await check("end")
    hub.lobby.close_room(room)
    await check("closed")
    ex, _ = hub.lobby.create_room("c", CreateRoomPayload(mode="expedition", pack_id=p, team_size=4))
    await check("create expedition")
    ex.exp_ai = 1
    await check("exp_ai")


async def test_no_user_gets_another_requests_reply(hub):
    hub.lobby.create_room("a", CreateRoomPayload(mode="expedition", pack_id=_pack(hub), team_size=4))
    one = await ask(hub, "x", 41)
    two = await ask(hub, "y", 42)
    assert one == expected(hub, 41) and two == expected(hub, 42)
    assert '"req_id":41' in one and '"req_id":42' in two
    assert await ask(hub, "z", None) == expected(hub, None)
