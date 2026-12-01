"""大廳、建立場次、場次大廳（課程 Client 2、3；Server 2 的缺額顯示）。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt


class LobbyView(QWidget):
    refresh_requested = Signal()
    create_requested = Signal()
    join_requested = Signal(str, str)   # code, team
    logout_requested = Signal()
    solo_requested = Signal()
    learning_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("LobbyView")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["代號", "主題", "人數", "狀態", "目前步驟"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.code = QLineEdit()
        self.code.setPlaceholderText("場次代號")
        self.team = QComboBox()
        self.team.addItems(["A", "B"])
        refresh = QPushButton("重新整理")
        create = QPushButton("建立場次")
        join = QPushButton("加入")
        logout = QPushButton("登出")
        self.solo_btn = QPushButton("速橋（單人）")
        self.solo_btn.setObjectName("soloButton")
        self.learning_btn = QPushButton("學習歷程")
        self.learning_btn.setObjectName("learningButton")
        self.solo_btn.clicked.connect(self.solo_requested.emit)
        self.learning_btn.clicked.connect(self.learning_requested.emit)
        refresh.clicked.connect(self.refresh_requested.emit)
        create.clicked.connect(self.create_requested.emit)
        join.clicked.connect(lambda: self.join_requested.emit(self.code.text().strip().upper(), self.team.currentText()))
        logout.clicked.connect(self.logout_requested.emit)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.code.setText(self.table.item(r, 0).text()))
        row = QHBoxLayout()
        for w in (self.code, QLabel("隊伍"), self.team, join):
            row.addWidget(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("<h3>大廳</h3>"))
        top.addStretch()
        for w in (refresh, create, self.solo_btn, self.learning_btn, logout):
            top.addWidget(w)
        self.message = QLabel("")
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.message)

    def set_rooms(self, rooms: list[dict]) -> None:
        self.table.setRowCount(len(rooms))
        for i, r in enumerate(rooms):
            values = [r["code"], r["pack_title"], f'{r["members"]}/{r["capacity"]}',
                      "等待中" if r["status"] == "LOBBY" else "進行中", r.get("current_step") or "—"]
            for j, v in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))


class CreateRoomDialog(QDialog):
    def __init__(self, packs: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("建立場次")
        self.packs = packs
        self.pack = QComboBox()
        for p in packs:
            self.pack.addItem(p["title"], p["pack_id"])
        self.concepts = QListWidget()
        self.team_size = QSpinBox()
        self.team_size.setRange(1, 2)
        self.pack.currentIndexChanged.connect(self._fill_concepts)
        self._fill_concepts()
        form = QFormLayout(self)
        form.addRow("主題包", self.pack)
        form.addRow("概念（1–3 個）", self.concepts)
        form.addRow("每隊人數", self.team_size)
        self.ai_fill = QCheckBox("人數不足時由 AI 學徒補位")
        form.addRow("", self.ai_fill)
        self.message = QLabel("")
        form.addRow(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _fill_concepts(self) -> None:
        self.concepts.clear()
        if not self.packs:
            return
        for c in self.packs[self.pack.currentIndex()]["concepts"]:
            item = QListWidgetItem(c["title"])
            item.setData(Qt.ItemDataRole.UserRole, c["concept_id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if self.concepts.count() == 0 else Qt.CheckState.Unchecked)
            self.concepts.addItem(item)

    def selected(self) -> dict:
        ids = [self.concepts.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.concepts.count())
               if self.concepts.item(i).checkState() == Qt.CheckState.Checked]
        return {"pack_id": self.pack.currentData(), "concept_ids": ids, "team_size": self.team_size.value(),
                "ai_fill": self.ai_fill.isChecked()}

    def _accept(self) -> None:
        n = len(self.selected()["concept_ids"])
        if not 1 <= n <= 3:
            self.message.setText("請選 1 到 3 個概念。")
            return
        self.accept()


class RoomView(QWidget):
    start_requested = Signal()
    leave_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("RoomView")
        self.title = QLabel("<h3>場次大廳</h3>")
        self.team_a = QListWidget()
        self.team_b = QListWidget()
        self.missing = QLabel("")
        self.start = QPushButton("開始")
        leave = QPushButton("離開")
        self.start.clicked.connect(self.start_requested.emit)
        leave.clicked.connect(self.leave_requested.emit)
        teams = QHBoxLayout()
        for name, lst in (("A 隊", self.team_a), ("B 隊", self.team_b)):
            col = QVBoxLayout()
            col.addWidget(QLabel(name))
            col.addWidget(lst)
            teams.addLayout(col)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(leave)
        buttons.addWidget(self.start)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addLayout(teams)
        layout.addWidget(self.missing)
        layout.addLayout(buttons)

    def set_status(self, status: dict, me: str) -> None:
        self.title.setText(f"<h3>場次大廳　代號：{status.get('code', '')}</h3>")
        for lst, team in ((self.team_a, "A"), (self.team_b, "B")):
            lst.clear()
            for u in status.get("teams", {}).get(team, []):
                lst.addItem(u + ("（建立者）" if u == status.get("creator") else ""))
        missing = status.get("missing", 0)
        slots = status.get("ai_fill_slots", 0)
        if missing == 0:
            self.missing.setText("人數到齊，可以開始！")
        elif slots == missing:
            self.missing.setText(f"還缺 {missing} 人；現在開始的話由 AI 學徒補位。")
        else:
            self.missing.setText(f"還缺 {missing} 人才能開始。")
        is_creator = status.get("creator") == me
        self.start.setVisible(is_creator)
        self.start.setEnabled(bool(status.get("can_start")))


class SoloDialog(QDialog):
    """速橋（單人）：選一個概念；過渡階段可選無提示探測（interfaces §5.7）。"""

    def __init__(self, packs: list[dict], parent=None, concept: tuple[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("速橋（單人，約 11 分鐘）")
        self.pack = QComboBox()
        self.concept = QComboBox()
        self.packs = packs
        for p in packs:
            self.pack.addItem(p["title"], p["pack_id"])
        self.pack.currentIndexChanged.connect(self._fill)
        self.probe = QCheckBox("無提示探測（過渡 → 熟練的升級挑戰）")
        form = QFormLayout(self)
        form.addRow("主題包", self.pack)
        form.addRow("概念", self.concept)
        form.addRow("", self.probe)
        form.addRow(QLabel("學徒會問你 2 題，也會講一段有錯的迷霧講法讓你抓錯。"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._fill()
        if concept:
            i = self.pack.findData(concept[0])
            if i >= 0:
                self.pack.setCurrentIndex(i)
            j = self.concept.findData(concept[1])
            if j >= 0:
                self.concept.setCurrentIndex(j)

    def _fill(self) -> None:
        self.concept.clear()
        pack = next((p for p in self.packs if p["pack_id"] == self.pack.currentData()), None)
        for c in (pack or {}).get("concepts", []):
            self.concept.addItem(c["title"], c["concept_id"])

    def selected(self) -> dict:
        return {"pack_id": self.pack.currentData(), "concept_ids": [self.concept.currentData()], "team_size": 1,
                "mode": "solo", "probe": self.probe.isChecked()}
