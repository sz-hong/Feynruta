"""登入與註冊畫面（課程 Client 2）。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)


class LoginView(QWidget):
    login_requested = Signal(str, str, str)      # server, username, password
    register_requested = Signal(str, str, str)

    def __init__(self, server: str = "http://127.0.0.1:8000") -> None:
        super().__init__()
        self.setObjectName("LoginView")
        title = QLabel("<h2>拱心群島</h2><p>登入後開始遊戲</p>")
        self.server = QLineEdit(server)
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText("註冊時再輸入一次密碼")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        form = QFormLayout()
        form.addRow("伺服器", self.server)
        form.addRow("帳號", self.username)
        form.addRow("密碼", self.password)
        form.addRow("確認密碼", self.confirm)
        self.login_btn = QPushButton("登入")
        self.register_btn = QPushButton("註冊")
        self.login_btn.clicked.connect(self._login)
        self.register_btn.clicked.connect(self._register)
        self.password.returnPressed.connect(self._login)
        buttons = QHBoxLayout()
        buttons.addWidget(self.login_btn)
        buttons.addWidget(self.register_btn)
        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.message)
        layout.addStretch()

    def _login(self) -> None:
        self.login_requested.emit(self.server.text().strip(), self.username.text().strip(), self.password.text())

    def _register(self) -> None:
        if len(self.username.text().strip()) < 3:
            self.show_message("帳號至少 3 個字元。")
            return
        if len(self.password.text()) < 8:
            self.show_message("密碼至少 8 個字元。")
            return
        if self.password.text() != self.confirm.text():
            self.show_message("兩次輸入的密碼不一樣。")
            return
        self.register_requested.emit(self.server.text().strip(), self.username.text().strip(), self.password.text())

    def show_message(self, text: str) -> None:
        self.message.setText(text)
