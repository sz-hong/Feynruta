"""學習歷程頁（specs/interfaces.md §5.7；FR-HIST、FR-REVIEW）。

分頁：歷史（場次與重播）、歷程（校準曲線、光點來源、階段）、獎章、複習（錯題本與到期概念）。
資料都來自 REST；個人資料只有本人看得到（game-rules §9）。
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QTabWidget,
    QVBoxLayout, QWidget,
)

from client.ui.reveal3d import Reveal3DView

TIER_NAMES = {"bronze": "銅", "silver": "銀", "gold": "金", "single": "達成"}
STAGE_NAMES = {"novice": "新手", "transition": "過渡", "expert": "熟練"}
VERDICT_MARK = {"ok": "✔", "partial": "◐", "wrong": "✖", "irrelevant": "無關", "pending": "暫定"}
REASON_NAMES = {"point_ok": "一次講對", "point_hint_ok": "用提示後講對", "chain": "因果鏈句", "question": "提問",
                "flag": "紅旗", "fog": "迷霧講法", "fog_clear": "迷霧沒有錯句且沒插", "repair": "修復",
                "review": "到期複習", "lesson": "錯題第 1 天再挑戰", "lesson_flip": "錯題第 7 天翻轉",
                "floor": "整場最低為 0", "session": "場次（舊紀錄）"}


class CalibrationChart(QWidget):
    """校準曲線：每場的平均校準得分（−3 到 +3），1.5 為準星門檻。"""

    def __init__(self, points: Optional[list] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.points: list[float] = self._values(points or [])
        self.setMinimumHeight(160)

    @staticmethod
    def _values(points: list) -> list[float]:
        """接受數字或 /me/profile 的 calibration_curve 項目（{"average": ...}）。"""
        return [float(p["average"] if isinstance(p, dict) else p) for p in points]

    def set_points(self, points: list) -> None:
        self.points = self._values(points)
        self.update()

    def _y(self, value: float, top: float, height: float) -> float:
        return top + (3 - value) / 6 * height

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        left, top, right, bottom = 36, 10, 10, 20
        pw, ph = max(1, w - left - right), max(1, h - top - bottom)
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(QPen(QColor("#999999"), 1))
        for v in (-3, 0, 3):
            y = self._y(v, top, ph)
            p.drawLine(left, int(y), w - right, int(y))
            p.drawText(2, int(y) + 4, f"{v:+d}")
        p.setPen(QPen(QColor("#d4a017"), 1, Qt.PenStyle.DashLine))
        y = self._y(1.5, top, ph)
        p.drawLine(left, int(y), w - right, int(y))
        if not self.points:
            p.setPen(QColor("#777777"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "還沒有押注紀錄")
            return
        n = len(self.points)
        step = pw / max(1, n - 1)
        pts = [QPointF(left + (i * step if n > 1 else pw / 2), self._y(max(-3, min(3, v)), top, ph))
               for i, v in enumerate(self.points)]
        p.setPen(QPen(QColor("#2e86c1"), 2))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        p.setBrush(QColor("#2e86c1"))
        for pt in pts:
            p.drawEllipse(pt, 3, 3)


class ReplayDialog(QDialog):
    """場次重播：每個概念的兩座橋與判定（2D），可切換 3D。"""

    def __init__(self, data: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("重播")
        self.resize(820, 560)
        self.data = data
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        score = data.get("score") or {}
        layout.addWidget(QLabel(f"亮度 {score.get('brightness', 0):.0f} / {score.get('max', 0)}　"
                                f"{'★' * int(score.get('stars', 0))}"))
        for c in data.get("concepts", []):
            self.list.addItem(QListWidgetItem(f"── {c.get('title', c['concept_id'])} ──"))
            stones = {s["stone_id"]: s for t in ("A", "B") for s in c.get("bridges", {}).get(t, [])}
            for v in c.get("verdicts", []):
                s = stones.get(v["stone_id"], {})
                who = f"（{s['author']}）" if s.get("author") else ""
                text = f"{v['team']} 隊 {VERDICT_MARK.get(v['verdict'], v['verdict'])} {s.get('text', '')}{who}"
                if v.get("correction"):
                    text += f"\n　更正：{v['correction']}"
                self.list.addItem(text)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list)
        self.view3d: Optional[Reveal3DView] = None
        self.toggle = QPushButton("看 3D 揭曉（第一個概念）")
        self.toggle.clicked.connect(self._toggle)
        layout.addWidget(self.toggle)
        layout.addWidget(self.stack, 1)

    def _toggle(self) -> None:
        if self.stack.currentWidget() is self.list and self.data.get("concepts"):
            if self.view3d is None:
                self.view3d = Reveal3DView()
                self.stack.addWidget(self.view3d)
            c = self.data["concepts"][0]
            stones = {s["stone_id"]: s for t in ("A", "B") for s in c.get("bridges", {}).get(t, [])}
            payload = {"order": [v["stone_id"] for v in c.get("verdicts", [])],
                       "verdicts": [{**v, "text": stones.get(v["stone_id"], {}).get("text", ""),
                                     "chain": stones.get(v["stone_id"], {}).get("chain", False)}
                                    for v in c.get("verdicts", [])]}
            if self.view3d.available:
                self.stack.setCurrentWidget(self.view3d)
                self.view3d.show_reveal(payload)
                self.toggle.setText("回到 2D 清單")
        else:
            self.stack.setCurrentWidget(self.list)
            self.toggle.setText("看 3D 揭曉（第一個概念）")


class LearningView(QWidget):
    back_requested = Signal()
    replay_requested = Signal(int)           # session_id
    challenge_requested = Signal(str, str)   # pack_id, concept_id

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("LearningView")
        self.tabs = QTabWidget()
        # 歷史
        self.history_list = QListWidget()
        self.history_list.itemDoubleClicked.connect(
            lambda it: self.replay_requested.emit(int(it.data(Qt.ItemDataRole.UserRole))))
        hist = QWidget()
        hl = QVBoxLayout(hist)
        hl.addWidget(QLabel("點兩下可以重播該場（只顯示橋，不顯示對手是誰寫的）"))
        hl.addWidget(self.history_list)
        # 歷程
        self.chart = CalibrationChart()
        self.profile_label = QLabel()
        self.profile_label.setWordWrap(True)
        prof = QWidget()
        pl = QVBoxLayout(prof)
        pl.addWidget(QLabel("<b>校準曲線</b>（每場平均；虛線 1.5 是準星門檻。只有你看得到，不作為成績）"))
        pl.addWidget(self.chart)
        pl.addWidget(self.profile_label, 1)
        # 獎章
        self.badge_list = QListWidget()
        # 複習
        self.review_list = QListWidget()
        self.review_list.itemDoubleClicked.connect(self._challenge_item)
        challenge = QPushButton("再挑戰選取的項目（速橋）")
        challenge.clicked.connect(lambda: self._challenge_item(self.review_list.currentItem()))
        rev = QWidget()
        rl = QVBoxLayout(rev)
        rl.addWidget(QLabel("錯題本：押 2–3 箱但沒講對的重點，第 1、7 天再挑戰。到期的概念依 1→3→7→14→30 天複習。"))
        rl.addWidget(self.review_list)
        rl.addWidget(challenge)
        for w, name in ((hist, "歷史"), (prof, "歷程"), (self.badge_list, "獎章"), (rev, "複習")):
            self.tabs.addTab(w, name)
        back = QPushButton("回大廳")
        back.clicked.connect(self.back_requested.emit)
        top = QHBoxLayout()
        top.addWidget(QLabel("<h3>學習歷程</h3>"))
        top.addStretch()
        top.addWidget(back)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.tabs, 1)

    # ------------------------------------------------------------------ data

    def set_history(self, rows: list[dict]) -> None:
        self.history_list.clear()
        for r in rows:
            mode = "速橋" if r.get("mode") == "solo" else "讀書會"
            item = QListWidgetItem(f"{(r.get('ended_at') or '')[:16].replace('T', ' ')}　{mode}　{r.get('pack_id')}　"
                                   f"{'★' * int(r.get('stars') or 0)}　光點 {r.get('xp', 0)}")
            item.setData(Qt.ItemDataRole.UserRole, r["session_id"])
            self.history_list.addItem(item)

    def set_profile(self, p: dict) -> None:
        self.chart.set_points([pt["average"] for pt in p.get("calibration_curve", [])])
        reasons = "".join(f"<li>{REASON_NAMES.get(k, k)}：{v:+d}</li>"
                          for k, v in sorted(p.get("xp_by_reason", {}).items(), key=lambda kv: -kv[1]))
        stages = "".join(f"<li>{s['pack_id']} / {s['chapter_id']}：{STAGE_NAMES.get(s['stage'], s['stage'])}"
                         f"{'（已通過探測）' if s.get('probe_passed') else ''}</li>" for s in p.get("stages", []))
        self.profile_label.setText(
            f"<p><b>累計光點</b> {p.get('total_xp', 0)}　<b>待複習</b> {p.get('due_reviews', 0)} 項</p>"
            f"<p><b>光點來源</b></p><ul>{reasons or '<li>尚無</li>'}</ul>"
            f"<p><b>各章節階段</b></p><ul>{stages or '<li>全部為新手</li>'}</ul>")
        self.badge_list.clear()
        for b in p.get("badges", []):
            tier = TIER_NAMES.get(b.get("tier"), "未獲得") if b.get("tier") else "未獲得"
            nxt = f"　下一階：{b['next']}" if b.get("next") is not None else ""
            self.badge_list.addItem(f"{b['name']}　{tier}　目前 {b.get('value')}{nxt}")

    def set_review(self, r: dict) -> None:
        self.review_list.clear()
        due_text = {"waiting": "未到期", "d1": "第 1 天再挑戰", "d7": "第 7 天再挑戰"}
        for e in r.get("lessons", []):
            item = QListWidgetItem(f"[{due_text.get(e['due'], e['due'])}] {e['concept_id']} / {e['point_id']}："
                                   f"{e.get('quote') or '（沒寫到）'}")
            item.setData(Qt.ItemDataRole.UserRole, (e["pack_id"], e["concept_id"]))
            self.review_list.addItem(item)
        for c in r.get("concepts_due", []):
            item = QListWidgetItem(f"[到期複習] {c['concept_id']}")
            item.setData(Qt.ItemDataRole.UserRole, (c["pack_id"], c["concept_id"]))
            self.review_list.addItem(item)

    def _challenge_item(self, item) -> None:
        if item is None:
            return
        pack_id, concept_id = item.data(Qt.ItemDataRole.UserRole)
        self.challenge_requested.emit(pack_id, concept_id)
