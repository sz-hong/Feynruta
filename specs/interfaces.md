# 規格：模組介面（M0–M3）

> 規格編號：SPEC-IFACE · 版本：1.3（2026-12-13，§1–§4 改成目前的程式；新增 §14 開島迷霧講法）· 狀態：**已核可**
> 文件修訂 1.5（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。
> 本文件定義 M0／M1 各模組的 Python 介面，**測試與實作都以本文件為準**（TDD：測試依本文件與驗收條件撰寫）。
> 協定細節見 [protocol.md](protocol.md)，規則見 [game-rules.md](game-rules.md)，需求見 [requirements.md](requirements.md)。
> **v9（2026-12-02）**：築橋對戰與速橋移除（expedition.md §15）。`backend/game/machine.py`（`GameMachine`）、AI 學徒、申訴、`ai_fill` 已刪除；各模式的狀態機改繼承 `backend/game/base.py` 的 `BaseGame`（`Outbound`、`AIRequest`、`Audience` 也從這裡匯入）。`scoring.py` 只剩 `calibration_points`。`client/rules/validate.py` 的 `ValidationContext` 只剩 `me`、`step`、`actors`、`paused`、`connected`；`GameState` 不再有石頭、提問、聊天、揭曉、修復、指派等欄位。島嶼探險的介面見 expedition.md。以下標題中標為「築橋類」的章節（§2.6–§2.7、§4.3–§4.7、§4.9、§5.2、§6.3–§6.4）只保留作為歷史紀錄。

所有程式從 repo 根目錄執行：`uvicorn backend.main:app`、`python -m client.main`、`pytest`。

## 1. `shared/protocol.py`（已實作）

- `parse_client_message(raw: dict) -> ClientMessage`：驗證外層與 payload；失敗拋 `ProtocolError(ErrorCode.INVALID_MESSAGE)`。`ClientMessage.payload` 為對應的 pydantic 模型。
- `client_message(type, payload=None, req_id=None) -> dict`、`server_message(type, payload=None, req_id=None) -> dict`、`result(req_id, payload)`、`error(req_id, code, message)`。
- 列舉：`ErrorCode`、`Step`（`DAILY`、`FIB_WRITE`、`FIB_VOTE`、`EXPLORE`、`NAVAL`、`SUMMARY`；`AI_PENDING` 是保留值，目前沒有模式會進入）；常數 `MAX_FRAME_BYTES = 64 * 1024`（WebSocket 訊框上限）。
- 各訊息的 payload 模型（`CLIENT_PAYLOADS`）與 Server 訊息類型（`SERVER_TYPES`）。築橋時代的 `Verdict`、`Card` 與石頭、問題字數常數已在 v9 移除。
- `ProtocolError(code, message)`：大廳與狀態機拒絕動作時拋出。

## 2. Server

### 2.1 `backend/config.py`

`Settings`（dataclass）欄位與預設值：`db_path="feynruta.db"`、`packs_dir="content/packs"`、`auth_timeout_sec=5`、`grace_sec=60`、`discuss_sec=60`（保留，目前沒有模式使用）；AI 欄位見 §4.1；限流與額度欄位見 §13.1。`get_settings() -> Settings`（可用環境變數 `FEYNRUTA_DB_PATH`、`FEYNRUTA_PACKS_DIR` 覆寫）。`hints_per_game`、`appeals_per_game` 已隨 v9 移除。

### 2.2 `backend/auth/passwords.py`

- `hash_password(password: str) -> str`：PBKDF2-SHA256（標準庫），含隨機 salt；回傳字串不得包含明文。
- `verify_password(password: str, hashed: str) -> bool`。

### 2.3 `backend/auth/tokens.py`

`TokenStore`：
- `issue(username) -> tuple[str, str | None]`：發新 token；若該使用者已有 token，舊 token 失效並一併回傳（供踢除舊連線）。
- `user_for(token) -> str | None`。
- `revoke(username) -> None`：使該使用者的 token 失效（不存在時不報錯）。
- v13：`TokenStore(ttl: float | None = None, clock=time.monotonic)`；`ttl` 秒後 `user_for` 回 `None` 並移除該 token（§13）。

### 2.4 `backend/store/db.py`

`Database(path: str)`，全部為 async（內部以 `asyncio.to_thread` 使用 `sqlite3`）：
- `init()`：建立資料表（data-model §2 的 `users`、`sessions`、`session_members`、`events`、`xp_ledger`）。
- `create_user(username, password_hash) -> bool`：帳號已存在回 `False`。
- `get_password_hash(username) -> str | None`。
- `create_session(room_code, pack_id, settings: dict, members: list[tuple[str, str]]) -> int`：members 為 `(username, team)`。
- `log_event(session_id, username: str | None, type: str, payload: dict) -> None`：`seq` 依序遞增。
- `events(session_id) -> list[dict]`：依 `seq` 排序，每筆含 `seq`、`username`、`type`、`payload`。
- `end_session(session_id, reason: str) -> None`。
- `add_xp(username, session_id, amount: int, reason_code: str) -> None`；`total_xp(username) -> int`。

### 2.5 `backend/packs/`

- `schema.py`：pydantic 模型 `Pack`、`Concept`、`Point`、`Misconception`、`FogSegment`、`FogSentence`、`InterleaveItem`，欄位同 data-model §3。驗證規則：每個概念 `points` 3–6 條、`interleave` ≥ 2、每個 `fog` 段落恰有 1 句 `is_error=true`（新手段落）、`chain` 中的 ID 必須存在於 `points`、`correct_choice` 在 `reason_choices` 範圍內。
- `loader.py`：`load_packs(directory: str) -> dict[str, Pack]`；任何檔案驗證失敗即拋 `PackError`。
- `content/packs/jh-science-seasons.json`：3 個概念，皆符合上列規則。

### 2.6 `backend/game/scoring.py`（純函式）

| 函式 | 規則（game-rules §7） |
| --- | --- |
| `calibration_points(level: int, success: bool) -> int` | 1 → +1／0；2 → +2／−1；3 → +3／−3 |
| `point_brightness(status: PointStatus) -> int` | `INITIAL_OK` 3；`HINT_OK` 2；`REPAIRED_WITH_WHY` 2；`REPAIRED` 1；`NONE` 0 |
| `chain_brightness(verdict: Verdict) -> int` | ✔ 1；其餘 0 |
| `chain_xp(verdict: Verdict) -> int` | ✔ 2；◐ 1；其餘 0 |
| `flag_brightness(verdict: Verdict) -> int` | ✖ +1；◐ 0；✔ 或無關 −1；暫定 0 |
| `flag_xp(verdict: Verdict) -> int` | ✖ +2；◐ +1；✔ 或無關 −1；暫定 0 |
| `question_xp(card: Card, answered: bool, deep_ok: bool \| None) -> int` | 未回答 0；M1 `deep_ok=None` 一律 +1；`deep_ok=True` 且為深層卡 +2；深層卡 `deep_ok=False` 0；基礎卡 +1 |
| `brightness_max(points_per_bridge: list[int], chain_slots: int) -> int` | `3 × sum(points_per_bridge) + chain_slots`；`points_per_bridge` 為每座橋（每個概念 × 2 隊）的重點數，`chain_slots` 為「真人人數 × 概念數」 |
| `stars(brightness: float, maximum: float) -> int` | ≥ 90% 3；≥ 70% 2；≥ 50% 1；否則 0；maximum 為 0 時回 0 |
| `clamp_total_xp(items: list[int]) -> int` | 總和最低為 0 |

`PointStatus` 為 `Enum`：`INITIAL_OK`、`HINT_OK`、`REPAIRED_WITH_WHY`、`REPAIRED`、`NONE`。


### 2.7 `backend/game/machine.py`（已移除，v9）

```python
@dataclass(frozen=True)
class Audience:
    kind: Literal["all", "team", "user"]
    key: str | None = None        # team: "A"/"B"；user: 使用者名稱

@dataclass(frozen=True)
class Outbound:
    audience: Audience
    message: dict                 # server_message() 的結果

class GameMachine:
    def __init__(self, pack: Pack, concept_ids: list[str], teams: dict[str, list[str]],
                 creator: str, rng: random.Random | None = None): ...
    step: Step                    # 目前步驟
    concept_id: str | None        # 目前概念（INTERLEAVE 之後為 None）
    paused: bool
    finished: bool                # SUMMARY 之後為 True
    def start(self) -> list[Outbound]
    def handle(self, user: str, msg_type: str, payload) -> tuple[dict, list[Outbound]]
    def on_disconnect(self, user: str) -> list[Outbound]
    def on_reconnect(self, user: str) -> list[Outbound]
    def on_grace_expired(self, user: str) -> list[Outbound]
    def on_discuss_timeout(self) -> list[Outbound]
    def snapshot_for(self, user: str) -> dict
    def recipients(self, outbound: Outbound) -> set[str]
    def final_xp(self) -> dict[str, int]
```

行為（M1：所有人為新手、對照模式判定）：

1. `start()`：送 `GAME_START`（all）、每人 `ASSIGNMENT`（user，含 `points:[{point_id,name}]`，同隊成員以輪流方式平分該概念全部重點）、`STEP {step: "BET"}`（all）。
2. `handle()`：
   - 不屬於目前步驟允許的訊息 → `ProtocolError(WRONG_STEP)`；場次暫停 → `SESSION_PAUSED`；同一步驟重複送出 → `ALREADY_SUBMITTED`；`concept_id` 不是目前概念 → `WRONG_STEP`。
   - `BET`：必須涵蓋自己全部負責重點（否則 `INVALID_MESSAGE`）；`stage` 必須符合目前步驟（BET→pre、REBET→post）。全員送出後推進。
   - `SUBMIT_STONES`：句數 ≥ 2 且 ≤ max(5, 重點數 + 1)，否則 `TOO_MANY_STONES`（少於 2 句也回 `TOO_MANY_STONES`）；單句超過上限 → `STONE_TOO_LONG`。回傳 `{stone_ids}`。**全員送出前不得送出任何 `STONES_REVEALED`**；全員送出後送 `STONES_REVEALED`（all），對手隊的石頭不含 `author`，本隊含 `author`（因此以 team 為對象分別送出）。
   - `USE_HINT`：每人每場 2 次、每重點 1 次（否則 `HINT_LIMIT`）；只能用在自己的負責重點；僅 EXPLAIN、QA 步驟可用；回傳 `{hint}`。
   - `ASK`：目標必須是對方隊的石頭（否則 `NOT_YOUR_TURN`）；每座橋需 1 題必問（`card=must`，任一對手成員）＋每位對手成員 1 題自選題；超出 → `ALREADY_SUBMITTED`。送 `QUESTION_POSTED`（all）。
   - `ANSWER`：只能回答針對自己隊石頭的問題（否則 `NOT_YOUR_TURN`）；同題只能答一次。送 `ANSWER_POSTED`（all，不含回答者）。所有必要問題都已提出並回答後推進到 REBET。
   - `PLACE_FLAGS`（FLAG 步驟，`final=false`）：`opponent_stone_id` 必須是對方的石頭或 null；新手的迷霧以 `fog_reason` 作答。全員送出後推進到 DISCUSS，並送 `FLAGS_LOCKED`。
   - DISCUSS：`CHAT` 轉送 all；`PLACE_FLAGS final=true` 每人一次（第二次 `ALREADY_MOVED`）；全員送出或 `on_discuss_timeout()` 後推進到 MARK 並送 `MARK_REQUEST`（含答案卡）。
   - MARK：`SELF_MARK` 只能標記自己的石頭（含因果鏈句）；`DISPUTE` 只能質疑對方的石頭。全員 `SELF_MARK` 後送 `REVEAL`（all），被質疑的石頭判定為 `pending`。
   - `REVEAL` 之後：若還有概念 → 下一個概念的 `BET`；否則 → `INTERLEAVE`（每人送 `INTERLEAVE_ITEM`）。
   - `INTERLEAVE_ANSWER` 全員送出 → `REPAIR`（每人 `REPAIR_TODO`）；`REPAIR` 全員送出 → `SUMMARY`，送 `SCORE_REPORT`（全場欄位給 all：`brightness`、`max`、`stars`；個人欄位以 user 分送：`xp`、`calibration`），`finished=True`。
   - `ADVANCE`：只有建立者（否則 `NOT_CREATOR`）；強制推進到下一步，未送出者視為放棄該步。
   - 每次推進都送 `STEP`（all），`payload` 含 `step`、`concept_id`、`actors`。
3. 迷霧講法（`FOG`）只送給本人（user）；`ASSIGNMENT`、`USE_HINT` 結果、`REPAIR_TODO`、`INTERLEAVE_ITEM` 只送本人。
4. `on_disconnect`：PLAYING 中有人離線 → `paused=True`，送 `PEER_DISCONNECTED` 與 `SESSION_PAUSED`（all）。`on_reconnect` → 若所有離線者都回來則 `paused=False`、送 `PEER_RECONNECTED`、`SESSION_RESUMED`，並送 `SESSION_SYNC`（user）。`on_grace_expired` → 該玩家視為放棄（之後步驟不再等他），若仍有其他真人則恢復；全部真人都放棄則 `finished=True` 並送 `SESSION_END {reason: "ABANDONED"}`。
5. 計分依 scoring.py；M1 修復內容視為修好（對照模式），`✖` 項目有寫 `why_wrong` 時為 `REPAIRED_WITH_WHY`。
6. `recipients(ob)`：all → 所有成員；team → 該隊成員；user → 該使用者。
7. 細節定案（TDD 第一輪後補充）：
   - `handle()` 回傳 `(result_payload: dict, outbound)`；`SUBMIT_STONES` 為 `{stone_ids}`、`USE_HINT` 為 `{hint, keyword_hit}`、`ASK` 為 `{question_id}`，其餘為 `{}`。
   - 錯誤碼：燈塔用在非自己負責的重點 → `INVALID_MESSAGE`；押注 stage 與步驟不符 → `WRONG_STEP`；紅旗插在自己隊的石頭 → `INVALID_MESSAGE`；質疑自己隊的石頭、自評別人的石頭 → `NOT_YOUR_TURN`；FLAG 步驟重複插旗、重複自評 → `ALREADY_SUBMITTED`。
   - `ASSIGNMENT` 在每個概念開始時送出；`FOG` 在進入 FLAG 時送出，payload 不含 `is_error`、`correct_choice`。
   - `REVEAL` 以 user 為對象分送（含本人私有的迷霧揭曉）；`SCORE_REPORT` 送兩種：全場一則（all）與每人一則（user）。
   - 問答時，被提問隊的任一成員都可以回答。
   - 所有非放棄的玩家都需送出 `REPAIR`（待修清單為空也送出空的 `items`）。
   - 登入回應與 `AUTH` 的 `RESULT` 中，`user` 為 `{"username": ...}`。

### 2.8 `backend/game/lobby.py`

```python
class Lobby:
    def __init__(self, packs: dict[str, Pack], code_factory: Callable[[], str] | None = None): ...
    def list_rooms(self) -> list[dict]       # 每筆：code, pack_title, members, capacity, status, current_step
    def create_room(self, user: str, payload: CreateRoomPayload) -> tuple[Room, list[Outbound]]
    def join_room(self, user: str, payload: JoinRoomPayload) -> tuple[Room, list[Outbound]]
    def leave_room(self, user: str) -> list[Outbound]
    def start_game(self, user: str) -> list[Outbound]
    def room_of(self, user: str) -> Room | None
    def recipients(self, room: Room, outbound: Outbound) -> set[str]
```

- `Room`：`code`、`creator`、`pack_id`、`concept_ids`、`team_size`、`teams: {"A": [...], "B": [...]}`、`status`（`"LOBBY"`／`"PLAYING"`）、`game: GameMachine | None`。
- 建立者自動加入 A 隊。`capacity = team_size × 2`。
- 錯誤：未知主題包或概念 → `INVALID_MESSAGE`；代號不存在 → `ROOM_NOT_FOUND`；已在其他場次 → `ALREADY_IN_ROOM`；隊伍已滿 → `TEAM_FULL`；非建立者開始 → `NOT_CREATOR`；未到齊 → `NOT_READY`；場次已開始後加入 → `SETTINGS_LOCKED`。
- 每次成員變動送 `LOBBY_STATUS`（all）：`teams`、`capacity`、`missing`、`can_start`。
- 大廳中建立者離開 → 解散，送 `SESSION_END {reason: "CREATOR_LEFT"}`；一般成員離開 → 更新 `LOBBY_STATUS`。

### 2.9 `backend/main.py`

`create_app(settings: Settings | None = None) -> FastAPI`；模組層級 `app = create_app()`。REST 依 protocol §2（`/auth/register`、`/auth/login`、`/auth/logout`、`/packs`），錯誤本文為 `{"code", "message"}`。WebSocket `/ws` 依 protocol §3：第一則必須 `AUTH`；之後大廳類訊息交給 `Lobby`、遊戲類交給該場次的 `GameMachine`；錯誤回 `ERROR`。

## 3. Client

### 3.1 `client/rules/validate.py`（純函式，不依賴 Qt）

```python
STEP_ACTIONS = {"DAILY": {"RECALL"}, "FIB_WRITE": {"FIB_WRITE"}, "FIB_VOTE": {"FIB_VOTE"},
                "SUMMARY": set(), "AI_PENDING": set()}

@dataclass
class ValidationContext:
    me: str
    step: str | None
    actors: list[str]
    paused: bool = False
    connected: bool = True

def validate(action: str, payload: dict, ctx: ValidationContext) -> str | None
def validate_expedition(action: str, payload: dict, on_island: bool) -> str | None
def validate_naval(action: str, payload: dict, sailing: bool) -> str | None
```

- `validate`（每日一橋、吹牛大會）：回傳 `None` 表示合法，否則回傳 `ErrorCode` 的值：連線中斷或暫停 → `SESSION_PAUSED`；步驟不允許 → `WRONG_STEP`；自己不在 `actors` → `NOT_YOUR_TURN`。內容格式由協定再驗證。
- `validate_expedition`（expedition §11）：回傳**白話的錯誤說明**或 `None`。不在島上 → 「你不在探險島上。」；`EXP_CHAT` 1–100 字；`EXP_INTERACT`／`EXP_ANSWER`／`EXP_RALLY_START`／`EXP_JIGSAW_*` 要指定遭遇；`EXP_ANSWER` 信心 1–3、文字 1–160 字、找錯句要選句、排序最多 8 張；`EXP_JIGSAW_PLACE` 要指定石塊、空位 −1～11；`EXP_JIGSAW_AGREE` 信心 1–3；`EXP_TALK` 的 `stage` 是 `retell`／`followup`、不跳過時 1–160 字；`EXP_USE_ITEM` 只能是 `hint`、`map`、`honey`；互問：邀請要指定玩家，其他要有 `peer_id`，`EXP_PEER_ASK` 要選重點、問題卡是 `PEER_CARDS`（`explain`、`why`、`example`、`compare`、`whatif`，與協定相同）、問題 8–120 字，`EXP_PEER_ANSWER` 信心 1–3、1–160 字，`EXP_PEER_GRADE` 是 `ok`／`partial`／`wrong`。
- `validate_naval`（naval §7）：不在砲戰中 → 「砲戰沒有在進行。」；`SEA_HELM` 要有 `take`；`SEA_DRAW` 的 `action` 是 `fire`／`repair`；`SEA_ANSWER`／`SEA_CANCEL` 要有 `qid`，`SEA_ANSWER` 信心 1–3、要作答（找錯句要選句、排序每張卡都要排上、最多 8 張）。
- 移動（`EXP_MOVE`、`SEA_STEER`、`BOAT_MOVE`）與大廳、港口的訊息不經這裡，由協定驗證。

### 3.2 `client/state/game_state.py`（純 Python，不依賴 Qt）

`GameState`：`apply(msg: dict) -> set[str]`，依 Server 訊息更新狀態，回傳本次變動的欄位名稱集合（處理函式是 `_on_<type 小寫>`，沒有的類型略過）。探險與砲戰的訊息不存在這裡，由 `MainWindow` 記住最近一次的 `EXP_WORLD`／`EXP_STATE`、`SEA_START`／`SEA_END`，其他原樣轉給頁面。

| 欄位 | 由哪些訊息更新 |
| --- | --- |
| `user` | `RESULT`（AUTH 的回應含 `user`） |
| `lobby` | `LOBBY_STATUS` |
| `mode`、`concepts`、`teams`、`bots` | `GAME_START`（同時清空上一場的 `score`、`daily_items`、`daily_results`、暫停狀態） |
| `step`、`concept_id`、`actors` | `STEP`（步驟不是 `AI_PENDING` 時清掉 `ai_status`） |
| `ai_status` | `AI_STATUS` |
| `fib_round`、`fib_options`、`fib_results` | `FIB_ROUND`（同時清空 `fib_options`）、`FIB_OPTIONS`、`FIB_RESULT`（以輪次為鍵） |
| `daily_items`、`daily_results` | `DAILY_ITEMS`、`RECALL_RESULT`（以 `item_id` 為鍵） |
| `score` | `SCORE_REPORT`（同一場的多則合併） |
| `learning_update` | `LEARNING_UPDATE` |
| `paused`、`pause` | `SESSION_PAUSED` → True 與 payload；`SESSION_RESUMED` → False |
| `ended` | `SESSION_END`（存 reason） |
| `kicked` | `KICKED` → True |
| `_SYNC_FIELDS` | `SESSION_SYNC`：以 payload 中的同名欄位整批覆寫（`mode`、`step`、`concept_id`、`actors`、`concepts`、`teams`、`bots`、`score`、`paused`、`daily_items`、`daily_results`、`fib_round`、`fib_options`） |

- `left_room`：玩家按「離開」後為真，之後收到的 `SESSION_PAUSED`／`SESSION_RESUMED`／`PEER_*`／`SESSION_END` 略過（避免舊場次的訊息殘留）；收到 `LOBBY_STATUS`／`GAME_START`／`SESSION_SYNC` 時重設。
- `to_dict()`：可直接 `json.dumps` 的完整快照，交給 3D 畫面（另含 `user`、`connected`、`my_team` 等）。
- `to_validation_context() -> ValidationContext`。

築橋時代（v8 以前）的 `ValidationContext` 欄位與 `GameState` 欄位（石頭、提問、紅旗、揭曉、修復）已隨 v9 移除，歷史見 git 紀錄。

### 3.3 `client/net/ws.py`、`client/bridge.py`、`client/web/`（2026-12-02 改版）

Client 畫面是一整個 3D 遊戲（requirements §8 2026-12-02）。分工：

- **Python**：`client/app.py` 的 `MainWindow`（`QMainWindow`）持有 `RestClient`、`WsClient`、`GameState`，所有網路、狀態、合法性檢查都在這裡；中央元件是一個全視窗 `QWebEngineView`，載入 `client/web/index.html`。
- **網頁**：只負責繪圖與收集輸入，不連網、不做規則判斷；所有操作都呼叫 Python。

`MainWindow` 公開成員（測試會直接使用）：`state`、`rest`、`ws`、`packs`、`screen`（`"login"`／`"lobby"`／`"room"`／`"game"`／`"learning"`）、`bridge`、`send(action, payload) -> 錯誤文字或 None`（先 `validate()` 再送出）、`_login(server, user, pw)`、`_register(...)`、`_join_room(code, team)`、`_lobby_reply(msg)`、`start_solo(payload)`、`_leave_room()`。

`client/bridge.py`：`GameBridge(QObject)`，以 `QWebChannel` 註冊為 **`game`**。

| 方向 | 成員 | 說明 |
| --- | --- | --- |
| Python → 網頁 | signal `event(str)` | JSON 字串，`{"kind": ..., ...}`，見下表 |
| 網頁 → Python | slot `ready()` | 頁面載入完成；Python 立即送一次完整 `state` 事件與 `packs` |
| | slot `login(server, username, password)`、`register(server, username, password)`、`logout()` | REST 帳號操作；結果以 `toast`／`state` 事件回報 |
| | slot `listRooms()`、`createRoom(json)`、`joinRoom(code, team)`、`solo(json)`、`startGame()`、`leaveRoom()` | 大廳與配對；`json` 為 `CREATE_ROOM` payload |
| | slot `send(action, json) -> str` | 遊戲動作；不合法時**同步**回傳白話錯誤文字，合法時回傳 `""` 並送出（Server 的錯誤以 `toast` 回報） |
| | slot `loadLearning()`、`replay(session_id)`、`rules() -> str` | 學習歷程、重播、規則卡（HTML） |

`event` 種類：

| kind | 欄位 | 時機 |
| --- | --- | --- |
| `state` | `screen`、`changed`（欄位名稱串列）、`conn`（`connected`／`reconnecting`／`disconnected`）、`state`（`GameState.to_dict()`） | 畫面切換、`GameState.apply()` 有變動、連線狀態改變 |
| `packs` | `packs` | 登入後取得主題包 |
| `rooms` | `rooms` | `LIST_ROOMS` 結果 |
| `learning` | `history`／`profile`／`review` 其中之一 | `loadLearning()` 的各個 REST 結果 |
| `replay` | `data`（interfaces §5.6 `replay_data()`） | `replay()` 成功 |
| `reply` | `action`、`ok`、`payload` | 遊戲動作收到 `RESULT`／`ERROR`（例如 `USE_HINT` 的 `hint`） |
| `toast` | `text`、`level`（`info`／`error`） | 錯誤碼的白話說明、註冊成功等 |
| `notice` | `title`、`text` | 場次解散、被踢出等需要玩家確認的訊息 |

`GameState.to_dict()`（純函式）：`_SYNC_FIELDS` 的欄位加上 `user`、`lobby`、`ai_status`、`learning_update`、`ended`、`kicked`、`pause`（`SESSION_PAUSED` 的 payload 或 null）、`assignment`、`assignment_meta`，以及衍生值 `my_team`、`meta`（目前概念的 assignment_meta）、`hints_left`、`hinted_points`、`submitted_steps`、`asked_own`、`must_asked`、`flags_moved`；集合轉成串列，可直接 `json.dumps`。

網頁（`client/web/`，全部以一般 `<script>` 載入，`file://` 可用、不連網）：`index.html`；`js/bridge.js`（連 QWebChannel；網址帶 `?mock` 時改用假資料，供瀏覽器預覽）；`js/world.js`（3D 場景、相機轉場、點選）；`js/hud.js`（面板元件）；`js/screens/*.js`（各畫面）；`models.js`、`kenney_nature.js`（模型）。貼上偵測在網頁端的輸入框攔截 `paste` 事件，記錄行號後隨 `SUBMIT_STONES` 的 `input.pasted_stones` 送出。

QtWebEngine 無法載入時，`client/main.py` 顯示「此電腦無法執行 3D 畫面」的對話框後結束。

自動測試：純 Python 部分（`GameState`、`validate`、`to_dict`）以 pytest；Qt 部分以 pytest-qt 測 `GameBridge` 的 slot 與事件、e2e 以 `MainWindow` 的公開方法玩完整場。

---

## 4. M2 模組介面

> 版本：1.1（2026-11-30）。M2 在 M1 介面上**只增不改**：不傳新參數時，行為與 M1 完全相同（M1 的測試必須全部繼續通過）。

### 4.1 `backend/config.py` 新欄位

`Settings` 新增：`ai="off"`（`"off"`／`"fake"`／`"claude"`）、`ai_model="claude-opus-5-5"`。`get_settings()` 讀環境變數 `FEYNRUTA_AI`（未設定時：有 `ANTHROPIC_API_KEY` 則 `"claude"`，否則 `"off"`）與 `FEYNRUTA_AI_MODEL`。

### 4.2 `backend/ai/`

```python
# backend/ai/client.py
TIMEOUTS: dict[str, float] = {"verify_repair": 15, "generate_fog": 30, "fib_bluff": 20}   # v9 移除 verify_bridge、judge_question；v11 新增 fib_bluff
MAX_ATTEMPTS = 3

class RetryableAIError(Exception): ...     # 逾時、連線錯誤、429、5xx
class FatalAIError(Exception): ...         # 其他 4xx、拒答、輸出格式錯誤
class AIUnavailable(Exception): ...        # AIRunner 放棄（交給備案）

class AIBackend(Protocol):
    async def call(self, kind: str, data: dict, timeout: float) -> dict: ...

class AIRunner:
    def __init__(self, backend: AIBackend, timeouts: dict[str, float] | None = None,
                 max_attempts: int = MAX_ATTEMPTS): ...
    async def run(self, kind: str, data: dict,
                  on_retry: Callable[[int], Awaitable[None]] | None = None) -> dict
```

`AIRunner.run` 規則：
1. 最多呼叫 `backend.call` `max_attempts` 次（含第一次）。
2. `RetryableAIError` → 若還有次數，先 `await on_retry(下一次的嘗試序號)`（2、3），再重試；`FatalAIError` → 立即拋 `AIUnavailable`，不重試。
3. 從第一次呼叫起算，總時間超過 `timeouts[kind]` → 拋 `AIUnavailable`（以 `asyncio.wait_for` 包住整個流程；傳給 `backend.call` 的 `timeout` 是剩餘秒數）。
4. 次數用完 → `AIUnavailable`。未知的 `kind` → `AIUnavailable`。

```python
# backend/ai/fake.py
class FakeAI:   # 符合 AIBackend；所有自動測試使用
    def __init__(self, responses: dict[str, dict | Callable[[dict], dict]] | None = None,
                 fail_times: int = 0, fatal: bool = False, delay: float = 0.0): ...
    calls: list[tuple[str, dict]]          # 每次呼叫的 (kind, data)
```

- 前 `fail_times` 次呼叫拋 `RetryableAIError`（`fatal=True` 時改拋 `FatalAIError`）；每次呼叫前 `await asyncio.sleep(delay)`。
- `responses` 有該 kind 時回傳其值（可呼叫者以 `data` 呼叫）；否則回傳預設輸出（見 §4.4 各 kind 的「預設」）。

```python
# backend/ai/claude.py
class ClaudeAI:  # 符合 AIBackend；以 Anthropic SDK 呼叫 Claude
    def __init__(self, client: anthropic.AsyncAnthropic, model: str = "claude-opus-5-5"): ...
# backend/ai/redact.py
def redact(text: str) -> str   # 手機號碼（09 開頭 10 碼，可含 - 或空白）、身分證字號（1 英文 + 1/2 + 8 數字）、email → 「［已遮蔽］」
```

### 4.3 `GameMachine` 新參數與方法（已移除，v9）

```python
@dataclass(frozen=True)
class AIRequest:
    request_id: str               # 場次內唯一，如 "ai1"
    kind: str                     # verify_bridge / verify_repair / judge_question / generate_fog
    data: dict

class GameMachine:
    def __init__(self, ..., judge: Literal["manual", "ai"] = "manual",
                 apprentices: Iterable[str] = (), appeals_per_game: int = 2): ...
    humans: list[str]             # members 扣掉 apprentices
    def take_ai_requests(self) -> list[AIRequest]           # 取出並清空待送的請求
    def on_ai_retry(self, request_id: str, attempt: int) -> list[Outbound]
    def on_ai_result(self, request_id: str, result: dict) -> list[Outbound]
    def on_ai_failed(self, request_id: str) -> list[Outbound]
```

`AI_STATUS` payload：`{request_id, kind, attempt, state}`，`state` 為 `working`／`retrying`／`fallback`，對象 all。

**判定模式 `judge="ai"`**（`judge="manual"` 時不產生任何 `AIRequest`，行為同 M1）：

| 時機 | 產生的請求 | `data` |
| --- | --- | --- |
| `start()` | 每個概念一個 `generate_fog` | `concept_id`、`answer_card`、`misconceptions:[{id, wrong, correct}]`、`stage:"novice"` |
| 石頭公開（EXPLAIN → QA） | `verify_bridge` | `concept_id`、`answer_card`、`stones:[{stone_id, kind, text, chain}]`（不含作者） |
| 每次 `ASK` | `judge_question` | `question_id`、`card`、`text`、`target_text` |
| REPAIR 全員送出且待修項目 ≥ 1 | `verify_repair` | `items:[{key, concept_id, point_id, chain, text, why_wrong, original, point_content}]` |

`answer_card` 格式同 `MARK_REQUEST`（`concept_id`、`points:[{point_id, name, content, source}]`、`acceptable`）。

各請求的結果格式（`on_ai_result` 的 `result`）與套用方式：

| kind | `result` | 套用 |
| --- | --- | --- |
| `verify_bridge` | `{"stones": [{stone_id, verdict, point_id, note, correction, confidence}]}` | 存為該概念的判定。`point_id` 不在答案卡 → 視為 `None`；`verdict` 不合法或 `confidence < 0.6` → `pending`；結果中缺少的石頭 → `pending` |
| `verify_repair` | `{"items": [{key, verdict, why_ok, too_similar}]}` | `verdict=ok` 且 `too_similar=false` → 修好（有 `why_wrong` 且 `why_ok` → `REPAIRED_WITH_WHY`，否則 `REPAIRED`）；其他 → 沒修好（`NONE`，無光點）；結果缺少的項目 → 依 M1（視為修好） |
| `judge_question` | `{"targeted": bool, "deep": bool}` | 揭曉計分時：`targeted=false` → 該題 0 光點；否則 `question_xp(card, answered, deep)`。揭曉前結果未到 → 依 M1（`deep_ok=None`） |
| `generate_fog` | `{"sentences": [{text, is_error, misconception}], "reason_choices": [3 個], "correct_choice": int}` | 3–4 句、恰 1 句 `is_error`、3 個選項且 `correct_choice` 在範圍內才採用（否則視同失敗）；採用後該概念所有真人拿到同一段 AI 迷霧（`FOG.sentences` 的 `sentence_id` 為 `ai1`、`ai2`…）；未採用則照 M1 用主題包迷霧 |

步驟推進（AI 模式）：
- DISCUSS 結束：`verify_bridge` 結果已到 → 直接揭曉（**跳過 MARK**，送 `REVEAL`，再進下一概念或 INTERLEAVE）；已失敗 → 進 MARK（對照模式，同 M1）；仍在等 → 進 `AI_PENDING`，送 `STEP {step:"AI_PENDING"}` 與 `AI_STATUS {state:"working", attempt:1}`。`AI_PENDING` 中結果到達 → 揭曉並推進；失敗 → 送 `AI_STATUS {state:"fallback"}`、進 MARK 並送 `MARK_REQUEST`。
- REPAIR 全員送出：待修項目為 0 → 直接 SUMMARY；否則進 `AI_PENDING`，等 `verify_repair`；結果到達或失敗（失敗時送 `AI_STATUS fallback` 並全部依 M1）→ SUMMARY。
- 任何 `on_ai_failed` 都送 `AI_STATUS {state:"fallback"}`（all）；`on_ai_retry` 送 `AI_STATUS {state:"retrying", attempt}`。
- 未知或已過期的 `request_id`（例如已被 `ADVANCE` 跳過）→ 回傳 `[]`，不改狀態。
- 場次暫停中收到 `on_ai_result`／`on_ai_failed`：回傳 `[]` 並保存，恢復時（`on_reconnect` 使 `paused=False`，或 `on_grace_expired` 恢復）再套用並推進。
- `AI_PENDING` 不允許任何玩家動作（`WRONG_STEP`），唯一例外是 `APPEAL`（§4.6）；建立者 `ADVANCE` 在 `AI_PENDING` 中 → 視同 AI 失敗（套用備案並推進）。
- `REVEAL` 的每句判定帶 AI 的 `note` 與 `correction`（AI 沒給 `correction` 時，✖／◐ 用答案卡該重點的 `content`）。

### 4.4 FakeAI 預設輸出

- `verify_bridge`：每顆非因果鏈石頭找答案卡中「與石頭文字共有字元最多」的重點，`verdict="ok"`、`confidence=0.9`；共有字元 < 2 → `irrelevant`；因果鏈句 → `ok`、`point_id=None`。
- `verify_repair`：全部 `ok`、`why_ok=true`、`too_similar=false`。
- `judge_question`：`{"targeted": true, "deep": card 屬於深層卡}`。
- `generate_fog`：取 `misconceptions[0]`：句子為答案卡前 2 條重點的 `content`（對句）＋ `wrong`（錯句，`misconception` 為該 id），`reason_choices` 為 `[correct, 另一條重點的 content, "其實沒有錯"]`，`correct_choice=0`。

### 4.5 AI 學徒補位（`apprentices`；已移除，v9）

- 學徒是 `members` 的一員（會分到重點、出現在 `teams`），但**不在 `actors`**、不收任何訊息（`GameMachine.recipients` 與 `Lobby.recipients` 都不含學徒）、不出現在 `final_xp`。
- 學徒的動作由狀態機自動完成：
  - 進入 EXPLAIN 時送出石頭：每條負責重點一顆（重點 `content`，超過 80 字截斷），加一句因果鏈；這些石頭自動標為 `(該重點, ok)`、因果鏈 `(None, ok)`（對照模式的自評）。
  - 石頭公開進入 QA 時：以「自選題」名額向對方隊**真人**的第一顆非因果鏈石頭提問（對方沒有真人石頭時才問學徒的；卡牌 `rephrase`，不使用必問）。
  - 有問題針對學徒的石頭時，學徒立即回答（`ANSWER_POSTED`）。
  - 不押注、不插旗、不做交錯與修復。
- 計分：學徒的石頭不計入任何人的亮度、光點與押注；某隊某重點的亮度只看**分給真人的重點**；`brightness_max` 的每座橋重點數＝分給該隊真人的重點數，`chain_slots`＝真人人數 × 概念數。插在學徒石頭上的旗照一般規則計分。
- 全部真人都放棄 → `SESSION_END {reason: "ABANDONED"}`（學徒不算）。

### 4.6 申訴 `APPEAL`（FR-JUDGE-4；已移除，v9）

- 任何步驟都可送（場次暫停除外）；`stone_id` 不存在 → `INVALID_MESSAGE`；該石頭所屬概念尚未揭曉 → `WRONG_STEP`；不是自己隊的石頭 → `NOT_YOUR_TURN`；同一人對同一石頭第二次 → `ALREADY_SUBMITTED`；每人每場第 3 次 → `APPEAL_LIMIT`。
- 回傳 `{appeal_id, correction, source}`：判定的重點的 `content` 與 `source`（判定沒有對應重點時兩者為 `None`）。申訴不改變分數（計分以揭曉時為準），只記錄於事件紀錄供教師複查。

### 4.7 大廳（`ai_fill`；已移除，v9）

- `Room` 新增 `ai_fill: bool`（來自 `CREATE_ROOM`）與 `apprentices: list[str]`（開始時填入）。
- `LOBBY_STATUS` 新增 `ai_fill_slots`：`ai_fill` 為真且兩隊都至少有 1 位真人時為 `missing`，否則 0。`can_start`：`missing == 0`，或 `ai_fill_slots == missing > 0`。
- `start_game`：缺額由學徒補上，名稱為 `AI學徒A`、`AI學徒B`（同隊第二位起加序號，如 `AI學徒A2`），加入 `teams`，並以 `apprentices` 傳給狀態機。不能補（`ai_fill` 為假或有一隊沒有真人）且有缺額 → `NOT_READY`。
- 註冊時帳號以 `AI學徒` 開頭 → `USERNAME_TAKEN`。

### 4.8 Hub（`backend/main.py`）

- `settings.ai == "claude"` → 以 `ClaudeAI` 建 `AIRunner`；`"fake"` → `FakeAI()`；`"off"` → 不建，所有場次 `judge="manual"`。`create_app(settings, ai_backend=None)` 可直接注入 `AIBackend`（測試用）。
- 每次 `dispatch` 後取出 `take_ai_requests()`，每個請求以 `asyncio.create_task` 執行 `AIRunner.run`（不阻塞事件迴圈）；`on_retry` → `on_ai_retry`；成功 → `on_ai_result`；`AIUnavailable` → `on_ai_failed`；結果都經 `dispatch` 送出。場次已結束或換了新的狀態機時丟棄結果。

### 4.9 Client：3D 揭曉（已移除，v9）

- 揭曉在遊戲畫面的 3D 場景中播放（§3.3），依 `REVEAL.order` 逐句把石頭放上兩座橋，✔ 綠、◐ 黃、✖ 紅、暫定灰、無關淡藍；被插旗的句子插著紅旗。Three.js 為本機的 `client/web/three.min.js`（r160，授權檔 `THREE_LICENSE.txt`），`qwebchannel.js` 由 Qt 內建的 `qrc:///qtwebchannel/qwebchannel.js` 提供。
- `GameState` 新增 `ai_status`（`AI_STATUS` 的 payload；進入非 `AI_PENDING` 的步驟時清為 `None`），遊戲畫面顯示「AI 判定中（第 n 次）」或「AI 暫時無法使用，改為對照模式」。

---

## 5. M3 模組介面

> 版本：1.2（2026-11-30）。M3 同樣**只增不改**：不傳新參數時行為與 M2 相同。範圍：速橋單人模式（FR-SOLO）、新手／過渡／熟練（FR-STAGE）、錯題本與間隔複習（FR-REVIEW）、歷史紀錄與學習歷程、獎章（FR-HIST）。AI 燈塔提示、AI 版學徒、更正卡朗讀不在本版（見 tasks.md）。

### 5.1 協定增修（protocol.md 同步）

| 項目 | 增修 |
| --- | --- |
| `CREATE_ROOM` | 新增 `mode`（`"group"` 預設／`"solo"`）、`probe: bool = false`。`solo` 時 `concept_ids` 必須恰 1 個（否則 `INVALID_MESSAGE`），`team_size`、`ai_fill` 忽略；`probe=true` 只允許在 `solo`，且建立者在該章節的階段必須是 `transition`（否則 `INVALID_MESSAGE`）。 |
| `ASSIGNMENT` | 新增 `bet_mode`（`"per_point"`／`"single"`）、`sampled`（抽查的重點 ID 串列；不公開時為 `null`）、`primer`（預習短文或 `null`）；`stage` 為本人的實際階段；熟練階段 `points[].name` 為 `null`。 |
| `BET` | `bet_mode="single"` 時 `bets` 必須恰為一筆 `{"point_id": "*", "level": 1–3}`（否則 `INVALID_MESSAGE`）。 |
| `FOG` | 過渡、熟練 `marked_sentence_id` 為 `null`；熟練 `reason_choices` 為 `[]`。 |
| `REVEAL`（本人部分） | 新增 `sampled`（本人的抽查重點，單一押注時才有，否則 `null`）。 |
| `LEARNING_UPDATE`（S→C，本人） | 場次結束並寫入資料庫後送出：`xp_awarded:[{reason, amount}]`、`new_badges:[{code, name, tier}]`、`lesson_added: int`、`stage_changes:[{pack_id, chapter_id, from, to}]`。 |
| REST | `GET /me/history`、`GET /me/profile`、`GET /me/review`、`GET /sessions/{id}/replay`（§5.6）；都需 `Authorization: Bearer`，否則 `401 UNAUTHORIZED`。 |

### 5.2 `GameMachine` 新參數（已移除，v9）

```python
GameMachine(..., mode: Literal["group", "solo"] = "group",
            stages: dict[str, str] | None = None,     # user -> "novice"/"transition"/"expert"；缺少者為 novice
            primers: Iterable[str] = (),               # 要在 ASSIGNMENT 附預習短文的 concept_id
            probe: bool = False)
def learning_report(self) -> dict[str, dict]      # 只含真人（§5.3）
def replay_data(self) -> dict                     # §5.6
```

**押注模式**：熟練階段的玩家（任何模式）與速橋模式的玩家用 `single`；其餘 `per_point`。`single` 時，系統在概念開始時從本人的負責重點中隨機抽 2 條（不足 2 條則全抽）為 `sampled`；新手與過渡在 `ASSIGNMENT` 公開 `sampled`，熟練不公開（揭曉時才在 `REVEAL` 告知）。校準：同一個押注對每條抽查重點各計一次 `calibration_points(level, success)`；`pre` 與 `post` 都計。用過燈塔的抽查重點不算成功（同 M1）。

**速橋（`mode="solo"`）**：`teams` 為 `{"A": [玩家], "B": [學徒]}`，學徒（§4.5）負責全部重點。差異：
- 問答：玩家**不需要**提問（可以不問）；學徒用必問（`card="must"`）與自選題（`rephrase`）各問玩家的一顆非因果鏈石頭（兩題可同一顆）；玩家回答完這 2 題即推進。玩家仍可向學徒提問（學徒會自動回答）。
- 插旗：對手（學徒）那面旗可以不插；學徒的石頭一律正確。
- `probe=True`：玩家以熟練條件遊玩（不顯示重點名稱、`single` 押注、不公開抽查、熟練迷霧），用於過渡 → 熟練的無提示探測。
- 亮度最大值只算玩家那座橋：`3 × 重點數 + 1`。

**階段效果**（game-rules §10）：

| 階段 | 重點名稱 | 迷霧講法 | 迷霧計分（每人每概念一次） |
| --- | --- | --- | --- |
| novice | 顯示 | 主題包 `stage="novice"` 段落（或 AI），標出錯句，3 選項 | 同 M1：選對原因 → 亮度 +1、光點 +2 |
| transition | 顯示 | 同新手段落但**不標出**（`marked_sentence_id=null`），仍給 3 選項 | `fog_sentence_id` 為錯句且（選對原因或 `fog_reason.text` 非空白）→ +1／+2；插在非錯句 → 亮度 −1、光點 −1；其他 0 |
| expert | 不顯示 | 主題包 `stage="expert"` 段落（0–2 句錯，沒有時用新手段落），不標出、無選項 | **以討論前（FLAG 步驟）的暗插計分**：插中錯句 → +1／+2；插在非錯句 → −1／−1；沒插且段落沒有錯句 → 光點 +1；其他 0 |

- 同一場不同階段的玩家拿不同的迷霧段落（段落池夠時）。AI 產生的迷霧只用於 novice 與 transition。
- 熟練玩家的 `USE_HINT` 照常可用（重點 ID 由 `ASSIGNMENT` 提供）。

### 5.3 `learning_report()`

每位真人一筆：

```python
{
  "mode": "group" | "solo", "probe": bool, "stars": int, "xp": int,
  "concepts": [{
     "concept_id", "chapter_id", "stage",
     "points": [{"point_id", "bet_pre": int|None, "bet_post": int|None, "sampled": bool,
                 "success": bool,           # 揭曉時講對且未用燈塔、沒有 ✖ 句
                 "hinted": bool, "wrong_text": str|None, "correction": str|None, "repaired": bool}],
     "chain_ok": bool}],
  "calibration": [int, ...],                # 每一次校準計分（依時間順序：每個概念先全部 pre、再全部 post，重點依負責順序）
  "flags": [bool, ...],                     # 每面計分的對手紅旗是否插中 ✖（依時間順序）
  "counts": {"points_first_ok", "chain_ok", "deep_questions", "flag_hits", "fog_hits_with_why", "repairs_ok"},
}
```

- `bet_pre`／`bet_post`：`per_point` 為該重點的押注；`single` 時只有 `sampled=True` 的重點填入那一個押注，其他為 `None`。
- `deep_questions`：本人提出、被回答、深層卡，且 AI 判定 `deep=true`（沒有 AI 判定時，深層卡被回答即算）。
- `fog_hits_with_why`：迷霧得分（亮度 +1）的次數。`repairs_ok`：修復後狀態為 `REPAIRED` 或 `REPAIRED_WITH_WHY` 的重點數。

### 5.4 `backend/learning/`（純函式，時間一律由參數傳入）

```python
# review.py
INTERVALS = [1, 3, 7, 14, 30]                    # 天
def next_mastery(level: int | None, success: bool, now: datetime) -> tuple[int, datetime]
    # 第一次（level None）：成功 → 0，失敗 → 0；之後成功 → min(level+1, 4)，失敗 → 0；next_due = now + INTERVALS[新 level] 天
def lesson_candidates(report: dict) -> list[dict]
    # bet_pre ≥ 2 且 success=False 的重點：{concept_id, point_id, quote: wrong_text, correction, bet_level: bet_pre}
def challenge(entry: dict, attempts: list[dict], success: bool, occurred_at: datetime) -> dict | None
    # 〔EAI 草案，取代原契約；data-model §2.1、SPEC-EXP-SYNC §2.6〕
    # entry：lesson_book 列（created_at、due_d1、due_d7、d1_end、d1_done、resolved_at）；d1_end 為 None 時視同 created_at + 7 天；due_d7 是本輪 D7 到期（舊語意）
    # attempts：該錯題已有的 lesson_attempts 列 [{round_no, window, success}]；窗口一律以 occurred_at 判定，不用 now
    # 回傳 None＝不寫嘗試、不發 XP：已結案；occurred_at < due_d1；D1 窗口內已有 (1,'d1') 或 d1_done；d1_end ≤ t < due_d7
    # 否則 {"attempt": {"round_no", "window", "success", "xp"}, "fields": {要更新的 lesson_book 快取}, "flipped": bool}：
    #   due_d1 ≤ t < d1_end 且沒有 (1,'d1') 且 d1_done = 0 → (1,'d1')；xp = 4 if success else 0；fields {d1_done: 1}
    #   t ≥ due_d7 → k = 1 + attempts 中 window='d7' 且 success=0 的筆數；(k,'d7')
    #     成功：xp 4、fields {resolved_at: t}、flipped True；失敗：xp 0、fields {due_d7: t + 7 天, d1_done: 1}（退版保護）
    # 呼叫端：attempt 以 tx.require 寫入（主鍵衝突 → Conflict → 重讀重做一次），fields 與 XP 同一交易
    # 呼叫者：探險合格結算事件、每日一橋的錯題題目，以及海上砲戰、吹牛大會（PM Q12 保留現行錯題挑戰行為）
    # 四者共用 lesson_attempts 主鍵，同一到期輪次只計一次，不重複發 XP；source = daily | expedition | naval | bluff

# stages.py
STAGES = ["novice", "transition", "expert"]
def next_stage(stage: str, recent: list[tuple[int, int]], probe_passed: bool) -> str
    # recent：該章節最近 3 個概念的 (負責重點數, 一次講對數)，新到舊；不足 3 筆 → 不變
    # rate = Σ講對 / Σ負責；rate < 0.5 → 降一級（最低 novice）；novice 且 rate ≥ 0.7 → transition；
    # transition 且 rate ≥ 0.7 且 probe_passed → expert；其他不變

# badges.py
BADGES: dict[str, dict]       # code -> {"name", "tiers": [銅, 銀, 金] 門檻 或 None}
def evaluate(stats: dict) -> dict[str, str]     # code -> 最高達成的 tier（"bronze"/"silver"/"gold"/"single"）
def progress(stats: dict) -> list[dict]         # 每枚 {code, name, tier|None, value, next|None}
```

獎章代碼與條件（game-rules §8）：

| code | 名稱 | `stats` 鍵 | 銅／銀／金 |
| --- | --- | --- | --- |
| `sharpshooter` | 準星 | `calibration`（串列，舊到新） | 最近 10／20／40 次平均 ≥ 1.5（次數不足不算；逐階判定，高階必須先達成低階） |
| `architect` | 閉卷建築師 | `points_first_ok` | 10／40／100 |
| `causal` | 因果大師 | `chain_ok` | 5／20／50 |
| `digger` | 深掘者 | `deep_questions` | 10／40／100 |
| `hawkeye` | 鷹眼 | `flag_hits` | 5／20／50 |
| `fog_hunter` | 迷霧獵人 | `fog_hits_with_why` | 5／20／50 |
| `flag_accuracy` | 插旗準確 | `flags`（串列，舊到新） | 最近 20 面插中率 ≥ 60%／70%／80%（不足 20 面不算） |
| `rebuilder` | 重建者 | `repairs_ok` | 3／10／25 |
| `guardian` | 長橋守護者 | `long_intervals`（間隔 ≥ 14 天的概念數） | 3／10／25 |
| `flipper` | 錯題翻轉 | `flips` | 1／5／15 |
| `author` | 出題人 | `approved_items`（M4 前恆為 0） | 1／5／15 |
| `all_lit` | 全島通明 | `three_star_sessions` | ≥ 1 → `single` |

`stats` 缺少的鍵視為 0 或空串列。

### 5.5 資料庫（`backend/store/db.py` 新增，皆 async）

資料表：`session_results(session_id, username, mode, report_json, stars, xp, ended_at)`、`session_replays(session_id, replay_json)`、`concept_results(username, session_id, pack_id, chapter_id, concept_id, assigned, first_ok, played_at)`、`concept_mastery(username, pack_id, concept_id, interval_level, next_due)`、`chapter_stage(username, pack_id, chapter_id, stage, probe_passed)`、`lesson_book(id, username, pack_id, concept_id, point_id, quote, correction, bet_level, created_at, due_d1, due_d7, d1_done, resolved_at)`、`user_badges(username, badge_code, tier, earned_at)`。時間以 ISO 8601 字串（UTC）存。

方法（名稱即用途）：`save_session_result`、`save_replay`、`replay(session_id) -> dict|None`、`session_members(session_id) -> dict[user, team]`、`history(username) -> list[dict]`、`reports(username) -> list[dict]`（舊到新）、`add_concept_result`、`recent_concept_results(username, pack_id, chapter_id, n=3)`、`get_mastery`／`set_mastery`、`mastery_list(username)`、`get_stage(username, pack_id, chapter_id) -> (stage, probe_passed)`（預設 `("novice", False)`）／`set_stage`、`add_lesson`、`open_lessons(username, pack_id, concept_id)`、`update_lesson(id, fields)`、`lessons(username)`、`badges(username) -> dict[code, tier]`、`set_badge(username, code, tier, earned_at)`、`xp_by_reason(username) -> dict[str, int]`。

### 5.6 `backend/learning/service.py` 與 REST

```python
async def record_session(db, pack, game, session_id: int, now: datetime) -> dict[str, dict]
    # 對每位真人：存 session_results、concept_results；更新 concept_mastery；處理錯題本再挑戰（challenge）並新增錯題；
    # 給複習光點（xp_ledger，reason "review"）；更新章節階段（probe 通過：probe 場且所有 sampled 都 success → probe_passed=True）；
    # 計算獎章並存新得到的；存 replay。回傳 user -> LEARNING_UPDATE payload。
async def history(db, user) -> list[dict]       # [{session_id, pack_id, mode, stars, xp, ended_at}]，新到舊
async def learner_model(db, user, now) -> dict
    # 探險報告讀不截斷的 stats（summary_version），較早的報告讀 answer_summary（SPEC-EXP-LEARN §5.1）。
    # 兩者都沒有時才讀 log，舊報告遭截斷的作答無法回補。吹牛大會讀 log，其餘模式讀 concepts[].points。
async def profile(db, user, now) -> dict        # {total_xp, xp_by_reason, calibration_curve:[{session_id, ended_at, average}],
                                                #  badges: progress(), stages:[{pack_id, chapter_id, stage, probe_passed}], due_reviews: int,
                                                #  learner_model: {concepts:[...], skills:[...]}（expedition.md §9.2）}
async def review(db, user, now) -> dict         # {lessons:[未解決的錯題，鍵 due 為 "waiting"/"d1"/"d7"], concepts_due:[{pack_id, concept_id, next_due}]}
async def replay(db, session_id, user) -> dict  # 非該場成員 → PermissionError；不存在 → KeyError
```

- 複習光點（xp_ledger 與 `LEARNING_UPDATE.xp_awarded` 的 reason 一律為 `"review"`）：再挑戰得到的光點；加上「概念到期複習」：玩家玩到 `next_due ≤ now` 的概念且本次該概念全部負責重點一次講對 → +4。
- `replay_data()` 格式：`{"teams", "concepts":[{"concept_id","title","bridges":{"A":[stone 含 author],"B":[...]},"verdicts":[REVEAL 的 verdicts],"questions":[{question_id,target_stone_id,card,text,answer}]}], "score": SCORE_REPORT 的全場欄位}`。`/sessions/{id}/replay` 回傳時移除**對手隊**石頭的 `author`（心理安全，game-rules §9）；學徒名稱照常顯示。
- REST 錯誤：replay 非成員 → `403 NOT_YOUR_TURN`；不存在 → `404 ROOM_NOT_FOUND`。
- Hub：`create_app(settings, ai_backend=None, clock=None)`，`clock()` 回傳目前 UTC 時間（測試可注入）。建立場次時依資料庫給 `stages`（每人取場次第一個概念所在章節的階段）與 `primers`（速橋且該玩家從未玩過該概念時）。場次結束後呼叫 `record_session` 並送 `LEARNING_UPDATE`。

### 5.7 Client

- 大廳有「速橋（單人）」與「學習歷程」入口。速橋設定選主題包與 1 個概念，可勾「無提示探測」。
- 學習歷程畫面（`screen == "learning"`）：分頁「歷史」（場次列表，點選後在 3D 場景重播兩座橋與判定）、「歷程」（校準曲線、光點來源、各章節階段）、「獎章」（12 枚與進度）、「複習」（錯題與到期概念，「再挑戰」直接建立該概念的速橋）。
- `GameState` 新增 `learning_update`（`LEARNING_UPDATE` payload）；`ValidationContext` 新增 `single_bet: bool`：為真時 `BET` 必須恰一筆 `point_id="*"`。
- 押注畫面：`single` 時只有一個押注選擇，並顯示抽查重點（若公開）；熟練時不顯示重點名稱；有 `primer` 時押注前先顯示預習短文。
- 迷霧畫面：過渡、熟練要自己點選句子（`fog_sentence_id`）；過渡另選原因或自己寫。
- 收到 `LEARNING_UPDATE` 時在結算畫面顯示新獎章、錯題本新增數與階段變化。

---

## 6. 規則 v8：多模式介面（取代前面章節中衝突的部分）

> 版本：2.0（2026-12-01）。規則見 [game-rules.md](game-rules.md) v8，協定見 [protocol.md](protocol.md) 3.0。**本節與 §2.7、§3、§4.3–4.7、§5 衝突時以本節為準**；v7 才有的步驟與訊息（`QA`、`REBET`、`FLAG`、`DISCUSS`、`INTERLEAVE`、`ASK`、`PLACE_FLAGS`、`INTERLEAVE_ANSWER`、`COMPARE`、`FOG`、`FLAGS_LOCKED`、`INTERLEAVE_ITEM`、過渡階段、無提示探測）全部移除。

### 6.1 `shared/protocol.py`

- `Step`：`BET`、`EXPLAIN`、`CHALLENGE`、`AI_PENDING`、`MARK`、`REPAIR`、`SUMMARY`、`HUNT`、`DAILY`。
- `Card`：`explain`、`why`、`example`；`DEEP_CARDS = {Card.WHY}`。
- 錯誤碼移除 `ALREADY_MOVED`，其餘不變。
- payload 模型（皆禁止多餘欄位）：
  - `CreateRoomPayload`：`mode: "bridge"|"solo"|"hunt"|"daily" = "bridge"`、`pack_id`、`concept_ids: list[str] = []`（0–3 個）、`team_size: 1–2 = 1`、`ai_fill = False`、`difficulty: "easy"|"normal"|"hard" = "normal"`。
  - `BetPayload`：`concept_id`、`bets:[{point_id, level 1–3}]`（1 筆以上）。
  - `UseHintPayload`：`concept_id`、`point_id`。
  - `ChallengePayload`：`concept_id`、`target_stone_id`、`card`、`text`（≥ 8 字）、`flag_stone_id: str | None = None`。
  - `AnswerPayload`：`question_id`、`text`（≥ 1 字）。
  - `RepairPayload`：`items:[{point_id: str|None, chain: bool = False, text, why_wrong: str|None}]`。
  - `HuntPayload`：`round: int ≥ 1`、`sentence_ids: list[str]`（0–2 個）、`reason: {choice: int|None, text: str|None} | None`。
  - `RecallPayload`：`item_id`、`text`（1–160 字）。
  - `RecallMarkPayload`：`item_id`、`verdict: "ok"|"partial"|"wrong"`。
  - `SubmitStonesPayload`、`ChatPayload`、`SelfMarkPayload`、`DisputePayload`、`AppealPayload`、`AuthPayload`、`JoinRoomPayload` 不變。
- `CLIENT_PAYLOADS`、`SERVER_TYPES` 依 protocol §5、§6 更新。

### 6.2 共同介面（三種狀態機都有）

`start()`、`handle(user, msg_type, payload) -> (dict, list[Outbound])`、`on_disconnect`、`on_reconnect`（送 `SESSION_SYNC`）、`on_grace_expired`、`snapshot_for(user)`、`recipients(outbound)`、`final_xp() -> dict[真人, int]`、`learning_report() -> dict[真人, dict]`、`replay_data() -> dict`、`take_ai_requests()`、`on_ai_retry`、`on_ai_result`、`on_ai_failed`；屬性 `mode`、`step`、`concept_id`、`members`、`humans`、`active`、`disconnected`、`paused`、`finished`、`creator`、`score_public`（結算後的全場欄位）。斷線、暫停、寬限逾時、`SESSION_PAUSED` 時拒絕動作、非成員 `NOT_YOUR_TURN`、`ADVANCE` 只限建立者（`NOT_CREATOR`）等規則同 §2.7。

### 6.3 築橋類：`backend/game/machine.py` 的 `GameMachine`（已移除，v9）

```python
GameMachine(pack, concept_ids: list[str],            # 恰 1 個概念
            teams: dict[str, list[str]], creator: str, rng=None, grace_sec=60, hints_per_game=2,
            judge="manual" | "ai", apprentices=(), appeals_per_game=2,
            mode="bridge" | "solo", stages: dict[str, str] | None = None,   # user -> "novice"/"expert"
            primers: Iterable[str] = ())
```

1. `start()`：`GAME_START`（all，含 `mode`）；每位真人 `ASSIGNMENT`（user）；`STEP {BET}`（all）。重點在同隊成員（含學徒）間輪流分配。`ASSIGNMENT`：`stage`、`bet_mode`（熟練為 `single`，否則 `per_point`）、`sampled`（`single` 時從本人負責重點隨機抽 2 條、不足全抽；只在 `single` 時存在，但**熟練不公開**，所以 `ASSIGNMENT.sampled` 一律為 `null`）、`primer`（概念在 `primers` 中時為短文，否則 `null`）、`points`（熟練 `name` 為 `null`）。
2. `BET`：`per_point` 必須恰好涵蓋本人全部負責重點，否則 `INVALID_MESSAGE`；`single` 必須恰一筆 `point_id="*"`，否則 `INVALID_MESSAGE`。重複 → `ALREADY_SUBMITTED`。全員送出 → `EXPLAIN`。
3. 進入 `EXPLAIN` 時，學徒自動送出石頭：每條負責重點一顆（重點 `content`，80 字截斷）＋因果鏈句，自動標為 `(重點, ok)`／`(None, ok)`。**速橋**的學徒另外把第 1 顆重點石頭換成主題包第 1 個迷思的 `wrong`，標為 `(該重點, wrong)`。
4. `SUBMIT_STONES`：同 §2.7（句數、字數、貼上、因果鏈索引 −1）。`USE_HINT` 只在 `EXPLAIN`（否則 `WRONG_STEP`），只能用在本人負責重點（否則 `INVALID_MESSAGE`），每人每場 `hints_per_game` 次、每重點 1 次（否則 `HINT_LIMIT`）；回傳 `{hint}`。全員送出 → 送 `STONES_REVEALED`（以 team 分送，本隊含作者）→ `STEP {CHALLENGE}`。
5. 進入 `CHALLENGE` 時，每位學徒自動挑戰：對對方隊**真人**的第一顆非因果鏈石頭（沒有時取任一非因果鏈石頭）提一題，`card="why"`，不插旗。AI 模式此時送 `verify_bridge`，`stones` **只含真人的石頭**（學徒的判定是固定的）。
6. `CHALLENGE`：目標必須是對方隊的石頭（否則 `NOT_YOUR_TURN`）；`flag_stone_id` 必須是對方隊的石頭或 `null`（否則 `INVALID_MESSAGE`）；每人一次（否則 `ALREADY_SUBMITTED`）。送 `QUESTION_POSTED`（all，不含紅旗）；回傳 `{question_id}`。問題目標是學徒的石頭時，學徒立即回答（`ANSWER_POSTED`）。AI 模式對真人的問題送 `judge_question`。`ANSWER`：問題必須針對本人隊（否則 `NOT_YOUR_TURN`），每題一次（否則 `ALREADY_SUBMITTED`）。`CHAT` 轉送 all。完成條件：所有在場真人都送出挑戰，且所有問題都有回答。
7. 挑戰結束：`judge="ai"` 且結果已到 → 直接揭曉；AI 已失敗或 `judge="manual"` → `MARK`（送 `STEP` 與 `MARK_REQUEST`）；仍在等 → `AI_PENDING`（`STEP`＋`AI_STATUS working`）。`MARK`：`SELF_MARK` 只能標本人石頭（否則 `NOT_YOUR_TURN`），`DISPUTE` 只能質疑對方石頭（否則 `NOT_YOUR_TURN`），全員自評 → 揭曉；被質疑的石頭為 `pending`。AI 規則（信心 < 0.6 → `pending`、缺少的石頭 → `pending`、過期請求忽略、暫停時保存）同 §4.3。
8. 揭曉：每位真人一則 `REVEAL`（`sampled` 為本人的抽查重點，`per_point` 時為 `null`）；計分（§6.4）。接著若有真人有待修項目 → `STEP {REPAIR}`（`actors` 只含有待修項目的真人）＋各自 `REPAIR_TODO`；否則直接結算。
9. `REPAIR`：不在 actors → `NOT_YOUR_TURN`；重複 → `ALREADY_SUBMITTED`。全部送出 → AI 模式且有項目時 `verify_repair`（`AI_PENDING`），否則依 M1 視為修好 → `SUMMARY`：`SCORE_REPORT`（all：`brightness`、`max`、`stars`；user：`xp`、`xp_items:[{reason, amount}]`），`finished=True`。
10. `APPEAL`：同 §4.6（揭曉後任何步驟，含 `SUMMARY`）。

### 6.4 築橋類計分（game-rules v8 §7.1、§7.2；已移除，v9）

- `success(user, point)`：本人寫了該重點的非貼上石頭且判定 `ok`、沒有該重點的 `wrong` 石頭、未對該重點用燈塔。
- 個人 `xp_items` 的 `reason`：`point_ok`（+3）、`point_hint_ok`（+2，用燈塔後講對）、`bet`（每個押注一筆：`calibration_points(level, success)`，可為負；`per_point` 每條負責重點一筆，`single` 每條抽查重點一筆）、`chain`（✔ +2、◐ +1）、`question`（被回答：+1；`why` 卡且 AI 判定 `deep=true` +2；AI 判定 `targeted=false` 0）、`flag`（`wrong` +2、`partial` 0、`ok`／`irrelevant` −1、`pending` 0）、`repair`（說出為什麼錯 +2、其他 +1）。`final_xp` 為加總，最低 0。學徒不計任何分數。
- 亮度：每隊每條**分給真人**的重點取最佳狀態（一次講對 3、用燈塔後講對 2、修復說出為什麼錯 2、其他修復 1）；每位真人因果鏈 ✔ +1。`max = 3 × 分給真人的重點數 + 真人人數`；`stars` 依 50／70／90%。
- `learning_report()`（每位真人）：

```python
{"mode": "bridge"|"solo", "stars", "xp",
 "concepts": [{"concept_id", "chapter_id", "stage",
               "points": [{"point_id", "bet": int|None, "sampled": bool, "success": bool, "hinted": bool,
                           "wrong_text": str|None, "correction": str|None, "repaired": bool}],
               "chain_ok": bool}],
 "calibration": [int, ...],     # 依負責重點順序，每個押注一筆（同 xp_items 的 bet）
 "flags": [bool, ...],          # 本人的紅旗是否插中 ✖（沒插或 pending 不列）
 "counts": {"points_first_ok", "chain_ok", "deep_questions", "flag_hits", "repairs_ok"}}
```

  `bet`：`per_point` 為該重點的押注；`single` 時抽查重點為那一個押注、其他 `None`。`deep_questions`：本人提出、被回答的 `why` 卡，且（沒有 AI 判定，或 AI 判定 `targeted` 且 `deep`）。
- `replay_data()`：同 §5.6（只有一個概念）。

### 6.5 抓冒牌句：`backend/game/hunt.py` 的 `HuntGame`（已移除，v10）

> v10：`backend/game/hunt.py`、`HuntGame`、`HuntPayload`、`Step.HUNT`、`HUNT_ROUND`／`HUNT_RESULT` 與 `CreateRoomPayload.difficulty` 都已刪除；舊的 `hunt` 學習紀錄仍可在學習歷程看到（重播走通用格式）。以下保留原設計供參考。

```python
HuntGame(pack, concept_ids: list[str], player: str, difficulty="easy"|"normal"|"hard", rng=None, grace_sec=60)
```

- 題源：所選概念的迷霧段落；`easy`／`normal` 用 `stage="novice"` 段落，`hard` 用 `stage="expert"` 段落（沒有時用新手段落）。以 `rng` 洗牌，最多 5 輪。
- `start()`：`GAME_START`（`mode="hunt"`）、`STEP {HUNT}`、第 1 輪 `HUNT_ROUND`（user）。`HUNT_ROUND`：`round`（從 1 起）、`total`、`concept_id`、`difficulty`、`sentences:[{sentence_id, text}]`、`marked_sentence_id`（只有 `easy` 為錯句 ID，否則 `null`）、`reason_choices`（`easy`、`normal` 為段落的 3 個選項；`hard` 為 `[]`）。
- `HUNT`：`round` 不是目前這一輪 → `WRONG_STEP`；`sentence_ids` 含不存在的句子 → `INVALID_MESSAGE`；`normal` 選超過 1 句 → `INVALID_MESSAGE`。計分（每輪）：
  - `easy`：`reason.choice == correct_choice` → +2、命中 1。
  - `normal`：選中錯句 +1；且（`reason.choice == correct_choice` 或 `reason.text` 非空白）再 +1、命中 1；選到非錯句 −1。
  - `hard`：每選中一句錯句 +2、命中 +1；每選到非錯句 −1；段落沒有錯句且沒選 +1。
- 回傳與 `HUNT_RESULT`（user）相同：`round`、`error_sentence_ids`、`corrections:[{sentence_id, correct}]`（錯句的正確說法，取自迷思的 `correct`）、`correct_choice`、`points`。接著送下一輪 `HUNT_ROUND`；最後一輪後 `STEP {SUMMARY}`、`SCORE_REPORT`（user：`xp`、`rounds`、`hits`）、`finished=True`。`xp` 為各輪加總，最低 0。
- `learning_report()`：`{"mode": "hunt", "stars": 0, "xp", "concepts": [], "calibration": [], "flags": [], "counts": {"fog_hits": hits}, "hunt": {"difficulty", "rounds", "hits"}}`。`replay_data()`：`{"rounds": [{round, concept_id, sentences(含 is_error), picked, points}]}`。

### 6.6 每日一橋：`backend/game/daily.py` 的 `DailyGame`

```python
DailyGame(pack, player: str, items: list[dict], judge="manual"|"ai", rng=None, grace_sec=60)
# items：[{item_id, kind: "lesson"|"concept"|"practice", concept_id, point_id, lesson_id: int|None}]
```

- `start()`：`GAME_START`（`mode="daily"`）、`STEP {DAILY}`、`DAILY_ITEMS`（user，每題 `prompt` 為「用 1–2 句講清楚「{重點名稱}」。」）。題目為 0 題時直接結算。
- `RECALL`：未知 `item_id` → `INVALID_MESSAGE`；同一題第二次 → `ALREADY_SUBMITTED`。`judge="ai"`：送 `verify_repair`（`items` 一筆：`key=item_id`、`concept_id`、`point_id`、`chain=false`、`text`、`why_wrong=null`、`original=null`、`point_content`），結果 `verdict` 為 `ok`／`partial` 直接採用，其他視為 `wrong`；AI 失敗 → 自動比對。`judge="manual"`：立即自動比對（v11.3，§12；原本的 `RECALL_CHECK` 自評已移除）。
- `RECALL_MARK`：v11.3 移除，送出 → `INVALID_MESSAGE`。
- 每題有結果時送 `RECALL_RESULT {item_id, verdict, correction（非 ok 時為重點 content，否則 null）, points}`；`ok` +2、`partial` +1、`wrong` 0。全部有結果 → `STEP {SUMMARY}`、`SCORE_REPORT`（user：`xp`、`grid`，依題目順序 🟩／🟨／🟥）。
- `learning_report()`：`{"mode": "daily", "stars": 0, "xp", "concepts": [], "calibration": [], "flags": [], "counts": {"recall_ok": n}, "daily": {"items": [{item_id, kind, concept_id, point_id, lesson_id, verdict}], "grid"}}`。

### 6.7 大廳與 Hub

- `Room` 新增 `difficulty`；`mode` 改為 `bridge`／`solo`／`hunt`／`daily`。`solo`、`hunt`、`daily` 在 `create_room` 時立即開始（容量 1；`solo` 另加學徒 `AI學徒B`）。`bridge`、`solo` 的 `concept_ids` 必須恰 1 個、`hunt` 1–3 個，否則 `INVALID_MESSAGE`；未知概念 → `INVALID_MESSAGE`。`JOIN_ROOM` 非 `bridge` 場次 → `TEAM_FULL`。`LOBBY_STATUS` 與 `list_rooms` 加 `mode`。
- Hub 建立狀態機：`bridge`／`solo` → `GameMachine`（`stages` 依資料庫；`primers`：速橋且玩家從未玩過該概念）；`hunt` → `HuntGame`；`daily` → `DailyGame`（`items` 由 `learning.service.daily_items` 產生）。AI 設定時 `judge="ai"`。

### 6.8 學習紀錄（`backend/learning/`）

- `stages.next_stage(stage, recent) -> str`（移除 `probe_passed` 參數）：不足 3 筆 → 不變（`transition` 視為 `novice`）；`rate < 0.5` → `novice`；`rate ≥ 0.7` → `expert`；其他不變。`STAGES = ["novice", "expert"]`。
- `review.lesson_candidates(report)`：`bet ≥ 2` 且 `success=False` 的重點（欄位 `bet_level` 取 `bet`）。`next_mastery`、`challenge` 不變。
- `service.daily_items(db, pack, user, now, rng) -> list[dict]`：依序取（最多 5 題）錯題本中該主題包到期（§5.4 `lesson_due` 為真）的錯題（`kind="lesson"`、`lesson_id`）→ 到期概念（`next_due ≤ now`，每個概念從其重點中以 `rng` 抽 1 條，`kind="concept"`）→ 不足 3 題時，從使用者玩過的該主題包概念（沒有則全部概念）隨機補 `kind="practice"`。`item_id` 依序為 `d1`、`d2`…。
- `service.record_session`：依 `report["mode"]`：
  - `bridge`／`solo`：同 §5.6（概念紀錄、間隔複習、錯題再挑戰與新增、複習加給、階段）。
  - `hunt`：只存結果與獎章。
  - `daily`：`lesson` 題以 `challenge(entry, verdict == "ok", now)` 處理；`concept` 題：到期且 `ok` → 複習加給 +4（reason `review`），並以 `next_mastery(level, verdict == "ok", now)` 更新；`practice` 題不影響排程。
- 獎章統計 `user_stats`：`calibration`、`flags`（築橋類串接）、各 `counts` 加總、`three_star_sessions`、`long_intervals`、`flips`、**`daily_days`**（`mode="daily"` 場次 `ended_at` 的不同日期數）。`BADGES`：`fog_hunter` 的鍵改為 `fog_hits`；`author`（出題人）改為 **`daily`（每日一橋，鍵 `daily_days`，3／10／30）**；其餘同 §5.4。
- `history()` 每筆含 `mode`；`profile()` 新增 `mode_counts: {mode: 場次數}`；`replay()` 對 `hunt`／`daily` 回傳其 `replay_data`（不需移除作者）。

### 6.9 Client（全 3D 網頁畫面架構，§3.3）

> **歷史紀錄**：本節是 v8 的增修。築橋類、抓冒牌句與 `RECALL_MARK`／`RECALL_CHECK` 已移除，目前的介面見 §3.1、§3.2。

Client 已改為全 3D 遊戲畫面：網路、狀態、合法性檢查在 Python（`MainWindow`、`GameState`、`validate`、`GameBridge`），`client/web/` 只繪圖與收集輸入。v8 的增修：

- `client/rules/validate.py`：步驟允許的動作：`BET`：`BET`；`EXPLAIN`：`SUBMIT_STONES`、`USE_HINT`；`CHALLENGE`：`CHALLENGE`、`ANSWER`、`CHAT`；`MARK`：`SELF_MARK`、`DISPUTE`、`CHAT`；`REPAIR`：`REPAIR`；`HUNT`：`HUNT`；`DAILY`：`RECALL`、`RECALL_MARK`；`SUMMARY`、`AI_PENDING`：無。`ValidationContext` 移除 `asked_own`、`must_asked_on_opponent`、`flags_moved`，新增 `challenged: bool`。檢查：`CHALLENGE`：已挑戰 → `ALREADY_SUBMITTED`；目標不是對方石頭 → `NOT_YOUR_TURN`；問題 < 8 字 → `INVALID_MESSAGE`；紅旗不是對方石頭 → `INVALID_MESSAGE`。`CHAT`：只在 `CHALLENGE`／`MARK`（否則 `WRONG_STEP`）。`BET`、`SUBMIT_STONES`、`USE_HINT` 同 §3.1、§5.7（`BET` 不再有 `stage`）。
- `GameState`：新增 `mode`（`GAME_START`）、`hunt_round`（`HUNT_ROUND`）、`hunt_results: dict[round, result]`（`HUNT_RESULT`）、`daily_items`（`DAILY_ITEMS`）、`daily_results: dict[item_id, result]`（`RECALL_RESULT`）、`recall_checks: dict[item_id, answer]`（`RECALL_CHECK`）、`challenged`（本人 `CHALLENGE` 成功後為真；換概念時重設）。移除 `fog`、`interleave_item`、`asked_own`、`must_asked`、`flags_moved`。`to_dict()` 的衍生值改為 `my_team`、`meta`、`hints_left`、`hinted_points`、`submitted_steps`、`challenged`，並含上述新欄位。
- `MainWindow.start_solo(payload)` 接受 `mode` 為 `solo`、`hunt`、`daily` 的 `CREATE_ROOM` payload（`GameBridge.solo(json)` 同）。`GameBridge.rules()` 回傳三種模式的規則卡（game-rules v8 §1）。
- 網頁：大廳加入「抓冒牌句」「每日一橋」的入口；遊戲畫面依 `mode` 顯示築橋類 5 步（押、講、挑戰、揭曉、修復、結算）、抓冒牌句（每輪句子、選句、原因、結果）、每日一橋（題目、作答、自評、方塊結果）；學習歷程顯示各模式名稱與新的 12 枚獎章。`?mock` 假伺服器依 v8 更新。

---

## 7. 真假大考驗（`fib`，規則 v8 §5.5）

> 版本：2.1（2026-12-02）。第二階段。不影響 §6 的其他模式。

### 7.1 `shared/protocol.py`

- `Step` 新增 `FIB_WRITE`、`FIB_VOTE`；`ErrorCode` 新增 `TOO_CLOSE`。
- `CreateRoomPayload.mode` 新增 `"fib"`；`team_size` 上限改為 3（`bridge` 仍只接受 1–2，超過 → `INVALID_MESSAGE`）。
- `FibWritePayload`：`round: int ≥ 1`、`text`（4–80 字）。`FibVotePayload`：`round: int ≥ 1`、`option_id: str`。
- `SERVER_TYPES` 新增 `FIB_ROUND`、`FIB_OPTIONS`、`FIB_RESULT`。

### 7.2 `backend/game/fib.py` 的 `FibGame`

```python
FibGame(pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str, rng=None, grace_sec=60, rounds=3)
too_close(fake: str, truth: str) -> bool        # 模組層級函式
```

- `too_close`：兩者先去掉所有空白與標點（Unicode 類別 P*、Z*、S*）；相同、或 fake 包含整個 truth、或 `difflib.SequenceMatcher(None, a, b).ratio() >= 0.8` → `True`。
- 題目：所選概念全部重點以 `rng` 洗牌後取前 `rounds` 條（不足全取）。`prompt` 為「關於「{重點名稱}」，哪一個說法是對的？」，正確答案為重點 `content`。
- `start()`：`GAME_START`（`mode="fib"`）、`STEP {FIB_WRITE}`、`FIB_ROUND`（all）。
- `FIB_WRITE`：只在 `FIB_WRITE`（否則 `WRONG_STEP`）；`round` 不是目前這一輪 → `WRONG_STEP`；同一輪第二次 → `ALREADY_SUBMITTED`；`too_close` → `TOO_CLOSE`（不算送出，可以重寫）。全部在場真人送出後：建立選項並進入 `FIB_VOTE`（`STEP`），每人一則 `FIB_OPTIONS`。
- 選項：每個不同的假說法（去掉前後空白後完全相同者合併）一個選項，加上正確答案一個選項；以 `rng` 洗牌；`option_id` 依序為 `o1`、`o2`…；`mine` 表示該選項含本人的說法。
- `FIB_VOTE`：只在 `FIB_VOTE`；`round` 不對 → `WRONG_STEP`；未知選項 → `INVALID_MESSAGE`；投自己寫的選項 → `INVALID_MESSAGE`；第二次 → `ALREADY_SUBMITTED`。全部在場真人投完：每人一則 `FIB_RESULT`；然後還有題目 → 下一輪（`STEP {FIB_WRITE}`、`FIB_ROUND`），否則 `STEP {SUMMARY}`、每人 `SCORE_REPORT {xp, rounds, truth_hits, fooled}`、`finished=True`。
- 計分（`xp_items`）：選中真的 `("fib_truth", 2)`；本人的說法每被一位**其他**玩家選中 `("fib_fool", 1)`。
- `FIB_RESULT.options[].votes` 為票數；不揭露作者與投票者。
- `ADVANCE`（建立者）：`FIB_WRITE` 中強制進入投票（沒寫的人該輪沒有選項）；`FIB_VOTE` 中強制公布（沒投的人該輪 0 分）。
- 斷線、暫停、寬限逾時同 §6.2；放棄的玩家不再被等待。
- 場上有至少兩位真人時，任一真人主動離開（`LEAVE_ROOM`）即結算。只計已公布的輪次，未完成的輪次不計分、不進重播。保留每位真人已取得的分數和學習紀錄，只有留場者收到結算和學習更新。只剩一位真人時離開則以 `ABANDONED` 結束，AI 船長不計入人數。
- `learning_report()`：`{"mode": "fib", "stars": 0, "xp", "concepts": [], "calibration": [], "flags": [], "lesson_checks", "counts": {"fog_hits": truth_hits, "fib_fooled": fooled}, "fib": {"rounds", "truth_hits", "fooled"}}`。`lesson_checks`（AC-SYNC-06d）：本人每一輪的投票 `{concept_id, point_id, success, ago_s}`，`success`＝押中真話；該輪除了真話之外沒有別人的說法可選（只剩真話）、或沒投票，不列。`replay_data()`：`{"mode": "fib", "rounds": [{round, point_id, prompt, correction, options(含 is_truth、votes)}]}`（不含作者與投票者）。

### 7.3 大廳、Hub、學習紀錄

- `fib` 場次：`capacity = team_size × 2`；可任選 A／B 隊加入；`missing = max(0, 2 − 人數)`；`can_start` 為人數 ≥ 2（不需滿員）；`ai_fill` 忽略、不補學徒。`concept_ids` 1–3 個，否則 `INVALID_MESSAGE`。
- Hub 以 `FibGame` 建立狀態機；學習紀錄 `record_session` 對 `fib` 只存結果與獎章（`fog_hits` 已計入迷霧獵人）。`history`、`profile.mode_counts`、`replay` 照 §6.8。

### 7.4 Client

- `validate`：`FIB_WRITE` 步驟允許 `FIB_WRITE`；`FIB_VOTE` 步驟允許 `FIB_VOTE`。
- `GameState` 新增 `fib_round`（`FIB_ROUND`）、`fib_options`（`FIB_OPTIONS`）、`fib_results: dict[round, result]`（`FIB_RESULT`）；`to_dict()` 包含這三者（`fib_results` 的鍵轉成字串）。
- 網頁：大廳加入「🎭 真假大考驗」入口（建立：主題包、1–3 個概念、人數上限 4／6）；場次大廳沿用；遊戲畫面依步驟顯示寫說法、投票、公布（真的選項、票數、你騙到幾人、正確說法）；結算顯示選中真的次數與騙到人數。`?mock&mode=fib` 可預覽。
- 規則卡加入真假大考驗（game-rules v8 §1）。

## 8. 海上砲戰（`naval`，[naval.md](naval.md)）

### 8.1 `backend/game/naval.py` 的 `NavalGame`

```python
NavalGame(pack, concept_ids: list[str], teams: dict[str, list[str]], creator: str, rng=None, grace_sec=60,
          clock=time.monotonic, duration=480.0)
```

- `concept_ids` 空清單＝主題包的全部概念。`teams` 的 A、B 各是一艘船；船長是各隊第一位成員；船的血量 = 10 × 對方人數。
- `start()`：每人一則 `SEA_START`。
- `tick()`：Hub 每 `tick_sec` 秒呼叫；處理作答逾時、時間到、射界內的裝填砲彈自動開火（naval.md §4）。狀態機不讀系統時間，只讀注入的 `clock()`。
- `remaining()`：剩餘秒數；`leaderboard()`：兩隊戰績（naval.md §6）；模組函式 `in_arc(x, z, heading, tx, tz)`：側舷射界與射程。
- 動作：`SEA_STEER`、`SEA_HELM`、`SEA_DRAW`、`SEA_ANSWER`、`SEA_CANCEL`（naval.md §5、§7）。
- 斷線不暫停（船長放開舵、作答中的題目作廢）；`on_reconnect` 重送 `SEA_START`（或 `SEA_END`）；`on_grace_expired`／`on_leave` 移除玩家；一隊沒人時另一隊以 `forfeit` 獲勝；沒人時 `finished=True` 且 `score_public=None`（不寫紀錄）。
- `learning_report()`：`{"mode": "naval", "stars": 0, "xp", "concepts"（信心 2–3 卻沒答對的題目）, "calibration", "flags": [], "lesson_checks", "counts": {"naval_damage", "naval_answers", "naval_wins"}, "naval": {team, winner, reason, won, score, damage, healed, self_damage, answers, correct, feedback}}`。`replay_data()`：`{"mode": "naval", "winner", "reason", "ships", "leaderboard", "events": [{kind, team, user, amount, volley?}]}`。
- `lesson_checks`（砲戰與吹牛大會，AC-SYNC-06d、PM Q12）：本人每一筆已判定的作答，依作答順序 `[{concept_id, point_id, success: bool, ago_s: float}]`。砲戰：只列本人有效、獨立的作答（W6-4，PM 2026-12-26）——`ok`（`success: true`）與 `wrong`（`false`）；`partial` 不是答錯也不是答對，不列；逾時、取消、斷線作廢的題目不列；`origin = ai` 的題目不列；本人在這一場已收到同一重點的更正（自己任一筆作答的結果，或逾時）之後，同重點的作答是看過答案的練習，不列（取消不送更正，不算看過）。隊友的結果只送隊友本人，不影響本人。`point_id` 是題目 key 的重點（同錯題本的對應）。`ago_s`＝作答到產生報告（對局結束）的秒數，以遊戲時鐘計；`record_report` 以 `now − ago_s` 作為作答時刻（`occurred_at`）判定窗口。**只給 `challenge()` 用**：不進 `concepts`，掌握度、錯題本、校準、雷達、XP 與現行相同；有這個欄位的報告，錯題再挑戰只看它（`concepts` 不再挑戰），沒有這個欄位的舊報告照舊。不含題目、答案或他人資料，不送給 Client、不進重播。
- 經驗值：`("naval", max(0, 傷害＋修船−炸膛))`；獲勝隊伍中沒離開的人另加 `("naval_win", 3)`。

### 8.2 大廳與 Hub

- `naval` 場次：`team_size` 1–3（預設 3），`capacity = 2 × team_size`；`JOIN_ROOM` 選隊、只能在 `LOBBY` 加入，該隊滿員 → `TEAM_FULL`；`missing` = 沒有人的船數；`can_start` 為兩艘船都有人。
- Hub：`START_GAME` 成功後為有 `tick()` 的狀態機建立背景工作（`tick_tasks`），每 `tick_sec`（預設 1 秒）在場次鎖內呼叫 `tick()` 並送出訊息；場次結束時停止，Server 關閉時取消。
- `SEA_STEER` 同 `EXP_MOVE`：不回覆；產生的 `SEA_SHIP` 不回傳給送出的人，其他訊息（自動開火的 `SEA_EVENT`、`SEA_CREW`、`SEA_END`）送給所有人。

### 8.3 Client

- `client/rules/validate.validate_naval(action, payload, sailing)`：見 naval.md §7。
- `MainWindow.naval`：最近一次的 `SEA_START`／`SEA_END`；收到 `SEA_START` 時切到 `naval` 畫面；`push_all()` 重送。所有 `SEA_*` 以事件 `{"kind": "naval", "type", "payload"}` 轉給網頁；動作的回覆以 `{"kind": "reply", "action", "ok", "payload"}` 轉給網頁。
- `GameBridge.seaSteer(x, z, heading)`：砲戰中才以 `ws.fire` 送出 `SEA_STEER`。
- 網頁：`screens/naval.js`（砲戰畫面）、`mock_naval.js`（瀏覽器預覽的假砲戰）；大廳的 ⚓ 砲戰海域與建立對話框（`lobby.js`）、兩艘船的等候室（`room.js`）、學習歷程的砲戰紀錄（`learning.js`）。

## 9. v10：繼續或新的一局、抓冒牌句移除、吹牛大會包裝、砲戰特效

### 9.1 抓冒牌句移除

- `shared/protocol.py`：`mode: Literal["expedition", "daily", "fib", "naval"]`；刪除 `Step.HUNT`、`HuntPayload`、`HuntReason`、Client 訊息 `HUNT`、Server 訊息 `HUNT_ROUND`／`HUNT_RESULT`、`CreateRoomPayload.difficulty`。
- `backend/game/lobby.py`：`SINGLE_MODES = {"daily"}`（建立後立即開始、容量 1）；`default_machine` 不再有 `hunt`。
- `backend/learning/service.py`：`replay()` 對 `daily` 回傳 `replay_data`；舊的 `hunt` 紀錄照通用格式。獎章「迷霧獵人」的 `fog_hits` 由吹牛大會（押中真的）累積，舊的抓冒牌句紀錄照算。
- Client：`validate.STEP_ACTIONS` 沒有 `HUNT`；`GameState` 刪除 `hunt_round`、`hunt_results`；`MainWindow.start_single` 只接受 `daily`。網頁刪除迷霧島、`huntDialog`、`huntPanel`、假 Server 的抓冒牌句。

### 9.2 島嶼探險：繼續或新的一局（expedition §10）

- `CreateRoomPayload.fresh: bool = False`、`JoinRoomPayload.fresh: bool = False`：只對 `expedition` 有效；`true` 時 Hub 在登島前呼叫 `db.reset_expedition_save(user, pack_id, port.fresh_carry(save))`：清掉遊戲進度、保留本人的已見歷程（SPEC-EXP-SYNC fresh 列；沒有歷程就等於刪除）。
- `Database.list_expedition_saves(username) -> list[{pack_id, state, updated_at}]`（新到舊）、`delete_expedition_save(username, pack_id)`。
- `GET /me/profile` 新增 `expedition_saves: [{pack_id, updated_at, lights, peak, bosses, cleared}]`。
- 網頁：出航與加入探險島的對話框依 `expedition_saves` 顯示「▶ 繼續上次進度／🆕 開新的一局」；新的一局先確認。
- 移動依視角：`APP.world.viewAzimuth()` 回傳相機相對於目標的方位角；探險畫面把 `W` `A` `S` `D` 的輸入向量依這個角度旋轉後再移動。

### 9.3 海盜酒館吹牛大會（`fib` 的包裝，game-rules §5.5）

- 協定、`FibGame`、計分都不變；只改畫面文字與場景。
- `models.js`：`FEYN.createTavern({sign, seed})`（木屋、招牌、骷髏旗、酒桶、燈籠柱；`userData.update(t)` 讓招牌搖晃、旗子飄動）、`FEYN.createBarrel(size, seed)`、`FEYN.createMug(size)`。
- `room.js`：`APP.buildTavernScene()` 回傳酒館、長桌、酒杯與酒桶的群組；`fib` 的等候室與遊戲畫面把它放在主群島後方。
- `game.js`：揭曉卡 `tav-truth`（金光）／`tav-busted`（黑煙）與落下的金幣；動畫延遲依 `revealAt[round]` 經過的時間平移，重畫時不重播；得分時在自己頭上爆金色火花、被拆穿時冒灰煙。
- `hud.js`：`ui.el` 的 `style` 支援 CSS 自訂屬性（`--d` 等，以 `setProperty` 設定）。

### 9.4 海上砲戰特效（naval §8）

- `client/web/js/naval_fx.js`：`APP.createNavalFx(scene)` 回傳 `{muzzle(at, dir, o), ball(from, to, o, onHit), impact(at, away, o), blast(at, o), repair(at), burn(at, intensity, dt), update(dt), clear(), dispose(), count()}`，粒子共用幾何與材質。
- `APP.world.shake(amp = 0.4, ms = 500)`：鏡頭震動（較小的震動不會蓋掉進行中的大震動）。
- `screens/naval.js`：`SEA_EVENT` 的 `shot` 先播開火與飛行，砲彈落地才更新血量與船的狀態；被打的是自己的船時呼叫 `world.shake` 並閃紅色暈影（`.naval-hurt`）。

## 10. v11：吹牛大會 AI 船長補位與酒館室內

規則見 [game-rules.md §5.5](game-rules.md)，協定見 [protocol.md](protocol.md)。

**Server**
- `CreateRoomPayload.ai_fill: bool = True`（只對 `fib` 有效）；`Room.ai_fill`。`fib` 的 `missing = max(0, (1 if ai_fill else 2) − 人數)`；`LOBBY_STATUS` 多 `ai_fill`、`ai_seats`（= 容量 − 人數，未勾選為 0）。
- `FibGame(pack, concept_ids, teams, creator, ai_seats=0, team_size=3, **kw)`：從 `BOT_NAMES` 挑沒被真人用掉的名字，放進人比較少、還沒滿的那一隊。`self.bots`（AI 船長）、`self.humans`（真人）；AI 船長在 `teams`／`members` 裡，但不在 `humans`：不收訊息、不得經驗值、沒有學習報告。
- `GAME_START`、`snapshot_for` 多 `bots`。
- 每輪 `_enter_write` 立刻用 `bluff_pool(concept, point, rng)` 幫 AI 船長寫好傳說，同時送出 AI 請求 `fib_bluff`（`meta.round`，`count` = AI 船長人數 + 2）。結果在同一輪押注開始前回來、且通過檢查才換掉備案；晚到或失敗都不顯示（`_fail`、`on_ai_retry` 回傳空串列）。
- 讓吹牛不容易被看穿（v11.1）：
  - `bluff_pool` 把重點改錯但句子說得通：同一句裡對比的兩邊整組對調（夏至…冬至…）；「條件」那段或「結果」那幾段只換一邊（每個分句只換一個相反詞，括號裡的補充跟著換；兩邊都換會變回真話，不用）；角度改成餘角、其他數字改大改小。改完和真話太像的去掉括號與最後的分句再試。
  - 和真話很像的（只差數字或方向）每輪最多一句，免得真話被一群雙胞胎圍住。
  - `alike(a, b)`：相似度 ≥ `ALIKE`（0.6）或字一樣只是順序不同，就算同一句；AI 船長的吹牛彼此不能 `alike`（兩句講同一件事，等於告訴大家這兩句都是假的）。
  - `disguise(text, truth, point)`：和重點用字的重疊、長度接近程度，減去「一定、永遠、所有……」這類一看就假的字眼；備案與 AI 多寫的句子都依這個分數挑（AI 自己排的順序也算一點）。
  - `_clean`：去掉「所以、因此……」這類接在前文的開頭；`match_style`：所有假說法（真人寫的也一樣）的句尾跟真話一致，標點不會洩漏哪一句是原文。
- `_enter_vote` 結尾 `_bots_vote()`：以 `BOT_TRUTH_RATE`（0.5）押真話，否則依權重押假的（偏向真人寫的）。
- `FIB_RESULT.options[].ai_authors`：只列 AI 作者；`SCORE_REPORT.ranking`：`[{name, bot, me, truth_hits, fooled, points}]`，只含本人與 AI 船長。

**AI**：`fib_bluff`（[ai.md §1](ai.md)），輸出 `BluffOut {bluffs: list[str]}`，逾時 20 秒、effort low，提示詞 `backend/ai/prompts/fib_bluff.md`。

**Client**
- `GameState.bots`（也在 `SESSION_SYNC` 同步）。`client/app.py` 建房時保留布林值的 `ai_fill`。
- `models.js`：`FEYN.createTavernInterior()` 回傳酒館室內的 Group，`userData.update(dt)` 燈火閃動、`userData.seat(team, i, n)` 回傳座位 `{x, z, ry}`、`userData.view` 是相機視角；`createAvatar({hat: "pirate"})` 三角帽與眼罩。
- `APP.TAVERN_AT`（室內放在高空的位置）、`APP.buildTavernScene()`、`APP.enterTavern(tavern, ms)`；`APP.buildAvatars(teams, cap, me, {tavern, bots, ghostLabel})`。
- `APP.world.setIndoor(on)`：進室內時調暗太陽、天光、輪廓光，離開時還原。
- `mock.js`：`lobbyStatus(..., aiFill)`、`startFib` 補 AI 船長、AI 船長的傳說與押注、`ai_authors`、`ranking`。

## 11. v11.2：講給村民聽不再自評

- 島嶼探險的 talk（村民、老學者、關主戰裡的講）由 AI 判定；沒有 AI（`judge="manual"`）或 AI 失敗時，Server 用 `judge_talk(text, answer_card, misconceptions) -> (verdict, reason)`（`backend/game/judge.py`；v11.3 起每日一橋共用）自動比對。依序：
  1. 太短 → `wrong`。
  2. 和某條迷思的相似度 ≥ 0.6 且比和重點更像（或包含迷思原句）→ `wrong`。
  3. 重點的方向詞（`fib.SWAPS`）講成相反詞的組數是奇數 → `wrong`；偶數表示整句反過來說，仍然是對的。
  4. 重點有數字、說法也有數字但都對不上 → `wrong`。
  5. `coverage = 0.6 × 重點內容關鍵字的涵蓋率 + 0.4 × 重點名稱的涵蓋率`（去掉常見虛字）：≥ 0.6 `ok`、≥ 0.35 `partial`，否則 `wrong`。
- `result.detail`：AI 判定為 `{"judge": "ai"}`；自動比對為 `{"judge": "auto", "feedback": 原因}`。
- 移除 `EXP_SELF_MARK`（協定、Server、`client/rules/validate.py`、`client/app.py`、web 畫面與假伺服器），也不再回傳或推送 `check`（答案卡）。
- 假伺服器 `judge=manual` 改為模擬自動比對。

## 12. v11.3：每日一橋不再自評

- `judge_talk` 從 `backend/game/expedition/judge.py` 移到 `backend/game/judge.py`，島嶼探險與每日一橋共用（測試：`backend/tests/test_judge.py`）。
- `DailyGame`：`RECALL` 在 `judge="manual"` 時立即呼叫 `_auto(item_id)`：以該題重點 `{name, content}` 與概念的迷思（`misconceptions[].wrong`）跑 `judge_talk`，回 `RECALL_RESULT`；`judge="ai"` 送 `verify_repair`，AI 失敗（`_ai_fallback`）也改用 `_auto`。步驟 `DAILY` 只允許 `RECALL`。
- `RECALL_RESULT` 新增 `judge`（`"ai"`／`"auto"`）；`auto` 另有 `feedback`（一句原因）。
- 移除 `RECALL_MARK`（協定 `RecallMarkPayload`、Server、`client/rules/validate.py`）與 `RECALL_CHECK`（Server 不再送；`GameState.recall_checks` 移除）。
- web `dailyPanel`：只有「📝 寫好了，送出」，沒有翻面答案卡與 🟩／🟨／🟥 自評按鈕；結果卡標出「🤖 AI 判定」或「🔎 自動比對：原因」。
- 假伺服器：`RECALL` 依字數模擬判定，`&judge=manual` 時結果標為自動比對。

## 13. v13：港口合併廣播與防濫用（deployment.md「資安與防濫用」、architecture.md §10）

### 13.1 `backend/config.py`

`Settings` 新增欄位，預設全部是 `0`（不限），測試直接建 `Settings()` 時不受限流影響：

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `ai_per_user_hour`、`ai_global_hour` | `int` | AI 呼叫額度（每位玩家、全站，每小時） |
| `login_per_min` | `int` | 每個來源 IP 每分鐘最多登入幾次 |
| `login_fail_per_user` | `int` | 每個帳號每 15 分鐘最多猜錯幾次 |
| `register_per_hour`、`register_global_hour` | `int` | 註冊上限（每 IP、全站，每小時） |
| `ws_msgs_per_sec` | `float` | 每條連線每秒平均最多幾則訊息（burst 為 2 倍） |
| `token_ttl_sec` | `float` | token 有效秒數 |
| `client_ip_header` | `str` | 反向代理覆寫的來源 IP 標頭；空字串表示用 TCP 對端位址 |
| `harbor_flush_sec` | `float` | 港口合併廣播間隔，預設 `0.1` |

`PRODUCTION_LIMITS`：`ai_per_user_hour=200`、`ai_global_hour=3000`、`login_per_min=30`、`login_fail_per_user=8`、`register_per_hour=10`、`register_global_hour=200`、`ws_msgs_per_sec=30`、`token_ttl_sec=604800`。`get_settings()` 以 `Settings(**PRODUCTION_LIMITS)` 起始，再用環境變數 `FEYNRUTA_<欄位名稱大寫>` 覆寫（含 `FEYNRUTA_CLIENT_IP_HEADER`、`FEYNRUTA_HARBOR_FLUSH_SEC`）。

### 13.2 `backend/security.py`

- `RateLimiter(rate: float, burst: float, clock=time.monotonic, max_keys=50_000)`：token bucket，每個 key 最多 `burst` 個額度，每秒補 `rate` 個。
  - `allow(key, cost=1.0) -> bool`：夠就扣掉並回 `True`。
  - `retry_after(key, cost=1.0) -> float`：還要等幾秒（不扣）。
  - `RateLimiter.per(count, window_sec) -> RateLimiter | None`：`window_sec` 秒內 `count` 次；`count == 0` 回 `None`（不限）。
  - key 超過 `max_keys` 時先丟掉已補滿的，仍太多就丟掉最舊的一半。
- `AIBudget(per_user_hour: int, global_hour: int, clock=...)`：`allow(user: str | None) -> bool`。先看個人額度（不足時不扣全站），再扣全站；`user=None` 只算全站；`0` 表示不限；`denied` 計數被拒次數。
- `client_ip(headers, peer: str | None, header: str) -> str`：`header` 非空且請求有這個標頭 → 取第一個值（最多 64 字元）；否則回 `peer`（沒有時 `"unknown"`）。不讀 `X-Forwarded-For`。

### 13.3 `backend/game/harbor.py`

- `Harbor.move(user, x, z, heading) -> bool`：更新位置並把船加入 `dirty`，不再回傳要送的訊息；沒有船或被節流（`MIN_INTERVAL`）回 `False`。
- `Harbor.flush() -> tuple[list[str], dict] | None`：取出 `dirty` 中仍在港口的船，回 `(港口所有人, BOAT_BATCH {boats: [...]})`；沒人動或港口少於 2 人回 `None`。每次呼叫都清空 `dirty`。
- `leave()` 會把該船從 `dirty` 移除。`FLUSH_SEC = 0.1`。

### 13.4 `backend/main.py`

- `Credentials.username`：`pattern=USERNAME_PATTERN`（`^[\w-]{3,20}$`）；`password` 8–`PASSWORD_MAX`（128）。`LoginBody` 的 `username ≤ 20`、`password ≤ 128`。
- HTTP middleware `_limit_body`：`Content-Length` 超過 `MAX_BODY_BYTES`（16 KB）或不是數字 → 413。
- `GET /healthz` → `{"ok": true}`。
- `register`：先扣 `register_ip`（key 為 `client_ip`）與 `register_all`，不足回 429 `RATE_LIMITED`。
- `login`：先扣 `login_ip`；帳號（`casefold()`）在 `login_fail` 已沒額度 → 429，不驗密碼；密碼錯誤時扣 `login_fail`。
- `Connection(ws, user, msgs_per_sec=0)`：`bucket`（`RateLimiter(rate, 2 * rate)`）與 `dropped`；`send_text(text)` 送已序列化的訊息。
- `Hub.handle`：以 `contextvars` 的 `_actor` 記下送出訊息的玩家（計時器、AI 回覆等背景工作設為 `None`）；超過 `bucket` 時 `dropped += 1`，有 `req_id` 回 `RATE_LIMITED`，沒有就丟掉。`ws_endpoint` 在 `dropped ≥ WS_DROP_LIMIT`（200）時以 1008 關閉。
- `Hub._after_dispatch`：`ai_budget.allow(_actor.get())` 為 `False` 時不建 AI task，直接 `on_ai_failed`（同 AI 關閉）。
- `Hub.broadcast(users, message)`：序列化一次，`asyncio.gather` 同時送出。
- 港口：`BOAT_MOVE` 被接受時啟動 `_harbor_flusher`（若沒在跑）。它每 `harbor_flush_sec` 呼叫 `Harbor.flush()` 並 `broadcast`，港口空了就結束；task 放在 `tick_tasks`，關閉時一起取消。
- WebSocket 收訊改成 `receive_text()` + `_decode(text)`：超過 `MAX_FRAME_BYTES` 或不是 JSON 拋 `ValueError`（認證後回 `INVALID_MESSAGE`，認證前斷線）。

### 13.5 Client

- `client/app.py`：`BOAT_BATCH` 原樣轉給頁面（`emit_event("boat", type="BOAT_BATCH", boats=[...])`）。
- `client/web/js/harbor.js` `onBoat`：`BOAT_BATCH` 逐艘當成 `BOAT_UPDATE` 處理，略過自己的船。
- `client/ui/common.py`：`RATE_LIMITED` →「操作太頻繁了，請稍等一下再試。」

## 14. 開島時以 AI 產生迷霧講法（`generate_fog`，expedition §12.1）

### 14.1 `backend/game/expedition/game.py`

- 常數：`FOG = "generate_fog"`、`AI_FOG_PER_CONCEPT = 1`、`AI_FOG_TEXT_MAX = 80`。
- `ExpeditionGame.__init__`：`judge == "ai"` 時，對 `world.zones` 的每個概念呼叫 `_request_fog(concept_id)`；請求在 Hub 處理建立場次的那則訊息時取出（`take_ai_requests()`），額度算在開島的玩家身上。
- `ai_fogs: dict[str, list[FogSegment]]`：AI 產生、通過檢查的段落（只在記憶體，不存檔）。
- `_request_fog(concept_id)`：概念沒有迷思卡時不請求。`data`：`concept_id`、`answer_card`（`concept_id`、`points:[{point_id, name, content, source}]`、`acceptable`）、`stage: "novice"`、`misconceptions:[{id, wrong, correct}]`（主題包段落還沒當過錯句的排前面）、`used`（主題包段落已當過錯句的迷思 id）。`meta = {"fog": concept_id}`。
- `_apply_fog(meta, result) -> list | None`：不合格回 `None`（視同失敗）。檢查：每句非空且 ≤ `AI_FOG_TEXT_MAX` 字、句子彼此不同、恰 1 句 `is_error` 且 `misconception` 是這個概念的迷思 id、`reason_choices` 恰 3 個非空、通過 `FogSegment` 的 schema（3–4 句、`correct_choice` 在範圍內）。合格時以 `fog_id = f"ai-{concept_id}-{n}"`、句子 id `s1`…加入 `ai_fogs`，回 `[]`（不送任何訊息）。
- `on_ai_retry`、`_fail`：`generate_fog` 的重試與失敗**不廣播 `AI_STATUS`**（不讓玩家等），失敗時只用主題包的段落。

### 14.2 `backend/game/expedition/questions.py`

- `make_question(..., ai_fogs: Sequence[FogSegment] = ())`：`qtype == "fog"` 時，段落清單是 `_interleave(ref 的 fog_ids, AI 段落的 fog_id)`（主題包、AI、主題包、AI……），以 `attempt` 輪流取。第一次遇到迷霧怪仍是主題包的段落，答錯重試時換成 AI 的新段落。
- `boss_round_question(..., ai_fogs=())` 轉給 `make_question`；合作關主戰（`coop.py`）傳入 `self.ai_fogs.get(cid, ())`。
- 海上砲戰不呼叫 AI，迷霧題只用主題包。

## 15. EAI 草案　P0 具體介面（先寫失敗測試）

依 PM 回覆，P0 只做 `solar_shadow` 的具體模組與薄介面。行為規則見 [SPEC-EXP-LAB](expedition-lab.md)（狀態機）與 [SPEC-EXP-SYNC](expedition-sync.md)（鍵、重送、延後結算）；交易見 [ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)。現有 §14 的 `generate_fog` 不改名。錯誤碼見 [通訊 §7](protocol.md)。

| 模組及介面 | 可觀察結果 |
| --- | --- |
| `backend/game/expedition/lab.py · project_shadow(height, altitude_deg) -> float` | 高度須正，角度範圍 (0, 90]。90° 回 0，超界拋 `ValueError`。判定用原值，呈現才四捨五入。 |
| `ExpeditionGame._on_exp_lab(user, pl) -> LabPlan` | 依 SPEC-EXP-SYNC §4.1 的順序驗證；失敗拋 `ProtocolError`（含選填 `detail`）。成功回 `LabPlan`，**呼叫後正式狀態不變**（AC-SYNC-00a）。組員推送逐一 `to_user`，不可用 ALL。 |
| `LabPlan {reply, writes(tx), apply(), outbound()}` | ADR-0001 §5.2。`apply` 只做指派、不拋例外；`outbound` 在 `apply` 之後才組裝。 |
| `ExpeditionGame.plan_settlement(lab, now) -> LabPlan` | 揭曉或全組關閉時一次結算全部已鎖首答（SPEC-EXP-SYNC §7.3），跳過已提前揭曉的 `attempt_id`；已結算時回空的 plan。 |
| `ExpeditionGame.plan_early_reveal(solo, now) -> LabPlan`、`plan_departed_release(lab, user, now) -> LabPlan` | 離組者個人提前揭曉（SPEC-EXP-LAB P30）只結算本人；收尾（P31）依 §2.5 的發布閘門推送暫緩的共享變化、補送位置，體力歸零時在離開實例的同一筆交易執行 `_knock_out`。皆以 `attempt_id` 與 `effect_id` 冪等。 |
| `ExpeditionGame.next_deadline() -> float \| None`、`on_timer(now) -> list[LabPlan \| Outbound]` | 預測窗口（含發布離組者暫緩的共享變化）、直接看正午、離組續做掛機上限、關主邀請、斷線寬限、交易重試的截止時間（SPEC-EXP-SYNC §8）；控制閒置與開放開始不設截止時間。用注入的 `clock`。 |
| `Hub.kick(user)`（探險房） | REST 重新登入踢掉舊連線後，比照斷線呼叫 `game.on_disconnect(user)` 並啟動寬限計時；WebSocket 直接取代舊連線時維持現行（SPEC-EXP-SYNC §6.2）。 |
| `Database.transaction()`（async context manager，`UnitOfWork`） | 緩衝語句，離開時一次 `BEGIN IMMEDIATE … COMMIT`；失敗拋 `StorageError`，guard 命中拋 `Duplicate`；區塊內不能讀（ADR-0001 §5.1）。既有公開方法簽名不變。 |
| 去重：`game.action_ledger` 與 `exp_lab_actions` | 鍵 `(session_id, username, action_id)`；雜湊為 JCS 正規化後 payload 的 SHA-256（SPEC-EXP-SYNC §4）。只記成功動作。 |
| `Player.extra`、`Player.save()`、`Player.load()` | 未知頂層鍵與 `eai_v1` 未知子鍵原樣寫回；`eai_v1.pending` 以 `"{session_id}:{island_seed}:{pack_revision}"` 為鍵（SPEC-EXP-SYNC §3）。 |
| `backend/learning/service.py · record_report` | 所有寫入合成單一交易，第一條為 `session_results` 的 guard，以 `visit_id` 去重（SPEC-EXP-SYNC §2.3）。錯題挑戰改用新 `challenge()`（§5.4）並寫 `lesson_attempts`（SPEC-EXP-SYNC §2.6）。 |
| 報告新欄位（探險） | **所有探險房**的新報告帶 `summary_version: 1` 與 `stats: {by_concept: {concept_id: {answered, ok, partial, wrong}}, by_qtype: {qtype: {…同上}}, ai_practice}`，不截斷，只彙總原六種題型、排除 `origin = ai`（SPEC-EXP-LEARN §5.1，一般房也藉此修正 #74）。**擴充房**另有 `kind: "report" \| "participation"`。`participation`：本趟有事件但沒有作答，XP 0、星 0、沒有 `concepts`，`record_report` 只寫 `session_results`（guard 照常），略過概念、間隔、錯題、XP 與獎章。舊報告沒有 `kind`，視為 `report` |
| `Hub(clock, sleep_until)` | 注入時鐘；`ExpeditionGame.clock` 用同一個。斷線寬限改以截止時間觸發，擴充房併入 `next_deadline()`（SPEC-EXP-SYNC §8）。測試用 `FakeClock.advance(s)` |
| `backend/learning/service.py · expedition_analysis(events, now) -> dict` | 純函式；契約與摘要欄位由 [SPEC-EXP-LEARN](expedition-learning.md) 定義，本表只保留名稱。 |
| `client/rules/validate.py · validate_expedition` 與 `GameBridge` | 保留現有入口；`EXP_ACTIONS` 白名單加入 `EXP_LAB`、`EXP_RALLY_SKIP`。新動作先做格式及在島檢查，狀態與權限以 Server 為準。佇列重送沿用原 `action_id`。 |

`expedition_analysis` 的摘要欄位（PR 72 原稿，SPEC-EXP-LEARN 定案後以該文件為準）：每筆帶 `schema_version: 1, concepts: [{pack_id, concept_id, first, supported, repair, transfer, d1, d7, sure_wrong, partial_count, by_level, by_modality, next_action}], cooperation`。比率物件為 `{numerator, denominator, rate}`，到期欄另有 `pending`，修正欄另有 `unattempted`。`by_level` 按 1–3 回題數、全對數及平均校準；`by_modality` 按操作、組句、自由說明回題數與答對數。`next_action` 帶原因、重點與可進入任務 ID，無候選可為 null。

**P1（不在 P0 實作）**

| 介面 | 啟用前置條件 |
| --- | --- |
| `backend/game/expedition/director.py · recommend(history, available, now, seed)` | 導演由 PM 排入 P1；P0 試玩資料顯示「下一步提示」需要個人化；SPEC-EXP-AI §3.4 的優先序有失敗測試 |
| `ExpeditionGame._on_exp_guide(user, pl)`、`EXP_GUIDE` | 完整學徒（PM A9）排入 P1；重連順序第 4 項（SPEC-EXP-SYNC §6.1）啟用 |
| `backend/ai · validate_exp_output(kind, data, candidates)` | `exp_dialogue` 滿足 [AI 契約 §8](ai.md) 的全部前置條件 |

## 16. EXT 草案　P1 的抽象層與啟用前置條件

依 PM 回覆（A1），登錄表、策略外掛、可替換儲存等「第二個案例再抽象」。P0 只有 §15 的具體實作；下表各項在條件成立前**不建立**，§15 的程式也不得預先依賴它們。

| 邊界 | P0 的替代 | 啟用前置條件 |
| --- | --- | --- |
| `load_packs(directory)` | **P0 保留**：既有回傳與 `PackError` 不變；版本 2 的 `activities` 正規化與驗證見 [SPEC-PACK](content-pack.md) | — |
| 活動登錄表 `resolve(model, model_version)`、`step(state, action, parameters)` | `lab.py` 直接實作 `solar_shadow`；`_on_exp_lab` 不經登錄表 | 第二種活動模型（EXT-08）有已審核內容與失敗測試；兩個模型的共同介面經技術主管複審 |
| 策略外掛 `select_strategy(intent, candidates, history, seed)` | 規則寫死於 SPEC-EXP-LAB | 至少兩種已核可策略，且 P0 試玩資料足以比較 |
| `assign_roles(mode, members, controls)` | P0 只有一個可讓出的控制權 `sun` | PM 依 P0 試玩結果核可第二個公開控制項或角色分工 |
| 可替換儲存 `commit_action(key, expected_revision, changes)` | 由 `Database.transaction()` 與 `LabPlan` 取代（ADR-0001） | 決定換 Supabase 且已排程；ADR-0001 階段 2 完成；CI 有 PostgreSQL 容器測試 |
| `try_enqueue(request)` | Hub 以 `ai_concurrency`、`ai_queue_max`、`ai_room_pending_max` 准入與取消（SPEC-EXP-SYNC §10） | 第一個 P1 LLM kind（`exp_dialogue`）啟用，需要去重或合併相同請求 |
| 呈現器掛載與跨版本協商 | P0 Client 只有日影盤與證據卡，版本旗標 `exp_ai_v1` | 新模型需要不同的必要操作時，另開能力旗標（不得沿用 `exp_ai_v1`） |
