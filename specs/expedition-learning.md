# 探險結算與個人學習分析

> SPEC-EXP-LEARN · 0.3 草案 · 2026-12-14 · FR-EAI-11、12、13 · 尚未實作
>
> 0.3 依 PM 回覆（PR 72，2026-12-14）修訂：P0 只算 `first / supported / repair / transfer / sure_wrong` 與試玩指標；新增 PM 評估指標、指標重疊矩陣、複習輪次（修正 sz-hong/Feynruta#73）、統計來源（修正 #74）、行為差異表與測試分層。事件欄位見 [SPEC-EVENT](learning-events.md)，鍵的格式見 [SPEC-EXP-SYNC](expedition-sync.md)。
>
> [日影實驗](expedition-lab.md) · [玩法與多人規則](expedition-ai.md) · [資料模型](data-model.md) · [AI 契約](ai.md) · [驗收任務](tasks.md) · [研究依據](../docs/literature-review.md)

## 1. 結算要回答的問題

玩家離島時先看到自己能做什麼、哪裡曾需要幫助、下一步怎麼確認。第二層才展開證據與隊伍成果。團隊點亮燈塔、村莊改建、按鍵速度或在線時間，都不能直接提高個人掌握度。

> **本趟示例**　你能判斷同一根旗桿在正午的影子比較短。改看船桅時，你沒有日影盤也選對了。下次試試看，從兩張桅杆照片找出比較接近正午的一張。
>
> **島上成果**　大家修好了遮陽棚。你操作了日影盤，還沒獨立解釋影子變短的原因。

現有兩條計算路徑用途不同。`ExpeditionGame._visit_report`（`backend/game/expedition/game.py:947-974`）的 `concepts[].points` 收講解、互問與其他高信心錯題，影響錯題與複習。`learner_model`（`backend/learning/service.py:197-245`）讀日誌中的多種題型，排除重講與反問。新版兩者都從同一份帶版本的資料衍生，各自列出分母，讀取優先序見 §5。

## 2. 哪些算個人證據

**獨立首答**＝`is_first` 且 `independent`（SPEC-EVENT §4）：可判定、第一次提交、提交前在本趟沒有看過該題的解答或內容提示、沒看過他人對同題的結果，而且之前的趟次沒看過這題的解法。雙人組各自先鎖定的預測符合這個條件。多人同場本身不算受助。只把系統觀察得到的協助列入，不分析聊天、錄音或推斷線下討論。

| 情況 | 個人分析 | 排除規則 |
| --- | --- | --- |
| 單人預測、雙人組揭曉前的鎖定、文字入口的首次講解 | 各記首次結果與信心 | 同一題重試不新增首答。重連或跨趟續做不另計。 |
| 鎖定前用過提示卷，看過答案卡、隊友結果或該題的揭曉 | 列為受助並記來源，可複選 | 不進無提示正確率、獨立校準或掌握升級。純操作指引不算協助。 |
| 證據、變式、重講 | 同一原題的推理或修正（`root_id`） | 保留原判定與首次信心，不再增加首答。 |
| 操作太陽、標記晨影 | 只記參與 | 只選對落點不能證明因果理解。 |
| 「這輪先看」、預測逾時轉觀摩、未提交就離開、沒有可驗證結果 | 計觀摩或缺資料 | 沒有分母，不算答錯，不扣體力。 |
| 題目內容 `origin = ai`（[AI 契約 §1.1](ai.md)） | 航海日誌照列並標示來源 | 不進任何指標的分子或分母，不寫錯題，不觸發 D1／D7，不進校準與掌握度。 |

**partial 一律這樣處理**：完全答對＝`ok`，錯誤＝`wrong`，`partial` 另列，**不進任何分子**。凡是「首答」類的分母都包含 `partial`。

## 3. 指標與規則

### 3.1 P0 範圍

| 階段 | 計算與顯示 |
| --- | --- |
| **P0** | 事件寫入；個人指標 `first`、`supported`、`repair`、`transfer`、`sure_wrong`（PM 指定）；§7 的試玩指標；§3.5 的「下一步」；複習輪次（§4，修正 #73）；統計來源（§5，修正 #74）；雷達不把教具結果灌入原六軸（AC-EAI-13g 的 P0 部分） |
| **P1** | `d1`、`d7` 比率的顯示（資料 P0 已開始寫）；`cooperation`；概念地圖的「已獨立應用」「延後仍會」標示；雷達旁的「操作預測」；`exp_dialogue` 的 A/B 指標（§7.5）；AI 回顧 |

P1 的啟用前置條件：P0 的事件與五項指標已上線並通過 AC-EAI-13a–13e，且至少完成一輪 §7 的試玩判讀。

### 3.2 個人指標

以本人、主題包、概念與選定期間分組，重點頁再依 `point_id` 細分。每個比率都回傳分子、分母與比率。內部用未四捨五入的值比較，輸出取兩位小數。分母為 0 時 `rate = null`，顯示「尚無資料」。所有指標先排除 `ai_item`。

| 欄位 | 分子 | 分母 | 另列 | 來源事件 |
| --- | --- | --- | --- | --- |
| `first` | 分母中 `verdict = ok` 的筆數 | `is_first ∧ independent` 的 `predicted`、`answered` | `partial` 筆數 | `predicted`、`answered`，加上曝光事件 |
| `supported` | 分母中 `ok` 的筆數 | `is_first ∧ ¬independent` 的 `predicted`、`answered`，依題去重 | 各協助來源的次數（可複選） | 同上 |
| `repair` | 分母中，之後有 `root_id` 指向它且 `verdict = ok` 的 `revised` 的原題數 | `is_first`（不論是否受助）、`verdict ∈ {wrong, partial}`、而且有修正機會的原題 | 有機會但沒有任何 `revised` 的「未嘗試」數 | `predicted`、`answered`、任一事件的 `stage_after`、`answered.repair_offered`、`revised` |
| `transfer` | 分母中 `ok` 的筆數 | `is_transfer` 的結算事件 | 換情境但受助的首答數（不進分母） | `predicted`、`answered`、`revised` |
| `sure_wrong` | 分母中 `wrong` 的筆數 | `first` 分母中 `confidence = 3` 的筆數 | 依信心 1–3 分列：筆數、`ok`、`partial`、`wrong`、現有校準分數平均（`backend/game/scoring.py:7-12`） | `predicted`、`answered` |
| `d1`、`d7`〔P1 顯示〕 | 該窗口 `success = 1` 的嘗試數 | 該窗口實際完成的嘗試數 | 已到期未作答數 | `lesson_attempts`（[資料模型 §2.1](data-model.md)） |
| `cooperation`〔P1〕 | 本人 `manipulated`、`observed`、`provided_evidence`、`skipped` 的次數；本人參與期間的全島成果 | — | — | 參與事件 |

**修正機會**＝Server 曾為該原題開放修正入口：同一 `root_id` 的任一事件有 `stage_after = variant`（日影委託，SPEC-EXP-LAB P16、P25），或 `answered.repair_offered = true`（其他村民的文字講解，Server 啟動了重講，現行 `_talk_start(retell=True)`，`game.py:818`）。

### 3.3 指標重疊矩陣

「互斥」：同一筆事件不會同時進兩者的分母。「可重疊」：同一筆事件可以同時計入。

| | `first` | `supported` | `repair` | `transfer` | `sure_wrong` | `d1`／`d7` |
| --- | --- | --- | --- | --- | --- | --- |
| `first` | — | 互斥 | 可重疊（原題在 `first` 分母，修正在 `repair`） | 可重疊（新委託的首答換了情境） | 子集（`sure_wrong` 分母 ⊂ `first` 分母） | 可重疊 |
| `supported` | | — | 可重疊 | 互斥（換情境但受助不進分母） | 互斥 | 可重疊 |
| `repair` | | | — | 可重疊（同一筆 `revised` 可兩邊都算） | 可重疊 | 可重疊 |
| `transfer` | | | | — | 可重疊 | 可重疊 |

各指標不合成總分。同一委託內的修正變式不新增首答，只進 `repair` 與 `transfer`。

### 3.4 概念地圖與題型雷達

- **概念地圖**保留既有四級與 `0.5` 部分分（[探險 §9.2](expedition.md)）。新資料只把獨立首答納入答題數與加權答對率。舊資料照舊呈現，標示「含舊版紀錄，協助狀態不詳」。〔P1〕新增「已獨立應用」需要有新版本的 `is_transfer ∧ ok`；「延後仍會」需要 `lesson_attempts` 有 `window = d7`、`success = 1` 的無提示嘗試。單靠舊等級不加這兩個標示。
- **題型雷達**保留原六軸與「答過三種以上才成形」。〔P0〕`predict`、`evidence`、`variant` 不灌入原六軸，日影盤的結果不能同時算進「講」與「應用」。〔P1〕另顯示「操作預測」＝`qtype = predict` 的 `first`。既有 `calibration_curve`、星等與 XP 照遊戲計分，另標示本節的「獨立校準」。

### 3.5 下一步（P0）

每個概念只給一個可做的建議，依下列順序取第一個成立的項目。同一級有多個重點時，取主題包中排序最前的重點。

| 順序 | 條件 | 範本 ID |
| --- | --- | --- |
| 1 | 有已到期、未結案的錯題（§4） | `next.lesson_due` |
| 2 | 有 `sure_wrong` 的獨立首答，之後同一重點還沒有獨立 `ok` | `next.sure_wrong` |
| 3 | 有受助作答，同一重點還沒有獨立 `ok` | `next.supported` |
| 4 | 只有參與或觀摩，沒有任何獨立首答 | `next.try_yourself`（邀請個人嘗試） |
| 5 | 有獨立 `ok`，但還沒有 `is_transfer` | `next.transfer` |

列出依據與可進入的任務，未解鎖時改引導到可用的替代任務。不得用低樣本、慢速或跳過推論能力不足：範本只能描述行為，不能出現「不會」「太慢」等評語。

## 4. 錯題與複習

1. **建錯題**　新版個人正式首答（含操作預測）在 `confidence ∈ {2, 3}` 且 `verdict = wrong` 時建錯題，依探險 §9。`partial` 只提示練習，不建錯題。`origin = ai` 不建錯題。依本人、主題包、概念、重點去重。不因同趟變式成功、提示後修正或隊伍勝利提前結案。舊報告不回填。`created_at` 取該結算事件的 `occurred_at`。
2. **輪次與窗口**　資料表與欄位見 [資料模型 §2.1 複習輪次](data-model.md)。窗口一律以事件的 `occurred_at` 判定，不用離島或結算時間（現行 `service.py:94` 用整趟結算的 `now`，`_record_daily` 的 `service.py:142` 同樣如此）。
   - 第 1 輪有 D1 與 D7 兩個窗口。D1 為 `[due_d1, due_d7)`，上界是**原本的** `due_d7`，不是延後後的值（sz-hong/Feynruta#73）。D7 為 `[due_d7, ∞)`。
   - D7 失敗時記下這次結果，開第 k+1 輪，本輪到期＝失敗的 `occurred_at` + 7 天。第 2 輪起只有 D7 窗口。
   - 輪次之間的空檔與未到期的作答，不寫嘗試、不發 XP，只記一般練習。錯過 D1 不補造成功或失敗。
3. **誰能觸發**　只有本人 `assistance` 為空（本趟鎖定或送出前沒有提示、答案、隊友結果或揭曉）的結算事件，且 `point_id` 相同、`origin = pack`，才算再提取。這裡不看 `seen_before`，因為再提取本來就是第二次作答。來源可以是探險或每日一橋。每個 `(錯題, 輪次, 窗口)` 只計一次，以先提交的交易為準。之後才提交、但 `occurred_at` 較早的作答，不改寫已記錄的結果，只記一般練習。重送沿用原 `event_id`，不重排、不重發 XP。
4. **XP**　沿用 `REVIEW_XP = 4`（`backend/learning/review.py:8`）：D1 成功 +4；D7 成功 +4 並結案（`flipped`）；失敗 0。
5. **間隔複習**　新版每趟每個概念，只依本概念**獨立首答**中每個重點的第一筆結果決定 `all_ok`，再更新一次間隔（1、3、7、14、30 天）。本趟沒有獨立首答的概念，不改間隔、階段或複習 XP。遊戲燈火與學習評量分開。
6. **AI 回顧**〔P1〕　只讀已算好的個人摘要，最多改寫一段建議，數字、日期與連結由程式插入。P0 一律用 §3.5 的規則句。

## 5. 統計來源與行為差異

### 5.1 讀取優先序

依 [SPEC-EVENT §5](learning-events.md)：**有版本就讀 evidence，無版本才讀 log**。以一趟為單位，只走一條路徑。

- 新版報告（有 `summary_version`）帶不截斷的 `stats` 摘要：`{by_concept: {concept_id: {answered, ok, partial, wrong}}, by_qtype: {qtype: {answered, ok, partial, wrong}}, ai_practice}`。`stats` 只彙總原六種題型，排除 `retell`、`followup`、教具題型與 `origin = ai`。`learner_model` 對這類報告讀 evidence 加 `stats`，`log` 只供顯示（sz-hong/Feynruta#74 選 (a)+(b)）。
- 所有探險房的新報告都帶 `stats`，不限擴充房，所以 #74 對一般探險房也修好。
- 舊報告沒有摘要，照現行方式讀 `log`，並在畫面註明「舊報告超過 200 題的部分無法回補」。
- 顯示上限不變：島上航海日誌面板 `EXP_LOG` 與通關畫面 `EXP_CLEAR` 顯示存檔最近 200 筆（`game.py:153`、`:546`、`:941`）；圖書塔「歷史」點開的每趟航海日誌，即 `GET /sessions/{id}/replay` 的 `visits[].log`，每趟最多 200 筆（`LOG_MAX`，`game.py:53`、`:964-968`）。

### 5.2 行為差異（舊 → 新）

每列都要有回歸測試：新規則一條，舊規則在適用範圍外維持不變一條。

| 行為 | 舊（現行程式） | 新 | 適用範圍 |
| --- | --- | --- | --- |
| `partial` 建錯題 | `lesson_candidates` 以 `success = False` 判斷，押 2–3 的 `partial` 也建錯題（`review.py:24`、`game.py:950-954`） | 只有 `wrong` 建錯題，`partial` 只提示練習 | 新版報告（擴充房）。是否全面套用待 PM 決定 |
| 同一重點的多筆結果 | `ok_by_point` 用 dict 生成式，最後一筆覆蓋前面（`service.py:80`），錯後改對會被當成答對 | 取本趟該重點**第一筆**獨立結果（依 `occurred_at`） | 新版報告 |
| 未作答的一趟 | 不寫報告，也不出現在歷史（`game.py:252`） | 有任何事件就寫 `kind: participation` 參與摘要：XP 0、星 0、沒有 `concepts`；`record_report` 略過概念、間隔、錯題、XP 與獎章 | 擴充房 |
| 間隔複習 | 報告中每個概念都更新 mastery（`service.py:84-89`），不分是否受助 | 沒有獨立首答就不更新；有就依 §4.5 | 新版報告 |
| 統計來源 | `learner_model` 讀已截斷的 `log`（`service.py:211-222`，#74） | 依 §5.1 讀 evidence 或 `stats` | 所有探險房的新報告 |
| 再挑戰的時間 | 用整趟結算的 `now`（`service.py:94`、`:142`） | 用事件的 `occurred_at` | 全部（探險與每日一橋）。沒有逐題時間的舊資料退回結算時間，並標示 |
| D7 失敗後的 D1 | 7 天內作答落入 D1 分支，可補發 4 XP（`review.py:35-38`，#73） | D1 上界是原本的 `due_d7`；失敗開新輪 | 全部 |
| AI 迷霧段落 | 押 2–3 答錯照樣建錯題（`game.py:808-811`） | 排除，見 [AI 契約 §1.1](ai.md) | 全部探險房 |

## 6. 顯示、保存與隱私

- 本人的 `EXP_LOG`、`EXP_CLEAR` 與個人重播的 `visits[].expedition` 加 `analysis`。圖書塔 `GET /me/profile` 的 `learner_model.expedition_analysis` 提供跨趟、依概念的相同統計。現有 `feedback` 等欄位保留。已結算的重播保留當時結果，跨趟頁顯示最新狀態。
- **大小預算**　`analysis` 每則 ≤ 16 KB（JSON 序列化後），整則訊息仍受 64 KB 訊框上限。超過時依序省略：重點層級的明細 → `sure_wrong` 的依信心分列 → 協助來源次數；五項指標的分子、分母與 `rate` 永遠保留，並加 `truncated: true`。完整明細從 `GET /me/profile` 讀取。
- 儲存全部去重後的事件，畫面只取最近 200 筆日誌。不得由截斷的日誌反算整趟。跨趟完成的修正：回顧列出當趟的修正動作，整體修正率回連原題，分母歸首答所在的趟次。
- **M4 之前個人分析只有本人可讀（A7）**。範圍包括 `analysis`、evidence、錯題、提示、信心、`assistance` 與選題原因。隊友只看得到協作需要的狀態（SPEC-EXP-LAB）。教師沒有任何讀取途徑，教師功能另訂授權與欄位清單，核可前不開放。
- **與 [遊戲規則 §9](game-rules.md) 的關係**　game-rules §9 已依 A7 修訂：M4 教師授權與欄位清單核可前，個人分析只有本人可讀，學生頁顯示「目前教師看不到」；核可後才改列教師看得到的欄位。本節與之一致。
- 試玩彙總只在 Server 端產出，不含帳號。分層人數少於 5 人時與相鄰分層合併顯示（試玩值）。
- AI 使用情形只留類別、成功或備案、耗時，不把原始聊天或語音寫入分析（[AI 契約 §9.3](ai.md)）。

## 7. 試玩與 PM 評估指標

PM 的問題：「不用打字，玩家會不會願意再試一題？」先分兩組，再看意願與節奏、學習品質。

### 7.1 分組與分層

- **兩組**　同在擴充房、同一位村民、同一重點。以本人內部鍵雜湊固定分組，同一人跨趟不換組（同 [AI 契約 §8.7](ai.md) 的做法）。對照組「文字版」只開文字入口（`path = talk`）；實驗組「操作版」開教具入口，並保留文字入口。組別寫在 `visit_started.arm ∈ {lab, text}`。
- **分層**　單人與雙人（`group_size`）分開看。實驗組內另列實際選擇的 `path`。
- **時間**　計時以 `visit_started` 為起點（`t_ms`）。所有「秒數」只累計本人停留在該遭遇內的時間：`encounter_entered` 到下一筆 `encounter_left` 之間。離線、走開、在別的遭遇都不算。
- **接觸**　本人在一趟內第一次對該村民 `encounter_entered {resume: false}`。每人每趟每村民最多 1 次。只是看見、路過而沒有 `EXP_INTERACT` 的不算。
- **觀摩**　接觸後選「這輪先看」或預測逾時（`skipped`），之後在揭曉時收到 `revealed {observing}`。觀摩者算接觸，不算提交。
- **三分法**　每個接觸只歸入一類：「提交」（有 `predicted` 鎖定或 `answered`）、「觀摩」、「未提交離開」（其餘）。三類加總等於接觸數。

### 7.2 意願與節奏

| 指標 | 分子（或統計量） | 分母（或母體） | 來源事件 |
| --- | --- | --- | --- |
| 接觸後首次提交率 | 歸為「提交」的接觸數 | 接觸數 | `encounter_entered`、`predicted`（鎖定時刻）、`answered` |
| 首次有效操作時間 | 中位數與 p90：接觸到第一個有效動作的停留秒數。有效動作＝鎖定預測、`manipulated`、`observed`、文字送出 | 至少有一個有效動作的接觸。沒有動作的不補 0 | `encounter_entered`／`left`、`predicted.occurred_at`、`manipulated`、`observed`、`answered.occurred_at` |
| 首次回饋時間 | 中位數與 p90：接觸到第一個結果回饋的停留秒數。回饋＝`revealed {locked}` 或文字判定送達（`answered.settled_at`） | 有回饋的接觸 | 同上，加 `revealed` |
| 等待隊友秒數 | 中位數與 p90：本人鎖定到全組都已表態（`revealed.ready_at` 或組關閉），只算停留時間 | 雙人組中已鎖定的成員 | `predicted.occurred_at`、`revealed.ready_at`、`encounter_left` |
| 未提交離開率 | 歸為「未提交離開」的接觸數 | 接觸數 | 接觸、提交事件，以及沒有 `skipped` |
| 逾時轉觀摩人數 | `skip_reason = predict_timeout` 的人次；另列 `chose_observe` | 雙人組的接觸數（也列比例） | `skipped` |
| 已可過關後自願再接一題 | 收到 `gate_reached` 之後，同一趟內又進入非關主、非老學者的遭遇並提交的人次 | 收到 `gate_reached` 的人次（每人每趟每區 1 次） | `gate_reached`、`encounter_entered`、提交事件 |
| 完成時間 | 中位數：接觸到 `stage_after = done` 的停留秒數 | 有完成的接觸 | 結算事件的 `stage_after` |

PM 要求特別列出逾時轉觀摩人數，避免用強制跳過製造「變快」的假象：凡是報「完成時間」或「首次回饋時間」，同一張表必須並列觀摩人數與未提交離開率。

### 7.3 學習品質

- 保留 `first / supported / repair / transfer / sure_wrong`（§3.2），依組別與分層並列。
- **同一個無提示新情境（探針）**　兩組都做同一題檢查理解，例如「兩張等高桅杆的影子照片，哪一張比較接近正午？」。沒有日影盤、沒有提示，三選一加信心。探針題在主題包標 `probe: true`（[SPEC-PACK §1.10](content-pack.md)），`context_id` 與所有練習情境都不同，每人每個探針終身一次。出現時機兩組相同：本人在這座島第一次對此重點走到 `done` 或 `retry_later` 後、回到探索前（SPEC-EXP-LAB §2.4）。
- **探針正確率**＝探針獨立首答中 `ok` 的筆數 / 探針的獨立首答數。`partial` 進分母、不進分子；受助的另列、不進分母。來源事件：`predicted` 或 `answered`，且 `item_id` 屬於探針。
- **只換外觀不算遷移**：外觀、地名、角色、台詞或選項順序改變時 `context_id` 不變，`is_transfer` 不成立。
- **完成變快但遷移下降時**　若操作版的完成時間中位數比文字版短，而且操作版的探針正確率比文字版低 ≥ 10 個百分點（試玩值），或 `transfer` 比上一輪試玩低 ≥ 10 個百分點，就判定「變快但遷移下降」。此時先調整提示與證據步驟，再試一輪，**暫不擴大**，P1 不排入。若操作版的觀摩加未提交離開比例比文字版高 ≥ 10 個百分點，「變快」不成立，不能據此宣稱改善。
- 不把沒有實際進行的真人試驗寫成「通過」。

### 7.4 回訪

- **首次登島**的範圍是「本人 × 主題包」：本人在該主題包最早的一筆 `visit_started`。若本人在該主題包已有無版本的舊探險報告，就不算首次登島。
- **次日回訪**：首次登島後 `[24, 48)` 小時內，本人在同一主題包又有 `visit_started`。分母是已有完整窗口（現在 ≥ 首次登島 + 48 小時）的首次登島者，**不論首次登島的 `entry_source`**。
- 分子依回訪那一趟的 `entry_source` 分列為 `self`、`assigned`、`unknown`。**無法辨識的回訪列為未知，不宣稱是自發**（PM）。窗口內只要有 `unknown`，自發回訪率就回 `null`，並給區間 `[self / 分母, (self + unknown) / 分母]`。M4 之前 Server 一律寫 `unknown`，所以只會有區間。
- 此指標和 D1 正確率不同。

### 7.5 〔P1〕`exp_dialogue` 的 A/B 指標

依 [AI 契約 §8.7](ai.md) 的門檻；組別同 §7.1 的雜湊分組，但對照組只用範本台詞。需要 P1 動詞 `line_shown {variant: ai|template, reject_reason}`，啟用前補進 SPEC-EVENT。

| 指標 | 分子 | 分母 | 單位與樣本 |
| --- | --- | --- | --- |
| 採用率 | 實驗組 `variant = ai` 的展示數 | 實驗組有資格的展示數：旗標開啟、該時機有句框候選、未超出 §8.6 預算 | 展示；另報每人平均，避免少數人主導 |
| 首次回饋時間 | 兩組各自的 p95：本人有效動作到回饋區第一句出現的毫秒數 | 每組有回饋的接觸 | 接觸；比較兩組 p95 的差 |
| 提交率 | 同 §7.2 的接觸後首次提交率 | 同 §7.2 | 以人為單位、做 cluster bootstrap 求 95% 信賴區間 |

**樣本數**　以提交率 0.80、雙尾 α = 0.05、檢定力 0.8 試算，若邊界是 −2 個百分點，每組約需 6,300 個接觸（未計同一人多次接觸的相關，實際更多）；邊界放寬為 −5 個百分點時，每組約 1,000 個接觸。課堂試玩規模多半達不到前者，邊界與最少樣本請 PM 決定；未達最少樣本時只做描述統計，不判定採用與否。

## 8. TDD 數值案例

時間以 `t0 = 2026-01-01T00:00:00Z` 起算。「停留」指 §7.1 的遭遇內時間。`T` 為 `lab_predict_window_s`（試玩值 30）。分層與注入見 §9。

| 案例 | 輸入 | 預期 |
| --- | --- | --- |
| AC-EAI-11a | 甲單人：本趟 60 秒進村民，63 秒關閉；100 秒再進；105 秒斷線，125 秒重連回到實驗；127 秒鎖定預測；128 秒轉太陽；129 秒揭曉；140 秒離開，200 秒第三次進入。乙單人：30 秒進村民，50 秒未提交就關閉。丙站在旁邊，沒有按 Enter | 接觸 2（甲、乙），提交 1，首次提交率 0.50；未提交離開 1/2 = 0.50，觀摩 0。甲首次有效操作 10 秒（3 + 5 + 2），首次回饋 12 秒；離線 20 秒與不在遭遇內的 37 秒都不算。甲的第二、三次進入不算新接觸。乙不進時間統計，不補 0。丙不是接觸。 |
| AC-EAI-11b | M4 之前。甲乙丙都是首次登島且已有完整窗口：甲第 25 小時回訪，乙第 30 小時回訪（其實是課堂指定，但系統無法辨識），丙沒回訪。丁只觀察了 10 小時。戊在同一主題包已有無版本的舊報告 | 次日回訪 2/3 = 0.67，來源 `self` 0、`assigned` 0、`unknown` 2。自發回訪率為 `null`，區間 `[0.00, 0.67]`，畫面寫「來源未知 2 人，不宣稱自發」。丁、戊不進分母。另測 M4 後甲為 `self`、乙為 `assigned`：自發 1/3 = 0.33，指定 1 人另列，區間收斂為單值。 |
| AC-EAI-11c | 雙人組甲乙在 0 秒同時進入預測。甲 5 秒鎖定；乙不動作。另測 `T − 1` 秒時乙仍為 `predicting`；`T` 秒時乙轉 `observing`。甲操作到 40 秒揭曉，交證據後 `done`。300 秒甲收到 `gate_reached`，320 秒進入寶箱並提交。丙單人進村民 20 秒後未提交關閉。丁 400 秒收到 `gate_reached`，直接去打關主 | 乙寫 `skipped {predict_timeout}`，沒有 `predicted`，體力與燈火不變；逾時轉觀摩 1 人次，自選 0。三分法：提交 1（甲）、觀摩 1（乙）、未提交離開 1（丙），未提交離開率 1/3 = 0.33。甲等待隊友 25 秒（`ready_at` = `T`）。自願再接一題 1/2 = 0.50（甲是、丁否）。分層：雙人接觸 2、提交 1；單人接觸 1、提交 0。 |
| AC-EAI-13a | 雙人組 L1：甲獨立押 3 答錯；乙獨立押 2 答對；甲操作到正午揭曉。甲證據正確後做變式（不同 `context_id`、無提示）答對；乙證據正確後完成。L1 關閉後，雙人組 L2：丙先用提示卷再押 2 答對；丁選「這輪先看」；丙操作揭曉後完成 | **甲**：`first` 0/1 = 0.00（partial 0）；`supported` 0/0、rate `null`；`repair` 1/1 = 1.00，未嘗試 0；`transfer` 1/1 = 1.00；`sure_wrong` 1/1 = 1.00，信心 3 有 1 筆 `wrong`、校準平均 −3，信心 1、2 的 rate 為 `null`；錯題 1 筆。變式不新增首答。**乙**：`first` 1/1 = 1.00；`supported`、`repair`、`transfer`、`sure_wrong` 皆 0/0、rate `null`；錯題 0。**丙**：`first` 0/0、`null`；`supported` 1/1 = 1.00，來源 `hint` 1；`repair`、`transfer`、`sure_wrong` 皆 `null`。**丁**：五項皆 `null`；只有 `skipped {chose_observe}` 1 筆與 `revealed {observing}` 1 筆，沒有 `predicted`、錯題或燈火變化。遮陽棚只有 1 座。 |
| AC-EAI-13b | 以 fixture 寫入同一趟、同一概念的三筆無提示首答（不同 `item_id`）：A 日影 `predicted` 信心 3 `ok`；B 日影村民的文字入口 `answered` 信心 3 `partial`，`stage_after = variant`，但沒做變式就離島（P0 預測沒有 `partial`，只有文字入口有）；C 另一位村民的 `answered`（文字）信心 2 `wrong`，`repair_offered = true`，沒有重講。另有兩筆 `followup` 與一次共同拼圖成功 | `first` 1/3 = 0.33，partial 另列 1；`supported` 0/0 `null`；`repair` 0/2 = 0.00，未嘗試 2；`transfer` 0/0 `null`；`sure_wrong` 0/2 = 0.00（B 的 partial 進分母不進分子）；依信心：3 為 2 筆（ok 1、partial 1、校準平均 0.00），2 為 1 筆（wrong 1、校準平均 −1），1 為 `null`。概念加權分 1.5/3，顯示 0.50。錯題 1 筆（C），B 不建錯題。反問與拼圖不進任何分母。 |
| AC-EAI-13c-1 | 錯題於 `t0` 建立（`due_d1` = t0 + 1 天、`due_d7` = t0 + 7 天）。`due_d1 − 1 秒` 提示後修正；剛好 `due_d1` 無提示答對；剛好 `due_d7` 無提示答錯；最後一筆重送 | 提前修正不寫嘗試、不結案。`(輪 1, d1, 成功)` +4 XP；`(輪 1, d7, 失敗)` 0 XP。`d1` 1/1、`d7` 0/1。本輪到期改為 t0 + 14 天，`round_no` = 2，`due_d7` 仍為 t0 + 7 天。重送不新增嘗試、不重排、不重發 XP。總 XP 4。 |
| AC-EAI-13c-2 | **D7 失敗後第 3 天作答**。錯過 D1。t0 + 8 天每日一橋答錯；t0 + 11 天在探險無提示答對；t0 + 15 天再無提示答對 | t0 + 8 天：`(輪 1, d7, 失敗)`，0 XP，本輪到期 t0 + 15 天，輪 2。t0 + 11 天：不是 D1（已超過原本的 `due_d7`），也未到第 2 輪到期，不寫嘗試、`d1_done` 仍為 false、0 XP（現行程式會給 4 XP，即 #73）。t0 + 15 天：`(輪 2, d7, 成功)`，+4 XP，結案。總 XP 4，共 2 輪。 |
| AC-EAI-13c-3 | **每日一橋與探險同一天各命中一次**。(i) t0 + 1 天 09:00 每日一橋答對，15:00 探險無提示答對。(ii) 另一筆錯題：t0 + 7 天 09:00 每日一橋答錯，15:00 探險無提示答對。(iii) 另一筆錯題：探險中在 `due_d1 − 10 秒` 作答，離島結算在 `due_d1 + 1 小時` | (i) `(輪 1, d1, 成功)` +4；探險那次不寫嘗試、0 XP。合計 4 XP，輪 1。(ii) `(輪 1, d7, 失敗)` 0 XP，本輪到期 t0 + 14 天 09:00；探險那次落在空檔，0 XP。合計 0 XP，輪 2。(iii) 依 `occurred_at` 不在 D1 窗口，不寫嘗試、0 XP，D1 窗口仍開著。 |
| AC-EAI-13d-1 | 測試主題包有 5 個日影委託（不同 `item_id`）。250 筆無提示首答，分散在 N = 50 趟、每趟 5 筆；第 1 趟第 1 筆押 1 答錯，其餘全對。最後一筆離線後以同一 `event_id` 重傳。另混入一份無版本的舊報告 | `first` 249/250，內部值 0.996，顯示 1.00，並同時顯示「249/250」；evidence 共 250 筆，重傳不新增。舊報告只進概念地圖的舊統計，不進 `first`。舊 Client 讀得到既有欄位。 |
| AC-EAI-13d-2 | #74 回歸。一般探險房，N = 2 趟：第 1 趟 210 題（第 1 題錯，其餘對），第 2 趟 40 題全對，都是新版報告。另一份無版本的舊報告，`log` 已截成 200 筆 | 新版兩趟：`learner_model` 該概念 `answered` 250、答對 249（現行程式只得 240／240）；加上舊報告後 `answered` 450。第 1 趟在圖書塔「歷史」的航海日誌（`visits[0].log`）顯示 200 筆，是第 11–210 題，不含答錯的第 1 題；但統計仍算到它。舊報告照 200 筆計，畫面註明無法回補。 |
| AC-EAI-13e | 擴充房場次 S：甲乙是成員，丙已註冊但從未進入 S。乙走文字入口，回答含金絲雀字串 `CANARY-B-7f3a`，押 3，鎖定前用提示卷，提示文字含 `CANARY-HINT-2c9e`。錄下甲與丙從連線到結束收到的全部 WebSocket 訊框 | 甲、丙收到的任何訊框都不含兩個金絲雀字串，也不含乙的 `analysis`、`confidence`、`assistance`。帶 `analysis` 的訊框只送給它的主人。甲 `GET /sessions/S/replay` → 200，`visits` 只有甲的趟次、不含金絲雀；加上 `?user=乙` 結果相同。甲送 `EXP_LOG {"user": "乙"}` → `ERROR {code: INVALID_MESSAGE}`（`EmptyPayload` 禁止額外欄位，`shared/protocol.py:59-70`、`:268`）。丙 `GET /sessions/S/replay` → **404 `ROOM_NOT_FOUND`**，因為丙在 S 沒有任何趟次，先丟 `KeyError`（`service.py:302-304` → `backend/main.py:613-614`），不是 403。丙送 `EXP_LOG {}` → `ERROR {code: WRONG_STEP, message: "not in a game"}`（`main.py:370-371`）。`FakeAI.calls` 中，乙的金絲雀只出現在乙自己的 `verify_repair` 請求。P0 沒有 AI 摘要。 |
| AC-EAI-13f | 甲在概念 K：p1 有到期錯題；p2 有獨立押 3 答錯（其錯題尚未到期）；p3 只有用提示後答對；p4 只有觀摩；p5 獨立答對但沒有換情境。依序處理：p1 完成 D1 → p2 變式答對 → p3 獨立答對 → p4 獨立答對 | 下一步依序為 `next.lesson_due`(p1) → `next.sure_wrong`(p2) → `next.supported`(p3) → `next.try_yourself`(p4) → `next.transfer`(p3，主題包排序最前)。每一步只回 1 個建議。範本文字不含「不會」「太慢」。 |
| AC-EAI-13g | 甲在概念 K 有一份舊報告（2 題 `talk` 答對）；新版有 `predicted` 情境 C1 獨立答對，之後 `predicted` 情境 C2 獨立答對（`is_transfer`），以及 `(輪 1, d7, 成功)` 的無提示嘗試。乙只有舊報告，等級 `mastered` | 〔P0〕雷達仍為六軸，`talk` 為 2 題、rate 1.00，其他軸不因日影盤改變；K 的答題數 4、加權答對率 1.00。〔P1〕K 顯示「已獨立應用」與「延後仍會」，並註明「含舊版紀錄，協助狀態不詳」；「操作預測」另顯示 2/2。乙沒有這兩個標示。 |

## 9. 測試分層

所有層都不連真的模型；時鐘、種子與 AI 皆由測試注入。

| 層 | 範圍與案例 | 時鐘 | 種子 | FakeAI |
| --- | --- | --- | --- | --- |
| 單元 | 指標計算、衍生旗標、讀取優先序、停留時間、複習輪次（`challenge` 新契約）、下一步。檔案：`backend/tests/test_learning_review.py` 擴充、新增 `test_learning_metrics.py`、`test_learner_model.py` 擴充。AC-EAI-13b、13c-1～3、13d-1、13f、AC-EXT-04a～d | 不用時鐘；每筆事件直接給 `occurred_at`（自 `t0` 起算） | fixture 固定，不用亂數 | 不使用；斷言沒有任何 AI 呼叫 |
| 整合 | `ExpeditionGame` 加 SQLite（暫存檔）加 `learning.service`，經由 `handle()` 驅動，檢查事件、報告、`lesson_attempts`、`LEARNING_UPDATE` 與 REST。AC-EAI-13a、13d-2、13g、AC-EXT-04c | 可手動推進的 `FakeClock`，注入 `Hub(clock=...)`（`main.py:97-99`）與遊戲計時器 | `ExpeditionGame(rng=random.Random(種子))`（`game.py:194`），固定地圖與出題 | `FakeAI()` 預設輸出（`backend/ai/fake.py:29`）；文字入口用固定 verdict |
| 多人模擬 | 2–4 個 WebSocket Client 依腳本操作，錄下每個收件人實際收到的訊框。AC-EAI-11a～c、13e，以及 SPEC-EXP-LAB 的雙人情境 | 同上 `FakeClock`。30 秒窗口、15 秒閒置、斷線寬限都由時鐘推進觸發，不用真的 `sleep`（現行寬限用 `asyncio.sleep`，`main.py:260`，需改成可注入；SPEC-EXP-SYNC） | 同上；Client 腳本無亂數 | `FakeAI(delay=…)` 模擬遲到；`fail_times` 模擬失敗 |
| 壓測 | `tools/loadtest.py` 新增 `lab` 情境：每 2 人一組，跑完預測、揭曉、證據、變式，並故意重送與舊版次。門檻沿用 SPEC-EXP-SYNC | 真實時鐘 | 每個機器人用 `--seed` 加編號，可重現 | Server 以 AI 關閉或 FakeAI 啟動，不產生 API 費用。結束後斷言：每個 `(username, attempt_id, verb)` 的結算事件 ≤ 1 筆、重複 XP = 0、事件數等於腳本預期 |
