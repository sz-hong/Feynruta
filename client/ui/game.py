"""遊戲工作台（client-ui §2；課程 Client 3、4）。

畫面只讀 GameState，所有送出都經過 send()：先做合法性檢查，再交給網路層。
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QRadioButton, QStackedWidget, QTextEdit, QVBoxLayout,
    QWidget,
)

from client.state.game_state import GameState
from client.ui.reveal3d import Reveal3DView

STEP_NAMES = [("BET", "押"), ("EXPLAIN", "講"), ("QA", "問答"), ("REBET", "再押"), ("FLAG", "插旗"),
              ("DISCUSS", "討論"), ("MARK", "揭曉"), ("INTERLEAVE", "先做別的"), ("REPAIR", "修復"),
              ("SUMMARY", "結算")]
CARDS = [("must", "必問"), ("example", "舉例"), ("rephrase", "換句話說"), ("define", "定義"), ("cause", "因果（深層）"),
         ("consequence", "後果（深層）"), ("compare", "比較（深層）"), ("counter", "反例（深層）"), ("link", "連結（深層）")]
VERDICT_COLORS = {"ok": "#3c9a5f", "partial": "#c9a227", "wrong": "#c0392b", "irrelevant": "#7f8c8d", "pending": "#95a5a6"}
BADGE_TIERS = {"bronze": "銅", "silver": "銀", "gold": "金", "single": "達成"}
STAGE_NAMES = {"novice": "新手", "transition": "過渡", "expert": "熟練"}
VERDICT_NAMES = {"ok": "✔ 正確", "partial": "◐ 不完整", "wrong": "✖ 錯誤", "irrelevant": "無關", "pending": "暫定"}

SendFn = Callable[[str, dict], Optional[str]]


class PasteAwareEdit(QTextEdit):
    """攔截貼上（game-rules §13.4），記錄含貼上內容的行號。"""

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptRichText(False)
        self.pasted_lines: set[int] = set()

    def insertFromMimeData(self, source) -> None:  # noqa: N802 (Qt 命名)
        before = self.textCursor().blockNumber()
        super().insertFromMimeData(source)
        after = self.textCursor().blockNumber()
        self.pasted_lines.update(range(before, after + 1))

    def reset(self) -> None:
        self.clear()
        self.pasted_lines.clear()


class GameView(QWidget):
    back_to_lobby = Signal()
    show_rules = Signal()

    def __init__(self, state: GameState, send: SendFn) -> None:
        super().__init__()
        self.setObjectName("GameView")
        self.state = state
        self._send = send
        self.step_bar = QLabel()
        self.status = QLabel()
        self.status.setWordWrap(True)
        rules = QPushButton("規則")
        rules.clicked.connect(self.show_rules.emit)
        top = QHBoxLayout()
        top.addWidget(self.step_bar, 1)
        top.addWidget(rules)

        self.my_bridge = QListWidget()
        self.opp_bridge = QListWidget()
        bridges = QVBoxLayout()
        self.my_label = QLabel("我們的橋")
        self.opp_label = QLabel("對方的橋（點選以提問或插旗）")
        for w in (self.my_label, self.my_bridge, self.opp_label, self.opp_bridge):
            bridges.addWidget(w)
        bridges.addWidget(self._build_reveal_box(), 2)

        self.panels = QStackedWidget()
        self._build_panels()
        body = QHBoxLayout()
        left = QWidget()
        left.setLayout(bridges)
        body.addWidget(left, 1)
        body.addWidget(self.panels, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(body, 1)
        layout.addWidget(self.status)

    # ------------------------------------------------------------------ reveal（M2：3D／2D）

    def _build_reveal_box(self) -> QWidget:
        self.reveal_box = QGroupBox("揭曉")
        layout = QVBoxLayout(self.reveal_box)
        self.toggle3d = QPushButton("切換成 2D")
        self.toggle3d.setObjectName("toggle3d")
        self.toggle3d.clicked.connect(self._toggle_3d)
        self.reveal_stack = QStackedWidget()
        self.reveal_2d = QListWidget()
        self.reveal_stack.addWidget(self.reveal_2d)
        self.reveal_3d: Optional[Reveal3DView] = None   # 第一次揭曉時才建立（載入網頁較慢）
        self.use_3d = True
        self.last_reveal: Optional[dict] = None
        layout.addWidget(self.toggle3d)
        layout.addWidget(self.reveal_stack, 1)
        self.reveal_box.setVisible(False)
        return self.reveal_box

    def _toggle_3d(self) -> None:
        self.use_3d = not self.use_3d
        self._show_reveal_widget()

    def _show_reveal_widget(self) -> None:
        if self.use_3d and self.reveal_3d is None and self.last_reveal is not None:
            self.reveal_3d = Reveal3DView()
            self.reveal_stack.addWidget(self.reveal_3d)
        use_3d = self.use_3d and self.reveal_3d is not None and self.reveal_3d.available
        self.toggle3d.setText("切換成 2D" if self.use_3d else "切換成 3D")
        if use_3d:
            self.reveal_stack.setCurrentWidget(self.reveal_3d)
            if self.last_reveal is not None:
                self.reveal_3d.show_reveal(self.last_reveal)
        else:
            self.reveal_stack.setCurrentWidget(self.reveal_2d)

    def _reveal_payload(self) -> dict:
        """REVEAL payload 加上石頭文字（3D 與 2D 都要顯示句子）。"""
        s = self.state
        stones = {st["stone_id"]: st for t in ("A", "B") for st in (s.bridges or {}).get(t, [])}
        reveal = dict(s.reveal or {})
        reveal["verdicts"] = [{**v, "text": stones.get(v["stone_id"], {}).get("text", ""),
                               "chain": stones.get(v["stone_id"], {}).get("chain", False)}
                              for v in reveal.get("verdicts", [])]
        return reveal

    def _update_reveal(self) -> None:
        self.last_reveal = self._reveal_payload()
        self.reveal_2d.clear()
        for v in self.last_reveal["verdicts"]:
            text = f"{v['team']} 隊｜{VERDICT_NAMES.get(v['verdict'], v['verdict'])}｜{v['text']}"
            if v.get("correction"):
                text += f"\n　更正：{v['correction']}"
            elif v.get("note"):
                text += f"\n　{v['note']}"
            item = QListWidgetItem(text)
            item.setForeground(QColor(VERDICT_COLORS.get(v["verdict"], "#95a5a6")))
            self.reveal_2d.addItem(item)
        self.reveal_box.setVisible(True)
        self._show_reveal_widget()

    # ------------------------------------------------------------------ send

    def send(self, action: str, payload: dict) -> None:
        problem = self._send(action, payload)
        if problem:
            self.status.setText(problem)

    def selected_opponent_stone(self) -> Optional[str]:
        item = self.opp_bridge.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    # ------------------------------------------------------------------ panels

    def _build_panels(self) -> None:
        self.waiting = QLabel("等待其他人完成這一步…")
        self.waiting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bet_panel = self._bet_panel()
        self.explain_panel = self._explain_panel()
        self.qa_panel = self._qa_panel()
        self.flag_panel = self._flag_panel()
        self.mark_panel = self._mark_panel()
        self.interleave_panel = self._interleave_panel()
        self.repair_panel = self._repair_panel()
        self.summary_panel = self._summary_panel()
        for p in (self.waiting, self.bet_panel, self.explain_panel, self.qa_panel, self.flag_panel,
                  self.mark_panel, self.interleave_panel, self.repair_panel, self.summary_panel):
            self.panels.addWidget(p)

    def _bet_panel(self) -> QWidget:
        box = QGroupBox("押：你有多確定能把負責的重點講對？")
        self.bet_form = QFormLayout(box)
        self.bet_combos: dict[str, QComboBox] = {}
        return box

    def _fill_bets(self) -> None:
        while self.bet_form.rowCount():
            self.bet_form.removeRow(0)
        self.bet_combos = {}
        meta = self.state.meta
        if meta.get("primer") and self.state.step == "BET":
            primer = QLabel(f"<b>預習短文</b>（只在第一次出現）：{meta['primer']}")
            primer.setWordWrap(True)
            self.bet_form.addRow(primer)
        if meta.get("bet_mode") == "single":
            names = {p["point_id"]: p.get("name") for p in self.state.assignment.get(self.state.concept_id, [])}
            sampled = meta.get("sampled")
            if sampled:
                text = "系統會抽查：" + "、".join(names.get(pid) or pid for pid in sampled)
            else:
                text = "系統會抽查 2 條重點，揭曉時才告訴你是哪 2 條。"
            note = QLabel(text + "　只押一次，這個押注對 2 條抽查各計一次。")
            note.setWordWrap(True)
            self.bet_form.addRow(note)
            combo = QComboBox()
            combo.addItems(["1 箱：不太確定", "2 箱：大概懂", "3 箱：非常確定"])
            combo.setCurrentIndex(1)
            self.bet_combos["*"] = combo
            self.bet_form.addRow("押注", combo)
            btn = QPushButton("送出押注")
            btn.clicked.connect(self._submit_bet)
            self.bet_form.addRow(btn)
            return
        for p in self.state.assignment.get(self.state.concept_id, []):
            combo = QComboBox()
            combo.addItems(["1 箱：不太確定", "2 箱：大概懂", "3 箱：非常確定"])
            combo.setCurrentIndex(1)
            self.bet_combos[p["point_id"]] = combo
            self.bet_form.addRow(p.get("name") or p["point_id"], combo)
        btn = QPushButton("送出押注")
        btn.clicked.connect(self._submit_bet)
        self.bet_form.addRow(btn)

    def _submit_bet(self) -> None:
        stage = "pre" if self.state.step == "BET" else "post"
        bets = [{"point_id": pid, "level": c.currentIndex() + 1} for pid, c in self.bet_combos.items()
                if pid == "*" or pid not in self.state.hinted_points or stage == "pre"]
        self.send("BET", {"concept_id": self.state.concept_id, "stage": stage, "bets": bets})

    def _explain_panel(self) -> QWidget:
        box = QGroupBox("講：不看資料，一行一句，講解這個概念")
        layout = QVBoxLayout(box)
        self.points_hint = QLabel()
        self.points_hint.setWordWrap(True)
        self.stones_edit = PasteAwareEdit()
        self.stones_edit.setPlaceholderText("每一行是一塊石頭（一句話，最多 80 字）")
        self.chain_edit = QLineEdit()
        self.chain_edit.setPlaceholderText("因為……所以……（把重點連起來）")
        hint_row = QHBoxLayout()
        self.hint_point = QComboBox()
        self.hint_keyword = QLineEdit()
        self.hint_keyword.setPlaceholderText("先猜一個關鍵詞")
        hint_btn = QPushButton("燈塔（提示）")
        hint_btn.clicked.connect(self._use_hint)
        for w in (self.hint_point, self.hint_keyword, hint_btn):
            hint_row.addWidget(w)
        submit = QPushButton("送出講解")
        submit.clicked.connect(self._submit_stones)
        layout.addWidget(self.points_hint)
        layout.addWidget(self.stones_edit, 1)
        layout.addWidget(QLabel("因果鏈句"))
        layout.addWidget(self.chain_edit)
        layout.addLayout(hint_row)
        layout.addWidget(submit)
        return box

    def _use_hint(self) -> None:
        pid = self.hint_point.currentData()
        self.send("USE_HINT", {"concept_id": self.state.concept_id, "point_id": pid,
                               "predicted_keyword": self.hint_keyword.text().strip()})

    def _submit_stones(self) -> None:
        lines = [ln.strip() for ln in self.stones_edit.toPlainText().split("\n")]
        stones, pasted, index = [], [], 0
        for i, ln in enumerate(lines):
            if not ln:
                continue
            stones.append({"kind": "text", "text": ln})
            if i in self.stones_edit.pasted_lines:
                pasted.append(index)
            index += 1
        self.send("SUBMIT_STONES", {"concept_id": self.state.concept_id, "stones": stones,
                                    "chain": self.chain_edit.text().strip(),
                                    "input": {"pasted_stones": pasted}})

    def _qa_panel(self) -> QWidget:
        box = QGroupBox("問答：點對方的一句話提問；回答對方問我們的問題")
        layout = QVBoxLayout(box)
        self.card = QComboBox()
        for value, name in CARDS:
            self.card.addItem(name, value)
        self.question = QLineEdit()
        self.question.setPlaceholderText("問題（至少 8 個字）")
        ask = QPushButton("提問")
        ask.clicked.connect(self._ask)
        self.incoming = QListWidget()
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("回答選取的問題")
        answer = QPushButton("回答")
        answer.clicked.connect(self._answer)
        layout.addWidget(QLabel("問題卡"))
        layout.addWidget(self.card)
        layout.addWidget(self.question)
        layout.addWidget(ask)
        layout.addWidget(QLabel("對方問我們的問題"))
        layout.addWidget(self.incoming, 1)
        layout.addWidget(self.answer)
        layout.addWidget(answer)
        return box

    def _ask(self) -> None:
        self.send("ASK", {"concept_id": self.state.concept_id, "target_stone_id": self.selected_opponent_stone(),
                          "card": self.card.currentData(), "text": self.question.text().strip()})

    def _answer(self) -> None:
        item = self.incoming.currentItem()
        if item is None:
            self.status.setText("請先選一個問題。")
            return
        self.send("ANSWER", {"question_id": item.data(Qt.ItemDataRole.UserRole), "text": self.answer.text().strip()})

    def _flag_panel(self) -> QWidget:
        box = QGroupBox("插旗：一面給對方的橋、一面給迷霧講法")
        layout = QVBoxLayout(box)
        self.no_opp_flag = QCheckBox("不插對方的橋（不插不扣分）")
        self.fog_list = QListWidget()
        self.reason_box = QVBoxLayout()
        self.reason_group = QButtonGroup(self)
        self.flag_btn = QPushButton("暗插紅旗")
        self.flag_btn.clicked.connect(self._place_flags)
        self.chat_view = QListWidget()
        self.chat_edit = QLineEdit()
        self.chat_edit.setPlaceholderText("討論（1 分鐘）")
        self.chat_edit.returnPressed.connect(self._chat)
        layout.addWidget(QLabel("對方的橋：在左邊選一句"))
        layout.addWidget(self.no_opp_flag)
        self.fog_help = QLabel("迷霧講法（標紅的那句是錯的，選出原因）")
        self.fog_help.setWordWrap(True)
        self.fog_reason_text = QLineEdit()
        self.fog_reason_text.setPlaceholderText("或自己寫為什麼錯")
        self.fog_reason_text.setVisible(False)
        layout.addWidget(self.fog_help)
        layout.addWidget(self.fog_list)
        layout.addLayout(self.reason_box)
        layout.addWidget(self.fog_reason_text)
        layout.addWidget(self.flag_btn)
        layout.addWidget(QLabel("討論"))
        layout.addWidget(self.chat_view, 1)
        layout.addWidget(self.chat_edit)
        return box

    def _fill_fog(self) -> None:
        self.fog_list.clear()
        for b in self.reason_group.buttons():
            self.reason_group.removeButton(b)
            b.deleteLater()
        fog = self.state.fog or {}
        marked = fog.get("marked_sentence_id")
        self.fog_reason_text.setVisible(fog.get("stage") == "transition")
        if marked:
            self.fog_help.setText("迷霧講法（標紅的那句是錯的，選出原因）")
        elif fog.get("stage") == "expert":
            self.fog_help.setText("迷霧講法：可能有 0–2 句錯。點選你認為錯的一句，沒把握就不要選。")
        else:
            self.fog_help.setText("迷霧講法：有一句錯。點選那一句，再選原因或自己寫為什麼錯。")
        for s in fog.get("sentences", []):
            item = QListWidgetItem(s["text"])
            item.setData(Qt.ItemDataRole.UserRole, s["sentence_id"])
            if s["sentence_id"] == marked:
                item.setForeground(QColor("#c0392b"))
            self.fog_list.addItem(item)
        for i, text in enumerate(fog.get("reason_choices", [])):
            rb = QRadioButton(text)
            self.reason_group.addButton(rb, i)
            self.reason_box.addWidget(rb)

    def _place_flags(self) -> None:
        final = self.state.step == "DISCUSS"
        opp = None if self.no_opp_flag.isChecked() else self.selected_opponent_stone()
        choice = self.reason_group.checkedId()
        fog = self.state.fog or {}
        sentence = None
        if not fog.get("marked_sentence_id"):
            item = self.fog_list.currentItem()
            sentence = item.data(Qt.ItemDataRole.UserRole) if item else None
        text = self.fog_reason_text.text().strip() if self.fog_reason_text.isVisible() else ""
        reason = None
        if choice >= 0 or text:
            reason = {"choice": choice if choice >= 0 else None, "text": text or None}
        payload = {"concept_id": self.state.concept_id, "final": final, "opponent_stone_id": opp,
                   "fog_reason": reason}
        if sentence:
            payload["fog_sentence_id"] = sentence
        self.send("PLACE_FLAGS", payload)

    def _chat(self) -> None:
        text = self.chat_edit.text().strip()
        self.send("CHAT", {"text": text})
        self.chat_edit.clear()

    def _mark_panel(self) -> QWidget:
        box = QGroupBox("揭曉（對照模式）：對照答案卡，標記自己每一句")
        layout = QVBoxLayout(box)
        self.answer_card_label = QLabel()
        self.answer_card_label.setWordWrap(True)
        self.mark_form = QFormLayout()
        self.mark_rows: dict[str, tuple[QComboBox, QComboBox]] = {}
        dispute = QPushButton("質疑對方選取的這一句")
        dispute.clicked.connect(lambda: self.send("DISPUTE", {"stone_id": self.selected_opponent_stone()}))
        submit = QPushButton("送出自評")
        submit.clicked.connect(self._self_mark)
        self.reveal_list = QListWidget()
        layout.addWidget(self.answer_card_label)
        layout.addLayout(self.mark_form)
        layout.addWidget(dispute)
        layout.addWidget(submit)
        layout.addWidget(QLabel("揭曉結果"))
        layout.addWidget(self.reveal_list, 1)
        return box

    def _fill_mark(self) -> None:
        while self.mark_form.rowCount():
            self.mark_form.removeRow(0)
        self.mark_rows = {}
        card = self.state.answer_card or {}
        self.answer_card_label.setText("<b>答案卡</b><br>" + "<br>".join(
            f"・{p['name']}：{p['content']}" for p in card.get("points", [])))
        team = self.state.my_team
        for s in (self.state.bridges or {}).get(team, []):
            if s.get("author") != self.state.user:
                continue
            point = QComboBox()
            point.addItem("（不對應任何重點）", None)
            for p in card.get("points", []):
                point.addItem(p["name"], p["point_id"])
            verdict = QComboBox()
            for value in ("ok", "partial", "wrong", "irrelevant"):
                verdict.addItem(VERDICT_NAMES[value], value)
            row = QHBoxLayout()
            row.addWidget(point)
            row.addWidget(verdict)
            holder = QWidget()
            holder.setLayout(row)
            label = ("因果鏈句：" if s.get("chain") else "") + s["text"]
            self.mark_form.addRow(label[:24], holder)
            self.mark_rows[s["stone_id"]] = (point, verdict)

    def _self_mark(self) -> None:
        marks = [{"stone_id": sid, "point_id": p.currentData(), "verdict": v.currentData()}
                 for sid, (p, v) in self.mark_rows.items()]
        self.send("SELF_MARK", {"concept_id": self.state.concept_id, "marks": marks})

    def _interleave_panel(self) -> QWidget:
        box = QGroupBox("先做別的：回答一題複習題")
        layout = QVBoxLayout(box)
        self.interleave_prompt = QLabel()
        self.interleave_prompt.setWordWrap(True)
        self.interleave_edit = QTextEdit()
        submit = QPushButton("送出")
        submit.clicked.connect(lambda: self.send("INTERLEAVE_ANSWER", {
            "item_id": (self.state.interleave_item or {}).get("item_id"),
            "text": self.interleave_edit.toPlainText().strip()}))
        layout.addWidget(self.interleave_prompt)
        layout.addWidget(self.interleave_edit, 1)
        layout.addWidget(submit)
        return box

    def _repair_panel(self) -> QWidget:
        box = QGroupBox("修復：不看資料，重講錯的和漏的")
        layout = QVBoxLayout(box)
        self.repair_form = QFormLayout()
        self.repair_rows: list[tuple[dict, QLineEdit, Optional[QLineEdit]]] = []
        self.flag_rows: list[tuple[dict, QCheckBox]] = []
        submit = QPushButton("送出修復")
        submit.clicked.connect(self._repair)
        layout.addLayout(self.repair_form)
        layout.addWidget(submit)
        layout.addStretch()
        return box

    def _fill_repair(self) -> None:
        while self.repair_form.rowCount():
            self.repair_form.removeRow(0)
        self.repair_rows, self.flag_rows = [], []
        todo = self.state.repair_todo or {"items": [], "flags_on_me": []}
        if not todo["items"]:
            self.repair_form.addRow(QLabel("沒有需要修復的地方，直接送出即可。"))
        for item in todo["items"]:
            text = QLineEdit()
            text.setPlaceholderText("重新講對")
            why = None
            label = "因果鏈句" if item["chain"] else f"重點 {item['point_id']}"
            self.repair_form.addRow(label, text)
            if item.get("needs_why"):
                why = QLineEdit()
                why.setPlaceholderText("為什麼原本的說法是錯的")
                self.repair_form.addRow("為什麼錯", why)
            self.repair_rows.append((item, text, why))
        for f in todo.get("flags_on_me", []):
            agree = QCheckBox(f"同意對方在 {f['stone_id']} 插的紅旗")
            self.repair_form.addRow(agree)
            self.flag_rows.append((f, agree))

    def _repair(self) -> None:
        items = []
        for item, text, why in self.repair_rows:
            if text.text().strip():
                items.append({"point_id": item["point_id"], "chain": item["chain"], "text": text.text().strip(),
                              "why_wrong": why.text().strip() if why else None})
        flags = [{"flag_id": f["flag_id"], "agree": cb.isChecked()} for f, cb in self.flag_rows]
        self.send("REPAIR", {"items": items, "flag_responses": flags})

    def _summary_panel(self) -> QWidget:
        box = QGroupBox("結算")
        layout = QVBoxLayout(box)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        back = QPushButton("回到大廳")
        back.clicked.connect(self.back_to_lobby.emit)
        layout.addWidget(self.summary_label, 1)
        self.learning_label = QLabel()
        self.learning_label.setWordWrap(True)
        layout.addWidget(self.learning_label)
        layout.addWidget(back)
        return box

    # ------------------------------------------------------------------ refresh

    def refresh(self, changed: set[str]) -> None:
        s = self.state
        bar = []
        for value, name in STEP_NAMES:
            bar.append(f"<b style='color:#d35400'>{name}</b>" if value == s.step else name)
        concept = next((c["title"] for c in s.concepts if c["concept_id"] == s.concept_id), "")
        self.step_bar.setText(f"<b>{concept}</b>　" + " › ".join(bar))
        if s.paused:
            self.status.setText("場次暫停中：有人斷線，等待重新連線…")
        if changed & {"bridges", "reveal", "concept_id"}:
            self._fill_bridges()
        if changed & {"questions"}:
            self._fill_incoming()
        if changed & {"chat"}:
            self.chat_view.clear()
            for c in s.chat:
                self.chat_view.addItem(f"{c['from']}：{c['text']}")
        if changed & {"fog"}:
            self._fill_fog()
        if changed & {"reveal"}:
            self._fill_reveal()
            if self.state.reveal:
                self._update_reveal()
        if changed & {"learning_update"} and s.learning_update:
            lu = s.learning_update
            lines = []
            for b in lu.get("new_badges", []):
                lines.append(f"🏅 新獎章：{b['name']}（{BADGE_TIERS.get(b['tier'], b['tier'])}）")
            for a in lu.get("xp_awarded", []):
                lines.append(f"複習光點 +{a['amount']}")
            if lu.get("lesson_added"):
                lines.append(f"錯題本新增 {lu['lesson_added']} 筆，明天與第 7 天會提醒你再挑戰。")
            for c in lu.get("stage_changes", []):
                lines.append(f"章節 {c['chapter_id']}：{STAGE_NAMES.get(c['from'], c['from'])} → {STAGE_NAMES.get(c['to'], c['to'])}")
            self.learning_label.setText("<br>".join(lines) or "本場沒有新的學習紀錄更新。")
        if changed & {"ai_status"} and s.ai_status:
            st = s.ai_status
            if st.get("state") == "fallback":
                self.status.setText("AI 暫時無法使用，改為對照模式。")
            elif st.get("state") == "retrying":
                self.status.setText(f"AI 判定中（第 {st.get('attempt')} 次嘗試）…")
            else:
                self.status.setText("AI 判定中…")
        if changed & {"step", "actors", "concept_id"}:
            self._switch_panel()
        if changed & {"score"} and s.score:
            sc = s.score
            items = "".join(f"<li>{i['reason']}：{i['amount']:+d}</li>" for i in sc.get("xp_items", []))
            self.summary_label.setText(
                f"<h3>亮度 {sc.get('brightness', 0):.0f} / {sc.get('max', 0)}　{'★' * sc.get('stars', 0)}</h3>"
                f"<p>你的光點：{sc.get('xp', 0)}　校準得分：{sc.get('calibration', 0)}（只有你看得到）</p><ul>{items}</ul>")

    def _switch_panel(self) -> None:
        s = self.state
        if s.step == "SUMMARY":
            self.panels.setCurrentWidget(self.summary_panel)
            return
        if s.user not in s.actors:
            self.panels.setCurrentWidget(self.waiting)
            return
        if s.step in ("BET", "REBET"):
            self._fill_bets()
            self.panels.setCurrentWidget(self.bet_panel)
        elif s.step == "EXPLAIN":
            self.stones_edit.reset()
            self.chain_edit.clear()
            pts = s.assignment.get(s.concept_id, [])
            if pts and all(p.get("name") is None for p in pts):
                self.points_hint.setText(f"熟練：自由講解這個概念（共 {len(pts)} 條重點，揭曉時抽查 2 條）")
            else:
                self.points_hint.setText("你負責的重點：" + "、".join(p["name"] for p in pts))
            self.hint_point.clear()
            for p in pts:
                self.hint_point.addItem(p["name"], p["point_id"])
            self.panels.setCurrentWidget(self.explain_panel)
        elif s.step == "QA":
            self.panels.setCurrentWidget(self.qa_panel)
        elif s.step in ("FLAG", "DISCUSS"):
            self.flag_btn.setText("移動並確認紅旗" if s.step == "DISCUSS" else "暗插紅旗")
            self.chat_edit.setEnabled(s.step == "DISCUSS")
            self.panels.setCurrentWidget(self.flag_panel)
        elif s.step == "MARK":
            self._fill_mark()
            self.panels.setCurrentWidget(self.mark_panel)
        elif s.step == "INTERLEAVE":
            self.interleave_prompt.setText((s.interleave_item or {}).get("prompt", ""))
            self.interleave_edit.clear()
            self.panels.setCurrentWidget(self.interleave_panel)
        elif s.step == "REPAIR":
            self._fill_repair()
            self.panels.setCurrentWidget(self.repair_panel)

    def _fill_bridges(self) -> None:
        s = self.state
        verdicts = {v["stone_id"]: v for v in (s.reveal or {}).get("verdicts", [])}
        team = s.my_team
        other = "B" if team == "A" else "A"
        for widget, t in ((self.my_bridge, team), (self.opp_bridge, other)):
            widget.clear()
            for st in (s.bridges or {}).get(t, []):
                prefix = "⛓ " if st.get("chain") else ""
                text = prefix + st["text"]
                v = verdicts.get(st["stone_id"])
                if v:
                    text = f"{VERDICT_NAMES[v['verdict']]}｜{text}"
                    if v.get("correction"):
                        text += f"\n　更正：{v['correction']}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, st["stone_id"])
                if v:
                    item.setForeground(QColor(VERDICT_COLORS[v["verdict"]]))
                widget.addItem(item)

    def _fill_incoming(self) -> None:
        s = self.state
        mine = {st["stone_id"] for st in (s.bridges or {}).get(s.my_team, [])}
        self.incoming.clear()
        for q in s.questions.values():
            if q.get("target_stone_id") in mine:
                status = "（已回答）" if q.get("answer") else ""
                item = QListWidgetItem(f"{q.get('text')} {status}")
                item.setData(Qt.ItemDataRole.UserRole, q["question_id"])
                self.incoming.addItem(item)

    def _fill_reveal(self) -> None:
        self.reveal_list.clear()
        reveal = self.state.reveal or {}
        for sent in (reveal.get("fog") or {}).get("sentences", []):
            if sent.get("is_error"):
                self.reveal_list.addItem(f"迷霧講法的錯句已揭曉：{sent.get('correction') or ''}")
        # 2D 揭曉動畫：逐句淡入顏色
        self._reveal_order = list(reveal.get("order", []))
        QTimer.singleShot(0, self._fill_bridges)

    def handle_reply(self, action: str, msg: dict) -> None:
        if msg.get("type") == "RESULT" and action == "USE_HINT":
            self.status.setText("提示：" + msg["payload"].get("hint", ""))
        elif msg.get("type") == "RESULT":
            self.status.setText("已送出。")
