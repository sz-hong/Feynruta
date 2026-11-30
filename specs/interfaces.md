# 規格：模組介面（M0／M1／M2）

> 規格編號：SPEC-IFACE · 版本：1.1（2026-11-30，新增 §4 M2）· 狀態：**已核可**
> 本文件定義 M0／M1 各模組的 Python 介面，**測試與實作都以本文件為準**（TDD：測試依本文件與驗收條件撰寫）。
> 協定細節見 [protocol.md](protocol.md)，規則見 [game-rules.md](game-rules.md)，需求見 [requirements.md](requirements.md)。

所有程式從 repo 根目錄執行：`uvicorn backend.main:app`、`python -m client.main`、`pytest`。

## 1. `shared/protocol.py`（已實作）

- `parse_client_message(raw: dict) -> ClientMessage`：驗證外層與 payload；失敗拋 `ProtocolError(ErrorCode.INVALID_MESSAGE)`。`ClientMessage.payload` 為對應的 pydantic 模型。
- `client_message(type, payload=None, req_id=None) -> dict`、`server_message(type, payload=None, req_id=None) -> dict`、`result(req_id, payload)`、`error(req_id, code, message)`。
- 列舉：`ErrorCode`、`Step`、`Verdict`、`Card`；常數 `MAX_STONE_CHARS=80`、`MAX_CODE_CHARS=2000`、`MAX_CHAT_CHARS=200`、`MIN_QUESTION_CHARS=8`。
- `ProtocolError(code, message)`：大廳與狀態機拒絕動作時拋出。

## 2. Server

### 2.1 `backend/config.py`

`Settings`（dataclass）欄位與預設值：`db_path="feynruta.db"`、`packs_dir="content/packs"`、`auth_timeout_sec=5`、`grace_sec=60`、`discuss_sec=60`、`hints_per_game=2`、`appeals_per_game=2`。`get_settings() -> Settings`（可用環境變數 `FEYNRUTA_DB_PATH`、`FEYNRUTA_PACKS_DIR` 覆寫）。

### 2.2 `backend/auth/passwords.py`

- `hash_password(password: str) -> str`：PBKDF2-SHA256（標準庫），含隨機 salt；回傳字串不得包含明文。
- `verify_password(password: str, hashed: str) -> bool`。

### 2.3 `backend/auth/tokens.py`

`TokenStore`：
- `issue(username) -> tuple[str, str | None]`：發新 token；若該使用者已有 token，舊 token 失效並一併回傳（供踢除舊連線）。
- `user_for(token) -> str | None`。
- `revoke(username) -> None`：使該使用者的 token 失效（不存在時不報錯）。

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


### 2.7 `backend/game/machine.py`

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
@dataclass
class ValidationContext:
    me: str
    my_team: str                       # "A" / "B"
    step: str | None                   # Step 值
    actors: list[str]
    paused: bool = False
    connected: bool = True
    assigned_points: list[str] = ()    # 本概念自己的負責重點 ID
    point_count: int = 0               # 本概念重點總數
    submitted_steps: set[str] = ()     # 本概念已送出過的步驟
    hints_left: int = 2
    hinted_points: set[str] = ()
    stone_teams: dict[str, str] = ()   # stone_id -> team
    asked_own: bool = False            # 本概念是否已問過自選題
    must_asked_on_opponent: bool = False
    flags_moved: bool = False

def validate(action: str, payload: dict, ctx: ValidationContext) -> str | None
```

回傳 `None` 表示合法，否則回傳 `ErrorCode` 的值（字串）。檢查依 client-ui §3，錯誤碼對應：
- 連線中斷、暫停 → `SESSION_PAUSED`；步驟不允許 → `WRONG_STEP`；自己不在 actors → `NOT_YOUR_TURN`。
- `BET`：未涵蓋所有負責重點或 level 不在 1–3 → `INVALID_MESSAGE`。
- `SUBMIT_STONES`：句數 < 2 或 > max(5, point_count + 1) → `TOO_MANY_STONES`；任一 text 石頭 > 80 字或 code／math > 2,000 → `STONE_TOO_LONG`；因果鏈句空白 → `INVALID_MESSAGE`；EXPLAIN 已送出 → `ALREADY_SUBMITTED`。
- `USE_HINT`：`hints_left` ≤ 0 或重點已用過 → `HINT_LIMIT`；不是自己的負責重點或預測關鍵詞空白 → `INVALID_MESSAGE`。
- `ASK`：目標石頭屬於自己隊或不存在 → `NOT_YOUR_TURN`；問題 < 8 字 → `INVALID_MESSAGE`；`card != must` 且 `asked_own` → `ALREADY_SUBMITTED`；`card == must` 且 `must_asked_on_opponent` → `ALREADY_SUBMITTED`。
- `PLACE_FLAGS`：`opponent_stone_id` 不是對方石頭 → `INVALID_MESSAGE`；`final=True` 且 `flags_moved` → `ALREADY_MOVED`。
- `CHAT`：不在 DISCUSS → `WRONG_STEP`；空白或 > 200 字 → `INVALID_MESSAGE`。

步驟允許的動作：BET／REBET：`BET`；EXPLAIN：`SUBMIT_STONES`、`USE_HINT`；QA：`ASK`、`ANSWER`、`USE_HINT`；FLAG：`PLACE_FLAGS`；DISCUSS：`PLACE_FLAGS`、`CHAT`；MARK：`SELF_MARK`、`DISPUTE`；INTERLEAVE：`INTERLEAVE_ANSWER`；REPAIR：`REPAIR`；SUMMARY：`COMPARE`。

### 3.2 `client/state/game_state.py`（純 Python，不依賴 Qt）

`GameState`：`apply(msg: dict) -> set[str]`，依 Server 訊息更新狀態，回傳本次變動的欄位名稱集合。欄位：

| 欄位 | 由哪些訊息更新 |
| --- | --- |
| `user` | `RESULT`（AUTH 的回應含 `user`）可由呼叫端設定 |
| `lobby` | `LOBBY_STATUS` |
| `concepts`、`teams` | `GAME_START` |
| `assignment` | `ASSIGNMENT`（以 concept_id 為鍵） |
| `step`、`concept_id`、`actors` | `STEP` |
| `bridges` | `STONES_REVEALED`（`{"A": [...], "B": [...]}`） |
| `questions` | `QUESTION_POSTED`、`ANSWER_POSTED`（以 question_id 為鍵，回答存到 `answer`） |
| `fog` | `FOG` |
| `chat` | `CHAT`（串列） |
| `answer_card` | `MARK_REQUEST` |
| `reveal` | `REVEAL` |
| `interleave_item` | `INTERLEAVE_ITEM` |
| `repair_todo` | `REPAIR_TODO` |
| `score` | `SCORE_REPORT`（同一場的多則合併） |
| `paused` | `SESSION_PAUSED` → True；`SESSION_RESUMED` → False |
| `ended` | `SESSION_END`（存 reason） |
| `kicked` | `KICKED` → True |
| 全部 | `SESSION_SYNC`：以 payload 中的同名欄位整批覆寫 |

切換到新的 `concept_id` 時，清空 `bridges`、`questions`、`fog`、`answer_card`、`reveal`。
`to_validation_context() -> ValidationContext`：由目前狀態產生合法性檢查所需的內容。

### 3.3 `client/net/ws.py`、`client/ui/*`

Qt 層（`QWebSocket`、畫面）以 `GameState` 與 `validate` 為核心，自動測試以 pytest-qt 做冒煙測試（啟動主視窗、登入畫面存在、錯誤碼顯示白話訊息）。

---

## 4. M2 模組介面

> 版本：1.1（2026-11-30）。M2 在 M1 介面上**只增不改**：不傳新參數時，行為與 M1 完全相同（M1 的測試必須全部繼續通過）。

### 4.1 `backend/config.py` 新欄位

`Settings` 新增：`ai="off"`（`"off"`／`"fake"`／`"claude"`）、`ai_model="claude-opus-5-5"`。`get_settings()` 讀環境變數 `FEYNRUTA_AI`（未設定時：有 `ANTHROPIC_API_KEY` 則 `"claude"`，否則 `"off"`）與 `FEYNRUTA_AI_MODEL`。

### 4.2 `backend/ai/`

```python
# backend/ai/client.py
TIMEOUTS: dict[str, float] = {"verify_bridge": 15, "verify_repair": 15, "judge_question": 10, "generate_fog": 30}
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

### 4.3 `GameMachine` 新參數與方法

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

### 4.5 AI 學徒補位（`apprentices`）

- 學徒是 `members` 的一員（會分到重點、出現在 `teams`），但**不在 `actors`**、不收任何訊息（`GameMachine.recipients` 與 `Lobby.recipients` 都不含學徒）、不出現在 `final_xp`。
- 學徒的動作由狀態機自動完成：
  - 進入 EXPLAIN 時送出石頭：每條負責重點一顆（重點 `content`，超過 80 字截斷），加一句因果鏈；這些石頭自動標為 `(該重點, ok)`、因果鏈 `(None, ok)`（對照模式的自評）。
  - 石頭公開進入 QA 時：以「自選題」名額向對方隊**真人**的第一顆非因果鏈石頭提問（對方沒有真人石頭時才問學徒的；卡牌 `rephrase`，不使用必問）。
  - 有問題針對學徒的石頭時，學徒立即回答（`ANSWER_POSTED`）。
  - 不押注、不插旗、不做交錯與修復。
- 計分：學徒的石頭不計入任何人的亮度、光點與押注；某隊某重點的亮度只看**分給真人的重點**；`brightness_max` 的每座橋重點數＝分給該隊真人的重點數，`chain_slots`＝真人人數 × 概念數。插在學徒石頭上的旗照一般規則計分。
- 全部真人都放棄 → `SESSION_END {reason: "ABANDONED"}`（學徒不算）。

### 4.6 申訴 `APPEAL`（FR-JUDGE-4，兩種模式皆可用）

- 任何步驟都可送（場次暫停除外）；`stone_id` 不存在 → `INVALID_MESSAGE`；該石頭所屬概念尚未揭曉 → `WRONG_STEP`；不是自己隊的石頭 → `NOT_YOUR_TURN`；同一人對同一石頭第二次 → `ALREADY_SUBMITTED`；每人每場第 3 次 → `APPEAL_LIMIT`。
- 回傳 `{appeal_id, correction, source}`：判定的重點的 `content` 與 `source`（判定沒有對應重點時兩者為 `None`）。申訴不改變分數（計分以揭曉時為準），只記錄於事件紀錄供教師複查。

### 4.7 大廳（`ai_fill`）

- `Room` 新增 `ai_fill: bool`（來自 `CREATE_ROOM`）與 `apprentices: list[str]`（開始時填入）。
- `LOBBY_STATUS` 新增 `ai_fill_slots`：`ai_fill` 為真且兩隊都至少有 1 位真人時為 `missing`，否則 0。`can_start`：`missing == 0`，或 `ai_fill_slots == missing > 0`。
- `start_game`：缺額由學徒補上，名稱為 `AI學徒A`、`AI學徒B`（同隊第二位起加序號，如 `AI學徒A2`），加入 `teams`，並以 `apprentices` 傳給狀態機。不能補（`ai_fill` 為假或有一隊沒有真人）且有缺額 → `NOT_READY`。
- 註冊時帳號以 `AI學徒` 開頭 → `USERNAME_TAKEN`。

### 4.8 Hub（`backend/main.py`）

- `settings.ai == "claude"` → 以 `ClaudeAI` 建 `AIRunner`；`"fake"` → `FakeAI()`；`"off"` → 不建，所有場次 `judge="manual"`。`create_app(settings, ai_backend=None)` 可直接注入 `AIBackend`（測試用）。
- 每次 `dispatch` 後取出 `take_ai_requests()`，每個請求以 `asyncio.create_task` 執行 `AIRunner.run`（不阻塞事件迴圈）；`on_retry` → `on_ai_retry`；成功 → `on_ai_result`；`AIUnavailable` → `on_ai_failed`；結果都經 `dispatch` 送出。場次已結束或換了新的狀態機時丟棄結果。

### 4.9 Client：3D 揭曉

- `client/web/reveal.html`＋`client/web/three.min.js`（Three.js r160 的本機檔案，以一般 `<script>` 載入，避免 `file://` 下 ES module 的跨來源限制；授權檔 `THREE_LICENSE.txt`），不連網；`qwebchannel.js` 由 Qt 內建的 `qrc:///qtwebchannel/qwebchannel.js` 提供。頁面提供全域函式 `showReveal(data)`，`data` 為 `REVEAL` payload；依 `order` 逐句把石頭放上兩座橋，✔ 綠、◐ 黃、✖ 紅、暫定灰、無關淡藍。
- `client/ui/reveal3d.py`：`Reveal3DView(QWidget)`，內含 `QWebEngineView` 與 `QWebChannel`（物件名 `bridge`，提供 `revealData` 屬性與 `revealChanged` signal）；`show_reveal(payload: dict)`。QtWebEngine 無法載入時 `Reveal3DView.available` 為 `False`，GameView 改用 2D。
- GameView 揭曉區有「3D／2D」切換按鈕（`objectName="toggle3d"`），預設 3D（可用時）。
- `GameState` 新增 `ai_status`（`AI_STATUS` 的 payload；進入非 `AI_PENDING` 的步驟時清為 `None`），工作台顯示「AI 判定中（第 n 次）」或「AI 暫時無法使用，改為對照模式」。
