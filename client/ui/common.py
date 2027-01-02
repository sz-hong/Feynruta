"""共用文字：錯誤訊息白話對照、規則卡、連線狀態（純 Python，不依賴 Qt；3D 畫面經 GameBridge 取得）。"""
from __future__ import annotations

ERROR_TEXT = {
    "INVALID_MESSAGE": "內容格式不正確，請檢查後再送出。",
    "UNAUTHORIZED": "登入已失效，請重新登入。",
    "USERNAME_TAKEN": "這個帳號已經有人使用了。",
    "BAD_CREDENTIALS": "帳號或密碼錯誤。",
    "ROOM_NOT_FOUND": "找不到這個場次代號。",
    "ALREADY_IN_ROOM": "你已經在另一個場次中。",
    "TEAM_FULL": "這一邊已經滿了，請換另一邊。",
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
    "AI_UNAVAILABLE": "AI 暫時無法使用，已改用自動比對。",
    "TOO_CLOSE": "酒館老闆搖頭：這段傳說太接近航海日誌的原文了，換一個以假亂真的說法吧。",
    "NETWORK_ERROR": "連不上伺服器，請確認位址與網路。",
    "TOO_FAR": "離得太遠了，再走近一點。",
    "LOCKED": "這裡還沒開放：先完成這一區的事件，或打倒前一區的關主。",
    "BUSY": "有人正在進行這個事件，或你已經在另一個事件裡。",
    "RATE_LIMITED": "操作太頻繁了，請稍等一下再試。",
    # SPEC-UI §7.1 錯誤訊息（STALE_REVISION 平常不顯示，只在沒有情境時當後備）
    "STALE_REVISION": "畫面已更新成最新狀態，請再操作一次。",
    "CLIENT_OUTDATED": "這個房間需要新版遊戲，請更新後再加入。",
    "STORAGE_RETRY": "存檔忙碌，請再試一次",
}


def error_text(code: str) -> str:
    return ERROR_TEXT.get(code, f"發生錯誤（{code}）。")


RULE_CARD = """<p class="rule-core"><b>把一個概念講到別人懂。</b>每一輪都是：講 → 被問 → 修。</p>
<h3>🏝️ 島嶼探險</h3>
<ol>
<li>走到村民、怪物、遺跡、奇花、寶箱旁邊按 Enter 出題。</li>
<li>講給村民聽之後，村民會反問一題（答對 +1 燈火，答錯不扣）；講錯可以當場再講一次。</li>
<li>一區完成 3 個事件（或拿到 6 燈火）就能挑戰關主；打倒守塔者通關。</li>
<li>每題選信心 1–3：越有把握，答對拿越多燈火，答錯也扣越多。</li>
<li>體力歸零回到這一區的入口，東西都還在。</li>
<li>答錯的題目找老學者重講；遇到隊友可以互問。</li>
</ol>
<h3>🍺 海盜酒館吹牛大會（真假大考驗）</h3>
<ol>
<li>每一輪編一段聽起來對、其實錯的說法。</li>
<li>大家的說法和老船長的航海日誌混在一起，押金幣找出真的。</li>
<li>押中航海日誌 +2；每騙到一位船長 +1。</li>
<li>揭曉時公布正確說法與出處，標出每一句錯在哪；空位由 AI 船長補上。</li>
</ol>
<h3>⚓ 海上砲戰</h3>
<ol>
<li>兩隊各一艘船，先打沉對方獲勝；8 分鐘到時比剩下的血量。</li>
<li>船長開船，敵船在船的側面就會自動開砲。</li>
<li>每個人答題：答對裝填砲彈或修船，答錯會炸膛。</li>
</ol>
<h3>📅 每日一橋</h3>
<ol>
<li>到期要複習的重點，每題用 1–2 句講清楚。</li>
<li>結果是一排 🟩🟨🟥，可以分享、不洩漏答案。</li>
</ol>"""


STATUS_TEXT = {"connected": "● 已連線", "reconnecting": "◌ 重新連線中…", "disconnected": "○ 未連線"}
