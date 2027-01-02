# 規格：系統架構

> 規格編號：SPEC-ARCH · 版本：1.1（2026-12-13，依目前程式更新模組、介面、流程與目錄）· 狀態：**已核可**
> 文件修訂 1.4（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。§6 增列 [ADR-0001](../docs/adr/0001-expedition-unit-of-work.md) 的工作單元路徑（草案，尚未實作；「舊路徑」即現行程式）；§12 依 PM 回覆改為 P0 具體實作。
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
        WEB[3D 遊戲頁面<br/>QWebEngineView + Three.js]
        BR[GameBridge<br/>QWebChannel]
        MW[MainWindow<br/>rules.validate]
        NET[網路層<br/>QWebSocket + REST]
        GS[GameState]
    end
    subgraph S[Server（FastAPI，單一程序）]
        T[傳輸層<br/>REST / WebSocket / 防濫用]
        A[應用層<br/>Hub、大廳、港口、四種模式的狀態機、學習紀錄]
        I[基礎設施<br/>SQLite、主題包、AI]
    end
    WEB <--> BR <--> MW --> NET
    NET <-->|HTTP / WebSocket| T
    NET --> GS --> BR
    T --> A --> I
```

- **Server 是唯一的權威**：遊戲狀態、判定、計分都在 Server。Client 只顯示 Server 推送的狀態，並在送出前做合法性檢查（課程 Client 4）。
- **四種模式**：島嶼探險（`expedition`，即時移動、最多 4 人合作）、海上砲戰（`naval`，即時對戰）、海盜酒館吹牛大會（`fib`，回合制）、每日一橋（`daily`，單人）。回合制的模式以 `STEP` 通知目前步驟與可動作者；探險與砲戰不送 `STEP`，改送自己的狀態訊息（`EXP_*`、`SEA_*`）。
- **群島大廳（港口）**：登入後玩家開船在港口裡移動，靠近某座島就能進入那個模式；船的位置由 Server 每 0.1 秒合併廣播（`BOAT_BATCH`）。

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
| `config` | 所有可調參數：認證逾時、斷線寬限、AI 模式與模型、限流與額度（正式環境預設 `PRODUCTION_LIMITS`） | — |
| `auth` | `passwords`（PBKDF2）、`tokens`（記憶體，7 天有效、同帳號重新登入使舊 token 失效） | S1 |
| `security` | 防濫用：token bucket 限流（登入、註冊、每條連線的訊息）、AI 呼叫額度、來源 IP（§10） | — |
| `store` | SQLite：使用者、場次、事件紀錄、經驗值、學習紀錄、探險存檔（見 data-model） | S7、紀錄 |
| `packs` | 載入並以 pydantic 驗證主題包 JSON（`schema.py`、`loader.py`） | S3 |
| `main`（`Hub`） | REST 端點、`/ws` 端點（5 秒內 `AUTH`、`_decode` 檢查大小、pydantic 驗證）、連線管理（`Connection`：一條連線一個使用者、限流 bucket）、把訊息分派給大廳／港口／場次、依 `Outbound` 的對象送出、斷線寬限計時、砲戰的每秒 ticker、港口的合併廣播、背景呼叫 AI、寫入資料庫 | S5、S6、S8 |
| `game.lobby` | 場次代號、建立／加入／離開、選隊、缺額計算、場次清單；一人只在一個場次；`default_machine()` 依模式建立狀態機 | S2、S7 |
| `game.harbor` | 港口（大廳）裡的船：位置、節流、回港位置；移動標成有變動，由 Hub 每 0.1 秒合併成一則 `BOAT_BATCH` 廣播 | S6 |
| `game.base` | `BaseGame`：所有模式共用的**純邏輯狀態機**基底：檢查步驟與角色、產生 `Outbound`（要送給誰、送什麼）、AI 請求與結果、斷線暫停／恢復、`SESSION_SYNC` 快照 | S3、S4、S5、S8 |
| `game.expedition` | 島嶼探險：`world.py`（地圖與事件）、`questions.py`（出題與判定）、`game.py`（狀態機）、`coop.py`（合作關主戰、拼遺跡）、`peer.py`（互問） | S3、S4 |
| `game.naval`、`game.fib`、`game.daily` | 海上砲戰、吹牛大會、每日一橋的狀態機 | S3、S4 |
| `game.scoring` | **純函式**：信心校準分數 | S4 |
| `game.judge` | 沒有 AI 時的自動比對（講給村民聽、反問、每日一橋） | S4 |
| `learning` | 學習紀錄：`review.py`（錯題本與間隔複習）、`stages.py`（新手／熟練）、`badges.py`（獎章）、`service.py`（寫入與 REST 查詢） | 紀錄 |
| `ai` | `client.py`（`AIRunner`：逾時、重試、`AI_STATUS`）、`claude.py`（Anthropic SDK）、`fake.py`（測試用）、`schemas.py`（結構化輸出）、`redact.py`（遮蔽個資）、`prompts/`（見 [ai.md](ai.md)） | S4 |

## 4. Client 子模組

| 子模組 | 職責 | 對應課程 Client 項目 |
| --- | --- | --- |
| `app` | 建立 `QApplication`、主視窗 `MainWindow`（全視窗 3D 頁面）、目前畫面 `screen`、把頁面的操作接到 net／rules | C1 |
| `net.rest` | 註冊、登入、登出、主題包清單、學習歷程（`QNetworkAccessManager`，非同步回呼） | C2 |
| `net.ws` | `QWebSocket` 連線、`AUTH`、`req_id` 對應、ping 與斷線偵測、自動重連 | C3、C5 |
| `state.game_state` | `GameState`：依 Server 推送的訊息更新本機狀態，回傳變動的欄位；Server 狀態為準 | C3 |
| `rules.validate` | 送出前的合法性檢查：目前步驟與角色、字數、信心 1–3、探險的遭遇與互問、砲戰的操作 | C4 |
| `bridge` | `GameBridge`：Python 與 3D 頁面之間的 `QWebChannel` 介面（interfaces §3.3） | C1、C3、C4 |
| `ui.common` | 錯誤訊息白話對照、規則卡文字、連線狀態文字 | C2、C5 |
| `web/` | 3D 遊戲畫面（Three.js）：`js/screens/` 的登入、港口大廳、場次大廳、遊戲（每日一橋、吹牛大會）、探險島、海上砲戰、學習歷程；只繪圖與收集輸入 | C1、C2、C3 |

## 5. 模組之間的介面

### 5.1 Server：狀態機介面

狀態機不碰網路，只接收訊息、回傳要送出的訊息清單（`backend/game/base.py`）：

```python
@dataclass(frozen=True)
class Outbound:
    audience: Audience      # ALL | to_team(team) | to_user(username)
    message: dict           # server_message(type, payload)，格式見 protocol.md

class BaseGame:
    def handle(self, user: str, msg_type: str, payload) -> tuple[dict, list[Outbound]]: ...
    #   回傳 (給請求者的 RESULT 內容, 要送出的訊息)；不合法時拋 ProtocolError（Hub 回 ERROR）
    def take_ai_requests(self) -> list[AIRequest]: ...
    def on_ai_result(self, request_id: str, result: dict) -> list[Outbound]: ...
    def on_ai_failed(self, request_id: str) -> list[Outbound]: ...
    def on_ai_retry(self, request_id: str, attempt: int) -> list[Outbound]: ...
    def on_disconnect(self, user: str) -> list[Outbound]: ...
    def on_reconnect(self, user: str) -> list[Outbound]: ...
    def on_leave(self, user: str) -> list[Outbound]: ...
    def on_grace_expired(self, user: str) -> list[Outbound]: ...
    def snapshot_for(self, user: str) -> dict: ...          # SESSION_SYNC
    def learning_report(self) -> dict[str, dict]: ...
    def replay_data(self) -> dict: ...
```

- Hub 依 `audience` 展開成具體使用者再送出（`recipients()`）。
- 「錯題與更正只給本人」「AI 船長不知道真話」「對方看不到你的信心」等規則，都在狀態機的單元測試中驗證。
- 子類別：`ExpeditionGame`、`NavalGame`、`FibGame`、`DailyGame`。

### 5.2 Server：AI 介面

```python
@dataclass(frozen=True)
class AIRequest:
    request_id: str
    kind: str               # verify_repair / generate_fog / fib_bluff
    data: dict

class AIRunner:             # backend/ai/client.py
    async def run(self, kind: str, data: dict, on_retry=None) -> dict: ...   # 失敗拋 AIUnavailable
```

- 狀態機只產生 `AIRequest`，不直接呼叫 AI。Hub 在處理完一則訊息後取出請求（`take_ai_requests()`），先問 `AIBudget`，再以 `asyncio.create_task` 在背景呼叫 `AIRunner.run()`；結果回來後交給 `on_ai_result()`／`on_ai_failed()`，**狀態機確認仍在等同一個請求編號**才套用。
- 沒有 AI、額度不足或 AI 失敗時一律有備案：自動比對（`game.judge`）或主題包內建的內容（[ai.md](ai.md) §1）。

### 5.3 共用訊息模型

`shared/protocol.py`：所有 WebSocket 訊息的 pydantic 模型與錯誤碼，**Server 與 Client 共用同一份檔案**，避免兩邊格式不一致。Client 打包時一併帶入。

### 5.4 Client：Python 與 3D 頁面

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
    A[啟動：載入設定、建立 SQLite 並執行遷移、驗證主題包] --> B[接受 REST：註冊／登入／登出／主題包／學習歷程]
    A --> C[接受 WebSocket /ws]
    C --> D{5 秒內 AUTH？}
    D -- 否 --> X[關閉連線 1008]
    D -- 是 --> E[登記連線；同帳號舊連線送 KICKED；若在場次中送重連快照：探險為 EXP_WORLD 起頭，其他模式為 SESSION_SYNC]
    E --> F[收訊：大小檢查 → 連線限流 → pydantic 驗證]
    F -- 不合格 --> G[回 ERROR]
    F -- 港口類 --> HB[game.harbor：移動標成有變動 → 每 0.1 秒合併廣播 BOAT_BATCH]
    F -- 大廳類 --> H[game.lobby 處理 → LOBBY_STATUS／場次清單]
    F -- 遊戲類 --> I[取場次 lock]
    I -- 舊路徑 --> I1[BaseGame.handle 改記憶體 → Outbound 清單]
    I1 --> L[回 RESULT → 寫入事件紀錄 → 依 audience 送出]
    I -- 擴充房 EXP_LAB --> U1[去重 → handle 回 LabPlan，記憶體未改]
    U1 --> U2{單一資料庫交易}
    U2 -- 失敗 --> U3[回 ERROR STORAGE_RETRY，不廣播]
    U2 -- 成功 --> U4[apply → 回 RESULT → 依收件人送出]
    L --> J{有 AI 請求？}
    U4 --> J
    J -- 是 --> K[額度與佇列上限 → 背景 task 呼叫 AI → 回來後取 lock → on_ai_result／on_ai_failed]
    L --> P[探險：存檔；每趟報告以單一交易寫入；場次結束：經驗值、學習更新]
    C -.斷線.-> N[on_disconnect：暫停或釋放控制權、寬限計時；重連恢復；逾時 on_grace_expired]
```

處理一則遊戲訊息的固定順序：

1. 檢查大小與限流，驗證格式（pydantic）。
2. 取這個場次的 `asyncio.Lock`（`Hub._room_lock`）：同一個場次的「改狀態 → 送出」一次只做一件，訊息才會照狀態改變的順序送到。
3. 狀態機檢查步驟與角色（不合法拋 `ProtocolError`，回 `ERROR`，不改狀態）。
4. 依路徑更新狀態與寫入：
   - **舊路徑**（目前所有訊息；P0 之後仍適用於擴充房以外的訊息）：更新記憶體；回 `RESULT` 給請求者、寫入事件紀錄（移動不回覆、不記錄），再依 `audience` 送出輸出訊息。
   - **工作單元路徑**（擴充房的 `EXP_LAB` 與實驗的伺服器端轉移，[ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)）：先查已處理動作；`handle` 回 `LabPlan`，記憶體不改；以 `Database.transaction()` 一次寫入事件、已處理動作、存檔與證據；失敗回 `ERROR STORAGE_RETRY` 並結束，狀態不變、不通知任何人；成功後 `apply`，再回 `RESULT`、依收件人送出。
5. 仍在 lock 內：舊路徑排入的探險存檔寫入；每趟報告（存檔、XP、`record_report`）合成一筆交易並以 `visit_id` 去重（[SPEC-EXP-SYNC §2.3](expedition-sync.md)）；取出 AI 請求，經額度與佇列上限（SPEC-EXP-SYNC §10）後建立背景 task；放開 lock。AI 在背景等待時不持有 lock，回來後再取 lock 套用。持有 lock 時唯一新增的等待是工作單元路徑的那一筆交易。
6. 回合制的模式：該步驟所有必要動作完成後，推進到下一步並廣播 `STEP`。砲戰另由 Hub 每秒呼叫 `tick()`；擴充房的實驗截止時間（預測窗口、關主邀請、交易重試）由 Hub 依 `next_deadline()` 排程呼叫 `on_timer()`（SPEC-EXP-SYNC §8）。

## 7. Client 運作流程

```mermaid
flowchart TD
    A[啟動 → 讀設定] --> B[登入／註冊畫面]
    B -->|REST login 成功| C[建立 QWebSocket → 送 AUTH]
    C --> D[港口大廳：開船、場次清單]
    D -->|靠近島按 Enter：建立或加入| E{模式}
    E -- 探險 --> X[收到 EXP_WORLD → 探險島畫面]
    E -- 砲戰／吹牛大會 --> R[場次大廳：隊伍、缺額 → 建立者開始]
    E -- 每日一橋 --> G[卡片畫面]
    R -->|GAME_START／SEA_START| G2[遊戲畫面]
    X --> I[使用者操作 → rules.validate]
    G --> I
    G2 --> I
    I -- 不合法 --> J[顯示原因，不送出]
    I -- 合法 --> K[送出 → 等 RESULT／ERROR；Server 推送 → GameState → 頁面重畫]
    K -->|SCORE_REPORT／SEA_END／通關| M[結算或航海日誌] --> D
    C -.斷線.-> N[燈籠閃爍：重新連線中 → 指數退避重試 → AUTH → SESSION_SYNC 還原]
```

- `QWebSocket` 在 Qt 事件迴圈中以 signal 回報收到訊息與斷線，不需另開執行緒，GUI 不會被阻塞。
- Client 每 15 秒送一次 WebSocket ping；30 秒未收到 pong 視為斷線（課程 Client 5）。

## 8. 目錄結構

```text
backend/
├── main.py              # FastAPI app、lifespan、Hub、REST 與 /ws
├── config.py            # Settings、正式環境的限流預設（PRODUCTION_LIMITS）
├── security.py          # RateLimiter、AIBudget、client_ip
├── auth/                # passwords.py、tokens.py
├── store/               # db.py
├── packs/               # loader.py、schema.py
├── game/                # base.py、lobby.py、harbor.py、judge.py、scoring.py、naval.py、fib.py、daily.py
│   └── expedition/      # game.py、world.py、questions.py、coop.py、peer.py
├── learning/            # review.py、stages.py、badges.py、service.py
├── ai/                  # client.py、claude.py、fake.py、schemas.py、redact.py、eval_prompts.py、prompts/
└── tests/
client/
├── main.py              # 進入點
├── app.py               # MainWindow（全視窗 3D 頁面）
├── bridge.py            # GameBridge（QWebChannel）
├── net/                 # rest.py、ws.py
├── state/               # game_state.py
├── rules/               # validate.py
├── ui/                  # common.py（錯誤訊息、規則卡文字）
├── web/                 # index.html、ui_skin.css、js/（main、screens/、explore/、harbor、world、gfx、cards、hud、feedback、sound、naval_fx、mock*）、
│                        # models*.js、kenney_*.js、three.min.js、assets/
├── tools/               # 模型、貼圖與 mock 資料的轉檔工具（deployment.md「Client 素材工具」）
└── tests/
shared/
└── protocol.py          # Server 與 Client 共用的訊息模型與錯誤碼
content/
└── packs/               # 主題包 JSON
tools/
└── loadtest.py          # 壓力測試（deployment.md「壓力測試」）
Dockerfile               # 正式環境的映像檔（deployment.md「正式環境（Render）」）
specs/                   # 規格（本目錄）
docs/                    # 課程文件、文獻整理、評估總結
```

## 9. 設計原則

1. **狀態機與計分是純邏輯**：不依賴 FastAPI、不依賴網路，可單獨測試。
2. **Server 權威**：Client 檢查合法性只是為了使用者體驗；Server 一律再檢查。
3. **AI 永遠有備案**：任何 AI 失敗都退回自動比對或主題包內建的內容，場次不會卡住。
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

## 11. EAI 草案　同一座島的狀態邊界

1. Python Client 收集文字、已確認轉寫或教具選項，經現有 QWebChannel、Client 驗證及 WebSocket 送出。Three.js 只做預覽、投影與收集輸入，不直連模型。
2. Hub 依連線識別真人，轉交同步的 `ExpeditionGame` 處理同島動作。先驗權、版本與重送，再由狀態機產生公開場景、組員進度及私人回饋。伺服器按房間順序保存並送出；不同玩家的個人資料分別投影。儲存失敗不得送成功或留下半套狀態：實驗動作走 [ADR-0001](../docs/adr/0001-expedition-unit-of-work.md) 的工作單元路徑，失敗回 `STORAGE_RETRY`。其他房間照常運作。
3. 模型呼叫沿用背景任務，並加上全站與每房上限（[SPEC-EXP-SYNC §10](expedition-sync.md)）。鎖內不等模型，遲到結果核對目標、版本與請求 ID。斷線釋放控制權、保存已鎖階段，重連由 Server 快照復原。房間銷毀取消預取並丟棄公開快取。
4. 學習服務從個人事件產生本趟與跨趟報告，AI 只可在已計算事實中選句。詳見 [多人狀態](expedition-ai.md)、[資料模型](data-model.md)及[分析規格](expedition-learning.md)。

## 12. EXT 草案　P0 的具體實作、P1 的抽象層與容量驗證（FR-EXT-07）

依 PM 回覆（A1），P0 只做 `solar_shadow` 的具體模組（[介面 §15](interfaces.md)）；活動登錄表、策略外掛、可替換儲存與通用佇列介面列為 P1，啟用前置條件見[介面 §16](interfaces.md)。各部分仍在同一個 Python 程序，延續 §9–11、NFR-2 至 5 及 NFR-11。

```mermaid
flowchart LR
    P[經驗證的主題包] --> G[房間狀態機：solar_shadow 具體模組]
    G --> PL[LabPlan：工作副本上的新狀態與寫入清單]
    PL --> S[單一交易：事件、已處理動作、存檔、證據]
    S -- 成功 --> AP[apply：換入新狀態]
    AP --> V[按收件人投影：全島、組員、本人]
    S --> L[學習服務]
    G -.請求.-> Q[有上限的 AI 背景任務]
    Q -.核對目標與請求 ID.-> G
```

- 房間由單一擁有者（房鎖）依序處理動作，權限與版本檢查先於狀態轉移。**P0 的具體做法**：plan → commit → apply（[ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)）。交易失敗捨棄工作副本、回 `STORAGE_RETRY`；交易已成功但通知遺失時，重送命中已處理動作，回原 `RESULT` 加 `duplicate: true`，再推最新快照（[SPEC-EXP-SYNC §4](expedition-sync.md)）。
- 首版採記憶體房間、SQLite 及既有背景工作機制。AI 背景任務的上限與預設值（依 [AI 契約 §11](ai.md) 的呼叫預算推算）：

  | 設定鍵 | 預設 | 意義 |
  | --- | --- | --- |
  | `ai_concurrency` | 8 | 全站同時呼叫模型的上限 |
  | `ai_queue_max` | 32 | 全站「進行中＋排隊」上限；超過直接走備案，記 `queue_full` |
  | `ai_room_pending_max` | 8 | 每房「進行中＋排隊」上限（開島 4 個 `generate_fog` + 4 人各 1 個 `verify_repair`）；超過走備案，記 `queue_full` |
  | `ai_queue_wait_s` | 3 | 玩家在等的請求排隊逾時即走備案，記 `timeout` |

  滿載時玩家在等的請求可淘汰排隊中的背景請求；不持有房鎖等待；房間銷毀時取消該房所有 AI 任務與計時器。記錄等待、回退與取消次數，不記原始回答。詳見 SPEC-EXP-SYNC §10。
- 現有 `tools/loadtest.py` 只涵蓋登入、移動及列表查詢。P0 的混合負載壓測（50 房 × 4 人、10 分鐘、0.5 CPU）、故障注入、門檻與 `--scenario lab` 工具需求見 [SPEC-EXP-SYNC §11](expedition-sync.md)。對照 NFR-8，分報網路往返與 Server 處理時間。未完成前不承諾新玩法容量。
- 只有在量測確認瓶頸後才另提部署變更。按瓶頸評估 PostgreSQL、共用快取或獨立工作程序。多實例前必須一併解決大廳、房間路由與唯一寫入者、連線身分、限流、額度、已處理動作快取、計時器及失效復原。單換資料庫仍無法安全分房（ADR-0001 §7）。

| 案例 | 操作 | 預期 |
| --- | --- | --- |
| AC-EXT-07a | 甲房填滿 AI 佇列並暫停模型，乙房同時移動、交卷及結算，甲房再關閉 | 乙房在釋放模型之前取得正確結果，超額請求走備案，甲房關閉時任務被取消、遲到回覆不影響乙房（SPEC-EXP-SYNC AC-SYNC-35、AC-SYNC-37）。 |
| AC-EXT-07b | 對 SQLite 分別注入提交前失敗、提交後通知遺失，重送同一動作 | 前者無部分成功、回 `STORAGE_RETRY`，後者回已提交結果（`duplicate: true`）。重試後僅一筆事件、一次進度和獎勵（SPEC-EXP-SYNC AC-SYNC-16、AC-SYNC-17）。記憶體測試替身屬 P1 的可替換儲存，P0 不做。 |
