"""共用文字：錯誤訊息白話對照、規則卡、連線狀態（純 Python，不依賴 Qt；3D 畫面經 GameBridge 取得）。"""
from __future__ import annotations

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
    "TOO_MANY_STONES": "句數不符合規定：至少 2 句；上限為「重點數 + 1」句（至少可寫 5 句）。",
    "STONE_TOO_LONG": "有一句太長了，每句最多 80 字。",
    "HINT_LIMIT": "這一場的提示已經用完，或這個重點已經用過提示。",
    "APPEAL_LIMIT": "申訴次數已經用完。",
    "SESSION_PAUSED": "場次暫停中（有人斷線或你未連線）。",
    "AI_UNAVAILABLE": "AI 暫時無法使用，已改用對照模式。",
    "TOO_CLOSE": "這個說法太接近正確答案了，換一個以假亂真的說法吧。",
    "NETWORK_ERROR": "連不上伺服器，請確認位址與網路。",
    "TOO_FAR": "離得太遠了，再走近一點。",
    "LOCKED": "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。",
    "BUSY": "有人正在進行這個事件，或你已經在另一個事件裡。",
}


def error_text(code: str) -> str:
    return ERROR_TEXT.get(code, f"發生錯誤（{code}）。")


RULE_CARD = """<h3>🏝️ 島嶼探險</h3>
<ol>
<li>每一區打倒關主，才能進下一區；打倒守塔者就通關。</li>
<li>走到村民、怪物、斷崖、奇花、寶箱旁邊按 Enter，就會出題。</li>
<li>每題都要選信心 1–3：越有把握，答對拿越多燈火，答錯也扣越多體力。</li>
<li>體力歸零回到這一區的入口，拿到的東西都還在。</li>
<li>答錯的題目可以找老學者重講，答對補體力。</li>
<li>遇到隊友可以互相出題、互相評分（即將開放）。</li>
</ol>
<h3>🕵️ 抓冒牌句</h3>
<ol>
<li>每一輪是一段講解，裡面混了冒牌的錯句。</li>
<li>找出錯句並說出為什麼錯；找錯句扣分，不確定可以不選。</li>
<li>每輪立即揭曉並給更正。</li>
</ol>
<h3>🎭 真假大考驗</h3>
<ol>
<li>每一輪是一條重點的題目。每人寫一個「聽起來很對、其實錯」的說法。</li>
<li>你的說法會和真正的重點混在一起，大家投票找出真的那一個。</li>
<li>選中真的 +2；每騙到一個人 +1。太接近正確答案的說法會被擋下。</li>
<li>每輪結束都會公布正確說法與出處。</li>
</ol>
<h3>📅 每日一橋</h3>
<ol>
<li>每天的題目是你到期要複習的重點。</li>
<li>不看資料，每題用 1–2 句講清楚。</li>
<li>結果是一排 🟩🟨🟥，可以分享，不會洩漏答案。</li>
</ol>"""


STATUS_TEXT = {"connected": "● 已連線", "reconnecting": "◌ 重新連線中…", "disconnected": "○ 未連線"}
