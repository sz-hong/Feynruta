"""G01 W3perf2 回歸：斷線後的離線清理（離港 BOAT_LEFT、斷線寬限）一定要做完。

CI 偶發失敗 test_harbor::test_boat_leaves_on_disconnect_and_harbor_leave 的原因：Starlette 的 TestClient 關閉
WebSocket 時先送 websocket.disconnect，緊接著取消 ASGI 任務的 anyio CancelScope；anyio 的取消會在**每一個**
await 再送一次。pump 結束時要等處理 task（多一次讓出），取消就落在那裡，接著 Hub.on_disconnected 裡第一個
真正讓出的 await（送 BOAT_LEFT 給別人）也被取消：船留在港裡。伺服器關閉或連線任務因其他原因被取消時一樣。
這裡用同樣的 anyio CancelScope 重現，不靠時序運氣。"""
from __future__ import annotations

import asyncio

import anyio
import pytest
from starlette.websockets import WebSocketDisconnect

from backend.tests.core_hub import FakeWS, settings

main = pytest.importorskip("backend.main")


class YieldingWS(FakeWS):
    """送出時真的讓出一次（像 ASGI 的 send），取消才有機會落在這裡。"""

    async def send_text(self, text: str) -> None:
        await asyncio.sleep(0)
        await super().send_text(text)

    async def send_json(self, message: dict) -> None:
        await asyncio.sleep(0)
        await super().send_json(message)


async def no_close(code):
    pass


@pytest.fixture
async def hub(tmp_path, packs_dir):
    h = main.Hub(settings(tmp_path, packs_dir))
    await h.db.init()
    yield h
    await h.shutdown()


async def _connect(hub, user):
    conn = main.Connection(YieldingWS(), user)
    await hub.on_authenticated(conn)
    await hub.handle(conn, {"type": "HARBOR_ENTER", "req_id": 1, "payload": {}})
    return conn


async def test_disconnect_cleanup_finishes_even_if_the_endpoint_is_cancelled_right_after_the_disconnect(hub):
    alice, bob = await _connect(hub, "alice"), await _connect(hub, "bob")
    scope: list[anyio.CancelScope] = []

    async def receive():
        asyncio.get_running_loop().call_soon(scope[0].cancel)     # TestClient.__exit__：close 之後立刻 cs.cancel
        raise WebSocketDisconnect(1000)

    async def endpoint():
        with anyio.CancelScope() as cs:
            scope.append(cs)
            await main.serve(hub, bob, receive, no_close)

    await asyncio.wait_for(asyncio.create_task(endpoint()), 2)
    for _ in range(50):                                            # 清理可以在別的 task 做完，但一定要做完
        if any(m["type"] == "BOAT_LEFT" for m in alice.ws.sent):
            break
        await asyncio.sleep(0.01)
    assert {"type": "BOAT_LEFT", "req_id": None, "payload": {"user": "bob"}} in alice.ws.sent
    assert "bob" not in hub.harbor.boats and "bob" not in hub.connections


async def test_disconnect_cleanup_runs_once_on_a_normal_disconnect(hub):
    alice, bob = await _connect(hub, "alice"), await _connect(hub, "bob")

    async def receive():
        raise WebSocketDisconnect(1000)

    await main.serve(hub, bob, receive, no_close)
    left = [m for m in alice.ws.sent if m["type"] == "BOAT_LEFT"]
    assert left == [{"type": "BOAT_LEFT", "req_id": None, "payload": {"user": "bob"}}]
    assert "bob" not in hub.harbor.boats
