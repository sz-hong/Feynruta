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


RULE_CARD = """<h3>🌉 築橋對戰／🧭 速橋</h3>
<ol>
<li><b>押 → 講 → 挑戰 → 揭曉 → 修復</b>，5 步。</li>
<li><b>押得準最划算</b>：押 3 箱講對 +3、講錯 −3。</li>
<li><b>講的時候不看資料</b>，最後一句用「因為……所以……」把重點連起來。</li>
<li><b>挑戰</b>：問對方 1 題、回答對方的問題；可以插 1 面紅旗在你覺得錯的句子。插在對的句子扣分，不插不扣。</li>
<li><b>用提示不扣分</b>，但那條重點最多拿 2 分；講錯的修好了也能拿分。</li>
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
