"""主視窗與畫面切換（課程 Client 1）。"""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QStackedWidget, QStatusBar

from client.net.rest import RestClient
from client.net.ws import WsClient
from client.rules.validate import validate
from client.state.game_state import GameState
from client.ui.auth import LoginView
from client.ui.common import STATUS_TEXT, RuleCardDialog, error_text
from client.ui.game import GameView
from client.ui.learning import LearningView, ReplayDialog
from client.ui.lobby import CreateRoomDialog, LobbyView, RoomView, SoloDialog


class MainWindow(QMainWindow):
    def __init__(self, server: str = "http://127.0.0.1:8000") -> None:
        super().__init__()
        self.setWindowTitle("拱心群島 Feynruta")
        self.resize(1100, 720)
        self.state = GameState()
        self.rest = RestClient(server, self)
        self.ws = WsClient(self)
        self.packs: list[dict] = []

        self.stack = QStackedWidget()
        self.login_view = LoginView(server)
        self.lobby_view = LobbyView()
        self.room_view = RoomView()
        self.game_view = GameView(self.state, self.send)
        self.learning_view = LearningView()
        for v in (self.login_view, self.lobby_view, self.room_view, self.game_view, self.learning_view):
            self.stack.addWidget(v)
        self.setCentralWidget(self.stack)
        self.conn_label = QLabel(STATUS_TEXT["disconnected"])
        bar = QStatusBar()
        bar.addPermanentWidget(self.conn_label)
        self.setStatusBar(bar)

        self.login_view.login_requested.connect(self._login)
        self.login_view.register_requested.connect(self._register)
        self.lobby_view.refresh_requested.connect(self._refresh_rooms)
        self.lobby_view.create_requested.connect(self._create_room)
        self.lobby_view.join_requested.connect(self._join_room)
        self.lobby_view.logout_requested.connect(self._logout)
        self.lobby_view.solo_requested.connect(lambda: self._solo())
        self.lobby_view.learning_requested.connect(self._show_learning)
        self.learning_view.back_requested.connect(lambda: self.stack.setCurrentWidget(self.lobby_view))
        self.learning_view.replay_requested.connect(self._replay)
        self.learning_view.challenge_requested.connect(lambda pack, cid: self._solo((pack, cid)))
        self.room_view.start_requested.connect(lambda: self.ws.send("START_GAME", {}))
        self.room_view.leave_requested.connect(self._leave_room)
        self.game_view.back_to_lobby.connect(self._leave_room)
        self.game_view.show_rules.connect(lambda: RuleCardDialog(self).exec())
        self.ws.message.connect(self._on_message)
        self.ws.status_changed.connect(self._on_status)
        self.stack.setCurrentWidget(self.login_view)

    # ------------------------------------------------------------------ auth

    def _set_server(self, server: str) -> None:
        self.rest.base_url = server.rstrip("/")

    def _register(self, server: str, username: str, password: str) -> None:
        self._set_server(server)

        def done(status, payload):
            if status == 201:
                self.login_view.show_message("註冊成功，請登入。")
            else:
                self.login_view.show_message(error_text(payload.get("code", "NETWORK_ERROR")))

        self.rest.register(username, password, done)

    def _login(self, server: str, username: str, password: str) -> None:
        self._set_server(server)

        def done(status, payload):
            if status != 200:
                self.login_view.show_message(error_text(payload.get("code", "NETWORK_ERROR")))
                return
            self.state.reset()
            self.state.user = username
            self.state.connected = False
            self.ws.open(self.rest.ws_url, payload["token"])
            self.rest.packs(lambda s, p: setattr(self, "packs", p if s == 200 else []))
            self.stack.setCurrentWidget(self.lobby_view)

        self.rest.login(username, password, done)

    def _logout(self) -> None:
        self.ws.close()
        self.rest.logout(lambda *_: None)
        self.state.reset()
        self.stack.setCurrentWidget(self.login_view)

    # ------------------------------------------------------------------ lobby

    def _refresh_rooms(self) -> None:
        self.ws.send("LIST_ROOMS", {}, lambda m: self.lobby_view.set_rooms(m["payload"].get("rooms", []))
                     if m["type"] == "RESULT" else None)

    def _create_room(self) -> None:
        if not self.packs:
            self.lobby_view.message.setText("尚未取得主題包，請稍候再試。")
            return
        dialog = CreateRoomDialog(self.packs, self)
        if dialog.exec():
            self.ws.send("CREATE_ROOM", dialog.selected(), self._lobby_reply)

    def _solo(self, concept: Optional[tuple[str, str]] = None) -> None:
        if not self.packs:
            self.lobby_view.message.setText("尚未取得主題包，請稍候再試。")
            return
        dialog = SoloDialog(self.packs, self, concept)
        if dialog.exec():
            self.start_solo(dialog.selected())

    def start_solo(self, payload: dict) -> None:
        def reply(msg: dict) -> None:
            if msg["type"] == "ERROR":
                self.lobby_view.message.setText(error_text(msg["payload"]["code"]))
                self.stack.setCurrentWidget(self.lobby_view)
        self.ws.send("CREATE_ROOM", payload, reply)

    # ------------------------------------------------------------------ learning（M3）

    def _show_learning(self) -> None:
        self.stack.setCurrentWidget(self.learning_view)
        self.refresh_learning()

    def refresh_learning(self) -> None:
        self.rest.history(lambda s, p: self.learning_view.set_history(p) if s == 200 else None)
        self.rest.profile(lambda s, p: self.learning_view.set_profile(p) if s == 200 else None)
        self.rest.review(lambda s, p: self.learning_view.set_review(p) if s == 200 else None)

    def _replay(self, session_id: int) -> None:
        def done(status, payload):
            if status == 200:
                ReplayDialog(payload, self).exec()
            else:
                QMessageBox.warning(self, "無法重播", error_text(payload.get("code", "NETWORK_ERROR")))
        self.rest.replay(session_id, done)

    def _join_room(self, code: str, team: str) -> None:
        self.ws.send("JOIN_ROOM", {"code": code, "team": team}, self._lobby_reply)

    def _lobby_reply(self, msg: dict) -> None:
        if msg["type"] == "ERROR":
            self.lobby_view.message.setText(error_text(msg["payload"]["code"]))
        else:
            self.stack.setCurrentWidget(self.room_view)

    def _leave_room(self) -> None:
        self.ws.send("LEAVE_ROOM", {})
        user = self.state.user
        self.state.reset()
        self.state.user = user
        self.stack.setCurrentWidget(self.lobby_view)
        self._refresh_rooms()

    # ------------------------------------------------------------------ game

    def send(self, action: str, payload: dict) -> Optional[str]:
        problem = validate(action, payload, self.state.to_validation_context())
        if problem:
            return error_text(problem)

        def reply(msg: dict) -> None:
            if msg["type"] == "RESULT":
                self.state.note_sent(action, payload)
            else:
                self.game_view.status.setText(error_text(msg["payload"]["code"]))
            self.game_view.handle_reply(action, msg)

        self.ws.send(action, payload, reply)
        return None

    def _on_message(self, msg: dict) -> None:
        changed = self.state.apply(msg)
        t = msg.get("type")
        if t == "LOBBY_STATUS" and self.state.step is None:
            self.room_view.set_status(msg["payload"], self.state.user or "")
            self.stack.setCurrentWidget(self.room_view)
        elif self.state.step is not None and self.stack.currentWidget() in (self.room_view, self.lobby_view,
                                                                              self.learning_view):
            self.stack.setCurrentWidget(self.game_view)
        elif t == "SESSION_END" and self.state.step is None:
            QMessageBox.information(self, "場次結束", "建立者離開，場次已解散。")
            self.stack.setCurrentWidget(self.lobby_view)
        elif t == "KICKED":
            QMessageBox.warning(self, "已登出", "你的帳號在其他地方登入。")
            self.ws.close()
            self.stack.setCurrentWidget(self.login_view)
        if changed:
            self.game_view.refresh(changed)

    def _on_status(self, status: str) -> None:
        self.state.connected = status == "connected"
        self.conn_label.setText(STATUS_TEXT.get(status, status))
