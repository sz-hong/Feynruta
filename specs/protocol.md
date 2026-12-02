# 規格：通訊協定

> 規格編號：SPEC-PROTO · 版本：3.1（2026-12-02，港口裡的船）· 狀態：**已核可**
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
| `POST /auth/register` | 註冊 | `username`（3–20 字元）、`password`（≥ 8 字元） | `201 {username}` | `409 USERNAME_TAKEN`、`422 INVALID_MESSAGE` |
| `POST /auth/login` | 登入 | `username`、`password` | `200 {token, user}` | `401 BAD_CREDENTIALS` |
| `POST /auth/logout` | 登出（在場次中視同離開） | — | `204` | `401 UNAUTHORIZED` |
| `GET /packs` | 主題包清單 | — | `200 [{pack_id, title, concepts:[{concept_id, title}]}]` | `401` |
| `GET /me/history`（M3） | 場次列表 | — | `200 [...]` | `401` |
| `GET /sessions/{id}/replay`（M3） | 重播資料（依權限過濾） | — | `200 {...}` | `403`、`404` |
| `GET /me/profile`（M3） | 學習歷程：光點、校準曲線、獎章、階段 | — | `200 {...}` | `401` |
| `GET /me/review`（M3） | 錯題本與到期複習 | — | `200 {...}` | `401` |

## 3. WebSocket 基本規則

- **訊框**：一個文字訊框 ＝ 一則 UTF-8 JSON，上限 64 KB。
- **外層格式**（固定）：

  ```json
  { "type": "SUBMIT_STONES", "req_id": 12, "payload": { } }
  ```

- **請求與回應**：Client 送出的每則訊息帶遞增的 `req_id`；Server 以 `RESULT`（成功）或 `ERROR`（失敗）回覆並帶相同 `req_id`。Server 主動推送的訊息 `req_id` 為 `null`。
- **認證**：連線後第一則必須是 `AUTH`；5 秒內未認證或失敗則關閉連線（關閉碼 1008）。token 不放在 URL。
- **連線偵測**：Server 採 uvicorn 的 WebSocket ping（20 秒間隔、20 秒逾時）；Client 每 15 秒送 ping，30 秒未收到 pong 視為斷線。
- **重連**：Client 以同一 token 重新連線並 `AUTH`；token 失效（例如 Server 重啟）則先 `POST /auth/login`。若仍在場次中，Server 認證成功後推送 `SESSION_SYNC`。
- **私有資訊**：押注、燈塔提示、迷霧講法的標示、指派的重點、個人報告只送給本人。

## 4. 步驟與可動作者

每場有一個 `mode`：`bridge`（築橋對戰）、`solo`（速橋）、`hunt`（抓冒牌句）、`daily`（每日一橋）、`fib`（真假大考驗）。每場只玩 1 個概念（`hunt`、`fib` 可選 1–3 個概念作為題源）。

**築橋類（`bridge`、`solo`）**：

| 步驟代碼 | 規則書 | 可動作者 | 允許的訊息 | 完成條件 |
| --- | --- | --- | --- | --- |
| `BET` | 押 | 所有真人 | `BET` | 全員送出 |
| `EXPLAIN` | 講 | 所有真人 | `SUBMIT_STONES`、`USE_HINT` | 全員送出 → 兩座橋同時公開 |
| `CHALLENGE` | 挑戰 | 所有真人 | `CHALLENGE`、`ANSWER`、`CHAT` | 全員送出挑戰，且所有問題都被回答 |
| `AI_PENDING` | 等待 AI | — | 無（`APPEAL` 除外） | AI 回應或失敗 |
| `MARK` | 對照模式自評 | 所有真人 | `SELF_MARK`、`DISPUTE`、`CHAT` | 全員自評完成 → 揭曉 |
| `REPAIR` | 修復 | 有待修項目的真人 | `REPAIR` | 全員送出（沒有人需要修復時直接結算） |
| `SUMMARY` | 結算 | — | `APPEAL` | — |

**抓冒牌句（`hunt`）**：`HUNT`（玩家送 `HUNT`，每輪一次，所有輪結束 → `SUMMARY`）。

**真假大考驗（`fib`）**：`FIB_WRITE`（每位真人送 `FIB_WRITE` → 全員送出）→ `FIB_VOTE`（每位真人送 `FIB_VOTE` → 全員投完，送 `FIB_RESULT`）→ 下一輪 `FIB_WRITE`；最後一輪後 `SUMMARY`。

**每日一橋（`daily`）**：`DAILY`（玩家送 `RECALL`；對照模式時另送 `RECALL_MARK`；全部題目有結果 → `SUMMARY`）。

推進：完成條件達成時自動推進；建立者可送 `ADVANCE` 強制推進。任何步驟都可送 `APPEAL`（揭曉後的築橋類）。

## 5. Client → Server 訊息

| 類型 | 用途 | payload | 成功時 `RESULT` |
| --- | --- | --- | --- |
| `AUTH` | 認證（含重連） | `token` | `{user}`；若在場次中另推送 `SESSION_SYNC` |
| `LIST_ROOMS` | 場次清單 | — | `{rooms:[{code, pack_title, mode, members, capacity, status, current_step}]}` |
| `CREATE_ROOM` | 建立場次 | `mode`（`bridge` 預設／`solo`／`hunt`／`daily`／`fib`）、`pack_id`、`concept_ids`（`bridge`／`solo` 恰 1 個；`hunt`／`fib` 1–3 個；`daily` 可省略）、`team_size`（`bridge` 1–2；`fib` 1–3，容量為 2 倍）、`ai_fill`（`bridge`）、`difficulty`（`easy`／`normal`／`hard`，`hunt`） | `{code}`；`solo`／`hunt`／`daily` 建立後立即開始 |
| `JOIN_ROOM` | 加入並選隊（`bridge`、`fib`） | `code`、`team`（`A`／`B`） | `{room}` |
| `LEAVE_ROOM` | 離開場次 | — | — |
| `START_GAME` | 建立者開始 | — | — |
| `ADVANCE` | 建立者強制推進 | — | — |
| `BET` | 押注 | `concept_id`、`bets:[{point_id, level}]`；熟練（`bet_mode="single"`）為恰一筆 `{point_id: "*", level}` | — |
| `SUBMIT_STONES` | 送出講解 | `concept_id`、`stones:[{kind:"text"|"code"|"math", text}]`、`chain`（因果鏈句）、`input:{pasted_stones:[index], reference_declared: bool|null}`（因果鏈句的索引為 -1） | `{stone_ids}` |
| `USE_HINT` | 燈塔（只在 `EXPLAIN`） | `concept_id`、`point_id` | `{hint}`（僅本人） |
| `CHALLENGE` | 挑戰對方的橋 | `concept_id`、`target_stone_id`（對方的石頭）、`card`（`explain`／`why`／`example`）、`text`（≥ 8 字）、`flag_stone_id`（對方的石頭或 null） | `{question_id}` |
| `ANSWER` | 回答 | `question_id`、`text` | — |
| `CHAT` | 聊天（`CHALLENGE`、`MARK`） | `text`（≤ 200 字） | — |
| `SELF_MARK` | 對照模式自評 | `concept_id`、`marks:[{stone_id, point_id|null, verdict:"ok"|"partial"|"wrong"|"irrelevant"}]` | — |
| `DISPUTE` | 對照模式質疑 | `stone_id` | — |
| `APPEAL` | 申訴 | `stone_id`、`reason` | `{appeal_id, correction, source}` |
| `REPAIR` | 修復 | `items:[{point_id|null, chain:bool, text, why_wrong}]` | — |
| `HUNT` | 抓冒牌句作答 | `round`、`sentence_ids:[...]`（0–2 句）、`reason:{choice|null, text|null}`（或 null） | 該輪結果（同 `HUNT_RESULT`） |
| `RECALL` | 每日一橋作答 | `item_id`、`text`（1–160 字） | — |
| `RECALL_MARK` | 每日一橋自評（對照模式） | `item_id`、`verdict`（`ok`／`partial`／`wrong`） | — |
| `FIB_WRITE` | 真假大考驗：寫假說法 | `round`、`text`（4–80 字） | — |
| `FIB_VOTE` | 真假大考驗：投票 | `round`、`option_id` | — |
| `HARBOR_ENTER` | 進入港口（大廳），出現自己的船；在場次中時回 `WRONG_STEP` | — | `{me:{user, x, z, heading}, boats:[{user, x, z, heading}]}`（含自己） |
| `HARBOR_LEAVE` | 離開港口（船消失） | — | —（可不帶 `req_id`） |
| `BOAT_MOVE` | 自己船的位置與船頭方向（弧度） | `x`、`z`、`heading` | **不回覆**、不帶 `req_id`；Server 把座標限制在海面範圍（x −50～50、z −50～24），每人每 0.05 秒最多處理一次 |

### 5.1 港口裡的船

大廳是一片群島港口，每個在大廳的玩家有一艘船（client-ui §1.1）。船只是大廳的呈現，與遊戲規則和學習紀錄無關，Server 不寫入資料庫。Client 進入大廳時送 `HARBOR_ENTER`，離開大廳時送 `HARBOR_LEAVE`；開船時約每 0.1 秒送一次 `BOAT_MOVE`。建立或加入場次成功、或連線中斷時，Server 會自動讓船離開港口。

## 6. Server → Client 訊息

| 類型 | 對象 | 用途 | 主要欄位 |
| --- | --- | --- | --- |
| `RESULT` | 請求者 | 請求成功 | `req_id`、回傳資料 |
| `ERROR` | 請求者 | 請求失敗 | `req_id`、`code`、`message` |
| `LOBBY_STATUS` | 場次成員 | 大廳狀態 | `mode`、`teams:{A:[...],B:[...]}`、`capacity`、**`missing`**、`can_start`、`ai_fill_slots` |
| `GAME_START` | 全場 | 開始 | `mode`、`concepts:[{concept_id, title, point_count}]`、`teams` |
| `ASSIGNMENT` | 本人 | 指派（築橋類） | `concept_id`、`stage`（`novice`／`expert`）、`bet_mode`、`sampled`、`primer`、`points:[{point_id, name}]`（熟練時 `name` 為 null） |
| `STEP` | 全場 | 目前步驟 | `concept_id`、`step`、`actors` |
| `STONES_REVEALED` | 全場 | 兩座橋同時公開 | `bridges:{A:[stone], B:[stone]}`；stone＝`{stone_id, kind, text, chain}`（**對手畫面不含作者**） |
| `QUESTION_POSTED` | 全場 | 新問題（紅旗位置保密到揭曉） | `question_id`、`target_stone_id`、`card`、`text`、`from_team` |
| `ANSWER_POSTED` | 全場 | 新回答 | `question_id`、`text`（不含回答者） |
| `CHAT` | 全場 | 聊天 | `from`、`text` |
| `AI_STATUS` | 全場 | AI 處理狀態 | `request_id`、`kind`、`attempt`、`state`（`working`／`retrying`／`fallback`） |
| `MARK_REQUEST` | 全場 | 進入對照模式 | `answer_card` |
| `REVEAL` | 每人一則 | 揭曉 | `concept_id`、`order`、`verdicts:[{stone_id, team, verdict, point_id, note, correction, flag_count, pasted}]`、`sampled`（本人） |
| `REPAIR_TODO` | 本人 | 待修清單 | `items:[{concept_id, point_id, chain, original, needs_why}]` |
| `SCORE_REPORT` | 全場＋本人 | 結算 | 築橋類全場：`brightness`、`max`、`stars`；本人：`xp`、`xp_items`；`hunt`：`xp`、`rounds`、`hits`；`daily`：`xp`、`grid` |
| `HUNT_ROUND` | 本人 | 抓冒牌句的一輪 | `round`、`total`、`concept_id`、`difficulty`、`sentences:[{sentence_id, text}]`、`marked_sentence_id`（簡單）、`reason_choices`（簡單、普通） |
| `HUNT_RESULT` | 本人 | 該輪結果 | `round`、`error_sentence_ids`、`corrections:[{sentence_id, correct}]`、`correct_choice`、`points` |
| `DAILY_ITEMS` | 本人 | 每日一橋題目 | `items:[{item_id, kind:"lesson"|"concept"|"practice", concept_id, point_id, prompt}]` |
| `RECALL_CHECK` | 本人 | 對照模式：請自評 | `item_id`、`answer:{name, content, source}` |
| `RECALL_RESULT` | 本人 | 該題結果 | `item_id`、`verdict`、`correction`、`points` |
| `FIB_ROUND` | 全場 | 真假大考驗的一輪題目 | `round`、`total`、`concept_id`、`point_id`、`prompt` |
| `FIB_OPTIONS` | 每人一則 | 投票選項 | `round`、`options:[{option_id, text, mine}]`（`mine` 為本人寫的說法） |
| `FIB_RESULT` | 每人一則 | 該輪結果 | `round`、`truth_option_id`、`options:[{option_id, text, is_truth, votes}]`、`correction:{name, content, source}`、`my_vote`、`fooled`（本人騙到幾人）、`points` |
| `LEARNING_UPDATE` | 本人 | 場次寫入後的學習更新 | `xp_awarded`、`new_badges`、`lesson_added`、`stage_changes` |
| `SESSION_PAUSED` | 全場 | 有人離線 | `user`、`grace_sec` |
| `SESSION_RESUMED` | 全場 | 恢復 | — |
| `PEER_DISCONNECTED`／`PEER_RECONNECTED` | 全場 | 成員離線／重連 | `user` |
| `SESSION_SYNC` | 重連者 | 還原完整狀態 | 場次、目前步驟、已公開內容、本人私有資訊 |
| `SESSION_END` | 全場 | 場次結束 | `reason`（`NORMAL`／`CREATOR_LEFT`／`ABANDONED`） |
| `KICKED` | 舊連線 | 同帳號在別處登入 | — |
| `BOAT_UPDATE` | 港口裡的其他人 | 某人的船出現或移動 | `user`、`x`、`z`、`heading`；剛進港口時多 `joined: true` |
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
| `TOO_MANY_STONES` | 句數超過上限 |
| `STONE_TOO_LONG` | 單句超過字數上限 |
| `HINT_LIMIT` | 燈塔次數用完，或該重點已用過 |
| `APPEAL_LIMIT` | 申訴次數用完 |
| `SESSION_PAUSED` | 場次暫停中 |
| `AI_UNAVAILABLE` | AI 暫時無法使用（已切換備案） |
| `TOO_CLOSE` | 真假大考驗的假說法太接近正確答案 |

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

### 8.3 築橋對戰：押、講、挑戰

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

### 8.4 揭曉（M1 對照模式）與修復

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

### 8.5 AI 驗橋與逾時備案（M2）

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

### 8.8 抓冒牌句與每日一橋（單人）

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    C->>S: CREATE_ROOM {mode: "hunt", difficulty: "normal"}
    S-->>C: RESULT {code} + GAME_START + STEP {HUNT}
    S-->>C: HUNT_ROUND {round: 1}
    C->>S: HUNT {round: 1, sentence_ids, reason}
    S-->>C: RESULT + HUNT_RESULT {round: 1}
    S-->>C: HUNT_ROUND {round: 2}
    Note over C,S: 最後一輪之後：STEP {SUMMARY} + SCORE_REPORT + LEARNING_UPDATE
    C->>S: CREATE_ROOM {mode: "daily"}
    S-->>C: GAME_START + STEP {DAILY} + DAILY_ITEMS
    C->>S: RECALL {item_id, text}
    S-->>C: RECALL_RESULT（AI 判定）或 RECALL_CHECK（對照模式）
    C->>S: RECALL_MARK {item_id, verdict}（對照模式）
    S-->>C: RECALL_RESULT
```
