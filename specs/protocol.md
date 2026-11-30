# 規格：通訊協定

> 規格編號：SPEC-PROTO · 版本：2.0（2026-11-30）· 狀態：**已核可**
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

一場遊戲的步驟順序（每個概念重複 1–8，最後一個概念後接交錯、修復與結算）：

| 步驟代碼 | 規則書 | 可動作者 | 允許的訊息 | 完成條件 |
| --- | --- | --- | --- | --- |
| `BET` | 押 | 所有玩家 | `BET` | 全員送出 |
| `EXPLAIN` | 講 | 所有玩家 | `SUBMIT_STONES`、`USE_HINT` | 全員送出 → 兩隊同時公開 |
| `QA` | 問答 | 所有玩家（問對方、答自己） | `ASK`、`ANSWER`、`USE_HINT` | 每座橋的問題都已提出並回答 |
| `REBET` | 再押 | 所有玩家 | `BET`（`stage: "post"`） | 全員送出 |
| `FLAG` | 插旗（暗插） | 所有玩家 | `PLACE_FLAGS` | 全員送出 |
| `DISCUSS` | 討論 1 分鐘 | 所有玩家 | `CHAT`（隨機制）、`PLACE_FLAGS`（`final: true`，各一次） | 時間到或全員按完成 |
| `REVEAL` | 揭曉 | — | （M1 對照模式時進入 `MARK`） | 判定完成 |
| `MARK` | 對照模式自評 | 石頭作者自評；對手可質疑 | `SELF_MARK`、`DISPUTE` | 全員自評完成 |
| `INTERLEAVE` | 先做別的 | 所有玩家 | `INTERLEAVE_ANSWER` | 全員送出 |
| `REPAIR` | 修復 | 有待修項目的玩家 | `REPAIR` | 全員送出 |
| `SUMMARY` | 結算 | 所有玩家 | `COMPARE`（選填）、`LEAVE_ROOM` | — |
| `AI_PENDING` | 等待 AI | — | 無 | AI 回應或逾時 |

推進：完成條件達成時自動推進；建立者可送 `ADVANCE` 強制推進（未送出者的草稿不送出，在修復時補）。計時只以 `STEP.remind_after_sec` 提醒。

## 5. Client → Server 訊息

| 類型 | 用途 | payload | 成功時 `RESULT` |
| --- | --- | --- | --- |
| `AUTH` | 認證（含重連） | `token` | `{user}`；若在場次中另推送 `SESSION_SYNC` |
| `LIST_ROOMS` | 場次清單 | — | `{rooms:[{code, pack_title, members, capacity, status, current_step}]}` |
| `CREATE_ROOM` | 建立場次（建立者自動加入 A 隊） | `pack_id`、`concept_ids`（1–3）、`team_size`（1–2）、`ai_fill`（M2）、`feedback`（`immediate`／`delayed`）、`mode`（`group`／`solo`，M3）、`probe`（M3） | `{code}` |
| `JOIN_ROOM` | 加入並選隊 | `code`、`team`（`A`／`B`） | `{room}` |
| `LEAVE_ROOM` | 離開場次 | — | — |
| `START_GAME` | 建立者開始 | — | — |
| `ADVANCE` | 建立者強制推進 | — | — |
| `BET` | 押注 | `concept_id`、`stage`（`pre`／`post`）、`bets:[{point_id, level}]`（熟練階段為 `level` 單一值） | — |
| `SUBMIT_STONES` | 送出講解 | `concept_id`、`stones:[{kind:"text"|"code"|"math", text}]`、`chain`（因果鏈句）、`input:{pasted_stones:[index], reference_declared: bool|null}`（因果鏈句的索引為 -1） | `{stone_ids}` |
| `USE_HINT` | 燈塔 | `concept_id`、`point_id`、`predicted_keyword` | `{hint}`（僅本人） |
| `ASK` | 提問 | `concept_id`、`target_stone_id`、`line`（程式碼行，選填）、`card`（`must`／`example`／`rephrase`／`define`／`cause`／`consequence`／`compare`／`counter`／`link`）、`text`（≥ 8 字） | `{question_id}` |
| `ANSWER` | 回答 | `question_id`、`text` | — |
| `PLACE_FLAGS` | 插旗 | `concept_id`、`final`（bool）、`opponent_stone_id`（或 null）、`fog_sentence_id`（或 null）、`fog_reason`（新手：`{choice}` 或 `{text}`） | — |
| `CHAT` | 討論訊息 | `text`（≤ 200 字） | — |
| `SELF_MARK` | 對照模式自評 | `concept_id`、`marks:[{stone_id, point_id|null, verdict:"ok"|"partial"|"wrong"|"irrelevant"}]` | — |
| `DISPUTE` | 對照模式質疑 | `stone_id` | — |
| `APPEAL` | 申訴 | `stone_id`、`reason` | `{appeal_id}` |
| `INTERLEAVE_ANSWER` | 交錯複習作答 | `item_id`、`text` | — |
| `REPAIR` | 修復 | `items:[{point_id|chain, text, why_wrong}]`、`flag_responses:[{flag_id, agree, reason}]` | — |
| `COMPARE` | 比較任務（選填） | `text` | — |

## 6. Server → Client 訊息

| 類型 | 對象 | 用途 | 主要欄位 |
| --- | --- | --- | --- |
| `RESULT` | 請求者 | 請求成功 | `req_id`、回傳資料 |
| `ERROR` | 請求者 | 請求失敗 | `req_id`、`code`、`message` |
| `LOBBY_STATUS` | 場次成員 | 大廳狀態 | `teams:{A:[...],B:[...]}`、`capacity`、**`missing`**、`can_start`、`ai_fill_slots` |
| `GAME_START` | 全場 | 開始 | `concepts:[{concept_id, title, point_count}]`、`teams`、`order` |
| `ASSIGNMENT` | 本人 | 指派 | `concept_id`、`stage`、`points:[{point_id, name}]`（熟練階段為空） |
| `STEP` | 全場 | 目前步驟 | `concept_id`、`step`、`actors`、`remind_after_sec`、`done_users` |
| `STONES_REVEALED` | 全場 | 兩隊的橋同時公開 | `bridges:{A:[stone], B:[stone]}`；stone＝`{stone_id, kind, text, chain:bool}`（**對手畫面不含作者**；本隊含作者） |
| `QUESTION_POSTED` | 全場 | 新問題 | `question_id`、`target_stone_id`、`card`、`text`、`from_team` |
| `ANSWER_POSTED` | 全場 | 新回答 | `question_id`、`text`（**對手畫面不含回答者**） |
| `FOG` | 本人 | 迷霧講法 | `concept_id`、`sentences:[{sentence_id, text}]`、`marked_sentence_id`（新手）、`marked_half`（過渡）、`reason_choices`（新手） |
| `FLAGS_LOCKED` | 全場 | 插旗完成狀態 | `done_users`（不含位置） |
| `CHAT` | 全場 | 討論訊息 | `from`、`text` |
| `AI_STATUS` | 全場 | AI 處理狀態 | `request_id`、`kind`、`attempt`、`state`（`working`／`retrying`／`fallback`） |
| `LEARNING_UPDATE`（M3） | 本人 | 場次寫入後的學習更新 | `xp_awarded`、`new_badges`、`lesson_added`、`stage_changes`（interfaces §5.1） |
| `MARK_REQUEST` | 全場 | 進入對照模式 | `answer_card:{points:[{point_id, name, content, source}]}` |
| `REVEAL` | 全場（私有欄位分送） | 揭曉 | `order:[stone_id]`、`verdicts:[{stone_id, verdict, point_id, note, correction, flag_count}]`、`fog:{sentences:[{sentence_id, is_error, correction}]}`、`unwritten_answers`（本人，問答答對但橋上沒寫的重點） |
| `INTERLEAVE_ITEM` | 本人 | 交錯複習題 | `item_id`、`prompt` |
| `REPAIR_TODO` | 本人 | 待修清單 | `items:[{point_id|chain, original, needs_why}]`、`flags_on_me:[{flag_id, stone_id}]` |
| `SCORE_REPORT` | 全場（私有欄位分送） | 結算 | 全場：`brightness`、`max`、`stars`；本人：`xp_items`、`calibration`、`needs_help_count` |
| `SESSION_PAUSED` | 全場 | 有人離線 | `user`、`grace_sec` |
| `SESSION_RESUMED` | 全場 | 恢復 | — |
| `PEER_DISCONNECTED`／`PEER_RECONNECTED` | 全場 | 成員離線／重連 | `user` |
| `SESSION_SYNC` | 重連者 | 還原完整狀態 | 場次、目前步驟、已公開內容、本人私有資訊 |
| `SESSION_END` | 全場 | 場次結束 | `reason`（`NORMAL`／`CREATOR_LEFT`／`ABANDONED`） |
| `KICKED` | 舊連線 | 同帳號在別處登入 | — |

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
| `ALREADY_MOVED` | 討論後已移動過紅旗 |
| `TOO_MANY_STONES` | 句數超過上限 |
| `STONE_TOO_LONG` | 單句超過字數上限 |
| `HINT_LIMIT` | 燈塔次數用完，或該重點已用過 |
| `APPEAL_LIMIT` | 申訴次數用完 |
| `SESSION_PAUSED` | 場次暫停中 |
| `AI_UNAVAILABLE` | AI 暫時無法使用（已切換備案） |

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

### 8.3 一個概念：押、講、問答

```mermaid
sequenceDiagram
    participant A as Client A
    participant S as Server
    participant B as Client B
    A->>S: BET {pre}
    B->>S: BET {pre}
    S-->>A: STEP {EXPLAIN}
    S-->>B: STEP {EXPLAIN}
    A->>S: SUBMIT_STONES
    S-->>A: RESULT {stone_ids}
    Note over S: B 尚未送出，A 的石頭暫不公開
    B->>S: SUBMIT_STONES
    S-->>A: STONES_REVEALED + STEP {QA}
    S-->>B: STONES_REVEALED + STEP {QA}
    A->>S: ASK {target_stone_id, card: "must"}
    S-->>B: QUESTION_POSTED
    S-->>A: QUESTION_POSTED
    B->>S: ANSWER
    S-->>A: ANSWER_POSTED（不含回答者）
    S-->>B: ANSWER_POSTED
```

### 8.4 插旗、討論與揭曉（M1 對照模式）

```mermaid
sequenceDiagram
    participant A as Client A
    participant S as Server
    participant B as Client B
    S-->>A: STEP {FLAG} + FOG（A 的版本）
    S-->>B: STEP {FLAG} + FOG（B 的版本）
    A->>S: PLACE_FLAGS {final: false}
    B->>S: PLACE_FLAGS {final: false}
    S-->>A: STEP {DISCUSS}
    S-->>B: STEP {DISCUSS}
    A->>S: CHAT
    S-->>B: CHAT
    S-->>A: STEP {REVEAL} + MARK_REQUEST {answer_card}
    S-->>B: STEP {REVEAL} + MARK_REQUEST {answer_card}
    A->>S: SELF_MARK
    B->>S: DISPUTE {stone_id}
    B->>S: SELF_MARK
    S-->>A: REVEAL（含 B 質疑的句子標為暫定）
    S-->>B: REVEAL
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
