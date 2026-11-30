"""共用介面：錯誤訊息白話對照、規則卡、連線狀態。"""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QWidget

ERROR_TEXT = {
    "INVALID_MESSAGE": "內容格式不正確，請檢查後再送出。",
    "UNAUTHORIZED": "登入已失效，請重新登入。",
    "USERNAME_TAKEN": "這個帳號已經有人使用了。",
    "BAD_CREDENTIALS": "帳號或密碼錯誤。",
    "ROOM_NOT_FOUND": "找不到這個場次代號。",
    "ALREADY_IN_ROOM": "你已經在另一個場次中。",
    "TEAM_FULL": "這一隊已經滿了，請選另一隊。",
    "SETTINGS_LOCKED": "場次已經開始，不能再加入或修改設定。",
    "NOT_READY": "還缺人，到齊才能開始。",
    "NOT_CREATOR": "只有建立者可以這樣做。",
    "WRONG_STEP": "現在還不能做這件事。",
    "NOT_YOUR_TURN": "這一步還沒輪到你。",
    "ALREADY_SUBMITTED": "這一步你已經送出過了。",
    "ALREADY_MOVED": "討論後只能移動一次紅旗。",
    "TOO_MANY_STONES": "句數不符合規定：至少 2 句；上限為「重點數 + 1」句（至少可寫 5 句）。",
    "STONE_TOO_LONG": "有一句太長了，每句最多 80 字。",
    "HINT_LIMIT": "這一場的提示已經用完，或這個重點已經用過提示。",
    "APPEAL_LIMIT": "申訴次數已經用完。",
    "SESSION_PAUSED": "場次暫停中（有人斷線或你未連線）。",
    "AI_UNAVAILABLE": "AI 暫時無法使用，已改用對照模式。",
    "NETWORK_ERROR": "連不上伺服器，請確認位址與網路。",
}


def error_text(code: str) -> str:
    return ERROR_TEXT.get(code, f"發生錯誤（{code}）。")


RULE_CARD = """<h3>規則卡</h3>
<p><b>目標</b>：全場一起點亮群島。一開始就講對最亮；講錯可以在修復時補回來。</p>
<ol>
<li><b>押</b>：你有多確定能講對（1–3 箱）。</li>
<li><b>講</b>：不看資料講成一座橋，最後一句用「因為……所以……」把重點連起來。講的時候看不到隊友寫什麼。</li>
<li><b>問答</b>：問對方一題，回答對方的問題。</li>
<li><b>再押</b>：被問過後還一樣確定嗎？</li>
<li><b>插旗</b>：一面紅旗給對方的橋、一面給迷霧講法；也可以不插。討論 1 分鐘，可以移動一次。</li>
<li><b>揭曉</b>：逐句顯示對錯，錯的有更正卡。</li>
<li><b>先做別的</b>：下一個概念，或複習以前的概念。</li>
<li><b>修復</b>：不看資料重講錯的和漏的；講錯的要說為什麼錯。</li>
</ol>
<p><b>記得三件事</b>：押得準最划算。旗插在正確或無關的句子上扣分，不插不扣。用提示不扣分，那個重點最多拿 2 分。</p>"""


class RuleCardDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("規則卡")
        layout = QVBoxLayout(self)
        label = QLabel(RULE_CARD)
        label.setWordWrap(True)
        layout.addWidget(label)
        ok = QPushButton("知道了")
        ok.clicked.connect(self.accept)
        layout.addWidget(ok)
        self.resize(480, 420)


STATUS_TEXT = {"connected": "● 已連線", "reconnecting": "◌ 重新連線中…", "disconnected": "○ 未連線"}
