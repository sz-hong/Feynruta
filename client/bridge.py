"""Python 與 3D 遊戲畫面之間的介面（interfaces §3.3）。

網頁端以 QWebChannel 取得物件 `game`：呼叫這裡的 slot 操作遊戲，監聽 `event` signal 取得狀態。
網頁只負責繪圖與收集輸入；連線、狀態、合法性檢查都在 MainWindow（Python）。
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Signal, Slot

from client.ui.common import RULE_CARD

if TYPE_CHECKING:  # pragma: no cover
    from client.app import MainWindow


def _default(o: Any):
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    return str(o)


def _load(text: str) -> dict:
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


class GameBridge(QObject):
    """在網頁端的名稱是 `game`。"""

    event = Signal(str)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.sent: list[dict] = []   # 送出過的事件（測試與除錯用，只保留最近 200 筆）

    def emit_event(self, kind: str, **data: Any) -> None:
        payload = {"kind": kind, **data}
        self.sent.append(payload)
        del self.sent[:-200]
        self.event.emit(json.dumps(payload, ensure_ascii=False, default=_default))

    # ------------------------------------------------------------------ 網頁 → Python

    @Slot()
    def ready(self) -> None:
        self.win.push_all()

    @Slot(str, str, str)
    def login(self, server: str, username: str, password: str) -> None:
        self.win._login(server, username, password)

    @Slot(str, str, str)
    def register(self, server: str, username: str, password: str) -> None:
        self.win._register(server, username, password)

    @Slot()
    def logout(self) -> None:
        self.win._logout()

    @Slot()
    def listRooms(self) -> None:  # noqa: N802 (網頁端命名)
        self.win._refresh_rooms()

    @Slot(str)
    def createRoom(self, payload: str) -> None:  # noqa: N802
        self.win.create_room(_load(payload))

    @Slot(str, str)
    def joinRoom(self, code: str, team: str) -> None:  # noqa: N802
        self.win._join_room(code.strip().upper(), team)

    @Slot(str)
    def single(self, payload: str) -> None:
        self.win.start_single(_load(payload))

    @Slot()
    def startGame(self) -> None:  # noqa: N802
        self.win.ws.send("START_GAME", {}, self.win._lobby_reply)

    @Slot()
    def leaveRoom(self) -> None:  # noqa: N802
        self.win._leave_room()

    @Slot(str, str, result=str)
    def send(self, action: str, payload: str) -> str:
        return self.win.send(action, _load(payload)) or ""

    @Slot(str)
    def showScreen(self, name: str) -> None:  # noqa: N802
        if name in ("lobby", "learning"):
            self.win.set_screen(name)
            if name == "lobby":
                self.win._refresh_rooms()
            # 圖書塔：learning.js enter() 會呼叫 loadLearning，這裡不再另外取（歷程 GET 有每分鐘上限）

    @Slot()
    def loadLearning(self) -> None:  # noqa: N802
        self.win.refresh_learning()

    @Slot(int)
    def replay(self, session_id: int) -> None:
        self.win._replay(session_id)

    # ------------------------------------------------------------------ 語音（G11，ADR-0002）：網頁只送按鍵與確認，收預覽文字

    @Slot(bool)
    def voiceEnable(self, on: bool) -> None:  # noqa: N802
        self.win.voice.enable(bool(on))

    @Slot()
    def voicePress(self) -> None:  # noqa: N802
        self.win.voice.press()

    @Slot()
    def voiceRelease(self) -> None:  # noqa: N802
        self.win.voice.release()

    @Slot(str)
    def voiceCancel(self, reason: str) -> None:  # noqa: N802
        self.win.voice.cancel(reason if reason in ("user", "blur", "leave") else "user")

    @Slot(str)
    def voiceTurn(self, key: str) -> None:  # noqa: N802
        self.win.voice.set_turn(key)

    @Slot(str, str, result=str)
    def voiceConfirm(self, action: str, payload: str) -> str:  # noqa: N802
        return self.win.voice.confirm(action, _load(payload)) or ""

    # 語音套件（PM-15）：只有玩家在安裝畫面按下才下載；FEYNRUTA_VOICE 關著時全部不做事
    @Slot()
    def voicePackInfo(self) -> None:  # noqa: N802
        if self.win.voice_pack is not None:
            self.win.voice_pack.push()

    @Slot()
    def voicePackInstall(self) -> None:  # noqa: N802
        if self.win.voice_pack is not None:
            self.win.voice_pack.install()

    @Slot()
    def voicePackCancel(self) -> None:  # noqa: N802
        if self.win.voice_pack is not None:
            self.win.voice_pack.cancel()

    @Slot()
    def voicePackRemove(self) -> None:  # noqa: N802
        if self.win.voice_pack is not None:
            self.win.voice_pack.remove()

    @Slot(bool)
    def readAloud(self, on: bool) -> None:  # noqa: N802
        self.win.voice.set_read_aloud(bool(on))

    @Slot(str)
    def say(self, text: str) -> None:
        self.win.voice.say(text)

    @Slot(str)
    def expedition(self, payload: str) -> None:
        self.win.start_expedition(_load(payload))

    @Slot(float, float, float)
    def expMove(self, x: float, z: float, heading: float) -> None:  # noqa: N802
        self.win.exp_move(x, z, heading)

    @Slot(float, float, float)
    def seaSteer(self, x: float, z: float, heading: float) -> None:  # noqa: N802
        self.win.sea_steer(x, z, heading)

    @Slot()
    def harborEnter(self) -> None:  # noqa: N802
        self.win.harbor_enter()

    @Slot()
    def harborLeave(self) -> None:  # noqa: N802
        self.win.harbor_leave()

    @Slot(float, float, float)
    def boatMove(self, x: float, z: float, heading: float) -> None:  # noqa: N802
        self.win.boat_move(x, z, heading)

    @Slot(result=str)
    def rules(self) -> str:
        return RULE_CARD
