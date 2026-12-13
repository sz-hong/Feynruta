"""REST 呼叫（註冊、登入、登出、主題包），使用 QNetworkAccessManager 非同步回呼。"""
from __future__ import annotations

import json
from typing import Callable, Optional

from PySide6.QtCore import QByteArray, QObject, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

Callback = Callable[[int, dict | list], None]

# 正式版連到的 Server。開發或區網自架時，用命令列參數或環境變數 FEYNRUTA_SERVER 覆寫（client/main.py）。
DEFAULT_SERVER = "https://feynruta.onrender.com"


class RestClient(QObject):
    def __init__(self, base_url: str = DEFAULT_SERVER, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.base_url = base_url.rstrip("/")
        self.token: Optional[str] = None
        self._nam = QNetworkAccessManager(self)

    def _request(self, method: str, path: str, body: Optional[dict], cb: Callback) -> None:
        req = QNetworkRequest(QUrl(self.base_url + path))
        req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        if self.token:
            req.setRawHeader(b"Authorization", f"Bearer {self.token}".encode())
        data = QByteArray(json.dumps(body or {}).encode())
        if method == "GET":
            reply = self._nam.get(req)
        else:
            reply = self._nam.post(req, data)

        def done() -> None:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            raw = bytes(reply.readAll().data())
            try:
                payload = json.loads(raw) if raw else {}
            except ValueError:
                payload = {}
            if reply.error() != QNetworkReply.NetworkError.NoError and not status:
                payload = {"code": "NETWORK_ERROR", "message": reply.errorString()}
            reply.deleteLater()
            cb(int(status), payload)

        reply.finished.connect(done)

    def register(self, username: str, password: str, cb: Callback) -> None:
        self._request("POST", "/auth/register", {"username": username, "password": password}, cb)

    def login(self, username: str, password: str, cb: Callback) -> None:
        def wrapped(status, payload):
            if status == 200:
                self.token = payload.get("token")
            cb(status, payload)

        self._request("POST", "/auth/login", {"username": username, "password": password}, wrapped)

    def logout(self, cb: Callback) -> None:
        self._request("POST", "/auth/logout", None, cb)
        self.token = None

    def packs(self, cb: Callback) -> None:
        self._request("GET", "/packs", None, cb)

    # M3：歷史與學習歷程
    def history(self, cb: Callback) -> None:
        self._request("GET", "/me/history", None, cb)

    def profile(self, cb: Callback) -> None:
        self._request("GET", "/me/profile", None, cb)

    def review(self, cb: Callback) -> None:
        self._request("GET", "/me/review", None, cb)

    def replay(self, session_id: int, cb: Callback) -> None:
        self._request("GET", f"/sessions/{session_id}/replay", None, cb)

    @property
    def ws_url(self) -> str:
        return self.base_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
