# 規格：通訊協定

> 規格編號：SPEC-PROTO · 版本：4.0（2026-12-02，v9：移除築橋對戰與速橋）· 狀態：**已核可**
> 文件修訂 4.4（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。文末「EAI 草案」依 PM 回覆收斂為 P0，鍵、重送與版本協商見 [SPEC-EXP-SYNC](expedition-sync.md)；§7 新增三個草案錯誤碼。
> **v9**：築橋對戰（`bridge`）與速橋（`solo`）的步驟、訊息與錯誤碼已移除（見文末「已移除（v9）」）。島嶼探險的訊息（`EXP_*`）見 [expedition.md §11](expedition.md)；v12 新增村民的再講一次與反問 `EXP_TALK`（雙向，expedition §4.2、§11）。
> 本文件是 Server 與 Client 的契約，實作於 `shared/protocol.py`。對應書面報告「方法」章 3-3（循序圖）。

## 目錄

1. [管道](#1-管道)
2. [REST API](#2-rest-api)
3. [WebSocket 基本規則](#3-websocket-基本規則)
4. [步驟與可動作者](#4-步驟與可動作者)
5. [Client → Server 訊息](#5-client--server-訊息)
6. [Server → Client 訊息](#6-server--client-訊息)
7. [錯誤碼](#7-錯誤碼)
8. [循序圖](#8-循序圖)

---

## 1. 管道

| 管道 | 用途 | 原因 |
| --- | --- | --- |
| REST（HTTP） | 註冊、登入、登出、主題包清單、（M3）歷史紀錄 | 一問一答，不需推送 |
| WebSocket `/ws` | 登入後的大廳與遊戲操作、所有推送 | 需要 Server 主動推送 |

本機與課堂 demo 使用 HTTP／WS；正式使用一律 HTTPS／WSS（requirements NFR-6）。

## 2. REST API

請求與回應皆為 UTF-8 JSON；登入後的請求帶 `Authorization: Bearer <token>`；失敗回 HTTP 狀態碼與 `{ "code": "...", "message": "..." }`。

| 方法與路徑 | 用途 | 請求 | 成功 | 主要錯誤 |
| --- | --- | --- | --- | --- |
| `GET /healthz` | 健康檢查（不需登入） | — | `200 {ok: true}` | — |
| `POST /auth/register` | 註冊 | `username`（3–20 字元，只能用字母（含中文）、數字、`_`、`-`）、`password`（8–128 字元） | `201 {username}` | `409 USERNAME_TAKEN`、`422 INVALID_MESSAGE`、`429 RATE_LIMITED` |
| `POST /auth/login` | 登入 | `username`（≤ 20 字元）、`password`（≤ 128 字元） | `200 {token, user}` | `401 BAD_CREDENTIALS`、`429 RATE_LIMITED` |
| `POST /auth/logout` | 登出（在場次中視同離開） | — | `204` | `401 UNAUTHORIZED` |
| `GET /packs` | 主題包清單 | — | `200 [{pack_id, title, chapters:[{chapter_id, title}], concepts:[{concept_id, title, chapter_id}]}]` | `401` |
| `GET /me/history`（M3） | 場次列表 | — | `200 [...]` | `401` |
| `GET /sessions/{id}/replay`（M3） | 重播資料（依權限過濾） | — | `200 {...}` | `403`、`404` |
| `GET /me/profile`（M3） | 學習歷程：光點、校準曲線、獎章、階段、學習者模型（`learner_model`，expedition.md §9.2） | — | `200 {...}` | `401` |
| `GET /me/review`（M3） | 錯題本與到期複習 | — | `200 {...}` | `401` |

**防濫用**（正式環境的預設值，可用環境變數調整；deployment.md「資安與防濫用」）：

- 請求 body 超過 16 KB 回 `413 INVALID_MESSAGE`。
- 註冊：每個來源 IP 每小時 10 個，整台 Server 每小時 200 個。
- 登入：每個來源 IP 每分鐘 30 次；同一個帳號（不分大小寫）15 分鐘內猜錯 8 次密碼後，連正確密碼也先回 429。
- 429 的 `message` 會寫還要等幾秒（例如 `retry after 110s`）。
- token 7 天後失效（回 `401 UNAUTHORIZED`，要重新登入）。

## 3. WebSocket 基本規則

- **訊框**：一個文字訊框 ＝ 一則 UTF-8 JSON，上限 64 KB。超過時 Server 回 `ERROR INVALID_MESSAGE`（`message too large`）；部署的 uvicorn 設 `--ws-max-size 65536`，在解析前就以關閉碼 1009 斷線。認證前的第一則訊息超過上限或不是 JSON 就斷線。二進位訊框視同斷線。
- **訊息頻率**：每條連線平均每秒最多 30 則（短時間可到 60 則）。超過的訊息直接丟掉：帶 `req_id` 的回 `ERROR RATE_LIMITED`，不帶的（移動）不回。同一條連線在任意 60 秒內被丟掉 200 則以上就以關閉碼 1008 斷線（W3 效能第二輪 R-3；60 秒前被丟掉的不再計入，偶爾卡頓後的一陣補送不會累積到斷線）。Client 移動每秒 10 則，正常操作碰不到。
- **收件佇列**（W3 效能，SPEC-EXP-SYNC §11.5）：Server 讀取與處理分開；處理不及時，訊息先在這條連線的佇列排隊，最多 512 則。佇列最後一則是 `EXP_MOVE`、新收到的也是 `EXP_MOVE` 時，新的取代舊的：只處理最新的位置，被取代的不回覆（移動本來就不回覆）、不計入上面的頻率。其他訊息一律照收到的順序處理，與移動的先後也不變，所以最多等前面的一則移動。頻率在處理時計算。佇列滿了，新收到的訊息視同超過頻率（回 `RATE_LIMITED`、計入 60 秒內的 200 則）。連線關閉前已收到的訊息照樣處理完。
- **外層格式**（固定）：

  ```json
  { "type": "EXP_INTERACT", "req_id": 12, "payload": { } }
  ```

- **請求與回應**：Client 送出的每則訊息帶遞增的 `req_id`；Server 以 `RESULT`（成功）或 `ERROR`（失敗）回覆並帶相同 `req_id`。Server 主動推送的訊息 `req_id` 為 `null`。
- **只送有填的欄位**：Client 送出的 payload 不帶沒填的選填欄位，也不把它寫成 `null`（`client_message()` 負責）。`EXP_LAB` 把 `null` 視為帶了該欄位，會回 `INVALID_MESSAGE`（SPEC-EXP-SYNC §4.2）。
- **認證**：連線後第一則必須是 `AUTH`；5 秒內未認證或失敗則關閉連線（關閉碼 1008）。token 不放在 URL。同帳號在別處登入時，舊連線收到 `KICKED` 後以關閉碼 4000 關閉。
- **連線偵測**：Server 採 uvicorn 的 WebSocket ping（20 秒間隔、20 秒逾時）；Client 每 15 秒送 ping，30 秒未收到 pong 視為斷線。
- **重連**：Client 以同一 token 重新連線並 `AUTH`；token 失效（例如 Server 重啟）則先 `POST /auth/login`。若仍在場次中，Server 認證成功後推送 `SESSION_SYNC`。
- **私有資訊**：押注、燈塔提示、迷霧講法的標示、指派的重點、個人報告只送給本人。
- **只送本人的訊息**（W4 X-8）：`EXP_DIRECTOR`、`EXP_GUIDE`（S→C）以及帶 `pick_reason` 的 `EXP_BATTLE` 一律逐一 `to_user`；Hub 在分送前檢查，對象不是單一玩家的就不送、記 ERROR（傳輸層的最後一道防線，見「EAI P1-A」一節）。`EXP_IDLE`、`EXP_GUIDE`（C→S）的結果只在請求者的 `RESULT`。

## 4. 步驟與可動作者

每場有一個 `mode`：`expedition`（島嶼探險，步驟 `EXPLORE`，見 expedition.md §11）、`daily`（每日一橋）、`fib`（真假大考驗，畫面包裝為「海盜酒館吹牛大會」）、`naval`（海上砲戰，步驟 `NAVAL`，見 [naval.md §7](naval.md#7-協定)）。`fib` 可選 1–3 個概念作為題源，`naval` 可選 0–3 個（不選＝全部概念）。

**抓冒牌句（`hunt`）——已移除（v10）**：`mode: "hunt"`、`HUNT`、`HUNT_ROUND`、`HUNT_RESULT` 與步驟 `HUNT` 不再存在，送出時協定驗證回 `INVALID_MESSAGE`。

**真假大考驗（`fib`）**：`FIB_WRITE`（每位真人送 `FIB_WRITE` → 全員送出；AI 船長在這一步開始時就寫好，不用等）→ `FIB_VOTE`（每位真人送 `FIB_VOTE` → 全員投完，送 `FIB_RESULT`）→ 下一輪 `FIB_WRITE`；最後一輪後 `SUMMARY`。

有兩位以上真人在場時，任一真人主動送出 `LEAVE_ROOM`，其餘玩家收到 `PEER_DISCONNECTED`（若暫停中則接著收到 `SESSION_RESUMED`），直接進入 `SUMMARY`。`SCORE_REPORT.rounds` 為已公布結果的輪數，可能為 0。離場者只收到請求回覆。

**海上砲戰（`naval`）**：`NAVAL`（船長開船、所有人同時拿題作答；Server 每秒推進時間並自動開火，打沉一艘船或 8 分鐘到 → `SUMMARY`）。不送 `STEP`，Client 收到 `SEA_START` 就切換畫面。

**每日一橋（`daily`）**：`DAILY`（玩家送 `RECALL`；AI 判定，沒有 AI 時自動比對；全部題目有結果 → `SUMMARY`）。

推進：完成條件達成時自動推進；建立者可送 `ADVANCE` 強制推進。結束後是 `SUMMARY`。等待 AI 時不換步驟（只廣播 `AI_STATUS`）；`AI_PENDING` 是 v8 留下的保留值，目前沒有模式會送出。

## 5. Client → Server 訊息

| 類型 | 用途 | payload | 成功時 `RESULT` |
| --- | --- | --- | --- |
| `AUTH` | 認證（含重連） | `token` | `{user}`；開關 `exp_ai_enabled` 開啟時另帶 `features` 與 `in_session`（布林，W6-Q2：這時是否仍在某個房間，即寬限期內也算）；若在場次中另推送 `SESSION_SYNC` |
| `LIST_ROOMS` | 場次清單 | — | `{rooms:[{code, pack_title, mode, members, capacity, status, current_step}]}` |
| `CREATE_ROOM` | 建立場次 | `mode`（必填：`expedition`／`daily`／`fib`／`naval`）、`pack_id`、`concept_ids`（`fib` 1–3 個；`naval` 0–3 個；`daily`、`expedition` 可省略）、`team_size`（`fib`、`naval` 1–3，容量為 2 倍；`expedition` 1–4）、`fresh`（`expedition`，預設 `false`：`true` 時先清除本人這個主題包的探險存檔，開新的一局；學習紀錄與錯題本不受影響）、`ai_fill`（`fib`，預設 `true`：開始時空位由 AI 船長補上，1 人就能開始；`false` 時要 2 人以上，v11）。v10 移除 `difficulty`（只給抓冒牌句用） | `{code}`；`expedition`／`daily` 建立後立即開始 |
| `JOIN_ROOM` | 加入（`fib` 選隊；`naval` 選船、只能在開始前加入；`expedition` 不分隊、隨時可加入） | `code`、`team`（`A`／`B`）、`fresh`（`expedition`，預設 `false`：登上別人的探險島時開新的一局，只清除本人的存檔） | `{room}`（含 `mode`）。已經在同一房（例如重連後重送）：不回 `ALREADY_IN_ROOM`，回同樣的 `{room}`，只對本人再推目前的快照（順序同重連：探險 `EXP_WORLD → EXP_LAB → EXP_STATE`，不另寫學習事件、不通知組員；其他模式 `SESSION_SYNC`，還在大廳則 `LOBBY_STATUS`）；不清存檔（`fresh` 不作用）、名單不變。版本檢查（`CLIENT_OUTDATED`）仍在前。在別的房才回 `ALREADY_IN_ROOM` |
| `LEAVE_ROOM` | 離開場次 | — | — |
| `START_GAME` | 建立者開始 | — | — |
| `ADVANCE` | 建立者強制推進 | — | — |
| `RECALL` | 每日一橋作答 | `item_id`、`text`（1–160 字） | — |
| `FIB_WRITE` | 真假大考驗：寫假說法（畫面上是「編冒險傳說」） | `round`、`text`（4–80 字） | — |
| `FIB_VOTE` | 真假大考驗：投票（畫面上是「押金幣」） | `round`、`option_id` | — |
| `SEA_STEER`／`SEA_HELM`／`SEA_DRAW`／`SEA_ANSWER`／`SEA_CANCEL` | 海上砲戰：船長開船（不回覆）、接手／放開舵、拿題（開砲或修船）、作答、放棄 | 見 [naval.md §7](naval.md#7-協定) | `SEA_DRAW`：題目 |
| `HARBOR_ENTER` | 進入港口（大廳），出現自己的船；在場次中時回 `WRONG_STEP` | — | `{me:{user, x, z, heading}, boats:[{user, x, z, heading}]}`（含自己） |
| `HARBOR_LEAVE` | 離開港口（船消失） | — | —（可不帶 `req_id`） |
| `BOAT_MOVE` | 自己船的位置與船頭方向（弧度） | `x`、`z`、`heading` | **不回覆**、不帶 `req_id`；Server 把座標限制在海面範圍（x −50～50、z −50～24），一律保留最新船位（W5k：不再丟棄 0.05 秒內的移動）；廣播照舊由每 0.1 秒一則的 `BOAT_BATCH` 合併 |

### 5.1 港口裡的船

大廳是一片群島港口，每個在大廳的玩家有一艘船（client-ui §1.1）。船只是大廳的呈現，與遊戲規則和學習紀錄無關，Server 不寫入資料庫。Client 進入大廳時送 `HARBOR_ENTER`，離開大廳時送 `HARBOR_LEAVE`；開船時約每 0.1 秒送一次 `BOAT_MOVE`。Server 不逐筆轉送移動：每 0.1 秒把這段時間內動過的船合成一則 `BOAT_BATCH` 送給港口裡每個人（v13，訊息數從每秒 N² 則降到 10N 則；specs/deployment.md「壓力測試」）。建立或加入場次成功、或連線中斷時，Server 會自動讓船離開港口。

回港位置（v12.2）：船因為進入場次（或 `HARBOR_LEAVE`）離開港口時，Server 在記憶體記住當下的船位；下次 `HARBOR_ENTER` 時把船放在最近那座島旁邊：沿「島中心 → 船」的方向推到登島提示範圍外約一個船身，船頭朝外；如果那個位置比較靠近別座島或在別座島的登島範圍內，就沿著原本那座島轉到第一個空位。離開時船不在任何島的岸邊（離岸超過登島提示範圍再多 1，例如從港口選單或按鈕進入）就原地放回。這次登入第一次進港、連線中斷之後、或伺服器重啟後，才用依帳號決定的出生點。不寫入資料庫，訊息格式不變（`BOAT_UPDATE` 的位置就是新位置）。

選這種做法而不是「每座島一個固定回港點」：玩家從島的哪一側登島就從哪一側回來，不會一回來就換了方向；而且等人中的場次小島是動態的，沒有固定點可用。

## 6. Server → Client 訊息

| 類型 | 對象 | 用途 | 主要欄位 |
| --- | --- | --- | --- |
| `RESULT` | 請求者 | 請求成功 | `req_id`、回傳資料 |
| `ERROR` | 請求者 | 請求失敗 | `req_id`、`code`、`message` |
| `LOBBY_STATUS` | 場次成員 | 大廳狀態（`fib`） | `mode`、`teams:{A:[...],B:[...]}`、`capacity`、**`missing`**、`can_start`；`fib` 另有 `ai_fill`、`ai_seats`（開始時會補上的 AI 船長數） |
| `GAME_START` | 全場 | 開始 | `mode`、`concepts:[{concept_id, title, point_count}]`、`teams`（`fib` 含 AI 船長）；`fib` 另有 `bots:[名字]` |
| `STEP` | 全場 | 目前步驟 | `concept_id`、`step`、`actors` |
| `AI_STATUS` | 全場 | 玩家在等的 AI 請求（講解判定）重試或改用備案 | `request_id`、`kind`、`attempt`、`state`（`retrying`／`fallback`；`working` 是保留值，目前不送）。背景請求（開島的 `generate_fog`、AI 船長的 `fib_bluff`）不送 |
| `SCORE_REPORT` | 全場＋本人 | 結算 | 本人：`xp`；`daily`：`xp`、`grid`；`fib`：`xp`、`rounds`、`truth_hits`、`fooled`、`ranking:[{name, bot, me, truth_hits, fooled, points}]`（只列本人與 AI 船長，v11） |
| `DAILY_ITEMS` | 本人 | 每日一橋題目 | `items:[{item_id, kind:"lesson"|"concept"|"practice", concept_id, point_id, prompt}]` |
| `RECALL_RESULT` | 本人 | 該題結果 | `item_id`、`verdict`、`correction`、`points`、`judge`（`ai`／`auto`）；`auto` 另有 `feedback`（一句原因） |
| `FIB_ROUND` | 全場 | 真假大考驗的一輪題目 | `round`、`total`、`concept_id`、`point_id`、`prompt`、`primer`（這個概念的入門說明，最多 2 句；v12） |
| `FIB_OPTIONS` | 每人一則 | 投票選項 | `round`、`options:[{option_id, text, mine}]`（`mine` 為本人寫的說法） |
| `FIB_RESULT` | 每人一則 | 該輪結果 | `round`、`truth_option_id`、`options:[{option_id, text, is_truth, votes, ai_authors, why_wrong}]`（`ai_authors`：吹這句的 AI 船長；不公開真人作者；`why_wrong`：假說法錯在哪，對照主題包最相近的迷思的 `correct`＋`why`，沒有對應時是正確說法；真話為 `null`；v12）、`correction:{name, content, source}`、`my_vote`、`fooled`（本人騙到幾人）、`points` |
| `SEA_START`／`SEA_SHIP`／`SEA_CREW`／`SEA_EVENT`／`SEA_RESULT`／`SEA_END` | 見 naval.md | 海上砲戰：開場、船位、船員狀態、命中／修船／炸膛、作答結果、結算 | 見 [naval.md §7](naval.md#7-協定) |
| `LEARNING_UPDATE` | 本人 | 場次寫入後的學習更新 | `xp_awarded`、`new_badges`、`lesson_added`、`stage_changes` |
| `SESSION_PAUSED` | 全場 | 有人離線 | `user`、`grace_sec` |
| `SESSION_RESUMED` | 全場 | 恢復 | — |
| `PEER_DISCONNECTED`／`PEER_RECONNECTED` | 全場 | 成員離線／重連 | `user` |
| `SESSION_SYNC` | 重連者 | 還原完整狀態 | 場次、目前步驟、已公開內容、本人私有資訊 |
| `SESSION_END` | 全場 | 場次結束 | `reason`（`NORMAL`／`CREATOR_LEFT`／`ABANDONED`） |
| `KICKED` | 舊連線 | 同帳號在別處登入；送出後 Server 以關閉碼 4000 關閉舊連線 | — |
| `BOAT_UPDATE` | 港口裡的其他人 | 某人的船出現（進入港口） | `user`、`x`、`z`、`heading`、`joined: true` |
| `BOAT_BATCH` | 港口裡的所有人（含自己） | 每 0.1 秒一次，這段時間內有人移動時才送 | `boats`：動過的船，每艘 `user`、`x`、`z`、`heading`；Client 略過自己的船 |
| `BOAT_LEFT` | 港口裡的其他人 | 某人的船消失（`HARBOR_LEAVE`、建立或加入場次成功、離線） | `user` |

## 7. 錯誤碼

| 錯誤碼 | 意義 |
| --- | --- |
| `INVALID_MESSAGE` | 格式錯誤或欄位缺漏 |
| `UNAUTHORIZED` | 未認證或 token 失效 |
| `USERNAME_TAKEN` | 帳號已存在 |
| `BAD_CREDENTIALS` | 帳密錯誤 |
| `ROOM_NOT_FOUND` | 場次代號不存在 |
| `ALREADY_IN_ROOM` | 已在其他場次中 |
| `TEAM_FULL` | 隊伍已滿 |
| `SETTINGS_LOCKED` | 場次建立後不能改設定 |
| `NOT_READY` | 人數未到齊 |
| `NOT_CREATOR` | 只有建立者能執行 |
| `WRONG_STEP` | 目前步驟不允許這個動作 |
| `NOT_YOUR_TURN` | 你不是這一步的可動作者 |
| `ALREADY_SUBMITTED` | 這一步已送出過 |
| `SESSION_PAUSED` | 場次暫停中 |
| `AI_UNAVAILABLE` | 保留：目前不會送出（AI 失敗一律改用備案，以 `AI_STATUS {state: fallback}` 通知） |
| `TOO_CLOSE` | 真假大考驗的假說法太接近正確答案 |
| `RATE_LIMITED` | 防濫用：訊息、登入或註冊太頻繁（REST 回 HTTP 429；specs/deployment.md「資安與防濫用」） |
| `TOO_FAR`／`LOCKED`／`BUSY` | 島嶼探險：離遭遇點太遠／區域或關主還沒解鎖／遭遇正被使用或自己在別的遭遇中（expedition.md §11） |
| `STALE_REVISION` | （EAI 草案，尚未實作）擴充房實驗：`move`／`take` 帶的控制項版次 `rev` 已過期。payload 另帶 `control_id` 與目前的 `rev`，之後推最新 `EXP_LAB`（[SPEC-EXP-SYNC §4](expedition-sync.md)） |
| `CLIENT_OUTDATED` | （EAI 草案）Client 未宣告 `exp_ai_v1` 卻要加入擴充房；不入房、不清檔（SPEC-EXP-SYNC §5） |
| `STORAGE_RETRY` | （EAI 草案）資料庫交易沒有寫入，狀態未改變；可用同一個 `action_id` 重送。payload 另帶 `action_id`（[ADR-0001](../docs/adr/0001-expedition-unit-of-work.md) §5.4） |

## 8. 循序圖

### 8.1 註冊、登入與認證

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    C->>S: POST /auth/register {username, password}
    S-->>C: 201 {username}
    C->>S: POST /auth/login {username, password}
    S-->>C: 200 {token, user}
    C->>S: WebSocket 連線 /ws
    C->>S: AUTH {token}
    S-->>C: RESULT {user}
```

### 8.2 建立、加入與開始（顯示缺額）

```mermaid
sequenceDiagram
    participant A as Client A（建立者）
    participant S as Server
    participant B as Client B
    A->>S: CREATE_ROOM {pack_id, concept_ids, team_size: 1}
    S-->>A: RESULT {code}
    S-->>A: LOBBY_STATUS {missing: 1, can_start: false}
    B->>S: LIST_ROOMS
    S-->>B: RESULT {rooms}
    B->>S: JOIN_ROOM {code, team: "B"}
    S-->>B: RESULT {room}
    S-->>A: LOBBY_STATUS {missing: 0, can_start: true}
    S-->>B: LOBBY_STATUS {missing: 0, can_start: true}
    A->>S: START_GAME
    S-->>A: GAME_START + ASSIGNMENT（私有）+ STEP {BET}
    S-->>B: GAME_START + ASSIGNMENT（私有）+ STEP {BET}
```

### 8.3 築橋對戰：押、講、挑戰（已移除，v9；保留作為歷史紀錄）

```mermaid
sequenceDiagram
    participant A as Client A
    participant S as Server
    participant B as Client B
    A->>S: BET
    B->>S: BET
    S-->>A: STEP {EXPLAIN}
    S-->>B: STEP {EXPLAIN}
    A->>S: SUBMIT_STONES
    S-->>A: RESULT {stone_ids}
    Note over S: B 尚未送出，A 的石頭暫不公開
    B->>S: SUBMIT_STONES
    S-->>A: STONES_REVEALED + STEP {CHALLENGE}
    S-->>B: STONES_REVEALED + STEP {CHALLENGE}
    A->>S: CHALLENGE {target_stone_id, card: "why", flag_stone_id}
    S-->>A: QUESTION_POSTED（不含紅旗位置）
    S-->>B: QUESTION_POSTED
    B->>S: ANSWER
    S-->>A: ANSWER_POSTED（不含回答者）
    B->>S: CHALLENGE
    A->>S: ANSWER
```

### 8.4 揭曉（M1 對照模式）與修復（已移除，v9）

```mermaid
sequenceDiagram
    participant A as Client A
    participant S as Server
    participant B as Client B
    S-->>A: STEP {MARK} + MARK_REQUEST {answer_card}
    S-->>B: STEP {MARK} + MARK_REQUEST {answer_card}
    A->>S: SELF_MARK
    B->>S: DISPUTE {stone_id}
    B->>S: SELF_MARK
    S-->>A: REVEAL（B 質疑的句子標為暫定）
    S-->>B: REVEAL
    S-->>A: STEP {REPAIR} + REPAIR_TODO
    A->>S: REPAIR
    S-->>A: STEP {SUMMARY} + SCORE_REPORT
    S-->>B: STEP {SUMMARY} + SCORE_REPORT
```

### 8.5 AI 驗橋與逾時備案（M2；已移除，v9。探險的 AI 判定見 expedition.md §8）

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    participant AI as AI 模組
    S-->>C: STEP {AI_PENDING}
    S->>AI: verify_bridge（第 1 次）
    AI--xS: 逾時
    S-->>C: AI_STATUS {attempt: 2, state: retrying}
    S->>AI: verify_bridge（第 2 次）
    AI-->>S: BridgeVerdict
    S-->>C: REVEAL
    Note over S,C: 若 3 次皆失敗或總時間超過 15 秒：<br/>AI_STATUS {fallback} → MARK_REQUEST（對照模式）
```

### 8.6 斷線與重連

```mermaid
sequenceDiagram
    participant A as Client A
    participant S as Server
    participant B as Client B
    A--xS: 連線中斷（ping 逾時或關閉）
    S-->>B: PEER_DISCONNECTED {A} + SESSION_PAUSED {grace_sec: 60}
    Note over A: 顯示「重新連線中」，指數退避重試
    A->>S: WebSocket 連線 + AUTH {token}
    S-->>A: RESULT + SESSION_SYNC
    S-->>B: PEER_RECONNECTED {A} + SESSION_RESUMED
```

### 8.7 同帳號重複登入

```mermaid
sequenceDiagram
    participant O as 舊 Client
    participant S as Server
    participant N as 新 Client
    N->>S: POST /auth/login
    S-->>O: KICKED
    S--xO: 關閉舊連線（不算離線、不暫停）
    S-->>N: 200 {token}
    N->>S: AUTH {token}
    S-->>N: RESULT + SESSION_SYNC（若在場次中）
```

### 8.8 每日一橋（單人）

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    C->>S: CREATE_ROOM {mode: "daily"}
    S-->>C: GAME_START + STEP {DAILY} + DAILY_ITEMS
    C->>S: RECALL {item_id, text}
    S-->>C: RECALL_RESULT（AI 判定；沒有 AI 時自動比對）
```

## 已移除（v9）

島嶼探險取代築橋對戰與速橋（expedition.md §15）。以下協定內容已從 `shared/protocol.py` 移除，Server 收到時回 `INVALID_MESSAGE`：

- 模式：`bridge`、`solo`；`CREATE_ROOM.ai_fill`（AI 學徒補位）；`LOBBY_STATUS.ai_fill_slots`。
- v11 起 `CREATE_ROOM.ai_fill` 重新加入，但意思不同：吹牛大會的 AI 船長補位（不是 v8 的 AI 學徒）。
- v10：模式 `hunt`、步驟 `HUNT`、訊息 `HUNT`／`HUNT_ROUND`／`HUNT_RESULT`、`CREATE_ROOM.difficulty`。
- 步驟：`BET`、`EXPLAIN`、`CHALLENGE`、`MARK`、`REPAIR`。
- Client → Server：`BET`、`SUBMIT_STONES`、`USE_HINT`、`CHALLENGE`、`ANSWER`、`CHAT`、`SELF_MARK`、`DISPUTE`、`APPEAL`、`REPAIR`。
- Server → Client：`ASSIGNMENT`、`STONES_REVEALED`、`QUESTION_POSTED`、`ANSWER_POSTED`、`CHAT`、`MARK_REQUEST`、`REVEAL`、`REPAIR_TODO`。
- 錯誤碼：`TOO_MANY_STONES`、`STONE_TOO_LONG`、`HINT_LIMIT`、`APPEAL_LIMIT`。
- `SESSION_SYNC` 的 `submitted_step`。

## EAI 草案　P0 日影實驗（同島 1–4 人一組）

> 依 PM 回覆（2026-12-14）收斂為 P0。狀態機見 [SPEC-EXP-LAB](expedition-lab.md)；鍵、重送、版本協商、延後結算與關主隱私的伺服器規則見 [SPEC-EXP-SYNC](expedition-sync.md)；交易見 [ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)。現有 `shared/protocol.py` 尚未接受下列欄位；實作時先寫嚴格模型（`extra="forbid"`）與雙端測試。學徒、`EXP_GUIDE`、四角色、語音屬 P1／P2，不在本節。

### 啟用與版本協商

- Server 開啟 `exp_ai_enabled` 時，`AUTH` 的 `RESULT` 帶 `features: ["exp_ai_v1"]`，以及 `in_session`（W6-Q2，新增的布林：認證當下仍在某個房間 → `true`；伺服器重啟過或寬限期已過 → `false`）。開關關閉時兩者都不帶，回覆與現在相同。Client 看到後，探險的 `CREATE_ROOM`、`JOIN_ROOM` 才帶 `exp_ai_v1: true`（舊版 Server 會因多餘欄位拒絕）。
- 房間版本 `exp_ai`（0 或 1）在建立時決定，之後不變。主題包沒有 P0 活動時降為 0，`CREATE_ROOM` 的 `RESULT` 為 `{code, exp_ai}`。
- `LIST_ROOMS.rooms[]` 增加 `exp_ai: int`；`EXP_WORLD` 增加 `exp_ai: int`。
- （技術主管補，W2）擴充房的 `EXP_WORLD.encounters[]` 中掛上活動的村民多一個 `lab: true`（只有布林，不帶 `activity_id`、題目或答案）；一般房與沒掛活動的遭遇不帶此欄。Client 據此顯示「講解／實驗」選擇。
- （技術主管補，W2）擴充房文字入口 `EXP_ANSWER` 的 `EXP_RESULT` 加 `probe_available: bool`（只送本人）：本人這次走到 `done` 或 `retry_later`、且本島本重點的探針尚未出現過時為 true（SPEC-EXP-LAB 探針文字版入口）。
- 未宣告 `exp_ai_v1` 的 Client 加入 `exp_ai = 1` 的房間回 `CLIENT_OUTDATED`，檢查早於入房、離開港口與 `fresh` 清檔。不沿用 `SETTINGS_LOCKED`。
- 完整的「Client 能力 × Server × 房間版本」表見 SPEC-EXP-SYNC §5。
- （W5m，位置合併）`exp_ai_enabled` 開啟時 `features` 另帶 `"pos_batch_v1"`（開關關閉時照舊沒有 `features`，AC-SYNC-21 不變）。Client 看到後，探險的 `CREATE_ROOM`、`JOIN_ROOM` 帶 `pos_batch_v1: true`；不論房間是不是擴充房都可以宣告。能力跟著**目前這條連線最後一次**的宣告：每次 `CREATE_ROOM`／`JOIN_ROOM`（含已在房內重送的 `JOIN_ROOM`）依這次的欄位重設；新登入（重連、被第二次登入踢掉）在重新宣告前一律視為沒有宣告。
  - 宣告過的人：其他人的移動改由 `EXP_PLAYERS_BATCH` 合併送達，不再收逐則的移動 `EXP_PLAYERS`。登島（`joined: true`）、被浪打回入口、閘門關閉時補送等非移動的 `EXP_PLAYERS` 照舊逐則送給所有人。
  - 沒宣告的人（舊 Client、開關關閉、舊 Server）：完全照舊收逐則的 `EXP_PLAYERS`。房間裡沒有人宣告時，Server 的移動處理與 W5k 完全相同（不排合併計時器）。
  - （W5q，重連後重新宣告）斷線重連、Server 把人放回原島（新登入之後的第一則 `EXP_WORLD`）時，Client 若在**這次** `AUTH` 的 `features` 看到 `pos_batch_v1`，就對原島再送**一次** `JOIN_ROOM {code, team: "A", exp_ai_v1?, pos_batch_v1: true}`（不帶 `fresh`），讓這條新連線重新拿到合併位置。規則：
    - 每次登入最多一次；不是重連回島（第一次登入、重連後被移到大廳、島已關閉、Client 自己已經送了 `CREATE_ROOM`／`JOIN_ROOM`、不在島上畫面、不知道島的代號）都不送；這次 `AUTH` 沒有 `pos_batch_v1`（舊 Server、開關關閉）也不送。
    - Server 對已在房內的 `JOIN_ROOM` 回同樣的 `RESULT`，再只對本人重送快照（§2 `JOIN_ROOM`）。Client **丟掉這一輪快照**：`RESULT` 之後的第一則 `EXP_WORLD`、它和下一則 `EXP_STATE` 之間的 `EXP_LAB`、那則 `EXP_STATE`；本人有進行中的關主回合（最近一則 `EXP_BATTLE` 沒有 `won`／`retreat`）時，再丟緊接著、同一場、帶 `encounter` 的那一則 `EXP_BATTLE`（重送的副本；回合結算的推送不帶 `encounter`，關主方式開關關著時 Server 也不重送，所以不會誤丟）。重連登入時的第一輪快照已經套用過，其後的回覆與推送也都已經到了，所以丟掉它不會少任何狀態；畫面上的實驗（含拖到一半的拉桿）、探針、導演卡、菁英與關主戰、聊天草稿、自己的化身位置、重送中的離線動作都不受影響，不論重送與 `JOIN_ROOM` 誰先誰後。中間夾著的其他訊息（例如 `EXP_PLAYERS_BATCH`、聊天）照常處理。
    - 舊版 Server（`JOIN_ROOM` 已在房內時再跑一次重連流程）多送的本人 `EXP_PLAYERS {joined: true}`，網頁本來就略過自己那一筆。
    - `JOIN_ROOM` 失敗：不提示、不換畫面，留在島上照舊收逐則的 `EXP_PLAYERS`。
  - 看得見的代價：網頁依 `age_ms` 把合併的位置畫在 250 ms 之前並依時間內插（第一筆、或停下超過 300 ms 再走時，先以畫面上的位置補一個起點，不往回跳也不一步跨完）。其他人的化身因此比逐則的指數平滑多晚約 0.09 秒，走路速度更均勻；自己的化身不受影響。


### 新增 Client → Server 訊息

| 類型 | payload | 成功時 `RESULT` |
| --- | --- | --- |
| `EXP_INTERACT`（擴充） | 原欄位加選填 `path: "solo_lab" \| "group_lab"`；省略走原講解 | `{lab, private}` |
| `EXP_LAB` | `{lab_id, action_id, action, ...}`；`lab_id` 由 Server 核發，`action_id` 由 Client 對每個邏輯動作產生（1–64 字元 `[A-Za-z0-9_-]`），重送沿用 | `{lab, private}`；結算時另帶本人 `result`；重送命中時另帶 `duplicate: true` |
| `EXP_RALLY_SKIP` | `{encounter_id}` | `{rally}`；只在擴充房、本人尚未到場且該關主正在集合時有效（SPEC-EXP-SYNC §9.3） |

`EXP_LAB` 的 `action`（P0 全集；不得附帶玩家身分、傷害、正解、判定或其他欄位）：

| action | 額外欄位 | 規則 |
| --- | --- | --- |
| `join` | 無（**不帶** `rev`） | 只在 `forming` 加入 |
| `start` | 無 | 發起人開始（離開時依加入順序遞補）；第二位組員加入後 `lab_start_open_s` 15 秒起，任一在線組員可開始，不自動開局。名單只凍結一次，同時開始的後到者回 `WRONG_STEP`；只有 1 人時照單人規則。`EXP_LAB.lab.start = {initiator, open_in_ms}` 只在 `forming` |
| `predict` | `choice_id`、`level: 1..3`、`use_charm?: bool` | 只鎖定本人首答，不結算；回本人 `stage: locked` |
| `observe` | 無 | 這輪先看；不判錯、不扣體力 |
| `leave` | 無 | 離組；不撤銷已鎖首答。在個人續做實例中即「離開，繼續探索」（SPEC-EXP-LAB §2.5 收尾點 ②） |
| `move` | `control_id`、`value_id`、`rev` | 只有 holder（`noon_any` 時任一組員可直接移到正午值）；`value_id` 為已定義的離散角度 ID；`predict` 階段不可移動；移到正午值即揭曉 |
| `yield` | 無 | 讓出本人握有的控制項 |
| `take` | `control_id`、`rev` | 控制項無人、holder 離線，或閒置滿 `lab_control_idle_s` |
| `evidence` | `item_id`、`choice_ids`（1–8 個不同的公開選項 ID） | 只判定本人當前證據 |
| `transfer` | `item_id`、`choice_ids` | 只判定本人當前變式 |

P0 **刪除** `split`（揭曉前不能分流）。舊稿的 `role` 欄位改為 `control_id`，`revision` 改為按控制項分開的 `rev`。

### 推送與快照

1. `EXP_LAB`（只送該組名單成員，逐一 `to_user`，不用 ALL）：`lab = {lab_id, encounter_id, path, phase, members: [{user, status, online}], controls: {sun: {holder, value_id, rev, idle_ms, idle_limit_ms, noon_any}}, predict_left_s?, start?, continues?, shadows[], observations[]?, chat?}`（白名單以 SPEC-EXP-LAB §3.1 為準）。`predict_left_s` 只在多人組（2–4 人）`predict` 階段；`shadows[]`（`{pole_id, length}`）在 `predict` 只有 `std` 的早晨影子，高桿揭曉後才出現；`observations[]`（`{obs_id, length}`）只在 `revealed`。`phase` 為 `forming / predict / operate / revealed / closed`；成員 `status` 為 `joined / predicting / locked / observing / working`，不含任何人的選項、信心或判定；**揭曉後所有成員的 `status` 一律送 `working`**，不洩漏誰對誰錯。`idle_ms`（int）為產生這份快照時 `holder` 已閒置的毫秒數（Server 端 `clock() − idle_since`；`holder` 為 null 時為 null）；Server **不推送**閒置到期，Client 以 `lab_control_idle_s × 1000 − idle_ms` 自行倒數後亮「接手」，`take` 由 Server 以注入時鐘再驗（未滿回 `BUSY`）。`noon_any` 跨過門檻時主動推送。`chat`（`[{user, text}]`，即島上最近 `CHAT_KEEP` 30 則，同 `EXP_WORLD.chat` 格式）只在 `phase` 進入 `revealed` 或 `closed` 的那一則 `EXP_LAB` 出現，用來補回揭曉前收不到的島上聊天；揭曉時另帶揭曉值。
2. `EXP_STATE` 增加 `private = {lab_id, attempt_id, stage, item, locked, result, assist, variant_left, guide}`，只給本人，空值為 null。`assist` 為 `["hint" | "seen_solution" | "peer" | "evidence_shown"]`；`variant_left` 為本島剩餘變式次數（上限 `lab_variant_max_per_island`）；`guide` 為 P1，P0 恆為 null。`result` 帶 `line: {template_id, text} | null`（每個回饋事件至多一句範本台詞，SPEC-EXP-LAB）。`stage` 為 `idle / predicting / locked / observing / evidence / variant / done / retry_later`。
3. `EXP_SCENE {effects: [effect_id], labs: [{lab_id, encounter_id, path, members: [user], joinable}]}`（ALL；`EXP_WORLD.labs` 同格式）：只有公開場景，不含題目、答案或成員狀態。**有活動的村民不寫入 `busy`**，也不送 `EXP_ENCOUNTER_UPDATE {busy_by}`；占用一律以 `labs` 表示（滿 `lab_group_max` 時 `joinable = false`）。其他遭遇的 `busy` 照舊。
4. **重連順序**（擴充房）：`EXP_WORLD → EXP_LAB → EXP_STATE（含 private）→ EXP_GUIDE`（`EXP_GUIDE` 為 P1，P0 不送）。探險不送 `SESSION_SYNC`。同帳號被踢下線的處理見 SPEC-EXP-SYNC §6.2。
5. **AI 來源標示**：`EXP_INTERACT` 回覆的 `question`、`EXP_ANSWER` 的 `result` 與推送 `EXP_RESULT` 增加 `origin: "pack" | "ai"`（[AI 契約 §1.1](ai.md)）。所有模式都帶；主題包題目為 `pack`。
6. **`AI_STATUS`**：擴充房只送請求者本人，不再以全場廣播（[AI 契約 §9.1](ai.md)；現行 `backend/game/base.py:157-159`）。

### 延後結算

- `predict`、`observe` 只寫本人存檔中的首答鎖，**不改**燈火、體力、區域燈火、全島燈火、`done`，也不產生 `EXP_SHARED`。
- 揭曉（holder，或 `noon_any` 時任一組員，把 `sun` 移到正午值）或全組關閉時，在單一交易內一次結算全部已鎖首答（含已離組、離線者），交易成功後才送：觸發者 `RESULT` → 每位在線名單成員 `EXP_LAB`、`EXP_STATE` → 全島**一則** `EXP_SHARED`。
- 揭曉前（組在 `predict`、`operate`，含單人），組內成員送的 `EXP_CHAT` 照常成功，但只送給組外的人與本人（回顯），不送其他組員；組內成員收不到任何島上的 `EXP_CHAT`，重連快照 `EXP_WORLD.chat` 也給空陣列。揭曉或關組時由 `EXP_LAB.chat` 一次補上最近 30 則，不再逐則補送 `EXP_CHAT`。互問邀請回 `BUSY`。
- 細節與驗收見 SPEC-EXP-SYNC §7。

### 重送、舊版次與錯誤

| 情況 | 回應（同一連線上先回覆、再快照） |
| --- | --- |
| 同一 `action_id`、同內容（雜湊範圍：去掉 `req_id`、補齊預設值後的 payload） | 原 `RESULT` 加 `duplicate: true`，再推本人最新 `EXP_LAB`、`EXP_STATE`；不重演副作用 |
| 同一 `action_id`、換內容 | `ERROR INVALID_MESSAGE` |
| `move`、`take` 的 `rev` 不是目前值 | `ERROR STALE_REVISION {control_id, rev}`（`rev` 為目前值），再推 `EXP_LAB` |
| 交易失敗 | `ERROR STORAGE_RETRY {action_id}`；狀態不變，可用同一 `action_id` 重送 |
| 新 `action_id` 再 `predict` 已鎖的題 | `ALREADY_SUBMITTED` |
| 非成員、`move` 時不是 holder | `NOT_YOUR_TURN` |
| `take` 時 holder 在線且閒置未滿 | `BUSY` |
| 組已關閉或階段不允許 | `WRONG_STEP`（不再用於版次衝突） |
| 越界選項、未定義的 `value_id` | `INVALID_MESSAGE` |
| 距離、占用、未解鎖 | `TOO_FAR` / `BUSY` / `LOCKED` |

`rev` 按控制項分開，從 0 起，holder 或值每變一次 +1；個人動作只驗個人階段與題號，互不衝突。

### 關主戰（擴充房）

- `EXP_BATTLE` 及所有巢狀 `battle`：`last` 一律為 `[]`，另給 `last_damage`（上一回合全隊總傷害）。個人結果只在本人的 `RESULT`。
- 回合結算前不逐人推送 `EXP_SHARED`；`_battle_resolve` 之後一次推送。
- `EXP_RALLY` 增加 `excused: [user]`；`need` 不含已選「先不參戰」或 `boss_invite_timeout_s` 內未到場的玩家。
- `members[].alive` 是已知、可接受的洩漏（SPEC-EXP-SYNC §9.2）。

### 大小

沿用 64 KB 訊框。`EXP_LOG`、`EXP_CLEAR`、`GET /me/profile`、`GET /sessions/{id}/replay` 的新增欄位與大小預算見 SPEC-EXP-LEARN。注意：重播讀的是已截斷的報告（`learning/service.py:297-309`），不能當作完整個人日誌的來源。

## EAI P1-A（W4）　導演、學徒、閒置指路、角色與私人副本

> 依 [W4 裁定](../docs/plans/w4-rulings.md) X-8、lab G-8、content §5；設計見 `docs/plans/w4-*.md`。全部在擴充房（`exp_ai = 1`）且對應的設定鍵開啟時才出現（SPEC-EXP-SYNC §12：`lab_roles`、`lab_continue_solo`、`strategy_registry_enabled`、`cross_pack_recall`，預設全關）；一般房與舊 Client 收不到。`shared/protocol.py` 對每一則新訊息都有嚴格模型（`extra="forbid"`、確切 JSON 型別）：C→S 解析失敗回 `INVALID_MESSAGE`；S→C 由 `server_message` 建立時驗證，不合格是 Server 的錯誤（拋例外，不送出）。

### 新增 Client → Server 訊息

| 類型 | payload | 成功時 `RESULT` | 規則 |
| --- | --- | --- | --- |
| `EXP_GUIDE` | `{action: "follow" \| "hidden" \| "muted" \| "help"}` | `{guide}`（同下方 S→C `EXP_GUIDE` 的 payload） | 學徒：跟隨、隱藏、靜音（PM-6：不主動出現示範台詞，求助與追問照常）、求助。求助的成本與上限照提示卷，記 `assistance: apprentice`（X-5） |
| `EXP_IDLE` | `{}` | `{landmark: {landmark_id, zone} \| null}` | Client 本機計時（作答、集合、聊天、選單、背景頁暫停），到 45 秒送一次。Server 只驗證並限次：作答中、集合中、實驗中（任一組的成員）、不在島上回 `WRONG_STEP`；同一趟同一區只回一次地標，之後回 `landmark: null`（lab G-8） |
| `EXP_LAB`（新 action） | 見下表 | 同 P0 | — |

`EXP_LAB` 新增的 `action`（P0 的欄位規則不變；`control_id` 不再只限 `sun`）：

| action | 額外欄位 | 規則 |
| --- | --- | --- |
| `continue_solo` | 無 | `lab_continue_solo` 開啟時，已 `locked` 的人轉入同一題的私人副本（lab §2.2）；首答仍是原鎖定那一筆 |
| `role_yield` | 無 | `lab_roles` 開啟時，讓出本人當值角色擁有的全部控制項（同 P0 `yield` 的時序與 `rev` 規則） |
| `draft` | `text: str`（去頭尾空白後 1–200 字；Server 以 `strip_unsafe` 清掉控制字元、刪除 HTML 標記；其餘的 `<`、`>` 換成全形 `＜`、`＞`，比較大小的意思不變） | `lab_roles` 開啟、本組在 `operate` 之後的查證或講解步驟、本人當值角色含查證者或講解者時才可送；其他 → `WRONG_STEP`。每人每組只送一次，第二次回 `ALREADY_SUBMITTED`。草稿未送出前只在本機，Server 不保存；送出後寫入 `exp_lab_actions`（同 P0 工作單元）。成功 `RESULT.private.draft = {author, role, text}`（只回作者本人） |
| `draft_view` | `user: str`（草稿作者） | 作者已送出**且**原組已共同揭曉（`phase = revealed` 由原組產生；個人提前揭曉、私人副本揭曉都不算）才回 `RESULT.private.draft = {author, role, text}`，只給發問者本人；條件不成立、作者不在原組或未送出 → `WRONG_STEP`，不帶任何內容。展開後本人**下一次**提交的查證或講解步驟記 `assistance` 含 `peer`；已鎖定的獨立預測不回寫 |
| `move`、`take`（擴充） | `control_id` | `control_id` 必須在登錄表的控制項集合內（`shared/protocol.py` 的 `LAB_CONTROL_IDS`，由 `backend/packs/registry.py` 在啟動時登錄；預設 `sun`、`page`、`mark`、`compare`、`reason_draft`）；不在集合內 → `INVALID_MESSAGE` |

### 新增 Server → Client 訊息（全部只送本人）

| 類型 | payload | 何時 |
| --- | --- | --- |
| `EXP_DIRECTOR` | `{suggestion_id, intent, reason_key, text, option_id: str \| null, point_id: str \| null}` | 導演在四個觸發點產生建議時（SPEC-EXP-AI §3.4、learning §1.2），只在 `strategy_registry_enabled` 開啟時；導演表第 5 列（無特定意圖的退路）送 `intent: "next"`。可忽略；不改島、題、關卡或移動權 |
| `EXP_GUIDE` | `{turn_id: int, mode: "follow" \| "hidden" \| "muted", memory: [{concept_id, point_id, state}], line: {intent_id, template_id, text, source: "template" \| "ai"} \| null}` | 學徒狀態或台詞改變時；擴充房重連順序 `EXP_WORLD → EXP_LAB → EXP_STATE → EXP_GUIDE` |
| `EXP_BATTLE`（擴充） | 原 `{encounter_id, battle}` 加 `pick_reason: {reason_key, point_id \| null} \| null` | 只在收件人**自己的**副本；`battle` 公開快照、隊友的副本、集合、重連與重播都不帶誰被個人化 |

### `EXP_LAB.lab` 新欄位（組員）

- `role_set_id: str | null`、`members[].role: str | null`（`lab_roles` 關閉時為 null 或不出現）。
- `members[].has_draft: bool`（`lab_roles` 開啟時出現）：只表示該員已送出草稿，任何時候都不含內容；只看到有草稿不算受助。草稿內容只經 `draft`／`draft_view` 的 `RESULT.private` 送給單一收件人，**不得**出現在 `EXP_LAB` 推播、`EXP_STATE`、重連快照或重播；重連後作者以 `draft_view {user: 本人}` 取回自己的草稿（作者看自己的草稿不需等共同揭曉；回覆同樣只有 `{draft}`），重連時的 `EXP_LAB` 推播不帶草稿。
- `controls` 以 `control_id` 為鍵：`{holder, holder_role?, value_id, rev, idle_ms, idle_limit_ms, noon_any?}`。
- `view`：模型專屬的公開投影，欄位白名單 `{model, cards?, seen?}`；`cards[]` 只有 `{card_id, title, seen, text?, date?, source?}`（content §1.2：`predict` 只有標題、`operate` 只有翻過的卡含內容、`revealed` 全部）。**不得**含判準、正解、`order`、`exclude`、任何人的選項或判定；`shared/protocol.py` 的 `LabView` 模型強制白名單。
- `view.notice: {label, text} | null`（PM-3 虛構練習標示；`label` 1–20 字、`text` 1–80 字；I-16）：主題包帶 `practice_notice` 時出現，Client 在進場、卡片與回顧顯示。
- `members[]` 白名單（`LabMember`）：只有 `{user, status, online, role?, has_draft?}`。`server_message` 建立 `EXP_LAB`、`EXP_STATE`、`EXP_WORLD`、`EXP_SCENE` 時，payload 任何層級出現草稿內容鍵（`draft`、`drafts`、`draft_text`，精確比對；`shared/protocol.py` 的 `DRAFT_CONTENT_KEYS`）一律拋例外不送；`has_draft`、`draft_peer` 這類只是名稱相近的鍵不算，`controls` 對照表裡登錄過的控制項 id（如 `reason_draft`）明確放行（值照樣檢查）。`register_lab_control_ids` 拒絕登錄草稿內容鍵當控制項 id。草稿內容只能走 `RESULT`。（W4d）

### 追問、示範與私人欄位（W4 整合裁定 I-12～I-16）

- **追問（學徒與村民共用）**：沿用 `EXP_TALK` 的 `stage = "followup"`，不另開訊息。`EXP_STATE.talk` 在這一步多帶 `followup`：companion `Followup.public()` 的欄位 `{intent, asker: "apprentice" | "villager", card, prompt, modality: "text" | "choice", point_name, bonus_eligible, choices?: [{choice_id, text}]}`，**不得**含答案卡、正解、更正或迷思 ID。C→S `EXP_TALK` 在 `modality = "choice"` 時以 `choice_id: str` 取代 `text`（兩者擇一，都缺或都給 → `INVALID_MESSAGE`；`choice_id` 不在本題選項內 → `INVALID_MESSAGE`）；`skip: true` 照舊。`talk_result` 在略過、離開或答錯時多帶 `correction: {correction, source}`（SPEC-EXP-AI §3.1：略過也呈現更正與出處）。只送本人。
- **示範**：探索中學徒（可示範狀態）的示範句走 `EXP_GUIDE.line`，`intent_id = "demo"`，另加 `cite: str | null`（出處；`line.source` 仍是 `template`／`ai` 生成來源）。實驗 P18 的證據示範沿用 `EXP_LAB` 回覆的 `demo`；只有示範出現在本人收到的回覆裡才記 `evidence_shown`（PM-7）。
- **離組續做入口**：`EXP_LAB` 本人回覆／推播的 `private.can_continue_solo: bool`。`lab_continue_solo` 開啟、本人已 `locked`、仍在原組且尚未進私人副本時為 `true`；其他情況 `false` 或不出現。Client 只在 `true` 時顯示按鈕。
- **`draft`／`draft_view` 的 `RESULT.private`**：只有 `{draft: {author, role, text}}`，不是完整的私人快照；Client 不得以它取代實驗快照。
- **`LabView.notice`**：`{label, text} | null`（content-pack §1.11 的虛構練習標示，`fictional: true` 的包才有）。`LabView` 不含 `current`（目前值看 `controls[control_id].value_id`）。
- **模型（`shared/protocol.py`，W4c）**：`FollowupView`（含 `FollowupChoice`；`modality = "choice"` 時 `choices` 2–8 個、`text` 時不得帶）；`ExpTalkPayload.choice_id`（`text`／`choice_id` 擇一，`choice_id` 只在 `followup`）；`TalkCorrection {correction, source}`（`check_talk_result`，Hub 在 `EXP_TALK` 的 `RESULT` 送出前驗證；狀態機改完前仍接受舊的字串 `correction`＋`source`）；`GuideLine.cite: str | null`（未帶視同 null）；`private.can_continue_solo` 必須是 bool；`check_lab_result(reply, action)` 在 `draft`／`draft_view` 時要求 `private` 只有 `{draft}`；`PracticeNoticeView {label, text}`。`server_message` 建立 `EXP_LAB`、`EXP_STATE`、`EXP_WORLD`、`EXP_SCENE` 時，任何層級出現 `answer_card`、`answer_choice`、`wrongs`、`misconception_id(s)`、`misconception_candidates` 一律拋例外；名為 `followup` 的物件必須符合 `FollowupView`；`talk.stage = "followup"` 時 `talk` 不得帶 `correction`、`source`。

### Hub 路由與限次（W4b）

`EXP_GUIDE`、`EXP_IDLE`（C→S）照一般探險訊息的路徑交給狀態機（`game.handle` → `_on_exp_guide`／`_on_exp_idle`，
回 `(RESULT payload, outbound)`；需要寫資料庫時回 `LabPlan`，走工作單元路徑）。Hub 在交給狀態機前：

1. 只在擴充房：一般房回 `WRONG_STEP`（同 `EXP_LAB`）。
2. 連線上限（每條連線的訊息額度）照舊；兩者都算 SYNC §4.3 的每場次動作上限。
3. `EXP_IDLE` 每條連線至少間隔 10 秒（Client 45 秒送一次）；太快回 `RATE_LIMITED`，不交給狀態機。
4. RESULT 送出前以嚴格模型驗證（`ExpIdleResult`、`ExpGuideResult`）；不符記 ERROR、回 `WRONG_STEP`，不送出內容。

### 未預期的例外（W4c）

Hub 處理一則訊息時（含狀態機、`plan.outbound()`、推送）拋出非 `ProtocolError` 的例外，**不得**讓該連線的處理迴圈結束：

1. 記 ERROR：房號、訊息類型、例外類別與最內層的程式位置；**不記** payload 或例外訊息文字（pydantic 的錯誤訊息會帶輸入值）。
2. 這則請求還沒回覆 → 回 `ERROR WRONG_STEP`，`message` 固定為 `server could not complete the request`，不帶 `detail`（協定沒有通用的伺服器錯誤碼）。已回覆（例如交易提交後才失敗）→ 不再回第二則。
3. 同一條連線的下一則訊息照常處理。
4. 交易已提交後才失敗（`outbound()` 或推送）：`RESULT` 與已處理動作都已寫入，不撤回；這次的推送略過，房間的變動序號照樣遞增（SYNC §4.2）。Hub 立刻給房內每位成員（含請求者）各送一份目前的快照（`lab_resync`：`EXP_LAB` → `EXP_STATE`，只送本人），所以每個人都看到已提交的狀態；某人的快照也失敗 → 記 ERROR 並記下，在他下一則訊息處理之前（持有房鎖）先補送，補成功後清除。同 `action_id` 重送照帳本回 `duplicate: true`，不會重複套用。

## EAI W5（G10）　回港卡、登島目標與回顧

依據 `docs/plans/w5-g10.md`、`docs/plans/w4-rulings.md` §5（W5-1、3、4、7、8、9、12、13）。旗標 `port_cards`（SYNC §12，預設關；Hub 放進 `game.flags`）。
一般房（`exp_ai = 0`）與旗標關：不出卡、不寫 `port`、不送下列任何訊息；`EXP_PORT_CHOICE`、`EXP_PORT_CHECK` 回 `WRONG_STEP`。
模型在 `shared/protocol.py`（全部 `extra="forbid"`、嚴格型別）。卡片、選擇、登島目標、學徒檢查、回顧的內容由 lab-engine
（`backend/game/expedition/port.py`）算；Hub 只負責投遞、路由與驗證。

### 新增 Server → Client 訊息（只送本人）

| 訊息 | payload（模型） | 何時 |
| --- | --- | --- |
| `EXP_PORT_CARD` | `PortCard {pack_id, card_id, kind, template_id, text, target: {concept_id, point_id, zone?, context_id?, variant_id?} \| null, reason_key}` | 見下方「投遞」 |

- `kind ∈ {lesson_due, sure_wrong, supported_retry, try_yourself, transfer, teach_check, none}`；`kind = none` 時 `target = null`、`text` 可以是空字串（只顯示「回大廳」）；其他種類 `text` 1–200 字。
- `card_id`、`target.*` 是 ID 格式；`template_id`、`reason_key` 是句框鍵（ID 格式外加 `.`，如 `next.try_yourself`、`port.none`）；`zone` ≥ 0。
- `target` 只帶概念／重點、區域提示，遷移卡另帶所選的反推情境 `context_id`、`variant_id`（W5-11）；**不帶** `encounter_id`（再登島是新島）。不含分數、排名、隊友資訊、`basis`、`visit_id`、`state`。
- `EXP_PORT_CARD` 屬 `PRIVATE_ONLY_TYPES`：Hub 只直接送給本人的連線，絕不以 `ALL`／`team` 送出；它不是房間訊息（玩家已離房）。

### 新增 Client → Server 訊息

| 訊息 | payload（模型） | 規則 |
| --- | --- | --- |
| `EXP_PORT_CHOICE` | `ExpPortChoicePayload {card_id, action: "accept" \| "decline"}` | 只在港口（不在任何房間）有效；在房內 → `WRONG_STEP`。`card_id` 不是本人任何存檔裡目前的卡 → `WRONG_STEP` |
| `EXP_PORT_CHECK` | `ExpPortCheckPayload {action?: change_condition \| missing_evidence \| finish, choice_id?}` | 只在房內（登島目標是學徒檢查時）；在港口 → `WRONG_STEP`。見「學徒檢查」 |

`EXP_PORT_CHOICE`：Hub 在本人的使用者鎖內讀存檔，呼叫 lab-engine 的純函式 `port.apply_choice(eai_v1, card_id, action)`：

- `accept` → `chosen`；`decline` → `declined`，且（`kind ≠ none` 時）`[kind, concept_id, point_id 或 ""]` 加進 `port.declined`（最多 16 筆，W5-2：只有明確的「先不要這個」才算拒絕）。
- 卡已不是 `offered`（選過、或已登島）→ 不改存檔（冪等）；回應照樣是 `RESULT {card_id, state}`，`state` 是卡目前的狀態。

### 學徒檢查（`kind = teach_check`，W5-4、W5-12）

玩家在港口接受學徒檢查卡 → 下次登島 `landing_goal.kind = teach_check`。檢查在房內進行：

- `EXP_PORT_CHECK` 由 Hub 在房鎖內交給 `ExpeditionGame.port_teach_check(user, action, choice_id)`：`action` 省略＝開始（已開始就重送同一畫面，不再寫事件）；
  其餘交給 companion 的 `teach_check_act`。本趟沒有學徒檢查目標、companion 拒絕這一步、或沒有 `port_teach_check` 的局 → `WRONG_STEP`。
  `choice_id` 只有 `missing_evidence` 帶、而且必帶。展示事件由 lab-engine 照一般流程寫（PM-7）；不加分、不加掌握。
- 與 `EXP_PORT_CHOICE` 分開的理由：選擇是港口的一次性決定；檢查是房內同一個目標上可重複的步驟，狀態在局裡。
- `RESULT {teach_check: TeachCheckView | null}`（`null`：新島上已沒有可示範的新場景，目標不變，W5-13）。送出前以 `PortCheckResult` 驗證，
  不合格 → 記 ERROR（只記驗證錯誤的第一行）、`WRONG_STEP`。只回本人。
- `TeachCheckView` 欄位照 companion `apprentice.TeachCheck.public()`：
  `{concept_id, point_id, speaker: "apprentice", rule: {name, content, source}, scene: {variant_id, prompt}, claim: {choice_id, text},
  shown: [{card_id, text}] (1–8), evidence_choices: [{card_id, text}] (2–8), actions, result, no_more_conditions, done}`。
- `result` 只在玩家指出證據之後才有：`actions` 仍含 `missing_evidence` 時 `result` 必須是 null；有值時是
  `{verdict: ok | wrong, picked, missing: {card_id, text}, correction, source}`，`picked` 必須是 `evidence_choices` 之一。
  `done` 時 `actions` 是空的；沒 `done` 時一定有 `finish`；`no_more_conditions` 時沒有 `change_condition`；動作不重複。

### 投遞（W5-1、W5-14）

港口一次只有一張邀請（SPEC-JOURNEY §3、AC-JNY-07）。

1. lab-engine 在 `remove_player` 算卡並寫進本人存檔 `eai_v1.port.card`（`state = "offered"`；每個包至多一張）。
2. 主動離開：Hub 寫完存檔、回 `LEAVE_ROOM` 的 `RESULT` 之後，從**資料庫裡的存檔**以剛離開那局的 `port_card_of(user, save)` 取**這個包**的卡送出；不另送別的包的卡。
3. `HARBOR_ENTER`（含斷線寬限期滿離島後回港）：Hub 讀本人所有包的存檔，以 port 模組的同一個 `port_card_of`（只讀存檔）取 `offered` 的卡，
   依 lab-engine 包內用的 SPEC-EXP-LEARN §3.5 順序（`port.NEXT_ORDER`，學徒檢查卡其後，`none` 最後）取最前一張，同級取 `pack_id` 小的；
   在 `HARBOR_ENTER` 的 `RESULT` 之後送出。**每次進港至多一張**。
4. 那一張這條連線已送過、還沒決定 → 什麼都不送（不換成另一張）。拒絕之後同一次進港不推下一張；下次 `HARBOR_ENTER` 才依第 3 步送下一張。
5. 冪等：重連後的新連線在第 3 步再送同一張（同 `card_id`、同內容），Client 以 `card_id` 去重。卡一旦不是 `offered` 就不再送。
6. 卡不合 `PortCard` → 記 ERROR（只記例外類別名）、不送。

### `EXP_STATE.private.landing_goal`（W5-3、W5-17）

`LandingGoal {goal_id, kind, state: "landed" | "swapped" | "free", encounter_id: str | null, zone: int | null, template_id, text, from_card: bool} | null`。
`kind` 同卡片；`state` 必填（由 lab-engine 填；Client 不自行推斷，重新載入頁面也看得到 `free`）：

- `landed`（原活動可行）、`swapped`（換成同目標的村民）：綁遭遇時一定有 `zone`；學徒檢查目標是 `landed`、不綁遭遇（`encounter_id = null`，`zone` 可為 null）。
- `free`（新島上沒有可行任務，自由探索）：`encounter_id`、`zone` 都是 null；`text` 仍必填。

每趟登島算一次後凍結，同趟重連照 SYNC §6.1 送同一份。只在本人的 `EXP_STATE.private`。

### 回顧 `recap`（`EXP_CLEAR` 推送、`EXP_LOG` 的 `RESULT`）

`Recap {facts: [{fact_id, kind?: success | repair | next, text}] (0–3 筆), source: "rule" | "ai"} | null`；`fact_id` 是本人本趟的事件 ID
（ID 格式外加 `:`、`.`，至多 128 字），`text` 1–200 字。本趟沒有可說的事實時 `facts` 是空的（不創造沒做過的事）。只本人。

#### AI 改寫的回顧（`exp_recap`，W5-16，P1）

只在 `exp_ai_enabled`、`port_cards` 都開、房間是擴充房、且 Hub 有 AI 時才有；任一關閉時行為與沒有這一節完全相同（不呼叫、不送新訊息）。

1. **觸發**：本人的規則回顧（`source: "rule"`）實際送到本人連線之後——`EXP_CLEAR` 推送或 `EXP_LOG` 的 `RESULT`。
   Hub 在房鎖內只做快照（已展示的回顧、本人本趟事件、`visit_id`），交給 `backend/ai/recap.py build_request`；
   AI 呼叫一律在房鎖外的背景 task（`produce`）。
2. **不呼叫的情況**（不扣額度）：沒有可用事實（`build_request` 回 None）；本人分組是 `control`（`learning_ctx[user]["ai_group"]`）；
   本趟已呼叫過一次（每人每趟最多 1 次 `exp_recap`）；本人本趟私人 AI 呼叫已達 `exp_private_calls_per_visit`（預設 6，SPEC-AI §8.6）；
   本人或全站的 AI 額度（`AIBudget`）不足；AI 佇列滿了（見下）。每一次嘗試（含重試）各算一次私人呼叫、各扣一次額度；
   重試時額度不足就放棄（`budget_visit`／`budget_user`／`budget_global`），規則回顧不變。
   - **AI 佇列（SPEC-EXP-SYNC §10）**：進行中的 `exp_recap` 算進 `ai_concurrency`（`ai_queue_depth()` 的「進行中」）、
     本房的 `ai_room_pending_max` 與全站的 `ai_queue_max`（「進行中＋排隊」）；其他 AI 請求的准入與開始也把它算進去，
     回顧結束時排隊中的請求接著開始。回顧**不排隊**：開始時任一上限已滿就記 `queue_full`、不呼叫——規則回顧已經在畫面上，
     晚到的改寫沒有用，排隊只會和玩家正在等的請求搶位子。
   - **回顧的累加（W5-18，lab-engine `recap_for`）**：空的回顧不凍結——登島後先開 `EXP_LOG` 得到空回顧，之後玩完實驗再開就有事實。
     已展示過的事實同趟保留 `fact_id`、順序與文字（含已採用的 AI 句子），不改寫；之後每次展示（`EXP_LOG` 或 `EXP_CLEAR`）
     把**尚未展示過的種類**（`success`、`repair`、`next` 的順序）接在後面，合計至多 3 筆，所以 `EXP_CLEAR` 涵蓋整趟。
     `repair` 只在本趟該重點**先有**答錯或部分對時才有（不創造沒做過的修正）；全部做對只有 `success`。
     **`next`（W5-19）**：只在 `EXP_CLEAR`（`EXP_LOG` 永遠不帶），且已有 `success` 或 `repair` 時才加；取自與回港卡同一個
     SPEC-EXP-LEARN §3.5 選擇、用回港卡的核可範本句，`fact_id` 為 `{visit_id}:next:{template_id}`；沒有下一步就不加。
     `next` 不是本人事件：不送進 `exp_recap` 請求，也不會單獨觸發呼叫。
     AI 仍是每人每趟至多 1 次，由**第一次非空**的規則回顧觸發；採用依 `fact_id` 套在當下已展示的回顧上（之後接上的事實保留規則句）。
     採用後 `source` 一直是 `"ai"`，之後接上新事實也不再觸發第二次呼叫。新的一趟（新 `visit_id`）從空的開始。
3. **結果**：AI 回來後 Hub 取房鎖，確認本人仍在同一房、同一趟（`visit_id` 相同），再呼叫 `Hub.on_recap_result(room_code, user, result, templates)`
   → lab-engine `port_recap_result`（已展示、未遲到、合法、非 `control`、每趟一次才採用）。房間或本人已不在、重連到另一趟、沒有採用 → 丟棄，不送任何訊息。
4. **採用時**送 `EXP_RECAP` 給本人：

| 訊息 | payload（模型） | 何時 |
| --- | --- | --- |
| `EXP_RECAP`（S→C，只送本人） | `ExpRecapPayload {visit_id, recap: Recap}`，`recap.source` 必須是 `"ai"` | 採用的那一刻一次 |

- `EXP_RECAP` 屬 `PRIVATE_ONLY_TYPES`：只能 `to_user`，`ALL`／`team` 一律丟棄並記 ERROR。Client 收到後以它取代本人畫面上同一趟（`visit_id`）的回顧；`visit_id` 不是目前這一趟就忽略。
- 之後同一趟的 `EXP_LOG`（含重連後）回的 `recap` 就是採用後的版本；`EXP_CLEAR` 已送出的不重送。
- 採用時 lab-engine 把事實 ID 記進 `port.recap_used`（`p.eai`）；採用本身不排存檔，`p.eai` 在下一次照一般流程的存檔（最晚離島）寫進資料庫。
  **伺服器在採用後、存檔前當掉**：這一筆 `recap_used` 遺失。玩家看不到差別——`recap_used` 目前只寫不讀（沒有任何規則依它挑事實或擋重複）；
  每趟一次靠的是記憶體裡的 `recap_shown` 與 `visit_id`，重啟後重新登島是新的一趟（新 `visit_id`、新事件），舊一趟的回顧不會再出現，
  所以不會看到錯的或重複的回顧。`AI_RESULT` 事件照常寫入，稽核不缺。日後若有規則讀 `recap_used`（例如跨趟不重複），要先改成採用時立即存檔。
- 結果記 `AI_RESULT`／`AI_FALLBACK` 事件（`kind: exp_recap`、`reject_reason`、`adopted`），不記句子內容。

### 私人性

`server_message` 建立 `EXP_LAB`、`EXP_WORLD`、`EXP_SCENE` 時，任何層級出現 `port`、`port_card`、`landing_goal`、`recap`、`declined`、
`last_context`、`recap_used`、`seen_variants`、`teach_check` 鍵一律拋例外（`EXP_STATE` 是本人的，`landing_goal` 只能在 `private`）。

### 固定分組（W5-7，AC-AI-19、AC-JNY-08）

- 試玩隊伍預先登錄在 `trial_teams_path`（SYNC §12；JSON `{"teams": [{"team_key", "members": [username…], "dialogue_arm": "ai" | "template"}]}`，
  `team_key` 是 ID 格式的假名隊號，一個帳號只能屬於一隊）。啟動時嚴格驗證，不合格不啟動。
- Hub 在每次有人登島（`_expedition_join`，`add_player` 之前）重算本場次的分組並寫進資料表 `session_trial`（每場次一列）：
  本場次到目前為止登島過的人全部屬於同一支登錄隊伍 → `{team_key, dialogue_arm, registered: true, mixed: false}`；
  有人不屬於任何隊伍 → `registered: false`；有人屬於不同隊伍 → `mixed: true`（一旦混隊，本場次之後一直是混隊）。
  未登錄或混隊時 `dialogue_arm = "template"`、`team_key` 取第一位登錄者的隊號（沒有就 null），不進主要比較。
- 分組由登錄表決定，所以同一隊跨趟（不同場次）得到同一個 `dialogue_arm`。
- 狀態機只讀 `game.trial = {team_key, dialogue_arm, registered, mixed, team_size}`（`team_size` 是登錄隊伍人數，未登錄為 null）；
  沒有登錄表時 `game.trial` 是 `{team_key: null, dialogue_arm: "template", registered: false, mixed: false, team_size: null}`。
- lab-engine 讀的對照組鍵：`learning_ctx[user]["ai_group"]`。有登錄表時 `dialogue_arm = ai` → `"ai"`、`template` → `"control"`
  （未登錄、混隊都是 `control`）；沒有登錄表（不是試玩）→ `null`，不分組。Hub 每次讀 `learning_ctx`（登島、`reload_learning`）都帶上，
  分組改變（混隊）時同局每個人一起改。

### 私人性的驗收（金絲雀）

每一種新訊息各一個測試：在本人的私人欄位放金絲雀字串，逐一檢查同島其他每位收件人收到的每一則訊息都不含它；Hub 對錯誤地址（`ALL`、`team`）的私人訊息一律不送。

## EAI W5（G08）　關主作答方式、階段與迷霧追問

> 依 [G08 契約](../docs/plans/w5-g08-contract.md)（PM 已核可；§G 優先於前文）。全部只在擴充房（`exp_ai = 1`）且對應旗標開啟時出現
> （SPEC-EXP-SYNC §12：`boss_explain_modes`、`boss_phases`、`fog_followups`，預設全關，Hub 放進 `game.flags`）。旗標關閉、一般房、
> 舊 Client：行為與訊息與沒有這一節完全相同。`shared/protocol.py` 的模型都是嚴格的（`extra="forbid"`、確切 JSON 型別）：
> C→S 不合格回 `INVALID_MESSAGE`；S→C 由 `server_message` 建立時驗證，不合格是 Server 的錯誤（拋例外，不送出）。
> 分工：回合狀態機、階段、改抽、追問行為與重連還原屬 lab-engine；本節定訊息、路由、計時與存檔的介面。

### 關主「講」回合的作答方式（`boss_explain_modes`）

回合抽到 `talk` 而該重點有已核可的組句判準時，本人副本的 `EXP_BATTLE` **不帶題目**，改帶 `mode_offer`；沒有核可判準時全隊在抽題時就改抽
非文字題型（不送 `mode_offer`，契約 A.1）。

**C→S `EXP_BOSS_MODE`**（模型 `ExpBossModePayload`）

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `encounter_id` | str（1–40） | 正在打的關主 |
| `round` | int（1–64） | 目前回合，與 `battle.round` 相同（從 1 起） |
| `mode` | `"ready" \| "free" \| "compose" \| "skip"` | `ready`＝選擇畫面已可操作（起算倒數）；`skip`＝這回合先跳過 |

| 情況 | 回應 |
| --- | --- |
| `ready`（第一次或重複） | `RESULT {mode_offer}`；已選過則回 `RESULT {my_mode, next_question?}`。重複的 `ready` 不重新計時、不改狀態 |
| `free`／`compose`（在 `mode_offer.options` 內） | `RESULT {my_mode, next_question}`：`free` 是現行 talk 題，`compose` 是組句題（下方） |
| `skip` | `RESULT {my_mode: "skip", unanswered: {round, reason: "skipped"}}`；本回合本人未作答 |
| 本回合已選、已跳過、已逾時或已作答，再送 `free`／`compose`／`skip` | `ALREADY_SUBMITTED`（選定後不可切換；截止後才到的一律拒絕） |
| `round` 不是目前回合、不在戰鬥中、本回合不是方式選擇、旗標關、`mode` 不在 `options` | `WRONG_STEP` |

`RESULT` 的形狀是 `ExpBossModeResult`（`check_boss_mode_result` 驗證）：`mode_offer` 與 `my_mode` 恰好一個；`next_question` 只跟 `free`／`compose`。

**選方式前不洩重點**：`pick_reason` 帶 `point_id`，不得和 `mode_offer` 出現在同一則（本人的 `EXP_BATTLE` 副本、`EXP_BOSS_MODE` 的 `RESULT`、進關主戰的 `EXP_INTERACT`／`EXP_RALLY_START` 的 `RESULT`）；選完（`my_mode` 為 free／compose）才可附。Hub 送 `RESULT` 前以 `check_boss_entry_result` 驗 `EXP_INTERACT`／`EXP_RALLY_START`（帶本人欄位時規則同 `EXP_BATTLE` 本人副本），不合格不送、記 ERROR、回 `WRONG_STEP`；推送由 `_check_server_payload` 擋。

**作答**：沿用 `EXP_ANSWER`。`free` 照舊文字；`compose` 的 `answer` 是證據 ID 的順序 `list[str]`：不重複、長度等於 `slots`、每個都在
本題 `evidence` 裡（`check_compose_answer`，不合格 `INVALID_MESSAGE`）。還沒選方式就送 `EXP_ANSWER` → `WRONG_STEP`；跳過或逾時後 →
`ALREADY_SUBMITTED`。同隊各人可選不同方式；首答鎖定、信心、難度、傷害規則都不變。

**S→C `EXP_BATTLE` 本人副本的新欄位**（只在收件人自己的副本；`battle` 公開快照、隊友的副本、`EXP_RALLY`、`EXP_ENCOUNTER_UPDATE`、
`EXP_WORLD`、`EXP_PLAYERS`、`EXP_SHARED`、`EXP_SCENE`、`EXP_LAB` 任何層級都不得出現）

| 欄位 | 形狀（模型） | 何時 |
| --- | --- | --- |
| `mode_offer` | `ModeOffer {round, options: ["free", "compose"], can_skip: true, left_s: int \| null}` | 本人本回合還沒選。`left_s = null`：不限時（單人）或尚未起算。不含題目、重點、概念或證據 |
| `my_mode` | `"free" \| "compose" \| "skip"` | 本人本回合已選（重連時取代 `mode_offer`） |
| `next_question` | 現行 talk 題；`compose` 時為 `ComposeQuestion` | 已選 `free`／`compose`，或本回合不是方式選擇（現行） |
| `unanswered` | `BossUnanswered {round, reason: "skipped" \| "timeout" \| "disconnected"}` | 本人該回合以未作答收場 |

`mode_offer` 與 `next_question` 不同時出現；`mode_offer` 與 `my_mode` 不同時出現。帶這四個欄位任一個的 `EXP_BATTLE` 屬只送本人的訊息
（`is_private_only`），Hub 對 `ALL`／`team` 一律丟棄並記 ERROR。

**組句題 `ComposeQuestion`**：`{qtype: "talk", mode: "compose", point_id, point_name, prompt, evidence: [{evidence_id, text}] (2–12), slots: int (1–8)}`。
嚴格白名單：**不得**含正確順序（`answers`）、哪張是干擾（`distractor_reason`）、`examples`、`status`、`source` 或任何人的答案。

**組句揭曉 `compose_reveal`（W5h，PM PR #82 補充：關主組句 §5.4）**：`compose` 作答的 `EXP_ANSWER` `RESULT.result.compose_reveal`，
只給作答的本人、作答之後才有；`mode_offer`、`EXP_BOSS_MODE` 的 `RESULT`、本人或隊友的 `EXP_BATTLE`、重連副本都不得帶。
模型 `ComposeReveal`（`check_compose_reveal`）：

| 欄位 | 形狀 | 說明 |
| --- | --- | --- |
| `order` | `[{evidence_id, text, source}]`（1–8） | 玩家排對的那一種合法順序；沒排對就是最接近的一種（同位置相同的卡最多，平手取主題包順序第一個）。`source` 是可展開的出處 |
| `matched` | bool | 玩家的順序等於 `order` |
| `one_of_several` | bool | 判準有多種合法順序（Client 標「其中一種排法」） |
| `difference` | `null` 或 `{kind: "distractor" \| "misplaced", slot, evidence_id, expected_id, reason}` | 規則式的一個關鍵差異：由左到右第一個和 `order` 不同的格子。`evidence_id` 是玩家放的卡、`expected_id` 是 `order` 在那一格的卡；玩家放的卡不在 `order` 裡 → `distractor`（真的干擾卡時 `reason` 是主題包審核過的干擾理由，沒有或那張卡在別種合法排法裡就 `null`），在 `order` 裡 → `misplaced`、`reason` 為 `null`。`matched` 時恰為 `null`，否則恰有一個。不含生成文字 |

**計時（PM-9，契約 G.1）**

- 多人房（開戰名單 ≥ 2）：每人各自 `boss_mode_timeout_s`（預設 30）。從 Server **第一次收到本人的 `ready`** 起算；送出 `mode_offer` 後
  `boss_mode_ready_grace_s`（預設 5）秒仍沒收到 `ready`，由 Server 自行起算。選定（`free`／`compose`）即取消倒數，之後沿用原答題規則（無期限）。
- 單人：不限時（`left_s = null`）。
- 截止由 Hub 的計時器驅動（狀態機的 `next_deadline()`／`on_timer()`，注入的時鐘），在房鎖內處理；與同時送達的選擇或答案以房鎖內先處理者為準，只有一個結果。
- 到期：本人在線記 `timeout`，離線記 `disconnected`。斷線期間倒數照走；重連不重新計時。
- 未作答（三種原因）都不推定自由講解、不記概念錯誤、不影響掌握、不當成 `wrong`；對戰鬥的影響沿用現行「未作答」規則。全員未選或都跳過：
  回合照常結算進入下一回合，不卡住、不無限重抽。
- 事件（SPEC-EVENT，learning 擴充）：未作答記 `unanswered_reason`，並記選擇畫面起算後經過的毫秒數 `mode_open_ms`；`compose` 作答記
  `answer_kind: compose`、`modality: operate`。

**重連**：未選者拿回 `mode_offer`（`left_s` 為剩餘秒數）；已選者拿回 `my_mode` 與該方式的 `next_question`；已作答者照現行等待結算：離線期間仍留在戰鬥裡（作答照常計入），結算前回來（含被同帳號登入踢掉後的新連線、對帳失敗的重載）在 `EXP_WORLD` 之後收到戰鬥副本 `EXP_BATTLE {encounter, battle}`；結算時仍離線就在結算時退出（SPEC-EXP-SYNC §9.4）。

**存檔（backend-core 裁定，W5 G08）**：關主戰現在只在記憶體裡（不寫 `eai_v1`、不經 ADR-0001 的交易；伺服器重啟後戰鬥本來就不存在，
島上狀態由存檔還原，關主回到可挑戰）。所以：

- 選定的方式與起算時刻寫進**記憶體中的回合狀態**，和首答鎖定在同一次房鎖內的同一個狀態機呼叫裡改（中間沒有 `await`），
  所以截止、重送、同時送達都只有一個結果；同一個行程內的斷線重連都能還原。狀態機回 `(reply, outbound)`，不回 `LabPlan`；
  截止由 `on_timer` 回 `Outbound`。
- **伺服器重啟**：與現行關主戰相同，進行中的戰鬥（含選定的方式）不還原，該回合不結算、不記未作答；玩家重新集合開戰。
  契約 A.5「伺服器重啟後都能還原」在關主戰持久化之前做不到，這一點已回報 PM（要做須先把整場戰鬥寫進存檔，另立工作）。
- 稽核：Hub 照常為每則 `EXP_BOSS_MODE` 記事件列（只有 C→S 的 `{encounter_id, round, mode}`），未作答原因由狀態機的學習事件記。

### 關主選題階段（`boss_phases`）

`quiz`/`talk` → `fog` → `scenario`/`chain` 循環；同一回合全隊同階段、同題型；缺題跳階段，禁止連續同型。沒有合法輪替時停止抽題、
記 `boss_material_shortage`，走現行結束規則。不新增訊息；因缺題而結束（開戰時或戰鬥中抽不到題）的那則公開 `EXP_BATTLE` 在 `battle` 裡 `retreat: true` 旁加 `reason: "material_shortage"`（只有這個值；回合用完或撤退不帶），讓 Client 說「題目用完了」而不是當成錯誤。不帶任何玩家或重點資料；沒有這欄的舊 Server 照現行撤退文字（Client 視為選填）。

### 迷霧怪證據追問（`fog_followups`）

迷霧怪遭遇結算之後，走 I-12 的追問通道：`EXP_STATE.talk.followup` 的 `asker` 加 `"monster"`（`FollowupView`），`intent: "counterexample"`。
回應沿用 `EXP_TALK {stage: "followup", choice_id | text | skip}`。一般怪最多 1 次、`elite: true` 最多 2 次；不發燈火、不重算傷害，原遭遇只結算一次。

### 開局免打字檢查（G08 D，AC-JNY-04；不新增訊息）

探險房建房、島建好之後（擴充房以掛上活動的島），Hub 呼叫 `backend.packs.typing_free.typing_free(pack, world, features)`，
`features` 只放本房真的開啟的功能：擴充房 `exp_ai`，再加上 `boss_explain_modes` 開啟時的 `boss_explain_modes`（一般房是空的；語音永遠不算）。
結果 `{ok, gaps: [{zone, reason, scope}], teacher_notes: [str]}`（`teacher_notes` 是 `teacher_notes(report, world)`，通過時為 `[]`）
寫進場次的開局紀錄 `sessions.settings_json.typing_free`，報告與教材頁由 learning 從這裡讀。**不送給任何玩家**；檢查出錯只記 ERROR，
開局紀錄不帶這個鍵，遊戲照常。其他模式不檢查。

### 教材報告：關主作答方式統計（REST）

`GET /sessions/{session_id}/boss_report`，授權與 `GET /debug/stats` 相同（營運端的 `FEYNRUTA_STATS_TOKEN`，Bearer）：沒設定 → 404；
Bearer 不對，**包括任何玩家的登入 token** → 401（目前沒有老師帳號；老師頁由營運端轉交）。場次不存在 → 404。
回應 `{session_id, pack_id, report}`，`report` 是 learning 的 `metrics.boss_round_report(events, typing_free)`（SPEC-EXP-LEARN §7.8）：
`events` 是該場次 `expedition_evidence` 全部列，`typing_free` 取自 `sessions.settings_json.typing_free`。只有彙總數字：沒有玩家名稱、
沒有作答文字。開局紀錄的 `typing_free` 形狀不對或讀不出來 → `report.typing_free = null`（未知，不當作支援），其他欄位照常。

### 鍵入講解的輸入方式（G11 預留）

`EXP_ANSWER`（`answer` 是文字時）與 `EXP_TALK`（帶 `text` 時）可帶 `input_mode: "text" | "voice"`，預設 `"text"`；其他值、或沒有文字卻帶
`"voice"` → `INVALID_MESSAGE`。只供記錄（事件欄位由 learning 定），**不影響判定**、不新增 AI 呼叫、不扣額度。
