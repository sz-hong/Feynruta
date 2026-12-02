"""WebSocket 連線（課程 Client 3、5）。使用 Qt 事件驅動的 QWebSocket，不阻塞 GUI。"""
from __future__ import annotations

import json
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebSockets import QWebSocket

from shared.protocol import client_message

PING_INTERVAL_MS = 15_000
PONG_TIMEOUT_MS = 30_000
BACKOFF_SEC = [1, 2, 4, 8, 16, 30]


class WsClient(QObject):
    message = Signal(dict)          # Server 推送與回應
    status_changed = Signal(str)    # "connected" / "reconnecting" / "disconnected"

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.url = ""
        self.token = ""
        self._req = 0
        self._pending: dict[int, tuple[str, dict, Optional[Callable[[dict], None]]]] = {}
        self._sock: Optional[QWebSocket] = None
        self._authed = False
        self._want = False
        self._attempt = 0
        self._outbox: list[dict] = []
        self._ping = QTimer(self)
        self._ping.setInterval(PING_INTERVAL_MS)
        self._ping.timeout.connect(self._send_ping)
        self._pong_deadline = QTimer(self)
        self._pong_deadline.setSingleShot(True)
        self._pong_deadline.timeout.connect(self._on_pong_timeout)

    # ------------------------------------------------------------------ public

    def open(self, url: str, token: str) -> None:
        self.url, self.token, self._want, self._attempt = url, token, True, 0
        self._connect()

    def close(self) -> None:
        self._want = False
        self._ping.stop()
        if self._sock is not None:
            self._sock.close()

    def send(self, msg_type: str, payload: Optional[dict] = None,
             on_reply: Optional[Callable[[dict], None]] = None) -> int:
        self._req += 1
        msg = client_message(msg_type, payload or {}, req_id=self._req)
        self._pending[self._req] = (msg_type, msg["payload"], on_reply)
        if self._sock is not None and self._authed:
            self._sock.sendTextMessage(json.dumps(msg, ensure_ascii=False))
        else:
            self._outbox.append(msg)   # 尚未認證或重連中：認證成功後依序送出
        return self._req

    def fire(self, msg_type: str, payload: Optional[dict] = None) -> bool:
        """不需要回覆、可以丟掉的訊息（例如港口裡的船位置）：沒有 req_id，斷線時不排隊。"""
        if self._sock is None or not self._authed:
            return False
        msg = client_message(msg_type, payload or {})
        self._sock.sendTextMessage(json.dumps(msg, ensure_ascii=False))
        return True

    # ------------------------------------------------------------------ internals

    def _connect(self) -> None:
        if self._sock is not None:
            self._sock.deleteLater()
        self._authed = False
        sock = QWebSocket()
        sock.connected.connect(self._on_connected)
        sock.disconnected.connect(self._on_disconnected)
        sock.textMessageReceived.connect(self._on_text)
        sock.pong.connect(lambda *_: self._pong_deadline.stop())
        self._sock = sock
        sock.open(QUrl(self.url))

    def _on_connected(self) -> None:
        auth = client_message("AUTH", {"token": self.token}, req_id=0)
        self._sock.sendTextMessage(json.dumps(auth))

    def _on_text(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if msg.get("req_id") == 0 and not self._authed:
            if msg.get("type") == "RESULT":
                self._authed = True
                self._attempt = 0
                self._ping.start()
                self.status_changed.emit("connected")
                outbox, self._outbox = self._outbox, []
                for queued in outbox:
                    self._sock.sendTextMessage(json.dumps(queued, ensure_ascii=False))
            else:
                self._want = False
                self.status_changed.emit("disconnected")
            self.message.emit(msg)
            return
        rid = msg.get("req_id")
        if rid in self._pending:
            _, _, cb = self._pending.pop(rid)
            if cb:
                cb(msg)
        self.message.emit(msg)

    def pending_request(self, req_id: int) -> Optional[tuple[str, dict]]:
        item = self._pending.get(req_id)
        return (item[0], item[1]) if item else None

    def _send_ping(self) -> None:
        if self._sock is not None:
            self._sock.ping()
            if not self._pong_deadline.isActive():
                self._pong_deadline.start(PONG_TIMEOUT_MS)

    def _on_pong_timeout(self) -> None:
        if self._sock is not None:
            self._sock.abort()

    def _on_disconnected(self) -> None:
        self._ping.stop()
        self._pong_deadline.stop()
        self._authed = False
        if not self._want:
            self.status_changed.emit("disconnected")
            return
        self.status_changed.emit("reconnecting")
        delay = BACKOFF_SEC[min(self._attempt, len(BACKOFF_SEC) - 1)]
        self._attempt += 1
        QTimer.singleShot(delay * 1000, self._connect)
