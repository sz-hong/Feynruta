"""G01 W3：REST body 上限以實際收到的位元組計算（deployment.md REST；DEFECT-1、eai-p0-review S-1）。

直接以 ASGI 呼叫，模擬分塊上傳（沒有 Content-Length、分多個 http.request 訊息），並確認超過 16 KB 後不再讀取。"""
from __future__ import annotations

import json

import pytest

main = pytest.importorskip("backend.main")


@pytest.fixture
def app(tmp_path, packs_dir):
    from backend.config import Settings
    return main.create_app(Settings(db_path=str(tmp_path / "r.db"), packs_dir=str(packs_dir)))


async def call(app, chunks, headers=()):
    """送出 chunks（每塊一個 http.request），回傳 (status, body, 被讀走的塊數)。"""
    queue = list(chunks)
    read = {"n": 0}
    sent: list[dict] = []

    async def receive():
        if not queue:
            return {"type": "http.disconnect"}
        read["n"] += 1
        body = queue.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(queue)}

    async def send(msg):
        sent.append(msg)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": "/auth/login", "raw_path": b"/auth/login", "query_string": b"",
             "root_path": "", "headers": [(b"content-type", b"application/json"), *headers],
             "client": ("127.0.0.1", 1234), "server": ("testserver", 80)}
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], body, read["n"]


async def test_chunked_body_over_16_kb_gets_413_and_reading_stops(app):
    chunks = [b'{"username":"abc","password":"'] + [b"x" * 10_000] * 100 + [b'"}']
    status, body, n = await call(app, chunks)
    assert status == 413
    assert json.loads(body)["code"] == "INVALID_MESSAGE"
    assert n <= 3                                   # 第 2 塊 10 KB 之後就超過 16 KB，不再讀


async def test_chunked_body_under_limit_is_processed(app):
    status, _, n = await call(app, [b'{"username":', b'"abc"}'])
    assert status == 422 and n == 2                 # 照常讀完並驗證（缺 password → 422，不是 413）


async def test_content_length_over_limit_still_413_without_reading(app):
    status, _, n = await call(app, [b"x" * 20_000], headers=[(b"content-length", b"20000")])
    assert status == 413 and n == 0
