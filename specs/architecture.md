# 規格：系統架構

> 規格編號：SPEC-ARCH · 版本：1.0（2026-11-30）· 狀態：**已核可**
> 需求見 [requirements.md](requirements.md)；訊息格式見 [protocol.md](protocol.md)；資料見 [data-model.md](data-model.md)。
> 本文件對應書面報告「方法」章的 3-1（子模組與介面）與 3-2（Client 與 Server 運作流程）。

## 目錄

1. [整體架構](#1-整體架構)
2. [技術選型](#2-技術選型)
3. [Server 子模組](#3-server-子模組)
4. [Client 子模組](#4-client-子模組)
5. [模組之間的介面](#5-模組之間的介面)
6. [Server 運作流程](#6-server-運作流程)
7. [Client 運作流程](#7-client-運作流程)
8. [目錄結構](#8-目錄結構)
9. [設計原則](#9-設計原則)
10. [部署與資安](#10-部署與資安)

---

## 1. 整體架構

```mermaid
flowchart LR
    subgraph C1[Client（PySide6）]
        UI[2D 介面<br/>Qt 元件]
        R3D[3D 揭曉<br/>QWebEngineView]
        NET[網路層<br/>QWebSocket + REST]
        ST[狀態儲存<br/>Store]
        VAL[合法性檢查]
    end
    subgraph S[Server（FastAPI）]
        T[傳輸層<br/>REST / WebSocket]
        A[應用層<br/>大廳、場次狀態機、計分]
        I[基礎設施<br/>SQLite、主題包、AI]
    end
    UI --> VAL --> NET
    NET <-->|HTTP / WebSocket| T
    NET --> ST --> UI
    ST --> R3D
    T --> A --> I
```

- **Server 是唯一的權威**：遊戲狀態、判定、計分都在 Server。Client 只顯示 Server 推送的狀態，並在送出前做合法性檢查（課程 Client 4）。
- 回合制：Server 以 `STEP` 訊息控制每一步誰能動作；討論時段開放即時訊息（隨機制）。

## 2. 技術選型

| 用途 | Server | Client |
| --- | --- | --- |
| 語言 | Python 3.12+ | Python 3.12+ |
| 框架 | `fastapi`、`uvicorn[standard]`（單一 worker） | `PySide6`（Qt 6） |
| 網路 | REST + WebSocket | `PySide6.QtWebSockets.QWebSocket`（事件驅動，不阻塞 GUI）；REST 用 `QNetworkAccessManager` |
| 資料 | `sqlite3`（以 `asyncio.to_thread` 執行）或 `aiosqlite` | 本機設定檔（伺服器位址、上次帳號；不存密碼） |
| 驗證 | `pydantic` | `pydantic`（與 Server 共用訊息模型，見 §5.3） |
| 密碼 | PBKDF2-SHA256（標準庫 `hashlib`，200,000 次，以 `asyncio.to_thread` 執行） | — |
| AI | `anthropic`（`AsyncAnthropic`），預設模型 `claude-opus-5-5`（可用 `FEYNRUTA_AI_MODEL` 改） | — |
| 畫面 | — | 全視窗 `PySide6.QtWebEngineWidgets.QWebEngineView` + `QWebChannel`；3D 遊戲頁面使用打包在本機的 Three.js r160 與 Kenney Nature Kit、Pirate Kit（CC0） |
| 測試 | `pytest`、`pytest-asyncio`、`httpx`、FastAPI `TestClient` | `pytest-qt` |

## 3. Server 子模組

| 子模組 | 職責 | 對應課程 Server 項目 |
| --- | --- | --- |
| `config` | 所有可調參數：逾時、重試次數、寬限時間、字數上限、燈塔次數等 | — |
| `auth` | 註冊、登入、登出、token（記憶體，7 天有效）、同帳號踢除 | S1 |
| `security` | 防濫用：token bucket 限流（登入、註冊、每條連線的訊息）、AI 呼叫額度、來源 IP（§10） | — |
| `store` | SQLite：使用者、場次、事件紀錄、計分（見 data-model） | S7、紀錄 |
| `packs` | 載入並驗證主題包 JSON；提供概念、答案卡、迷霧講法、提示、交錯題 | S3 |
| `realtime.ws` | `/ws` 端點：5 秒內完成 `AUTH`、以 pydantic 驗證每則訊息、分派給大廳或場次 | S5、S6 |
| `realtime.connections` | ConnectionManager：使用者 ↔ 連線、每條連線一個送出佇列與送出 task、斷線通知 | S6、S8 |
| `game.lobby` | 場次代號、建立／加入／離開、選隊、缺額計算、場次清單；一人只在一個場次 | S2、S7 |
| `game.harbor` | 港口（大廳）裡的船：位置、節流、回港位置；移動標成有變動，由 Hub 每 0.1 秒合併成一則 `BOAT_BATCH` 廣播 | S6 |
| `game.machine` | **純邏輯狀態機**：依規則書 8 步處理訊息、檢查合法性、產生「要送給誰、送什麼」的輸出事件 | S3、S4、S5 |
| `game.scoring` | **純函式**：亮度、光點、校準、紅旗結算（game-rules §7） | S4 |
| `game.judge` | 判定協調：對照模式（M1）或 AI 驗橋（M2），逾時切換 | S4 |
| `game.presence` | 斷線寬限計時、暫停與恢復、`SESSION_SYNC` 快照 | S8 |
| `ai` | AI 函式、逾時與重試、假實作（M2，見 [ai.md](ai.md)） | S4 |

## 4. Client 子模組

| 子模組 | 職責 | 對應課程 Client 項目 |
| --- | --- | --- |
| `app` | 建立 `QApplication`、主視窗（全視窗 3D 頁面）、目前畫面 `screen`、把使用者操作接到 net／rules | C1 |
| `net.rest` | 註冊、登入、登出、主題包清單（`QNetworkAccessManager`，非同步回呼） | C2 |
| `net.ws` | `QWebSocket` 連線、`AUTH`、送出佇列、`req_id` 對應、ping 與斷線偵測、自動重連 | C3、C5 |
| `state.store` | 依 Server 推送的事件更新本機狀態，發出 Qt signal 讓畫面更新；Server 狀態為準 | C3 |
| `rules.validate` | 送出前的合法性檢查（目前步驟、角色、句數、字數、紅旗數、燈塔次數） | C4 |
| `bridge` | `GameBridge`：Python 與 3D 頁面之間的 `QWebChannel` 介面（interfaces §3.3） | C1、C3、C4 |
| `ui.common` | 錯誤訊息白話對照、規則卡文字、連線狀態文字 | C2、C5 |
| `web/` | 3D 遊戲畫面（Three.js）：登入、大廳、場次大廳、8 步、揭曉、結算、學習歷程；只繪圖與收集輸入 | C1、C2、C3 |

## 5. 模組之間的介面

### 5.1 Server：狀態機介面

狀態機不碰網路，只接收事件、回傳輸出事件清單：

```python
class Outbound(NamedTuple):
    audience: Audience   # ALL | TEAM(team) | USER(username) | OPPONENTS_OF(username)
    message: ServerMessage  # pydantic 模型，見 protocol.md

class GameMachine:
    def handle(self, user: str, msg: ClientMessage, now: float) -> list[Outbound]: ...
    def on_disconnect(self, user: str, now: float) -> list[Outbound]: ...
    def on_reconnect(self, user: str, now: float) -> list[Outbound]: ...
    def on_judge_result(self, request_id: str, result: JudgeResult) -> list[Outbound]: ...
    def snapshot_for(self, user: str) -> SessionSync: ...
```

- 傳輸層依 `audience` 展開成具體使用者，放進各連線的送出佇列。
- 「石頭全隊送出才公開」「個人押注只給本人」「對手看不到回答者」等規則，都在狀態機的單元測試中驗證。

### 5.2 Server：判定介面

```python
class Judge(Protocol):
    # verify_bridge、judge_question 已在 v9 移除（築橋對戰與速橋，expedition.md §15）
    async def verify_repair(self, card: AnswerCard, items: list[RepairItem]) -> RepairVerdict: ...
```

- `ManualJudge`（M1 對照模式）：不自行判定，改為讓狀態機進入「自評／質疑」子步驟。
- `AIJudge`（M2）：呼叫 [ai.md](ai.md) 的函式；逾時或失敗時回傳 `fallback=True`，狀態機切換到對照模式。

### 5.3 共用訊息模型

`shared/protocol.py`：所有 WebSocket 訊息的 pydantic 模型與錯誤碼，**Server 與 Client 共用同一份檔案**，避免兩邊格式不一致。Client 打包時一併帶入。

### 5.4 Client：Store 與畫面

```python
class Store(QObject):
    lobby_changed = Signal(LobbyStatus)
    step_changed = Signal(StepNotice)
    stones_revealed = Signal(StonesRevealed)
    ...
    def apply(self, msg: ServerMessage) -> None: ...   # 只依 Server 訊息改變狀態
```

畫面只讀 Store、只透過 `net.ws.send()` 送出；送出前呼叫 `rules.validate`。

### 5.5 Client：Python 與 3D 頁面（2026-12-02 改版）

```mermaid
flowchart LR
    W[3D 頁面<br/>client/web/] -- "game.login / send(action, json) …" --> B[GameBridge]
    B -- "event(json)：state / rooms / reply / toast …" --> W
    B --> M[MainWindow]
    M --> V[rules.validate]
    M --> N[net.rest / net.ws]
    N -- Server 訊息 --> S[GameState.apply]
    S -- 變動的欄位 --> B
```

頁面不連網、不處理遊戲規則；所有操作經 `QWebChannel` 物件 `game` 交給 Python，Python 檢查合法性後才送給 Server，Server 的推送套用到 `GameState` 後再以 `state` 事件交給頁面重畫。完整介面見 [interfaces.md](interfaces.md) §3.3。

## 6. Server 運作流程

```mermaid
flowchart TD
    A[啟動：載入設定、建立 SQLite、驗證主題包] --> B[接受 REST：註冊／登入／登出／主題包]
    A --> C[接受 WebSocket /ws]
    C --> D{5 秒內 AUTH？}
    D -- 否 --> X[關閉連線]
    D -- 是 --> E[登記連線；若在場次中送 SESSION_SYNC]
    E --> F[接收訊息 → pydantic 驗證]
    F -- 格式錯 --> G[回 ERROR]
    F -- 大廳類 --> H[game.lobby 處理 → 更新 LOBBY_STATUS]
    F -- 遊戲類 --> I[取場次 lock → GameMachine.handle → 輸出事件]
    I --> J{需要判定？}
    J -- 是 --> K[放開 lock → 非同步呼叫 Judge → 回來後再取 lock 套用]
    J -- 否 --> L[依 audience 放進各連線送出佇列]
    K --> L
    L --> M[寫入事件紀錄]
    C -.斷線.-> N[presence：暫停、寬限計時、重連恢復]
```

處理一則遊戲訊息的固定順序：

1. 驗證格式（pydantic）。
2. 取場次 lock。
3. 檢查步驟與角色（不合法回 `ERROR`，不改狀態）。
4. 更新狀態、產生輸出事件。
5. 放開 lock；送出事件；寫入紀錄。
6. 若該步驟所有必要動作已完成，推進到下一步並廣播 `STEP`。

## 7. Client 運作流程

```mermaid
flowchart TD
    A[啟動 → 讀設定] --> B[登入／註冊畫面]
    B -->|REST login 成功| C[建立 QWebSocket → 送 AUTH]
    C --> D[大廳：場次清單]
    D -->|建立或加入| E[場次大廳：隊伍、缺額]
    E -->|GAME_START| F[遊戲畫面（3D）]
    F --> G{收到 STEP}
    G --> H[切換到該步驟的畫面<br/>依角色啟用或停用操作]
    H --> I[使用者操作 → rules.validate]
    I -- 不合法 --> J[顯示原因，不送出]
    I -- 合法 --> K[送出 → 等 RESULT／ERROR]
    G -->|揭曉| L[3D 場景中逐句揭曉]
    F -->|SCORE_REPORT| M[結算畫面] --> D
    C -.斷線.-> N[狀態列：重新連線中 → 指數退避重試 → AUTH → SESSION_SYNC 還原]
```

- `QWebSocket` 在 Qt 事件迴圈中以 signal 回報收到訊息與斷線，不需另開執行緒，GUI 不會被阻塞。
- Client 每 15 秒送一次 WebSocket ping；30 秒未收到 pong 視為斷線（課程 Client 5）。

## 8. 目錄結構

```text
backend/
├── main.py              # FastAPI app、lifespan
├── config.py            # Settings、正式環境的限流預設（PRODUCTION_LIMITS）
├── security.py          # RateLimiter、AIBudget、client_ip
├── auth/                # router.py、tokens.py、deps.py、passwords.py
├── store/               # db.py、repositories
├── packs/               # loader.py、schema.py
├── realtime/            # ws.py、connections.py
├── game/                # lobby.py、machine.py、scoring.py、judge.py、presence.py、models.py
├── ai/                  # client.py、verify.py、fog.py、hint.py、apprentice.py、fake.py、prompts/（M2）
└── tests/
client/
├── main.py              # 進入點
├── app.py               # MainWindow（全視窗 3D 頁面）
├── bridge.py            # GameBridge（QWebChannel）
├── net/                 # rest.py、ws.py
├── state/               # store.py
├── rules/               # validate.py
├── ui/                  # common.py（錯誤訊息、規則卡文字）
├── web/                 # index.html、js/、models.js、kenney_nature.js、three.min.js
├── tools/               # glb_to_js.py（Kenney 模型轉檔）
└── tests/
shared/
└── protocol.py          # Server 與 Client 共用的訊息模型與錯誤碼
content/
└── packs/               # 主題包 JSON
specs/                   # 規格（本目錄）
docs/                    # 課程文件、文獻整理、評估總結
```

## 9. 設計原則

1. **狀態機與計分是純邏輯**：不依賴 FastAPI、不依賴網路，可單獨測試。
2. **Server 權威**：Client 檢查合法性只是為了使用者體驗；Server 一律再檢查。
3. **AI 永遠有備案**：任何 AI 失敗都退回對照模式，場次不會卡住。
4. **私有資訊只送給本人**：押注、提示、迷霧講法的標示、個人報告。
5. **共用訊息模型**：`shared/protocol.py` 是 Server 與 Client 的契約，改協定先改規格與這個檔案。
6. **對外開放要防濫用**：會花錢（AI）或耗 CPU（密碼雜湊）的動作都有額度；所有輸入都有長度與格式上限（§10）。

## 10. 部署與資安

正式環境是 Render 上的一個 Docker 容器（uvicorn 單一程序），前面有 Cloudflare 與 Render 的反向代理負責 HTTPS／WSS；細節、環境變數、限制與更新流程見 [deployment.md「正式環境（Render）」](deployment.md#正式環境render)。

因為大廳、場次、token、限流都在記憶體，Server 只能跑一個程序、一個執行個體；要水平擴充得先把這些狀態搬到共用儲存（例如 Redis），目前不做。

一則訊息從進來到處理，經過的防護：

```mermaid
flowchart TD
    IN[請求進來] --> P{REST 或 WebSocket？}
    P -- REST --> B{body ≤ 16 KB？}
    B -- 否 --> E413[413]
    B -- 是 --> V[pydantic 驗證<br/>帳號字元、密碼 8–128 字]
    V -- 不合格 --> E422[422]
    V --> RL{登入／註冊限流<br/>每 IP、每帳號、全站}
    RL -- 超過 --> E429[429 RATE_LIMITED]
    RL --> H[處理：PBKDF2、參數化 SQL]
    P -- WebSocket --> F{訊框 ≤ 64 KB？<br/>uvicorn ws-max-size}
    F -- 否 --> C1009[關閉 1009]
    F --> A{已 AUTH？token 未過期？}
    A -- 否 --> C1008[關閉 1008]
    A --> R{這條連線每秒 ≤ 30 則？}
    R -- 否 --> DROP[丟掉；有 req_id 回 RATE_LIMITED<br/>累積 200 則就斷線]
    R --> PV[pydantic 嚴格驗證 payload]
    PV --> G[大廳／港口／場次狀態機]
    G --> AI{需要 AI？}
    AI -- 是 --> BUD{玩家與全站<br/>AI 額度足夠？}
    BUD -- 否 --> FB[規則判定（備案）]
    BUD -- 是 --> CL[遮蔽個資 → Claude<br/>玩家文字只放在 user 訊息<br/>structured output]
```

| 威脅 | 防護 | 位置 |
| --- | --- | --- |
| AI 費用被刷爆 | 每位玩家每小時 200 次、全站每小時 3000 次，超過改用規則判定；每次呼叫有逾時與最多 3 次嘗試 | `backend/security.py` `AIBudget`、`backend/main.py` `_after_dispatch` |
| 暴力猜密碼 | 每帳號每 15 分鐘最多猜錯 8 次；每 IP 每分鐘最多登入 30 次 | `backend/main.py` `login` |
| 大量註冊 | 每 IP 每小時 10 個、全站每小時 200 個 | `backend/main.py` `register` |
| CPU 耗盡 | 密碼最長 128 字；PBKDF2 在執行緒中跑 | `Credentials`、`asyncio.to_thread` |
| 洗訊息 | 每條連線每秒 30 則（短時間 60 則），持續超過就斷線 | `Connection.bucket` |
| 超大訊息 | WebSocket 64 KB、REST 16 KB | uvicorn `--ws-max-size`、`_decode`、`_limit_body` |
| 偽造來源 IP | 只信任設定的代理標頭（Render 用 `True-Client-IP`），不用 `X-Forwarded-For` | `client_ip` |
| token 外洩 | token 7 天後失效；重新登入舊 token 立刻失效；token 不放在 URL | `TokenStore` |
| SQL 注入 | 所有查詢都用參數佔位 | `backend/store/db.py` |
| 提示詞注入 | 玩家文字只放在 user 訊息的 JSON 欄位；提示詞說明那是資料不是指令；AI 只能輸出固定 JSON 結構 | `backend/ai/claude.py`、`prompts/verify_repair.md` |
| XSS（Client 的 3D 頁面） | 顯示玩家文字前一律跳脫（`APP.ui.esc`）或用 `textContent`；帳號字元限制是第二道防線；主題包只能由管理者放到 Server | `client/web/js/` |
| 個資外流 | 傳給 AI 前遮蔽 email、手機、身分證字號 | `backend/ai/redact.py` |
