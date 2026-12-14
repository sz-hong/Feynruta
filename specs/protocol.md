# 規格：通訊協定

> 規格編號：SPEC-PROTO · 版本：4.0（2026-12-02，v9：移除築橋對戰與速橋）· 狀態：**已核可**
> 文件修訂 4.2（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。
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
- **訊息頻率**：每條連線平均每秒最多 30 則（短時間可到 60 則）。超過的訊息直接丟掉：帶 `req_id` 的回 `ERROR RATE_LIMITED`，不帶的（移動）不回。一條連線累積被丟掉 200 則就以關閉碼 1008 斷線。Client 移動每秒 10 則，正常操作碰不到。
- **外層格式**（固定）：

  ```json
  { "type": "EXP_INTERACT", "req_id": 12, "payload": { } }
  ```

- **請求與回應**：Client 送出的每則訊息帶遞增的 `req_id`；Server 以 `RESULT`（成功）或 `ERROR`（失敗）回覆並帶相同 `req_id`。Server 主動推送的訊息 `req_id` 為 `null`。
- **認證**：連線後第一則必須是 `AUTH`；5 秒內未認證或失敗則關閉連線（關閉碼 1008）。token 不放在 URL。同帳號在別處登入時，舊連線收到 `KICKED` 後以關閉碼 4000 關閉。
- **連線偵測**：Server 採 uvicorn 的 WebSocket ping（20 秒間隔、20 秒逾時）；Client 每 15 秒送 ping，30 秒未收到 pong 視為斷線。
- **重連**：Client 以同一 token 重新連線並 `AUTH`；token 失效（例如 Server 重啟）則先 `POST /auth/login`。若仍在場次中，Server 認證成功後推送 `SESSION_SYNC`。
- **私有資訊**：押注、燈塔提示、迷霧講法的標示、指派的重點、個人報告只送給本人。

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
| `AUTH` | 認證（含重連） | `token` | `{user}`；若在場次中另推送 `SESSION_SYNC` |
| `LIST_ROOMS` | 場次清單 | — | `{rooms:[{code, pack_title, mode, members, capacity, status, current_step}]}` |
| `CREATE_ROOM` | 建立場次 | `mode`（必填：`expedition`／`daily`／`fib`／`naval`）、`pack_id`、`concept_ids`（`fib` 1–3 個；`naval` 0–3 個；`daily`、`expedition` 可省略）、`team_size`（`fib`、`naval` 1–3，容量為 2 倍；`expedition` 1–4）、`fresh`（`expedition`，預設 `false`：`true` 時先清除本人這個主題包的探險存檔，開新的一局；學習紀錄與錯題本不受影響）、`ai_fill`（`fib`，預設 `true`：開始時空位由 AI 船長補上，1 人就能開始；`false` 時要 2 人以上，v11）。v10 移除 `difficulty`（只給抓冒牌句用） | `{code}`；`expedition`／`daily` 建立後立即開始 |
| `JOIN_ROOM` | 加入（`fib` 選隊；`naval` 選船、只能在開始前加入；`expedition` 不分隊、隨時可加入） | `code`、`team`（`A`／`B`）、`fresh`（`expedition`，預設 `false`：登上別人的探險島時開新的一局，只清除本人的存檔） | `{room}`（含 `mode`） |
| `LEAVE_ROOM` | 離開場次 | — | — |
| `START_GAME` | 建立者開始 | — | — |
| `ADVANCE` | 建立者強制推進 | — | — |
| `RECALL` | 每日一橋作答 | `item_id`、`text`（1–160 字） | — |
| `FIB_WRITE` | 真假大考驗：寫假說法（畫面上是「編冒險傳說」） | `round`、`text`（4–80 字） | — |
| `FIB_VOTE` | 真假大考驗：投票（畫面上是「押金幣」） | `round`、`option_id` | — |
| `SEA_STEER`／`SEA_HELM`／`SEA_DRAW`／`SEA_ANSWER`／`SEA_CANCEL` | 海上砲戰：船長開船（不回覆）、接手／放開舵、拿題（開砲或修船）、作答、放棄 | 見 [naval.md §7](naval.md#7-協定) | `SEA_DRAW`：題目 |
| `HARBOR_ENTER` | 進入港口（大廳），出現自己的船；在場次中時回 `WRONG_STEP` | — | `{me:{user, x, z, heading}, boats:[{user, x, z, heading}]}`（含自己） |
| `HARBOR_LEAVE` | 離開港口（船消失） | — | —（可不帶 `req_id`） |
| `BOAT_MOVE` | 自己船的位置與船頭方向（弧度） | `x`、`z`、`heading` | **不回覆**、不帶 `req_id`；Server 把座標限制在海面範圍（x −50～50、z −50～24），每人每 0.05 秒最多處理一次 |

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

## EAI 草案　同島實驗與私人學習回饋

對應 [SPEC-EXP-AI §4](expedition-ai.md) 與 [SPEC-EXP-LEARN §5](expedition-learning.md)。沿用 `EXPLORE`、§3 訊框、認證與 §7 錯誤碼。以下為待實作增量，現有 `shared/protocol.py` 尚未接受新欄位。實作時先寫嚴格模型與雙端測試。

### 啟用與相容

Server 在 `AUTH` 成功回覆選填 `features: ["exp_ai_v1"]`。新 Client 只向已宣告支援的 Server 在探險 `CREATE_ROOM` 或 `JOIN_ROOM` 送選填 `exp_ai_v1: true`。預設 false。以建立者及 Server 已支援的主題包決定房間版本，加入時只表示 Client 能力，不能升級現有房間。一般房間沿用舊契約。擴充房間須在大廳標示；舊 Client 嘗試加入回 `SETTINGS_LOCKED` 並提示版本需求，驗證須早於入組或 `fresh` 清檔。重連按原場次版本還原。無 AI 金鑰仍可建立擴充房間。首版能力涵蓋[日影及證據卡](activity-system.md)的共用動作。超出此集合的必要操作須另外協商版本，規則見[介面 §16](interfaces.md)。

### 新增動作

- `EXP_INTERACT` 保留原欄位。支援教具的村民另可傳 `path: "solo_lab"` 或 `"group_lab"`，省略走原講解。回 `{lab, private}`。加入既有組用下表 `join`。一般提問照 §5 與 [探險 §11](expedition.md)。
- `EXP_LAB` 請求帶 `{lab_id, action_id, action, ...}`，兩個 ID 均為 1–64 字元字串。前者由 Server 核發，後者由 Client 對每次邏輯動作產生，網路重送重用。回 `RESULT {lab, private}`，結算可帶本人 `result`。禁止附送玩家身分、傷害、正解、判定或額外欄位。

| action | 額外欄位 | 權限及結果 |
| --- | --- | --- |
| `join`、`start` | `revision` | 集合中可加入，僅發起者能開始。發起者離開則依加入順序遞補。 |
| `predict` | `choice_id, level: 1..3, use_charm?: bool` | 本人未提交且尚未揭曉，選項須屬於本題。回本人已鎖定狀態。 |
| `observe`、`split`、`leave` | 無 | 分別放棄本輪預測、已提交者分流、退出。分流回新私人 lab，保留原題識別及首答。 |
| `move` | `revision, control_id, value_id` | 只有當值者可送已定義的離散值（角度刻度或可翻閱的卡片 ID）。拖曳中間影格留在 Client。 |
| `yield`、`take` | `revision, role` | 釋出角色或接手空缺、逾時角色。同時接手以 Server 先接受者為準。 |
| `evidence`、`transfer` | `item_id, choice_ids`（1–8 個不同的公開選項 ID） | 只判定本人當前證據或變式，必須符合題目選項數與順序規則。 |

- `EXP_GUIDE {turn_id, action_id, action, ...}` 僅處理私人引導，`action` 為 `skip`、`evidence`（同上 `choice_ids`）或 `explain`（`text` 1–160 字）。回 `{guide}`，結束時為 null。原有講解、反問與文字判定仍循 `EXP_ANSWER`、`EXP_TALK`；生成台詞不新增計分路徑。學徒收起及靜音由 Client 控制。

### 通知與錯誤

1. `EXP_WORLD` 增加 `exp_ai_v1, effects: [effect_id], labs: [{lab_id, encounter_id, joinable}]`。同島以 `EXP_SCENE {revision, effects, labs}` 推送完整公開狀態。角色、題目與答案不放入全島訊息。
2. `EXP_LAB` 推送只給該組，`lab = {lab_id, encounter_id, revision, phase, members, controls}`。`phase` 為 `forming / predict / observe / verify / closed`。全員已預測或選擇觀摩且至少一人提交時才從 `predict` 進入 `observe` 並揭曉。未決定者的所有快照須遮蔽本輪結算變化，含分流或離組造成的變動。成員只有 `user, role, ready`。`controls` 只有公開教具設定，含核可的呈現器 ID、可用角色組合與可見的控制值。揭曉前不含實測值或待翻閱的史料。`EXP_STATE` 給本人增 `private = {lab_id, attempt_id, stage, item, locked, result, guide}`，空值為 null。`item` 帶題幹與選項 ID、顯示文字，`guide` 帶 `turn_id, speaker, line, choices, can_skip`。私有畫面可藉重連恢復。投影與可判定的結果分開傳送。
3. 每個房間的公共場景與每組實驗各有獨立版本，從 0 遞增。共用修改成功版本 +1。舊版回 `WRONG_STEP` 並另推目前授權快照。私人提交僅驗階段與題號。重複的 `(session, user, action_id)` 同內容回目前本人快照，不重演副作用；同 ID 換內容回 `INVALID_MESSAGE`。新 ID 重答鎖定題回 `ALREADY_SUBMITTED`。非成員或角色不符回 `NOT_YOUR_TURN`，越界選項回 `INVALID_MESSAGE`，距離、占用、未解鎖沿用 `TOO_FAR / BUSY / LOCKED`。
4. 擴充房的 `EXP_BATTLE` 及所有巢狀 `battle` 將 `last` 改為空陣列，另給 `last_damage` 全隊總和；個人結果只送本人。`EXP_LOG`、`EXP_CLEAR`、`GET /me/profile`、`GET /sessions/{id}/replay` 的新增欄位見 SPEC-EXP-LEARN。沿用 64 KB 訊框上限，先省略舊日誌明細，保留摘要與狀態，完整個人日誌可從既有 REST 重播讀取。
