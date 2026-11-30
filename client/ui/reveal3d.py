"""3D 揭曉（specs/client-ui.md §5、interfaces §4.9）：QWebEngineView 載入本機 reveal.html，
以 QWebChannel 傳入揭曉資料。QtWebEngine 無法使用時 available=False，由 GameView 改用 2D。"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Property, QObject, QUrl, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
REVEAL_HTML = WEB_DIR / "reveal.html"

try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineWidgets import QWebEngineView
    _WEBENGINE = True
except ImportError:  # pragma: no cover - 依安裝環境
    _WEBENGINE = False


class RevealBridge(QObject):
    """在 JavaScript 端的名稱是 `bridge`。"""

    revealChanged = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data = ""

    def _get(self) -> str:
        return self._data

    revealData = Property(str, _get, notify=revealChanged)

    def set_data(self, payload: dict) -> None:
        self._data = json.dumps(payload, ensure_ascii=False)
        self.revealChanged.emit(self._data)


class Reveal3DView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bridge = RevealBridge(self)
        self.last_payload: dict | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = None
        self.available = _WEBENGINE and REVEAL_HTML.exists()
        if self.available:
            try:
                self.view = QWebEngineView(self)
                self.channel = QWebChannel(self.view.page())
                self.channel.registerObject("bridge", self.bridge)
                self.view.page().setWebChannel(self.channel)
                self.view.setUrl(QUrl.fromLocalFile(str(REVEAL_HTML)))
                layout.addWidget(self.view)
            except Exception:  # pragma: no cover - 例如沒有 GPU 的環境
                self.available = False
                self.view = None
        if not self.available:
            layout.addWidget(QLabel("3D 揭曉無法使用，請改用 2D。"))

    def show_reveal(self, payload: dict) -> None:
        self.last_payload = payload
        self.bridge.set_data(payload)
