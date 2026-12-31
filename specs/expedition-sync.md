# 島嶼探險實驗的同步、鍵與重送契約

> SPEC-EXP-SYNC · 0.2 草案 · 2026-12-14 · PR 72 審查 B1、B2、B4、B10 與 C 的協定、資料部分 · 尚未實作
>
> [交易 ADR-0001](../docs/adr/0001-expedition-unit-of-work.md) · [實驗狀態機 SPEC-EXP-LAB](expedition-lab.md) · [通訊](protocol.md) · [介面 §15](interfaces.md) · [架構 §6](architecture.md) · [資料模型 §4](data-model.md) · [學習事件](learning-events.md) · [AI 契約](ai.md) · [部署](deployment.md)

## 0. 範圍與用語

- 只適用 P0：一位村民、一個日影盤（`solar_shadow`），一組實驗 1–4 人（PM 第二輪），房間版本 `exp_ai = 1`（下稱**擴充房**）。一般房（`exp_ai = 0`）只受下列幾項影響，其餘不變：§2.3 每趟報告去重（所有模式）、§2.4 遷移、§3.2「未知欄位保留」、§6.2 被踢下線（所有探險房）、§10 AI 任務上限與取消（所有模式；`AI_STATUS` 只送本人僅限擴充房）。
- **組**＝一個 `lab_id`。**名單**＝`start` 時凍結的成員。**組階段** `lab.phase`：`forming → predict → operate → revealed → closed`。**個人階段** `private.stage`：`idle | predicting | locked | observing | evidence | variant | done | retry_later`。兩者的轉移表由 SPEC-EXP-LAB 定義，本文件只規定伺服器怎麼保存、去重、排序與通知。
- **控制項**：P0 只有 `sun`。`lab.controls = {sun: {holder, value_id, rev, idle_since}}`。
- **首答鎖**＝本人對一題的第一次正式預測，持久保存（§3）。**控制鎖**＝誰握著 `sun`，只在記憶體（§3.3）。
- 交易一律經 `Database.transaction()`，流程見 ADR-0001 §5。下文「單一交易」都指同一筆 UoW。

## 1. 鍵表（B2）

| 鍵 | 產生者與時機 | 格式 | 唯一範圍 | 持久化位置 | 保留期 |
| --- | --- | --- | --- | --- | --- |
| `visit_id` | Server。`ExpeditionGame.add_player` 讓新玩家登島時核發；寬限內重連沿用（`game.py:220-222` 已在島上時不重建）；主動離開或寬限期滿即結束。非探險模式的每場報告用 `s{session_id}` | `v_` + 32 位小寫十六進位（uuid4）；測試注入 `id_factory` | 全域 | 記憶體 `Player.visit_id`（不進存檔）；`session_results.visit_id`；`expedition_evidence.visit_id` | 同 `session_results`（帳號存在期間）；證據列依 §2.5 |
| `lab_id` | Server。`EXP_INTERACT {path: solo_lab\|group_lab}` 建立新組成功時 | `lab_` + 32 hex | 全域 | 記憶體 `game.labs`（`closed` 後移除）；`eai_v1.pending.*.lab_id`；`exp_lab_actions.lab_id`；`expedition_evidence.lab_id`；`events` 的 `EXP_LAB` payload | 記憶體到組關閉；其餘隨所在列 |
| `attempt_id` | Server。教具：玩家在某題實例**第一次進入 `predicting`** 時（單人 `start`；多人組 `start` 時名單內每人各一）。文字入口：Server 送出 `EXP_INTERACT` 題目時。變式、重講另發新的 `attempt_id`。曝光、趟次、參與類事件**沒有** `attempt_id`（欄位為 NULL） | `att_` + 32 hex | 全域 | `eai_v1.pending`；`expedition_evidence` | 隨所在列 |
| `root_id` | Server。首答的 `root_id` = 自己的 `attempt_id`；同一 pending 題的證據、變式沿用首答的 `root_id` | 同 `attempt_id` | 全域 | `eai_v1.pending`；`expedition_evidence` | 隨所在列 |
| `event_id` | Server。每寫一筆事件時，規則見下表 | 見下表；總長 ≤ 64 | `(username, event_id)` | `expedition_evidence` 主鍵 | §2.5 |
| `effect_id` | 主題包作者（SPEC-PACK 的 `activities[].effect_id`）。**套用時機**（技術主管補，W2）：該活動在這座島**第一次發布正的全島燈火貢獻**的那一則 `EXP_SHARED`（組揭曉、單人結算或離組收尾發布，受發布閘門限制）；同一筆交易把 `effect_id` 加入 `game.effects` 並推 `EXP_SCENE.effects`；該交易有這個活動的事件時，證據列的 `effect_id` 寫在其中第一筆，沒有（例如掛機上限 ④ 的發布）則不另寫證據列。重啟後依 `shared_hold` 補套用時只補本人區域燈火，不把效果加到新島場景（新島的公共場景由當場任務推進） | `^[a-z0-9_-]{1,48}$` | 同一座島 `(session_id, effect_id)` 只套用一次 | 記憶體 `game.effects`；套用時寫一筆證據的 `effect_id` 欄 | 隨主題包 |
| `action_id` | **Client**。每個邏輯動作產生一個（建議 uuid4），網路重送、斷線後佇列重送都沿用 | `^[A-Za-z0-9_-]{1,64}$` | `(session_id, username, action_id)`；Server **不單獨信任** `action_id` | 記憶體 `game.action_ledger`；`exp_lab_actions` | 場次結束後 `action_ledger_keep_h`（24 h） |

**`event_id` 組成**（[SPEC-EVENT §2](learning-events.md) 的 PK 與 U 由這裡保證）

| 事件類別 | 組成 | `seq` 來源 | 唯一性怎麼成立 |
| --- | --- | --- | --- |
| 結算、唯一（`predicted`、`answered`、`revised`） | `{attempt_id}:{verb}:1` | 固定 1 | 同一 `(attempt_id, verb)` 只有一個 `event_id`，主鍵擋第二筆，即 U |
| 結算、可多筆（`provided_evidence`） | `{attempt_id}:{verb}:{seq}` | `eai_v1.pending.*.seq`，該 attempt 內從 1 遞增，隨存檔保存 | 重送靠 `action_id`（§4）回原結果，不再產生新 `seq` |
| 每趟至多一筆（`visit_started`、`visit_ended`、`first_action`） | `{visit_id}:{verb}` | 無 | 主鍵 |
| 每區每動詞一筆（`gate_reached`、`first_zone_submit`） | `{visit_id}:{verb}:{zone}` | 無 | 主鍵即「每 `(visit_id, verb, zone)` 一筆」 |
| 每組一筆（`revealed`、`skipped`） | `{lab_id}:{verb}` | 無 | 主鍵含 `username`，所以是每人每組一筆 |
| 每人每島每探針一筆（`probe_offered`） | `{visit_id}:{verb}:{seq}` | 同下列 `Player.event_seq` | 「每島每重點一次」由 Server 記憶體的探針狀態保證；離開回饋卡時以同一 `event_id` 補寫 `probe_outcome` |
| 其他可多筆（`encounter_*`、`hint_used`、`answer_seen`、`peer_result_seen`、`manipulated`、`observed`） | `{visit_id}:{verb}:{seq}` | 記憶體 `Player.event_seq`，每趟從 1 遞增，不進存檔 | 趟次只在記憶體存在，Server 重啟即結束該趟（`visit_ended` 缺漏，讀取端依 SPEC-EVENT §3 截尾），不會重用 `seq` |

- 長度上限：`v_`／`lab_`／`att_` 前綴 + 32 hex 最長 36 字，此類含 seq 的最長動詞 `encounter_entered` 17 字，`seq` ≤ 6 位，合計 ≤ 62。
- 沒有 `attempt_id` 的事件 `root_id` 也是 NULL；`attempt_id` 非 NULL 時 `root_id` 必填（SPEC-EVENT 只要求 `provided_evidence`、`revised` 帶 `root_id`，其餘結算事件寫自己的 `attempt_id`）。
- **寫入時機**：結算事件與 `manipulated`、`observed`、`revealed`、`skipped` 寫在造成它的 `LabPlan` 交易裡（ADR-0001）。其餘曝光與趟次事件先放 `Player.event_buf`，併入本人下一筆交易；最遲在 `_expedition_persist`（`main.py:190-200`）或離島交易寫出。Server 當機會遺失緩衝中的曝光事件，這是已知取捨：曝光事件只用來扣減 `independent`，遺失時偏向高估。學習分析確認可接受，條件是：結算事件的 `assistance` 由 Server 依記憶體與 `pending` 中的協助狀態（SPEC-EXP-LAB 的 `assist`）計算，不回讀證據表，所以當機遺失曝光列不影響首答的 `assistance`；只影響讀取端跨趟的 `seen_before`（SPEC-EVENT §4）。

不是鍵的欄位：`req_id`（每條連線遞增，只配對回覆，不用於去重）、`rev`（控制項計數，§4）、`turn_id`（`EXP_GUIDE`，P1）。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-01 | 擴充房，`id_factory` 依序產生 `v_1`、`v_2`… | 甲登島、斷線 30 秒後重連、主動離開、再加入同一房、再離開 | 第一趟 `visit_id = v_1`，重連後不變；再加入後為 `v_2`；`session_results` 兩列 `visit_id` 分別為 `v_1`、`v_2` |

## 2. 資料表、遷移與保留

### 2.1 已處理動作表

```sql
CREATE TABLE IF NOT EXISTS exp_lab_actions (
    session_id   INTEGER NOT NULL,
    username     TEXT    NOT NULL,
    action_id    TEXT    NOT NULL,
    lab_id       TEXT    NOT NULL,
    action       TEXT    NOT NULL,          -- join/start/predict/…
    payload_hash TEXT    NOT NULL,          -- §4.1 的 SHA-256 十六進位
    result_json  TEXT    NOT NULL,          -- 原 RESULT payload（未壓縮 ≤ 8 KB）；新列存 zlib 壓縮的 BLOB，見下
    created_at   REAL    NOT NULL,          -- Unix 秒
    PRIMARY KEY (session_id, username, action_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_exp_lab_actions_session ON exp_lab_actions (session_id);
```

- 只記**成功**的動作；驗證錯誤與 `STORAGE_RETRY` 不寫。
- **儲存格式（W3 效能第二輪 R-2）**：`result_json` 存 RESULT payload 的 JSON 文字（`ensure_ascii=False`、`separators=(",",":")`，UTF-8）經 zlib 壓縮後的位元組（SQLite `BLOB`；欄位宣告仍是 `TEXT`，SQLite 依值保留型別）。8 KB 上限量的是**壓縮前**的 UTF-8 長度。讀取時依值的型別解：`BLOB` 先解壓再解析，`TEXT`（本規則之前寫入的舊列）直接解析，不做資料遷移；舊列 24 小時內隨 §2.5 清除。重送的 `RESULT` 由解回來的 payload 送出，內容與第一次相同（AC-SYNC-10、AC-SYNC-15 不變）。
- 去重的快速路徑是記憶體 `game.action_ledger`（本場次全部，P0 每人每組約 10–20 筆）。資料表是同一筆交易內的 guard（`INSERT … ON CONFLICT DO NOTHING`，0 列即 `Duplicate`）與稽核紀錄。房間不跨重啟存活，所以重啟後不需要從表重建快取。

### 2.2 `expedition_evidence`

```sql
CREATE TABLE IF NOT EXISTS expedition_evidence (
    username        TEXT    NOT NULL,
    event_id        TEXT    NOT NULL,               -- §1「event_id 組成」
    schema_version  INTEGER NOT NULL DEFAULT 1,
    session_id      INTEGER NOT NULL,
    visit_id        TEXT    NOT NULL,
    verb            TEXT    NOT NULL,
    occurred_at     TEXT    NOT NULL,               -- ISO 8601 UTC 毫秒；結算事件取鎖定或送出時刻
    t_ms            INTEGER NOT NULL,               -- 距本趟 visit_started，同一時鐘
    settled_at      TEXT,                           -- 結算事件必填
    pack_id         TEXT    NOT NULL,
    pack_revision   TEXT    NOT NULL,
    encounter_id    TEXT,
    lab_id          TEXT,
    group_size      INTEGER,                        -- 1–4；start 時凍結
    path            TEXT,                           -- solo_lab、group_lab、talk
    concept_id      TEXT,
    point_id        TEXT,
    item_id         TEXT,
    context_id      TEXT,
    origin          TEXT,                           -- pack、ai
    attempt_id      TEXT,                           -- 曝光、趟次、參與類為 NULL
    root_id         TEXT,
    qtype           TEXT,
    modality        TEXT,
    stage           TEXT,                           -- 事件被接受之前
    stage_after     TEXT,
    choice_ids      TEXT,                           -- JSON 陣列
    confidence      INTEGER,                        -- 1–3；協定欄位 predict.level 寫入時改名
    assistance      TEXT,                           -- JSON 陣列，去重後排序；結算事件可為 '[]'
    verdict         TEXT,
    judge           TEXT,
    repair_offered  INTEGER,                        -- answered 專用，0／1
    covers_item_ids TEXT,                           -- JSON 陣列，曝光事件
    model           TEXT,
    model_version   INTEGER,
    rubric_id       TEXT,
    strategy_id     TEXT,                           -- P1；P0 為 NULL
    effect_id       TEXT,                           -- 本規格擴充：套用場景效果時（§1）
    detail          TEXT,                           -- JSON 物件：動詞專屬欄位（entry_source、arm、team_key、team_size、mixed、action_kind、end_reason、resume、left_reason、zone、answer_kind、revealed_as、ready_at、skip_reason、control_id、value_id）
    PRIMARY KEY (username, event_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_evidence_visit ON expedition_evidence (username, session_id, visit_id);
CREATE INDEX IF NOT EXISTS ix_evidence_point ON expedition_evidence (username, pack_id, concept_id, point_id, occurred_at);
CREATE INDEX IF NOT EXISTS ix_evidence_item  ON expedition_evidence (username, item_id, occurred_at) WHERE item_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_evidence_time  ON expedition_evidence (occurred_at);
```

- 欄位、型別與必填條件以 [SPEC-EVENT §2、§3](learning-events.md) 為準；本表只決定儲存方式。陣列欄位存 JSON 文字；`text[]` 欄位在 Supabase 對應 `jsonb`（deployment.md）。
- 動詞專屬欄位放 `detail`，不各開一欄：它們只在單一動詞出現，讀取端不以它們做索引查詢。`repair_offered` 例外，依學習分析 Agent 要求獨立成欄。
- 舊草案欄位對照：`level` → `confidence`；`role` → `group_size` + `path`；`elapsed_ms` → `t_ms`（基準改為本趟 `visit_started`）；`assistance_json` → `assistance`；`due_window` **刪除**，D1／D7 窗口改由 `lesson_attempts` 記錄（data-model §2.1）。
- `ix_evidence_item` 供 SPEC-EVENT §4 的 `seen_before`、`is_first` 查詢。
- 列舉值（`verb`、`stage`、`qtype`、`modality`、`path`、`origin`、`assistance`、`verdict`、`judge`）由 [SPEC-EVENT](learning-events.md) 定義。資料庫不加 `CHECK`，由寫入端驗證，避免列舉擴充時要改表。
- 證據列**不可更新**。結算時才寫正式的 `predicted`（§7）；鎖定時只寫存檔。`occurred_at` 取鎖定時刻（存於 `pending.locked_at`），`settled_at` 取結算交易的時刻。
- 估算：每列含索引約 0.7 KB；P0 每人每題實例 ≤ 12 列，約 8 KB。

### 2.3 `session_results` 去重

| 項目 | 規則 |
| --- | --- |
| 新欄位 | `visit_id TEXT NOT NULL DEFAULT ''` |
| 唯一性 | 部分唯一索引 `ux_session_results_visit ON session_results (session_id, username, visit_id) WHERE visit_id <> ''` |
| 值 | 探險用 `Player.visit_id`；其他模式用 `s{session_id}`（每人每場只寫一份） |
| 寫入 | `record_report`（`service.py:66-111`）的所有寫入（`session_results`、`concept_results`、`concept_mastery`、`lesson_book`、`user_badges`、XP）與 `_expedition_persist`（`main.py:190-200`）的存檔、XP 合成**單一交易**。第一條語句是 guard：`INSERT INTO session_results … ON CONFLICT (session_id, username, visit_id) WHERE visit_id <> '' DO NOTHING`；0 列 → `Duplicate` → 整筆不寫，也不送第二則 `LEARNING_UPDATE` |
| 讀取 | `record_report` 需要的 mastery、錯題、獎章在交易前讀好。同一位玩家的「讀 → 寫」以 `Hub._user_lock(user)` 包住，避免探險離島與另一房的每日一橋同時更新同一列 |
| 舊資料 | 既有列的 `visit_id` 為 `''`，不受唯一索引約束，查詢不變 |
| 儲存格式（W3 效能第二輪 R-2） | `report_json` 與 §2.1 的 `result_json` 相同：新列存 zlib 壓縮的 JSON（`BLOB`），讀取時 `BLOB` 先解壓、`TEXT`（舊列）直接解析，不改寫舊列。報告內容與壓縮前逐鍵相同 |
| 退版（R-2） | 舊版 Server 的 `reports()` 無法解析 `BLOB` 列（`/me/profile`、`/me/review` 會失敗）。退回本規則之前的版本前，先在停機狀態執行 `python -m backend.store.db --decompress <db>`：把兩表的 `BLOB` 列改寫成同內容的 `TEXT`，可重跑。這是 §2.4 第 6 點「退版可直接執行」的例外，由技術主管裁定（W3 效能第二輪） |
| 退版 | 舊版 Server 寫入時 `visit_id` 取預設 `''`，同場次兩趟仍能寫入（部分索引不擋） |
| 重試佇列上限（W3 裁定） | 寫入失敗的報告留在 Hub 的重試佇列（ADR-0001 §10），**最多 1000 筆**（`report_queue_max`）。滿了再加一筆時丟掉**最舊**的一筆：記一筆 ERROR，只含 `visit_id`、`session_id` 與帳號，不含任何作答文字；`reports_dropped` 計數加一，`GET /debug/stats`（§11.4）會列出。正常關閉 Server 時最後再寫一次，最多等 5 秒；仍沒寫入的記 CRITICAL（同樣不含作答文字） |

### 2.4 `PRAGMA user_version` 遷移

`db.py` 目前只有 `CREATE TABLE IF NOT EXISTS`（`db.py:12-120`），沒有版本。現有資料庫一律視為版本 0。

1. `init()` 照舊執行 `_SCHEMA`（版本 0 的表）。
2. 讀 `PRAGMA user_version`。
3. 小於 `SCHEMA_VERSION`（P0 = 1）時：若磁碟可用空間 ≥ 檔案大小 × 2 + 50 MB，先 `VACUUM INTO '<db>.pre-v{目標}'` 備份；不夠就記警告並略過（Render 硬碟快照兜底）。
4. `BEGIN IMMEDIATE` → 依序執行 `MIGRATIONS[現版 + 1 … 目標]` → `PRAGMA user_version = 目標` → `COMMIT`。任一條失敗就 `ROLLBACK`，Server 不啟動（同主題包驗證失敗）。
5. 遷移 1 的內容（`MIGRATIONS[1]` 是一個 Python 函式，在同一連線、同一交易內執行）：
   1. 建立 §2.1、§2.2 的表與索引。
   2. `ALTER TABLE session_results ADD COLUMN visit_id TEXT NOT NULL DEFAULT ''`；建立 `ux_session_results_visit`；建立 `ix_session_results_user ON session_results (username, ended_at)`（`history`、`reports` 查詢用，`db.py:274-286`）。
   3. 建立 `lesson_attempts`（DDL 以 [data-model §2.1](data-model.md) 為準），另建 `ix_lesson_attempts_lesson ON lesson_attempts (lesson_id, window, success)`，供「`k` = 1 + D7 失敗筆數」查詢。
   4. `ALTER TABLE lesson_book ADD COLUMN d1_end TEXT`（可為 NULL，舊版 Server 新增錯題時不會寫它）。
   5. 逐列回填：`d1_end = created_at + 7 天`。用 Python 的 `_dt`／`_iso`（`db.py:125-134`）換算，不用 SQLite 的日期函式，以保持現有 `isoformat()` 格式。只處理 `d1_end IS NULL` 的列，所以重跑無害。**不改寫** `due_d7` 或其他既有欄位（PM：保留原到期資料）。
   6. 讀取端遇到 `d1_end IS NULL`（退版期間舊版新增的列）視同 `created_at + 7 天`。
   7. W6-1 的 `boss_battles`（§9.6）不是遷移：只新增一張表，和 §11.5 的索引一樣寫在 `_SCHEMA`（`CREATE TABLE IF NOT EXISTS`），`SCHEMA_VERSION` 仍為 1。舊版 Server 不讀不寫它。
6. `user_version` 大於 `SCHEMA_VERSION`（被較新版寫過）：記警告、照常啟動。為此**遷移只能新增表、欄位與索引**，不得改名、刪欄或改語意，舊版才能退回執行。P0 沒有例外：`due_d7` 維持舊語意，新版 D7 失敗時同時寫 `due_d7` 與 `d1_done = 1`，退版後不會提早出題，也不會補發 XP（data-model §2.1 退版保護、AC-SYNC-06c）。
7. 備份檔在下一次成功啟動且已過 7 天時刪除。

### 2.5 保留與刪除（正式環境 1 GB 硬碟）

| 資料 | 保留 | 清除方式 |
| --- | --- | --- |
| `exp_lab_actions` | 場次結束後 `action_ledger_keep_h`（24 h） | 啟動時與每小時一次：刪除 `sessions.ended_at` 早於期限的場次列；未結束但 `started_at` 超過 48 h 的視為已結束（重啟遺留） |
| `expedition_evidence` | `evidence_keep_days`（≤ 365 天，PM Q10 暫定） | 每小時刪除 `occurred_at` 超過期限的列 |
| 一般場次事件（`expedition_evidence` 中非結算動詞：`encounter_*`、`manipulated`、`observed`、`skipped` 等） | `session_event_keep_days`（≤ 30 天，PM Q10 暫定） | 同上，依動詞分開計算期限 |
| 證據列數上限 | `evidence_max_rows`（250,000，約 175 MB） | 超過時先刪 180 天以前的列；仍超過則停止寫入只表示參與的動詞（`manipulated`、`observed`），記警告 |
| 備份檔 | §2.4 第 7 點 | — |
| `boss_battles`（§9.6） | 戰鬥結束即刪；等待認領的列 24 h | 結束時同一筆交易刪除；每小時刪 `owner_session IS NULL` 且 `started_at` 超過 24 h 的列 |
| 帳號刪除（目前沒有此功能） | — | 功能上線時一併刪除該帳號在上述兩表的列 |

**PM Q10 前提**　上列期限是暫定上限。正式收集前須先確認學校政策、告知方式、刪除流程與備份清理；學校規定較短時以較短者為準。確認前**只用測試資料**，不收真實學生資料。備份檔（§2.4 第 7 點）也要在期限內清除。

- 每小時檢查資料庫所在磁碟的可用空間。低於 `storage_min_free_mb`（100 MB）時記警告，並拒絕**建立新組**（`EXP_INTERACT path` 回 `STORAGE_RETRY`）；已開始的組照常結算。
- 清除後不自動 `VACUUM`（需要與資料庫等量的暫存空間）。新建資料庫設 `PRAGMA auto_vacuum = INCREMENTAL`，清除後執行 `PRAGMA incremental_vacuum(1000)`；既有資料庫維持原設定。
- `events` 表的保留不在本文件範圍，現況是永久保存，列為待決事項。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-02 | `user_version = 0` 的資料庫，含同一探險場次、`visit_id` 空白的兩筆舊報告 | 啟動 Server 兩次 | 第一次後 `user_version = 1`，三張新表（含 `lesson_attempts`）、§2.4 第 5 點列出的索引與 `lesson_book.d1_end` 存在，兩筆舊報告仍在；第二次啟動不再執行遷移 |
| AC-SYNC-03 | 同上；注入遷移 1 的第 3 條語句失敗 | 啟動 | 啟動失敗；`user_version` 仍為 0；沒有任何新表或新欄位 |
| AC-SYNC-04 | 擴充房，甲有一份 `visit_id = v_1` 的報告 | 對同一份報告呼叫兩次寫入（模擬重試） | `session_results` 1 列；`xp_ledger`、`lesson_book`、`concept_results` 都只多一次；第二次沒有 `LEARNING_UPDATE` |
| AC-SYNC-05 | 已遷移的資料庫 | 用舊版的 `save_session_result`（不帶 `visit_id`）寫同一場次兩趟 | 兩次都成功 |
| AC-SYNC-06 | 注入時鐘；某場次 `ended_at = T`，有 5 筆 `exp_lab_actions` | 在 `T + 24h − 1s`、`T + 24h + 1s` 各跑一次清除 | 第一次 5 筆；第二次 0 筆；其他場次的列不變 |

### 2.6 `lesson_attempts` 的寫入與 `source_key`

規則與 DDL 屬 [data-model §2.1](data-model.md)；這裡只定鍵與交易。

| 來源 | `source` | `source_key` | `occurred_at` | 寫在哪筆交易 |
| --- | --- | --- | --- | --- |
| 探險 | `expedition` | 合格結算事件的 `event_id`（`{attempt_id}:predicted:1` 或 `{attempt_id}:answered:1`）。`attempt_id` 全域唯一，所以不必加帳號 | 該事件的 `occurred_at`（鎖定或送出時刻） | 寫入該事件的結算交易（§7.3） |
| 每日一橋 | `daily` | `{session_id}:{username}:{item_id}`，`item_id` 為 `DailyGame` 的 `d1…dN`（`service.py:25`），每場內唯一 | `record_report` 的 `now`（現行報告沒有逐題時刻） | `record_report` 的單一交易（§2.3） |
| 海上砲戰、吹牛大會 | `naval`、`bluff` | `{session_id}:{username}:{concept_id}:{point_id}` | 報告 `lesson_checks` 的作答時刻：`record_report` 的 `now − ago_s`（SPEC-IFACE `learning_report()`；沒有這個欄位的舊報告為 `now`）。同一場同一重點只有第一筆寫入的作答算（同一 `source_key`） | `record_report` 的單一交易 |

- 一筆作答只寫一列：`challenge()`（SPEC-IFACE §5.4）決定 `(round_no, window)` 或不寫。
- **探險的結算交易怎麼拿到錯題資料**（技術主管補，W2）：`LabPlan` 規劃不能讀資料庫，所以遊戲在登島時（`add_player` 之前、房間鎖外）載入本人的錯題與既有嘗試快取，結算時以 `settlement_lesson_ops` 規劃、在 `plan.writes` 內以 `apply_lesson_ops` 寫入，套用後更新快取。撞到 `Conflict` 時 Hub 先 `await game.reload_learning(user)` 重讀快取，再重新規劃一次（即上一點的「重讀一次再重做」）；仍衝突回 `STORAGE_RETRY`。
- 擴充房的教具與文字入口結算事件**只在結算交易**寫 `lesson_attempts`；`record_report` 收到同一趟的 `evidence` 時不再為這些事件寫嘗試（避免 `Duplicate` 讓整份報告被當成重送）。離組者在報告交出後才結算（SPEC-EXP-LAB 情境 (a)(iii)）也因此不漏。一般房仍由 `record_report` 依報告寫。
- 主鍵 `(lesson_id, round_no, window)` 撞到既有列（例如每日一橋與探險同時命中同一輪）：該語句以 `tx.require` 執行，0 列就丟 `Conflict`，**整筆交易回滾**；呼叫端在 `Hub._user_lock(user)` 內重讀一次再重做，重做時 `challenge()` 看到既有嘗試，回「不寫」，這一題只算一般練習。最多重做 1 次，仍衝突就記錯誤並回 `STORAGE_RETRY`。
- `UNIQUE (source, source_key)` 撞到：表示同一事件重送，視同 `Duplicate`，不重發 XP。
- 海上砲戰、吹牛大會**保留**現行的錯題挑戰行為（PM Q12，現行 `service.py:91-99`），改走 `challenge()` 新契約並寫 `lesson_attempts`。同一到期輪次已有任何來源的嘗試時，不再發 XP。每個模式都要有回歸測試（AC-SYNC-06d）。合格作答來自報告的 `lesson_checks`（本人、同重點、主題包題目、無提示；砲戰答錯、吹牛大會押到假說法記為失敗的嘗試），不是 `concepts`；所以其他計分與現行相同。吹牛大會押中真話＝知道該重點（每一輪的題目就是主題包的一個重點，真話沒有作者），只剩真話可選的那一輪不算。
- **只記本人的有效、獨立作答**（W6-4，PM 2026-12-26）：複習失敗只在本人親自給了有效、獨立的作答且答錯時記一次。斷線、略過、單純逾時、隊友的結果、看過答案之後的練習都不算本人答錯（也不算答對）。砲戰的部分正確不列。吹牛大會：沒投票（離開、斷線、主持人跳過）不列；投了再離開仍是本人的作答；重複投票與揭曉後重送被拒；同一場每一輪是不同重點。同一錯題同時在兩種模式到期：Hub 以 `user_lock` 串行寫報告，第二份讀到第一份的嘗試，同一輪次只寫一筆；重送依 `(source, source_key)` 不寫。路徑與測試：`backend/tests/test_learning_review_w6.py`。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-06d | 錯題 N 在 D1 窗口 | 同一天依序：海上砲戰報告命中 N（答對）→ 吹牛大會報告命中 N（答對）→ 每日一橋答對 N | 恰 1 列 `(N, 1, d1)`，`source = naval`；XP +4 一次；後兩次只算一般練習。另測：只打吹牛大會時 `source = bluff`、+4 一次；砲戰與吹牛大會其他計分與現行相同 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-06a | 版本 0 的資料庫，錯題 L：`created_at` 12/01、`due_d7` 12/20（曾 D7 失敗延期） | 啟動新版 | `user_version = 1`；L 的 `d1_end = 12/08`、`due_d7` 仍為 12/20，字串格式與 `_iso()` 相同；其他既有欄位逐位元相同；`lesson_attempts` 為空；再啟動一次，值不變 |
| AC-SYNC-06c | 新版資料庫，錯題 M：`created_at` 12/01，D1 未作答；12/08 在新版 D7 失敗 | 12/10 換回舊版 `challenge()`（現行 `review.py:31-41`）與舊版 `daily_items` 讀同一列；12/10 答對、12/15 答對 | 新版失敗後 `due_d7 = 12/15`、`d1_done = 1`。舊版 12/10：M **不在**每日一橋到期清單，答對得 0 XP（沒有提早出題、沒有補發）；12/15：照舊版 D7 成功 +4 一次。XP 帳本在 12/08–12/15 間沒有第二筆 +4 |
| AC-SYNC-06b | 錯題 L 在 D1 窗口；甲同時有一場每日一橋（錯題題目 `d2`，答對）與一場探險（同重點合格首答，答對） | 每日一橋的 `record_report` 交易與探險揭曉的結算交易（§7.3，探險端在這筆交易內寫 `lesson_attempts`）交錯執行，每日一橋先 commit | `lesson_attempts` 恰好 1 列 `(L, 1, d1)`，`source = daily`、`source_key = {session_id}:甲:d2`；探險的結算交易回滾後重做一次，重做時不寫 `lesson_attempts`，該首答只算一般練習；複習 XP 恰好 +4 一次；探險結算的其他部分（燈火、證據、`EXP_SHARED`）照常寫入且只一次 |

## 3. 存檔：個人首答鎖

### 3.1 `eai_v1` 結構

```json
{
  "…現有欄位": "…",
  "eai_v1": {
    "v": 1,
    "pending": {
      "812:1739201:jcs1-3f9a0c2b7d41e655": {
        "shadow-noon-1": {
          "lab_id": "lab_…", "attempt_id": "att_…", "root_id": "att_…",
          "stage": "locked", "choice_id": "inside", "level": 2, "use_charm": false,
          "locked_at": "2026-12-14T08:00:00.000Z", "locked_t_ms": 41250, "seq": 0,
          "settled": false, "awarded": []
        }
      }
    }
  }
}
```

| 規則 | 說明 |
| --- | --- |
| `pending` 的鍵 | 字串 `"{session_id}:{island_seed}:{pack_revision}"`。`pack_revision` 的格式由 SPEC-PACK 定義，不得含 `:` |
| 內層鍵 | `item_id`（主題包的題目 ID） |
| 何時寫入 | 第一次 `locked` 或 `observing` 時寫入；`predicting` 不寫（沒有可保存的事實） |
| `stage` | 只存 `locked | observing | evidence | variant | done | retry_later` |
| `shared_hold` | 個人提前揭曉（SPEC-EXP-LAB P30）後尚未推送的全島貢獻 `{effect_id, zone, lights}`；收尾時於同一筆交易清除。登島時若仍存在（重啟遺留），以 `effect_id` 去重套用一次後清除 |
| `locked_at`、`locked_t_ms` | 鎖定時刻與當時的 `t_ms`；結算事件的 `occurred_at`、`t_ms` 取這兩個值（SPEC-EVENT：結算事件取鎖定時刻） |
| `locked_visit` | 鎖定當下本人的 `visit_id`；已鎖首答的結算列（`predicted`、`skipped {restart_closed}`）取這個值（§7.3 第 4 步）。選填：舊存檔沒有這個欄位時，結算列沿用寫入當下的 `visit_id` |
| `settled`、`awarded` | 結算交易設 `settled = true`；`awarded` 記已給過的獎勵標籤（`lights`、`hp`、`done`、`item:hint`），重試時不重給 |
| 大小 | 每個鍵最多 32 題；超過時拒絕建立新組（`BUSY`） |
| `port`（W5 G10） | `{card, declined, last_context, recap_used, seen_variants}`，只本人、本包；內容由 lab-engine（`port.py`）寫。Hub 讀取經 `backend/store/db.py` 的 `port_state(save)`：缺欄位或壞資料 → 預設 `{card: null, declined: [], last_context: {}, recap_used: [], seen_variants: []}`（與 lab-engine 的 `port.port_state` 相同），`save_version` 不升。`card` 必須是物件且 `card_id` 是 ID 格式、`state ∈ {offered, chosen, declined, landed, swapped, free}`，否則視為 null；`declined` 是 `[kind, concept_id, point_id]` 三個字串，最多 16 筆（留最新的）；`last_context` 是 `{"concept_id:point_id": context_id}`（字串對字串）；`recap_used` 是 `fact_id` 字串，最多 64 筆；`seen_variants` 是本人實際被展示過的變式 ID，最多 64 筆（W5-12、W5-13）。寫回用 `with_port(save, port)`：預設值就不留 `port` 鍵。港口的選擇用 lab-engine 的 `port.apply_choice`。隊友記憶、開門、XP、`done` 不由這裡改 |

### 3.2 寫回與相容

- **未知欄位原樣保留**：`Player.load`（`game.py:157-178`）把不認得的頂層鍵存進 `Player.extra`；`Player.save`（`game.py:149-155`）回傳 `{**extra, **已知欄位}`。`eai_v1` 內不認得的子鍵也照抄。一般房同樣適用：在一般房玩過不會丟掉 `eai_v1`。
- **登島（擴充房）**：`pending` 中鍵 ≠ 目前 `(session_id, island_seed, pack_revision)` 的項目：
  - `settled = true`：直接移除（證據已寫）。
  - `settled = false` 且 `stage = locked`（例如 Server 重啟、組沒有結算）：記為**重啟關閉**（PM Q7）：寫一筆 `skipped {skip_reason: restart_closed}`（`occurred_at`、`t_ms` 取 `locked_at`、`locked_t_ms`），**不扣不獎、不做正式判定**，不寫 `predicted`、不帶選項與信心，然後移除。此題對本人不算首答、不算 `seen_before`，之後可正常作答。
  - 重啟前已 commit 的交易（已結算的燈火、證據、錯題、`done`）**原樣還原**，不重算。
  - 這些清理與存檔在同一筆交易（ADR-0001 §4.1 階段 1 ②）。
- **登島（一般房）**：`pending` 不動。
- **`fresh: true`**：清掉整份遊戲進度，含 `eai_v1` 的鎖、學徒、角色記憶、回港卡與拒絕清單；正式結果已在證據表，未結算的鎖隨之作廢。只保留本人的已見歷程（W5h）：`eai_v1.port` 的 `seen_ids`、`seen_variants`、`exposed_items`、`last_context`、`seen_v`、`seen_unknown`、`seen_trimmed`，以及 `eai_v1.solutions_seen`、`eai_v1.probes_seen`、`eai_v1.items_shown`（W5v：被出過的主題包題目，SPEC-EXP-AI §3.4）、`eai_v1.items_shown_unknown`（W6-R12；玩過卻沒有 `items_shown` 的舊存檔也寫成只有這個標記的存檔，不刪除）。整份存檔以單一語句換成只有這些欄位的存檔（沒有任何歷程就照舊刪除），中途失敗舊存檔原樣保留。沒有 `seen_v` 的舊存檔玩過（有任何舊紀錄）→ 保留為 `seen_unknown`，不會變成「已知且空白」。
- **退版**：舊版 Server 的 `Player.save` 會丟掉 `eai_v1`。視為「退版等於關閉功能」，不做補救；再升級後視為沒有 `pending`。

### 3.3 兩種鎖分開

| | 個人首答鎖 | 小組控制鎖 |
| --- | --- | --- |
| 內容 | 本人對一題的預測、信心、護符 | 誰握著 `sun`、目前角度、`rev` |
| 位置 | 存檔 `eai_v1.pending`（交易寫入） | 記憶體 `lab.controls`，**不寫資料庫** |
| 釋放 | 不釋放；只會被結算 | 讓出、閒置 `lab_control_idle_s` 後被接手、離組、斷線、被踢 |
| 重啟後 | 依 §3.2 處理 | 消失（組也消失） |
| 交易 | 鎖定、結算都要交易 | 改變控制權不需交易；只有 `move` 觸發揭曉時才進交易 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-07 | 擴充房，甲 `predict {choice_id: inside, level: 2}` 成功；乙同組已在另一題結算 +2 | 以同一個資料庫重建 Hub（模擬重啟），甲、乙登上新開的擴充島 | 重建前甲存檔有 `stage = locked`、`settled = false`；登島後該項移除，證據表多 1 筆 `skipped {skip_reason: restart_closed}`、`occurred_at` 等於鎖定時刻，**沒有** `predicted`、不含 `choice_id` 與信心；甲的燈火、體力、錯題與重建前相同；甲之後對同題作答時 `is_first` 成立、不是 `seen_before`。乙重啟前已 commit 的燈火 +2 與證據原樣存在，不重算 |
| AC-SYNC-08 | 甲的存檔含頂層 `zzz: 1` 與 `eai_v1.future_x: [1]` | 甲進一般房，走動、答一題、離開 | 寫回的存檔兩欄原樣存在 |
| AC-SYNC-09 | 甲握有 `sun` 並已鎖首答 | 重建 Hub 後甲登入 | 沒有任何組與 holder；`pending` 仍在並依 §3.2 處理 |

## 4. 重送、舊版次與錯誤碼（B4）

### 4.1 處理順序

一則 `EXP_LAB` 依序經過：

1. **格式**：pydantic `extra="forbid"`。失敗回 `INVALID_MESSAGE`（不查去重）。
2. **房間版本**：一般房回 `WRONG_STEP`。
3. **去重**：以 `(session_id, username, action_id)` 查 `game.action_ledger`。雜湊 = SHA-256（十六進位）of JCS（RFC 8785）正規化後的 `payload`；payload 先經 pydantic 驗證並以 `model_dump(mode="json")` **補齊預設值**，再剔除 `req_id`（若誤放在 payload 內）。W4 之後新增的選填欄位（`draft` 的 `text`、`draft_view` 的 `user`）值為 null 時不進雜湊，既有 action 的雜湊因此不變（`backend/game/plan.py` 的 `HASH_IF_PRESENT`）。外層的 `req_id` 本來就不在 payload，不影響雜湊。
4. **驗證**（依序，第一個失敗即回）：組存在且未關閉（否則 `WRONG_STEP`）→ 是名單成員（`NOT_YOUR_TURN`）→ 組階段允許這個 action（`WRONG_STEP`）→ 控制項版次（`move`、`take`：`rev` ≠ 目前值 → `STALE_REVISION`）→ 控制權（`move`：不是 holder 回 `NOT_YOUR_TURN`，但 `noon_any` 為真且移到正午值時任一組員皆可；`take`：holder 在線且未讓出、閒置未滿 `lab_control_idle_s` 回 `BUSY`，同 SPEC-EXP-LAB L09、L11）→ 值域（`INVALID_MESSAGE`）→ 首答（已鎖再 `predict` → `ALREADY_SUBMITTED`）→ 距離、占用、解鎖（`TOO_FAR`／`BUSY`／`LOCKED`）。
5. **plan → commit → apply**（ADR-0001）。交易失敗回 `STORAGE_RETRY`。
6. 送 `RESULT`，再送通知。

版次檢查排在控制權之前：舊封包一律得到 `STALE_REVISION` 與最新快照，Client 可以自動重新同步。

### 4.2 規則表

| 情況 | 回應 | 之後推送（只給請求者） | 狀態與紀錄 |
| --- | --- | --- | --- |
| 同 `action_id`、同雜湊（已成功過） | `RESULT {…原 result, duplicate: true}` | `EXP_LAB`（若仍是成員且組未關閉）→ `EXP_STATE`（含 `private`） | 不變；不寫事件、證據或已處理動作 |
| 同 `action_id`、不同雜湊 | `ERROR INVALID_MESSAGE`（`action_id reused`） | 無 | 不變 |
| 新 `action_id`，交易撞到已存在的結算證據（同一 `attempt_id` 已由別的路徑結算，W5i） | 不是 `action_id reused`：Hub 記內部錯誤（只記房號與動作種類），把那些 attempt 交給 lab-engine 記成已結算，重新規劃一次並照一般結果回覆；重新規劃仍失敗 → `ERROR STORAGE_RETRY {action_id}` | 依結果 | 首答維持原判定、只結算一次；伺服器端計時器的 plan 同樣標記後重新規劃一次 |
| 同 `action_id`，前次得到 `STORAGE_RETRY` 或其他錯誤 | 當成新動作處理 | 依結果 | 前次沒有寫入，所以不構成重複 |
| `move`／`take` 的 `rev` 過期 | `ERROR STALE_REVISION {control_id, rev: 目前值}` | `EXP_LAB` 快照 | 不變 |
| 新 `action_id` 對已鎖的題再 `predict` | `ERROR ALREADY_SUBMITTED` | 無 | 不變 |
| 交易失敗 | `ERROR STORAGE_RETRY {action_id}` | 無；其他組員也收不到任何訊息 | 記憶體不變 |
| `join`、`start` 帶 `rev` | `ERROR INVALID_MESSAGE`（多餘欄位） | 無 | 不變 |

- **版次按控制項分開**：`lab.controls[c].rev` 從 0 起，holder 或 `value_id` 每變一次 +1（`take`、`yield`、`move`、斷線或被踢釋放都算）。沒有整組共用的版次；個人動作（`predict`、`observe`、`evidence`、`transfer`、`leave`）只驗個人階段與題號，互不衝突。
- **`ERROR` 的額外欄位**：`ProtocolError` 加選填 `detail: dict`，`error()`（`shared/protocol.py:341-342`）把它併入 payload：`{code, message, control_id?, rev?, action_id?}`。
- **訊息順序**：同一連線上一律「先 `RESULT`／`ERROR`，再快照」。`WRONG_STEP` 不再用於版次衝突。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-10 | 雙人組在 `predict`；甲送 `predict` `a1`，測試讓甲的連線在 `RESULT` 前中斷 | 甲重連後重送 `a1`（同內容、新的 `req_id`） | 甲依序收到 `RESULT`（`duplicate: true`，其餘欄位與第一次相同）、`EXP_LAB`、`EXP_STATE`；`exp_lab_actions`、`expedition_evidence`、`events` 的列數都不變；乙沒有收到新訊息 |
| AC-SYNC-11 | 同上，`a1` 已成功 | 甲以 `a1` 改送另一個 `choice_id` | `ERROR INVALID_MESSAGE`；`pending` 的 `choice_id` 不變；沒有快照 |
| AC-SYNC-12 | `operate`，`sun` 的 holder 為甲、`rev = 3`；乙 `take {rev: 3}` 成功（`rev` 變 4） | 甲送 `move {rev: 3}` | 甲先收到 `ERROR STALE_REVISION {control_id: sun, rev: 4}`，再收到 `EXP_LAB`（holder 乙、`rev = 4`）；角度不變 |
| AC-SYNC-13 | `sun` 無 holder、`rev = 4` | 甲、乙在同一事件迴圈各送 `take {rev: 4}` | 先處理者成功（`rev = 5`）；另一人得到 `STALE_REVISION {rev: 5}` 與快照 |
| AC-SYNC-14 | 組在 `forming` | 送 `join {rev: 0}`；再送 `join`（不帶 `rev`） | 前者 `INVALID_MESSAGE`；後者成功 |
| AC-SYNC-15 | `a2` 為 `predict {choice_id: c, level: 1}` 已成功 | 重送 `a2`，payload 多寫 `use_charm: false`、外層 `req_id` 不同 | 視為同內容：`RESULT` 帶 `duplicate: true` |
| AC-SYNC-16 | 注入下一筆交易在 COMMIT 前失敗 | 甲送 `predict` `a3`；移除注入後重送 `a3` | 第一次 `ERROR STORAGE_RETRY {action_id: a3}`，甲的 `private.stage` 仍是 `predicting`，乙沒有收到訊息；第二次一般 `RESULT`（沒有 `duplicate`），乙收到 `EXP_LAB` |
| AC-SYNC-17 | 交易成功，但讓甲的連線在送出 `RESULT` 時失敗 | 乙觀察；甲重連後重送同一動作 | 乙照常收到 `EXP_LAB`；甲重送得到 `duplicate: true` |
| AC-SYNC-18 | 甲的 `move` `a4` 得到 `STALE_REVISION` | 甲以 `a4`、新的 `rev` 重送 | 視為新動作並成功（前次錯誤沒有記入） |
| AC-SYNC-17b | 甲的 `predict` `a5` 交易已 COMMIT，但 Hub 收到失敗（提交後通知遺失） | 甲再送 `a5`，再以新的 `a6` 送 `predict` | 第一次就是一般 `RESULT`（Hub 查帳本確認已提交），乙收到 `EXP_LAB`；重送 `a5` 得 `duplicate: true`；`a6` 得 `ALREADY_SUBMITTED`。全程一筆已處理動作、一筆事件、一份存檔 |
| AC-SYNC-17c | 同 17b，且 Hub 查帳本也失敗 | 甲以新的 `a6` 送 `predict`（查帳本恢復） | 第一次 `STORAGE_RETRY {action_id: a5}`；`a6` 前先補完 `a5`（套用或重讀存檔），`a6` 得 `ALREADY_SUBMITTED`；查帳本仍失敗時 `a6` 得 `STORAGE_RETRY {action_id: a6}` |

**提交後通知遺失（W4b 裁定）。** 帶已處理動作的交易（`EXP_LAB`）拋 `StorageError` 時，Hub 不直接回
`STORAGE_RETRY`，先以新的讀取查 `exp_lab_actions(session_id, 本人, action_id)`：

1. 有這一列 → 交易其實已提交：照成功處理（併入學習彙總、`apply()`、一般 `RESULT`、`outbound()`）。
2. 沒有 → `STORAGE_RETRY {action_id}`（同 AC-SYNC-16）。
3. 查帳本也失敗 → `STORAGE_RETRY {action_id}`，並把（房間, 本人）標為**未核對**，記下這筆 plan。未核對期間本人在這間房的
   每個 `EXP_LAB` 先重查那一列：查不到結果（又失敗）→ 這則也回 `STORAGE_RETRY {action_id: 這則的}`；查到有列 →
   房間從那時起沒有其他變動就套用記下的 plan（`apply()`、`outbound()`），有變動就讀本人存檔重載進狀態機
   （`game.reload_player(user, save)`，同重連時以存檔為準）；查到沒有列 → 解除標記。之後才處理這則訊息。
   房間結束或本人離開時標記一併丟棄（存檔已是權威）。

### 4.3 每個場次的動作上限（W3 裁定；docs/security/eai-p0-review.md S-2）

| 項目 | 規則 |
| --- | --- |
| 範圍 | 擴充房與一般探險房裡會寫入資料庫或推給別人的探險動作：`EXP_LAB`、`EXP_INTERACT`、`EXP_ANSWER`、`EXP_RALLY_START`、`EXP_RALLY_SKIP`、`EXP_PEER_*`。走路的 `EXP_MOVE` 不算（不寫資料庫；Client 每秒 10 則，另有連線上限） |
| 上限 | 每位玩家在每個場次（`session_id`, `username`）一個 token bucket：每秒補 20、最多累積 20（`session_actions_per_sec` = 20）。用注入的單調時鐘計算 |
| 超過 | 回 `ERROR RATE_LIMITED`（帶 `req_id`）；不經狀態機、不查去重帳本，**不寫** `exp_lab_actions`、證據與 `events`，也不推送任何訊息。之後可用同一 `action_id` 重送（未處理過） |
| 與連線上限 | 先檢查連線上限（protocol §1，每秒 30 則），再檢查本節；兩者都過才處理 |
| 轉動合併 | 同一位組員的 `EXP_LAB move` 推給其他組員時，100 ms 內的多次只送最後一則（`lab_move_coalesce_ms` = 100）：第一則立即送，之後 100 ms 內的推送暫存、只留最新一則，時間到才送出。這段期間這個房間有任何其他推送，先送出暫存的那一則，順序不變。請求者自己的 `RESULT` 不合併 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-44 | 擴充房，甲在 `operate` 握 `sun`；注入時鐘 1 秒內不前進 | 甲送 300 則 `move` | 最多 20 則（＋時鐘前進補回的額度）回 `RESULT`，其餘回 `RATE_LIMITED`；`exp_lab_actions` 最多約 20 列、`manipulated` 證據最多約 20 列 |

## 5. 版本協商

| 項目 | 規則 |
| --- | --- |
| Server 開關 | 設定 `exp_ai_enabled`（預設 `false`，試玩時開）。開啟時 `AUTH` 的 `RESULT` 帶 `features: ["exp_ai_v1"]` |
| Client 宣告 | 只有在 `AUTH` 回覆看到 `exp_ai_v1` 後，`CREATE_ROOM`／`JOIN_ROOM` 才帶 `exp_ai_v1: true`。舊版 Server 的 payload 是 `extra="forbid"`（`shared/protocol.py:59-60`），多送會被拒 |
| 房間版本 | `exp_ai ∈ {0, 1}`，建立時決定，之後不變。加入者只表示能力，不能升級房間 |
| 大廳 | `LIST_ROOMS.rooms[].exp_ai: int`（新版 Server 一律帶，0 或 1）；`EXP_WORLD.exp_ai: int` |
| 檢查時機 | `JOIN_ROOM` 的版本檢查早於 `lobby.join_room`、離開港口與 `fresh` 清檔（`main.py:450-457` 的順序要調整） |

| Client | Server | 房間 | 行為 |
| --- | --- | --- | --- |
| 舊 | 舊 | — | 現況 |
| 新 | 舊 | — | `AUTH` 回覆沒有 `features`；Client 不送 `exp_ai_v1`，隱藏實驗入口 |
| 舊 | 新 | 0 | 現況（`LIST_ROOMS` 多一個 `exp_ai` 欄，舊 Client 忽略） |
| 舊 | 新 | 1 | `JOIN_ROOM` 回 `ERROR CLIENT_OUTDATED`（`message` 寫需要 `exp_ai_v1`）；不入房、不清檔、不離開港口 |
| 新 | 新（開關關） | — | `AUTH` 沒有 `features`；同「新 × 舊」 |
| 新 | 新 | 建立，帶 `exp_ai_v1`，主題包有 P0 活動 | 房間 `exp_ai = 1`；`RESULT {code, exp_ai: 1}` |
| 新 | 新 | 建立，帶 `exp_ai_v1`，主題包沒有活動 | 降為一般房；`RESULT {code, exp_ai: 0}`，Client 提示「這個主題包沒有實驗委託」 |
| 新 | 新 | 加入 0 | 一般房行為 |
| 新 | 新 | 加入 1，帶 `exp_ai_v1` | 擴充房行為 |
| 新 | 新 | 加入 1，未帶 | 同舊 Client：`CLIENT_OUTDATED` |
| 任一 | 新 | 1，重連 | 能力不在 `AUTH` 協商；一律依房間版本送快照（§6）。若玩家換成舊 Client 重連，舊 Client 忽略不認得的訊息（`client/net/ws.py:88-112` 不檢查類型），只是無法操作實驗；預測窗口與控制閒置的計時保證組不會卡住 |
| — | 退回舊版 | — | 擴充房隨重啟消失；`eai_v1` 依 §3.2 被丟掉；新表舊版不讀不寫 |

`daily`、`fib`、`naval` 帶 `exp_ai_v1: true` 時忽略，房間一律 `exp_ai = 0`。拒絕舊 Client 不沿用 `SETTINGS_LOCKED`。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-19 | 擴充房 `R1`；丙在港口，存檔有 3 燈火 | 丙送 `JOIN_ROOM {code: R1, team: A, fresh: true}`，不帶 `exp_ai_v1` | `ERROR CLIENT_OUTDATED`；丙的存檔仍在；丙仍收得到 `BOAT_BATCH`；`R1` 人數不變 |
| AC-SYNC-20 | `exp_ai_enabled = true`；主題包 P 沒有活動 | 新 Client 以 P 建房並帶 `exp_ai_v1`，再 `LIST_ROOMS` | `RESULT {code, exp_ai: 0}`；清單中該房 `exp_ai = 0` |
| AC-SYNC-21 | `exp_ai_enabled = false` | `AUTH`；再建探險房帶 `exp_ai_v1` | `AUTH` 的 `RESULT` 沒有 `features`；房間 `exp_ai = 0` |

## 6. 重連與被踢

### 6.1 重連訊息順序

`ExpeditionGame.on_reconnect`（現行 `game.py:279-284`）在擴充房對**重連者本人**依序送：

1. `EXP_WORLD`（含 `exp_ai`、`effects`、公開的 `labs`；本人在 `predict`／`operate` 組內時 `chat` 為 `[]`，§7.5 第 4 點；本人所在組仍在 `predict` 時，離組者的位置用凍結值、`shared` 不含暫緩的貢獻，§7.4 第 6 點）
2. `EXP_LAB`（只在本人是某個未關閉組的名單成員時）
3. `EXP_STATE`（含 `private`）
4. `EXP_GUIDE`（P1 才有；P0 不送）

之後照現行送 `EXP_PLAYERS {joined}`（ALL）、`_coop_recheck`、`_states_others`，並對同組其他成員送 `EXP_LAB`。探險不送 `SESSION_SYNC`；architecture §6 的流程圖已同步修正。

### 6.2 被踢下線

現況有兩條路，都**不會**呼叫 `on_disconnect`：

| 路徑 | 現況 | P0 改為 |
| --- | --- | --- |
| 新連線 `AUTH` 時舊連線還在 | `old.kicked = True` 後關閉舊連線（`main.py:274-279`）；舊連線的 `on_disconnected` 因 `kicked` 直接返回（`main.py:289`）；接著對新連線 `on_reconnect` | 維持現行：不送 `EXP_PLAYER_LEFT`，**不**釋放控制權（控制者仍是同一使用者，閒置規則照舊，同 SPEC-EXP-LAB §3.3）；新連線依 §6.1 取得快照 |
| REST 登入踢掉舊連線（`main.py:568-570` → `kick`，`main.py:314-322`） | 舊連線收到 `KICKED`，從 `connections` 移除；玩家仍留在島上、不在 `disconnected`，若新裝置一直不連線就成為「在線幽靈」，關主集合的 `need` 永遠等他 | 探險房改成與斷線相同：`kick` 後呼叫 `game.on_disconnect(user)` 並啟動寬限計時（同 `main.py:302-304`）；之後的 `AUTH` 取消計時並 `on_reconnect`（`main.py:280-286`）。其他模式維持 protocol §8.7「不算離線、不暫停」 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-22 | 雙人組 `operate`，甲已鎖首答 | 甲斷線後在寬限內重新 `AUTH` | 甲收到的訊息類型依序以 `RESULT`、`EXP_WORLD`、`EXP_LAB`、`EXP_STATE` 開頭，`EXP_STATE.private.stage = locked`；沒有 `SESSION_SYNC` |
| AC-SYNC-23 | 甲握有 `sun`（`rev = 2`），乙同組 | 甲從另一條 WebSocket 以同一 token `AUTH` | 乙沒有收到 `EXP_PLAYER_LEFT`，`sun` 的 holder 仍是甲、`rev = 2`；甲的新連線收到 §6.1 順序 |
| AC-SYNC-24 | 同上 | 甲在別處 `POST /auth/login`，之後不再連線 | 舊連線收到 `KICKED`；乙收到 `EXP_PLAYER_LEFT` 與 `EXP_LAB`（holder null）；`grace_sec` 後甲離島，存檔的 `pending` 仍在 |

## 7. 延後結算的伺服器實作

### 7.1 鎖定只記錄

`predict`、`observe` 成功時，單一交易只寫：`exp_lab_actions`、`events`（`EXP_LAB`）、本人存檔（`pending` 新項）。**不改**燈火、`peak`、體力、區域燈火、全島燈火、`attempts`、`log`、`visit`、錯題、`done`，也不產生 `EXP_SHARED`。唯一的道具變化是 `use_charm` 時預扣護符 1 個（SPEC-EXP-LAB P04），與首答鎖同一筆交易。組員收到的 `EXP_LAB` 只把本人的成員 `status` 改成 `locked` 或 `observing`，不含 `choice_id`、`level`。

### 7.2 結算時機

| 觸發 | 條件 |
| --- | --- |
| 揭曉 | 組在 `operate`，holder（`noon_any` 時任一組員）送 `move` 到主題包標為正午的 `value_id`（單人相同） |
| 全組關閉 | 名單成員全部離組、離島或寬限期滿（SPEC-EXP-LAB L15）。「兩人已鎖、無人轉到正午」不設逾時關閉，改用 `lab_noon_any_s`（SPEC-EXP-LAB §5.2） |
| 無人提交 | 全員觀摩或逾時轉觀摩：直接關閉，沒有結算內容，只寫 `closed` 事件 |

### 7.3 單一交易的內容

對名單中每位**已鎖首答**的人（含已離組、離線者；「退出不撤銷已鎖首答」）：

1. 依 SPEC-EXP-LAB 的判準算 `verdict`。
2. 用現有規則算燈火：`lights_delta(level, verdict)`（`game.py:68-74`）、護符（`game.py:789-791`）、`HP_LOSS`（`game.py:33`）、`peak` 與升級（`game.py:826-840`）。觀摩者沒有燈火與體力變化。
3. 區域燈火、`attempts`、`log`、`visit`、錯題依 SPEC-EXP-LAB 與 SPEC-EXP-LEARN。
4. 寫正式 `predicted` 證據；`pending.settled = true`，`awarded` 加上 `lights`、`hp`。證據的 `visit_id` 為鎖定首答當趟的 `visit_id`（`pending.locked_visit`），與結算當下本人是否已回島或在哪一趟、由哪個場次關閉無關；已鎖首答的**每一筆**結算列都適用，含 §3.2 的 `skipped {skip_reason: restart_closed}`。舊存檔的 `pending` 沒有 `locked_visit` 時，沿用寫入當下本人的 `visit_id`。
5. 全島燈火：把所有人的正燈火加總，**只呼叫一次** `_shared_add` 的純函式版本；跨過里程碑時，在線者的燈塔提示與他們的存檔也進同一筆交易。
6. `done` 與開門：P0 的個人完成要等證據與變式（SPEC-EXP-LAB），所以揭曉時通常沒有新的 `done`；但不變式是**任何 `done` 或開門門檻的變化都不得早於該組的結算交易**。

不呼叫會改記憶體的 `_apply`、`_award`；改用 `plan_settlement(lab, now) -> LabPlan`，在工作副本上計算。結算以 `lab.settled` 與每人的 `pending.settled` 保證只做一次；重複觸發（例如計時器又到）時 plan 回空。

### 7.4 結算後的通知（commit 與 apply 之後）

1. 對觸發揭曉的 holder 送 `RESULT {lab, private, result}`。
2. 對每位在線的名單成員（含已離組但仍在島上的人）依序送 `EXP_LAB`（`phase = revealed`，含揭曉值與 `chat` = 島上最近 `CHAT_KEEP` 30 則，§7.5）→ `EXP_STATE`（`private.result` 只含本人）。
3. 對全島送**一則** `EXP_SHARED`。
4. 區域燈火改變影響關主門檻時，依現行 `_states_others` 更新其他人的 `EXP_STATE`。
5. 離線者重連時依 §6.1 取得結果。
6. **離組者提前揭曉的發布閘門**（SPEC-EXP-LAB §2.5）：原組仍在 `predict` 且有組員是 `predicting` 時，P30 的共享變化留在 `lab.departed_shared`，不送 `EXP_SHARED`、`zone_lights`、`boss_ready`。對原組所有仍在組內的成員（含觀摩者）過濾離組者的 `EXP_PLAYERS` 位置更新，§6.1 重連快照也用離組當下的凍結位置；`EXP_WORLD.shared` 本來就不含暫緩的貢獻。原組離開 `predict` 的同一處理步驟內，發布暫緩的變化並補送目前位置。發布內容只含全島合計、門與位置，不帶使用者名稱或判定。

### 7.5 揭曉前的聊天

組在 `predict`、`operate` 時（含單人，同 SPEC-EXP-LAB §3.5 與 L16）：

1. **組員送出**：`EXP_CHAT` 照常成功、照常寫入 `game.chat`（最近 `CHAT_KEEP` 則，`game.py:46`、`:540`），但收件人改為「組外的人 + 本人回顯」，不送其他組員（現行 `_on_exp_chat` 以 ALL 廣播，`game.py:530-541`，要改為 `recipients` 過濾）。
2. **組員收到**：任何人（含組外的人、同組組員）的 `EXP_CHAT` 都不送給仍在組內的成員。不另設暫扣佇列。
3. **補送**：組進入 `revealed` 或 `closed` 時，給每位在線名單成員的那則 `EXP_LAB` 帶 `chat` = 當下 `game.chat`（最近 `CHAT_KEEP` 30 則，依原順序；§7.4 第 2 點）。不再逐則補送 `EXP_CHAT`。
4. **重連快照**：重連者若是 `predict` 或 `operate` 組的名單成員，§6.1 的 `EXP_WORLD.chat` 依第 2 點過濾，送空陣列 `[]`；揭曉或關組時再由第 3 點補上。
5. 互問邀請以 `BUSY` 拒絕。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-25 | 甲、乙同組；丙在島上別處；甲燈火 5、體力 10 | 甲 `predict` 錯誤選項、信心 3 | 三人收到的訊息中 `EXP_SHARED` 為 0 則；甲的 `EXP_STATE` 燈火 5、體力 10；乙的 `EXP_LAB` 只見甲 `locked`，全部訊息不含甲的 `choice_id` |
| AC-SYNC-26 | 甲錯誤信心 3、乙正確信心 2 都已鎖；乙握 `sun` | 乙 `move` 到正午 | 恰好 1 筆交易，含 2 筆 `predicted` 證據；甲燈火 −3、體力 −3，乙燈火 +2；全島恰好 1 則 `EXP_SHARED`（總數 +2），且在交易之後送出；丙只收到 `EXP_SHARED` |
| AC-SYNC-27 | 甲已鎖後 `leave`；乙鎖定 | 乙揭曉 | 甲在同一筆交易結算一次；甲（在線）收到 `EXP_LAB` 與 `EXP_STATE`；之後甲再觸發任何計時器，結算筆數不變 |
| AC-SYNC-28 | 甲、乙都已鎖 | 兩人都 `leave` | 組關閉時結算一次；再次觸發關閉不增加證據列 |
| AC-SYNC-29 | 甲、乙在 `predict`；丙不在組內 | 丙送 `EXP_CHAT "答案是外圈"`；甲送 `EXP_CHAT "我選內圈"`；之後乙揭曉 | 甲的聊天成功（不是錯誤），丙與甲本人收到、乙收不到；揭曉前甲、乙都沒有收到丙的那則；揭曉時甲、乙的 `EXP_LAB`（`phase = revealed`）`chat` 依原順序含這兩則；揭曉後沒有逐則補送的 `EXP_CHAT`（同 AC-LAB-13） |
| AC-SYNC-42 | 甲、乙在 `operate`；丙不在組內 | 丙送 `EXP_CHAT "答案是外圈"`；乙斷線後重連；之後乙揭曉 | 乙重連收到的 `EXP_WORLD.chat` 為 `[]`，重連快照中沒有任何訊息含 "答案是外圈"；丙重連時 `EXP_WORLD.chat` 照常含該則；揭曉時乙的 `EXP_LAB.chat` 含該則 |
| AC-SYNC-43 | 甲、乙、丁同組在 `predict`；甲已鎖後離組，P30 答對 +2，並離開實例走到別處；乙 `predicting`；丁斷線 | 丁在窗口內重連；乙鎖定使預測關閉 | 丁重連收到的 `EXP_WORLD`：`shared` 不含 +2、甲的座標等於離組當下、沒有 `boss_ready`；第三者戊（不在組內）在同一時刻的快照含甲的新座標，但**不含** +2（SPEC-EXP-LAB §2.5 發布閘門：暫緩期間任何人都看不到）。預測關閉的同一處理步驟內，乙與丁恰收到一則 `EXP_SHARED` 與甲的 `EXP_PLAYERS` 新位置；所有訊息不含甲的 `choice_id`、`level`、`verdict` |
| AC-SYNC-30 | 甲、乙都已鎖；注入下一筆交易失敗 | 乙 `move` 到正午；移除注入後以同一 `action_id` 重送 | 第一次 `STORAGE_RETRY`，`sun` 角度不變、沒有 `EXP_SHARED`；重送後結算一次 |

## 8. 計時器

探險目前沒有房間計時器（只有砲戰的 `_ticker`，`main.py:240-256`）。P0 新增：

- `ExpeditionGame.next_deadline() -> float | None`（用 `self.clock`，`game.py:202`，測試可注入）與 `on_timer(now) -> list[LabPlan | Outbound]`。
- Hub 每個擴充房一個截止時間 task：每次 dispatch 後重新設定；到期時取房鎖、呼叫 `on_timer`，`LabPlan` 走 ADR-0001 的交易，失敗依 ADR-0001 §5.4 重試。
- 需要截止時間的：預測窗口 `lab_predict_window_s`（到期時一併發布離組者暫緩的共享變化，§7.4 第 6 點）、直接看正午 `lab_noon_any_s`（到期推 `noon_any: true`，L14）、離組續做的掛機上限 `lab_departed_hold_s`（SPEC-EXP-LAB §2.5 收尾點 ④）、關主邀請 `boss_invite_timeout_s`、交易重試 `storage_retry_s`。開放開始 `lab_start_open_s` 與控制閒置一樣不設截止時間、不推送，`start` 時由 Server 判定。只改公開布林的轉移不寫資料庫，不需交易。
- **控制閒置不設截止時間、不推送**（SPEC-EXP-LAB L13）：快照帶 `idle_ms`，Client 自行倒數；`take` 時 Server 以注入時鐘判定 `clock() − idle_since ≥ lab_control_idle_s`（未滿回 `BUSY`）。
- 房間銷毀時取消這個 task（§10 的取消規則）。

**斷線寬限也走注入的時鐘**（學習分析的 `visit_ended`、`encounter_left`、L15 的「寬限期滿關組」都依賴它）

現行 `_grace_timer` 直接 `await asyncio.sleep(self.settings.grace_sec)`（`main.py:258-269`），測試只能真的等 60 秒或改設定。P0 改為：

| 項目 | 規格 |
| --- | --- |
| 時鐘來源 | `Hub(clock: Callable[[], float] = time.monotonic, sleep_until: Callable[[float], Awaitable[None]] | None = None)`。房間內的 `ExpeditionGame.clock`（`game.py:202`）由 Hub 建立遊戲時傳入同一個 `clock`，兩者不得各自取時間 |
| 截止時間 | `on_disconnected` 記 `grace_deadline[user] = clock() + grace_sec`（取代只存 task）。`AUTH` 重連或 REST 踢除後重連時刪除 |
| 觸發 | 擴充房：寬限到期併入上面的房間截止時間 task，`ExpeditionGame.next_deadline()` 回傳 `min(實驗截止, 斷線者的寬限截止)`，`on_timer(now)` 對到期者執行現行 `on_grace_expired` 與離島流程（`main.py:262-267`）。其他房：保留每人一個 task，但等待改用 `sleep_until(deadline)`，醒來後再以 `clock() ≥ deadline` 確認 |
| 測試介面 | 假時鐘 `FakeClock` 提供 `advance(s)`；`sleep_until` 由它實作成「時鐘到達才完成」的 future。`await fake.advance(61)` 後，所有到期的寬限與實驗計時都已在房鎖內處理完，不需真的等待 |
| 順序 | 同一時刻多個到期：先寬限（離組會改變名單），再實驗截止；同類依 `user` 字典序，結果可重現 |
| 交易 | 寬限期滿造成的關組結算與 `visit_ended`、離島存檔同一筆交易（ADR-0001）；失敗依 `storage_retry_s` 重試，期間玩家仍算離線、不在名單計時內重複觸發 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-31a | `FakeClock`；甲、乙同組，甲已鎖、乙握 `sun`；`grace_sec = 60` | 乙斷線；`advance(59)`；`advance(2)` | 59 秒時乙仍在名單、沒有 `visit_ended`；61 秒時乙離島，同一筆交易寫入乙的 `encounter_left (left_reason = visit_ended)` 與 `visit_ended (end_reason = grace_expired)`；甲收到的 `EXP_LAB.members` 不再有乙；整個測試實際耗時 < 1 秒 |
| AC-SYNC-31b | 同上 | 乙斷線；`advance(30)`；乙重新 `AUTH`；`advance(60)` | 乙沒有離島；沒有 `visit_ended`；`visit_id` 不變 |
| AC-SYNC-31c | 甲、乙同組，乙已鎖首答 | 乙離島（P09 departed），在組關閉前回到**同一座**島（新的 `visit_id`）；之後組關閉（L15） | 乙的 `predicted` 證據帶**舊**的 `visit_id`（鎖定當趟）；新一趟的 analysis 不計這筆首答；乙恰好 1 筆結算 |

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-31 | 注入時鐘；預測窗口 30 秒，甲已鎖、乙未表態；注入下一筆交易失敗 | 時鐘到 30 秒 | 乙仍在 `predicting`；1 秒後重試成功，乙轉為 `observing`、組進入 `operate`；乙的燈火與體力不變 |

## 9. 關主隱私（B10）

只適用擴充房；一般房維持現狀（`backend/tests/test_expedition_coop.py:101` 與 `client/web/js/mock_explore.js` 依賴逐人 `last`，需依 `exp_ai` 分支）。

### 9.1 回合內不推燈火增量

- `_award` 在關主戰中（`"battle" in cur`）不呼叫 `_shared_add`（`game.py:840`），改把實際正燈火累加到 `b["shared_pending"]`。本人的 `EXP_STATE` 照常只送本人。
- `_battle_resolve`（`coop.py:216-252`）在送出本回合的 `EXP_BATTLE` 之後，以 `shared_pending` 呼叫一次 `_shared_add`，送一則 `EXP_SHARED`，並清零。
- 戰鬥未經結算就結束（`_battle_leave` 全員離開、`_battle_end`，`coop.py:254-290`）時，在 `_battle_end` 補做同一件事。

### 9.2 `battle` 快照

- `_battle_public`（`coop.py:192-195`）在擴充房回傳 `last: []` 與 `last_damage`（上一回合全隊總傷害）。`RESULT` 內巢狀的 `battle`、`EXP_BATTLE`、遭遇的 `public.battle` 全部套用。
- `members[].answered` 保留（等待提示需要）。燈火延後後，作答先後不再對應燈火變化。
- **已知、可接受的洩漏**：`members[].alive` 變 false 近似「信心 3 答錯」（`HP_LOSS[3] = 3`）；兩人局可由 `last_damage` 減去自己的傷害推知隊友；體力歸零時 `_knock_out` 廣播位置（`game.py:924-931`）。規格與 SPEC-EXP-LAB 明寫這三項，不承諾完全匿名。

### 9.3 邀請：「先不參戰」與逾時

現行 `_rally_check` 要求所有在線者都到（`coop.py:108`），實驗中的人不會到，關主永遠開不了。擴充房改為：

- `need = online − excused`。`_rally_public` 增加 `excused: [user]`，`need`、`min`、`max` 都以新的 `need` 計。
- 擴充房所有未到場者都能選擇先不參戰，包括自由探索、讀回饋、互問與實驗中。已到場者沿用離開集合。一般房維持原規則。
- 新增 Client 訊息 `EXP_RALLY_SKIP {encounter_id}`：立即列入 `excused`，回 `RESULT {rally}`。
- 首次 `EXP_RALLY` 起算共用 `boss_invite_timeout_s`，到期仍未到場者列入 `excused`。遲到者與重連者可趕上本次集合但不延長期限。僅有已到場者時以該名單開戰，零人時撤銷集合並取消計時。離線不列入 need。
- 開戰前，被排除的人仍可 `EXP_INTERACT` 關主加入集合；實驗中加入即離組（等同 `leave`，保留已鎖首答）。其他遭遇按原退出條件處理，不強迫關閉。
- 開戰後名單固定（現行 `_battle_start`）。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-32 | 擴充房，甲、乙合作關主戰第 1 回合 | 甲先答對（信心 3）；乙稍後答對 | 乙答之前：甲、乙、場外丙收到的訊息沒有 `EXP_SHARED`，所有 `EXP_SHARED.total` 與開戰前相同；乙答後：恰好 1 則 `EXP_SHARED`，排在本回合 `EXP_BATTLE` 之後；所有 `battle` 的 `last` 為 `[]`、`last_damage = 4` |
| AC-SYNC-33 | 一般房，同樣操作 | 同上 | 現行行為：甲答完立即有 `EXP_SHARED`，`last` 逐人列出 |
| AC-SYNC-34 | 注入時鐘；甲、乙在 `predict`；丁在島上別處；丙發起關主集合 | `t = 1` 甲送 `EXP_RALLY_SKIP`；乙不回應；丁走到集合 | `t = 1` 起 `need` 不含甲；`t = 29.9` 仍含乙；`t = 30` 不含乙，丙、丁到齊即開戰；若乙在 `t = 20` 走到集合，乙離組、`pending` 仍為 `locked` |
| AC-SYNC-34a | 甲集合，乙看證據卡，丙探索，丁在 T−1 秒登島 | 乙略過，丙不動，丁另測有無到場 | T 秒甲與已到場者開戰，乙保有證據，不等丙丁。甲若在其他人到場前離開則取消。一般房仍等所有在線者 |

### 9.4 關主戰一定有進展（W5t）

等待名單 W＝還在場（`alive`）、本回合還沒定（不在 `answered`）的人。進行中的戰鬥 W 一定不空（W 空了就結算這一回合），W 上每個人一定屬於下表其中一列；「截止時間」那一欄有值的，一定出現在 `next_deadline()`，Hub 在每次 dispatch 與寬限變動後重排（§8）：

| 狀態 | 誰結束它 | Server 的截止時間 |
| --- | --- | --- |
| 多人房（開戰名單 ≥ 2）選方式中（`offered`） | 本人送 `free`／`compose`／`skip`；不選則 Server 記 `timeout`（到期時離線記 `disconnected`） | （第一次 `ready`，或送出 + `boss_mode_ready_grace_s`）+ `boss_mode_timeout_s` |
| 單人選方式中 | 本人 | 沒有（單人不限時，SPEC-PROTO G08） |
| 已選 `free`／`compose`，或不是「講」的回合：等作答 | 本人作答；AI 判定中則 AI 結果或備案（§10） | 沒有作答時限 |
| 離線，「講」的回合還沒定（選方式中，或已選 `free`／`compose` 還沒作答；關主方式開關開著） | 留在戰鬥裡。回來之後同上一列；選方式中的倒數照走，到期記 `disconnected`；寬限期滿離島，離島即退出戰鬥（`_battle_leave`）；回合結算時仍離線就在結算時退出（`boss_drop_disconnected`） | `grace_sec`（選方式中另有上面的倒數） |
| 伺服器端轉移交易失敗的退避中 | 計時器在退避到期時重試，超過 `storage_retry_max` 次凍結那個轉移 | `storage_retry_s` |

不在 W 上的離線者（W5u）：

- 不是「講」的回合、還沒作答就離線：立即退出這場戰鬥（expedition.md §6.1「離線，視同退出」），不進 W。關主方式開關關著時，任何回合離線都立即退出（現行）。
- 本回合已經定了（`free`／`compose` 作答、跳過、逾時，或不是「講」的回合已作答；關主方式開關開著）才離線：已在 `answered`，不在 W、不加任何截止時間，不拖延別人。人留在戰鬥裡（`alive`）直到這一回合結算，他的作答照常計入這一回合的傷害（SPEC-PROTO G08「重連」「已作答者照現行等待結算」）：
  - 結算前回來（重連、被同帳號登入踢掉後新連線連上、對帳失敗重載本人 `reload_player`）：仍在戰鬥裡，`EXP_WORLD` 之後收到戰鬥副本 `EXP_BATTLE {encounter, battle, …}`（同重連）。
  - 結算時仍離線：結算時退出（`boss_drop_disconnected`，同上一段的「講」的回合）。這一回合打倒關主時他是參戰者（存檔記一筆、學習事件各一次，與在線時相同）；撤退時同在線者。
  - 寬限期先到：離島即退出戰鬥（`_battle_leave`），他這一回合的作答不再計入；剩下的人都定了就結算。
  - 自己按「離開」：照舊立即退出。
  - 剩下沒定的最後一人離開或離線（其餘都已作答、離線）：照常結算；結算後沒有在場的人就撤退，戰鬥結束、不留任何等待。

不會被關在外面：W 上連線中的人，「最少的合法動作」（選方式中按跳過、其他時候作答）一定被接受並讓他離開 W；截止之後才到的選擇回 `ALREADY_SUBMITTED`，此時計時器一定已經或馬上記下逾時。

上限：

- 全員離線：`grace_sec`（加交易退避）內結束。全員照最少的合法動作走：`BOSS_MAX_ROUNDS`（8）回合內結束。
- 連線中的人不作答，戰鬥就等他（沒有作答時限）。這是規則，不是卡住；Client 端的計時（例如壓測工具的 180 秒）要扣掉這段。
- 「講」的回合最多 4 回合（題型不連續重複；有階段時「講」只在第一階段）。玩家都立即作答、但每個「講」回合都有人不選時，Server 自己等的時間最多 4 ×（`boss_mode_ready_grace_s` + `boss_mode_timeout_s`）：預設 140 秒，壓測設定（4 秒、1 秒）20 秒。每一次「選定後離線、沒有回來」另加最多 `grace_sec`（預設 60 秒），每一次交易退避最多 `storage_retry_s` × `storage_retry_max`（預設 30 秒）。

### 9.4.1 斷線保留與隊友多等上限（W6-2，裁定 W6-R7、W6-R8）

擴充房的所有關主戰都適用，與 G08 旗標無關；取代上一節「不在 W 上的離線者（W5u）」與「離線，講的回合還沒定」兩列裡「立即退出」「結算時退出」的部分。一般房照舊（離線即退出）。

- **保留**：參戰者離線後留在戰鬥裡（`alive`），直到島上的斷線寬限 `grace_sec`（60 秒）期滿才退出（`_battle_leave`，不扣不給）。任何題型都一樣。
- **本回合**：W（還在場、本回合有題、還沒定的人）裡只剩離線者，且至少一位參戰者在線時，起算全隊這一回合的**合計**額度 `boss_offline_wait_s`（`lab_cfg`，預設 10 秒，試玩值）。有人回來就停表（剩餘額度凍結），再離線接著扣，不重置。額度用完時，W 上每位離線者記 `unanswered {unanswered_reason: disconnected}`（任何題型；`answered` 裡 `damage 0`），不呼叫 `_apply`：不算答錯、不扣血、不扣燈火、不進日誌、錯題與到期複習，不算個人學習機會。然後照常結算。原有較早的截止（選方式倒數）照原樣，先到先算。截止含等號：`now ≥ 截止` 即用完；回來的請求與計時器同一時刻到，先記用完再處理回來。
- **後續回合**：出題時仍離線的參戰者這一回合**不出題、不等他**（`b["out"]`；本人副本 `sitting_out: true`），回來之後從下一回合起照常出題。已作答後才離線：已在 `answered`，不拖延，回合照常結算，他的作答照常計入。
- **全員離線（含單人）**：沒有在線的參戰者時額度不走、選方式倒數不記逾時、回合不推進；保留到寬限期滿，各自退出，最後一人退出時撤退。出題時沒有任何在線的參戰者 → 這一回合暫停出題（`held`），第一位回來的人回來時才出題。
- **畫面**：`battle.members[].offline: true`（離線的參戰者）；有本回合有題、還沒定的離線者時才有 `battle.offline_wait = {users, left_s, running}`（`users`：這些人，不會是空的；`left_s`：剩餘額度，無條件進位；`running`：是否在扣）。狀態切換（開始扣、停表、用完）時送一則 `EXP_BATTLE` 給在線的參戰者。共用快照，不含任何人的題目或作答。
- **事件**：額度用掉 > 0 的回合結算時，替每位在線、在等的參戰者寫一筆 `boss_waited {round, offline_wait_ms}`（不評量；欄位見 SPEC-EVENT，learning W6-5 的 p90 用）。離線者本人寫 `unanswered`。
- **上限**：每回合在線者最多多等 `boss_offline_wait_s`；8 回合合計 ≤ 80 秒（預設）。
- **不出題的人**（`out`）：出題時清掉本人上一回合的題目（`current.key`、`question` 為空）；這一回合他的 `EXP_ANSWER`、提示卷、`EXP_BOSS_MODE`（含 `ready`）一律 `WRONG_STEP`，不扣卷、不改任何狀態。
- **沒有人有題（重新出題）**：任何變化（離開、體力歸零、寬限期滿、被踢、回來）之後，若 W 是空的、這一回合沒有人作答過、而且有在線的參戰者 → 立刻替在線的參戰者重出這一回合（回合數不變，照這一回合原本的題型輪替起點）；教材不足 → 跟結算時一樣撤退（`reason: material_shortage`）。只有「在場的人全離線」時 W 才可以是空的（不變式）。
- **額度已是 0**（設定為 0，或用完時沒有人在線來不及記）：一旦該開始扣就立刻記用完。斷線時先記已經到期的，再停表。`boss_offline_wait_s` 設定必須 `>= 0`（`FEYNRUTA_BOSS_OFFLINE_WAIT_S`，否則啟動失敗）。

### 9.5 關主戰快照與還原（W6-1，裁定 W6-R1～R6）

介面（lab-engine 提供，backend-core 儲存；只在擴充房）：

- `game.boss_dirty: set[str]`：狀態變了的關主戰 `encounter_id`（開戰、出題、選方式、作答鎖定、回合結算、成員離開或離線、結束）。backend-core 在 `take_saves()` 之後讀，與同一次 dispatch 的存檔同一筆交易寫入，提交後自行清空；交易失敗就留著，下次再寫。
- `game.boss_snapshot(encounter_id) -> dict`：純 JSON。頂層可讀欄位 `v`（1）、`battle_id`（整場不變，還原後沿用）、`encounter_id`、`pack_id`、`pack_revision`、`members`、`rev`（每次變動 +1）、`over`。其餘不透明：回合狀態（體力、回合、階段、上一題型、`answered`、`modes`、`out`、額度剩餘秒數）、每位成員本人的題目、答案鍵、首答、方式、`pick_reason`、組句卡與遊戲亂數狀態。所有時間存**剩餘秒數**，停機時間不計入。`over: true`（已結束或不認得）→ 刪除該列。
- `game.boss_restore(snapshot, user) -> list[Outbound]`：在認領的島 `add_player` 之後呼叫。第一次重建戰鬥，之後每位進島的成員各呼叫一次。回傳本人的副本（重連副本加 `restored: true`）。`v` 不認得、`pack_revision` 不同、不是成員、這座島的同一關主已開或忙碌 → `ValueError`（backend-core 刪除該列，不扣不給）。計時從那位玩家載入完成（這次呼叫）起繼續；還沒回來的成員視為離線（§9.4.1），從認領起算 `grace_sec` 沒回來就退出。
- 實作細節（W6-1，lab-engine）：
  - `boss_dirty` 每次讀取時比對每一場的狀態指紋（回合狀態與成員本人的題目、方式、作答；不含亂數與剩餘秒數），變了就 `rev + 1`、加入集合；結束的戰鬥加入一次，之後 `boss_snapshot` 回 `{v, battle_id, encounter_id, rev, over: true}`。`boss_snapshot` 不改任何狀態，同一狀態呼叫兩次結果相同（剩餘秒數依呼叫當下計算）。
  - 遊戲亂數：快照存這一場當下的亂數狀態；還原的戰鬥之後抽題用自己的亂數（照快照接著抽），不用新島的房間亂數。進行中的戰鬥照舊用房間亂數。
  - 計時：額度在扣時存剩下的秒數（停表）；選方式的 `sent_at`／`ready_at` 存成相對秒數。還原時（第一位登島的人載入完成）接著算。
  - 還沒回來的成員：視為離線（§9.4.1），從認領起算 `grace_sec` 還沒登這座島就退出（不扣不給）。他的題目留在伺服器，回來時原樣接回。
  - 判定中（等 AI 結果）重啟：結果已遺失，那位玩家回到可作答（不在 `answered`、草稿不存伺服器）。
  - 快照頂層 `members` 只列**還在場**（`alive`）的成員：已離開或被擊倒的人不會被 Hub 認領這一列。認領時這位玩家已不在場或正在別的遭遇 → `BossRestoreRefused`（`LookupError`，**不是** `ValueError`）：在任何狀態改變之前拋出，Hub 放開認領、保留該列（照 §9.6 第 4 點「其他例外」）。已重建後才登島、不能接回的人：已離開或被擊倒回空清單；正在別的遭遇 → `ValueError`（Hub 只記錄，不刪列）。
  - 在島上但沒有接回這一場的成員（例如以「重新開始」登島）算**離線**（§9.4.1），不出題、不收戰鬥推送。例外：戰鬥結束時全島都收到的那一則 `EXP_BATTLE {encounter_id, battle: {won: true, …}, gate_opened}`（同沒有重啟時被擊倒的成員；W6-10 驗收，協調者裁定）照常收到。
  - **兩段快照與明確標記（W6-P1；推翻上面「純 JSON 一整份」與「每次讀取比對指紋」）**：
    - `boss_snapshot(eid)` 回 `{v: 2, battle_id, encounter_id, pack_id, pack_revision, members, rev, over, static_rev, static, state}`。結束：`{v: 2, battle_id, encounter_id, rev, over: true}`（不變）。
    - `static`：JSON **字串**，一回合大約變一次的部分：亂數狀態、每位成員本人的題目、答案鍵、`public`、組句卡與另一題（`free_question`、`compose_*`），內含自己的 `static_rev`。只在這些物件被換掉（出題、換題、方式回合發題）、回合或亂數物件換了時重組，`static_rev + 1`；沒變就回**同一個**字串物件。亂數存的是重組當下的狀態（還原後從這裡接著抽，跟 v1 一樣是合法的接續，不保證與沒重啟時抽到同一題）。`static_rev` 每場從 1 起，還原後接著快照的值往上加，同一個 `battle_id` 不會有兩份內容同號。
    - `state`：小的 dict `{battle, players}`：戰鬥本體（不含亂數）與每位成員的小欄位（方式、作答、判定中等），不含任何題目或答案鍵；不經過 JSON 來回、不深拷貝大物件。
    - `pack_revision` 每局算一次（快取）。
    - `boss_restore(snap, user)` 收 Hub 接回的 v2（`static` 是字串或已解開的 dict），`static` 裡的 `static_rev` 必須等於列上的 `static_rev`，不等或沒有 `static` → `ValueError`（Hub 刪列）。仍收舊的 v1 一整份快照。
    - `game.boss_active`：便宜的閘門（O(戰鬥數)，不算指紋）：有擴充房的關主戰，或結束的戰鬥還在 `boss_dirty` 裡沒回報。`False` 時 Hub 不讀 `boss_dirty`、不做任何關主的事。
    - `boss_dirty`：會改狀態的入口（`handle`（`EXP_MOVE` 除外：身上有遭遇時移動是 no-op）、`add_player`、`remove_player`、`on_disconnect`、`on_reconnect`、`resync`、`on_grace_expired`、`on_leave`、AI 結果／失敗／重試、`on_timer_giveup`、關主戰截止時刻到了的 `on_timer`、`boss_restore`）把碰到的戰鬥記下來（使用者入口：這個人所在的戰鬥；其他：全部；回傳 LabPlan 時 `apply`／`outbound` 之後再記全部）。讀取時只替記下的戰鬥算一次指紋（變了才 `rev + 1`），另外便宜地檢查新開與消失的戰鬥。沒有人碰：不算任何指紋。
    - 測試用 `boss_dirty_missed()`：全部重算指紋並重組 static 比對，回報漏標的戰鬥；liveness fuzz 每一步都查（I5）。
    - 成本（`tools/bench_boss_round.py`，4 人、每回合 4 次作答＋20 次移動，同一台機器）：關主相關 CPU 每回合 2357 → 499 µs（約 21%），寫出的資料每回合約 53 KB → 17 KB（static 每回合寫一次）。
  - 提交通知遺失：由 Hub 的提交標記處理（§9.6），已提交的那一次照成功套用 flush，不會再寫同一批證據。`boss_mark_written` 不再被 Hub 呼叫。
  - **重啟前已結算回合的 XP（W6-D2；W6-R1「結算只生效一次」）**：探險 XP 只在離開時寫進這一趟的報告一次（`xp` 取 `visit_lights`），舊一趟的報告隨行程消失。所以戰鬥本體帶每位成員**這一場**累計的燈火變化 `xp: {user: n}`（和 `visit_lights` 同一個來源，跨程序累計；舊快照沒有就是 0）。重建時把它當成「之前的程序已拿到」的基數；接回時本人的 `carried_xp` **設成**（不是加上）這個基數，所以重複接回、再重啟一次（快照帶的是總和）都只算一次。本人這一趟的報告寫出時（離開房間、寬限到期移出），每一場的 `xp` 都拿掉這個人：已寫進報告的不會再被帶到下一次快照。報告的 `xp = max(0, visit_lights + carried_xp)`；接回後沒再作答就離開，參與摘要的 `xp` 也是 `carried_xp`（原本是 0）。`carried_xp` 不算這一趟的作答、燈火、回饋或學習統計（`visit.lights`、`stats` 不變）。沒有接回的人（「重新開始」、在別的島、寬限到期）不給，同 W6-R3。重啟弄丟的探索 XP 不在範圍內。
  - `boss_flush()`：緩衝中的事件包成 LabPlan（與計時器的寫入同一路徑）；只在 `apply` 清空，提交失敗時下一次回同一批（同 `event_id`）再加上新的；沒有東西 → `LabPlan.noop()`。
- 結算只生效一次：已作答的燈火與體力已隨當時的存檔寫入，還原不重算；`answered` 原樣還原，回合只結算一次。草稿不存在伺服器，只還原已鎖定的作答。快照內容只送本人，不進任何廣播、log 或別人的 REST（W6-R5）。

### 9.6 關主戰跨重啟：儲存、認領與登島（W6-1，backend-core；W6-R1–R6）

推翻 w5-g08-lab.md §3／§6「重啟即結束」。房間照舊不跨重啟（W6-R2）；跨重啟的只有擴充房（`exp_ai = 1`）的關主戰。快照內容與 `boss_dirty`／`boss_snapshot`／`boss_restore` 由 lab-engine 定義（§9.5）；本節是 Hub 與資料庫的部分。

**表**（寫在 `_SCHEMA`，只新增，不改版本；§2.4 第 5 點之 7）：

```sql
CREATE TABLE boss_battles (
    battle_id     TEXT PRIMARY KEY,          -- 快照的 battle_id，整場戰鬥（含還原後）不變
    pack_id       TEXT NOT NULL,
    pack_revision TEXT NOT NULL,
    members_json  TEXT NOT NULL,             -- 開戰時的成員（JSON 陣列），認領時比對
    rev           INTEGER NOT NULL,          -- 快照的 rev
    static_rev    INTEGER NOT NULL DEFAULT 0,-- 這一列配對的 static 版本（§9.5 v2）
    state         TEXT NOT NULL,             -- 快照去掉 static 的部分；不透明，任何廣播、日誌、他人的 REST 都不得出現（W6-R5）
    owner_session INTEGER,                   -- 正在跑這場戰鬥的場次；NULL = 等待認領
    started_at    REAL NOT NULL,             -- 第一次寫入的時刻（注入時鐘）；24 h 期限從這裡算
    updated_at    REAL NOT NULL
) WITHOUT ROWID;
CREATE TABLE boss_battle_static (            -- W6-P1：大段（約一回合變一次），static_rev 變了才寫
    battle_id  TEXT PRIMARY KEY,
    static_rev INTEGER NOT NULL,
    static     TEXT NOT NULL                 -- 不透明，同上
) WITHOUT ROWID;
-- 觸發器：刪 boss_battles 的列時一併刪 static（over、關閉、清除、已結束場次，任何一條路徑都兩段一起刪）
```

**兩段（W6-P1）**：`boss_snapshot` v2（§9.5）交出 `static`（快取的 JSON 字串、`static_rev`）與小的 `state`。每次轉移只 upsert `boss_battles`（不含 static）；`static_rev` 與本房間**已提交**的不同（開戰、新回合、認領後第一次寫）才在同一筆交易另寫 `boss_battle_static`，且只在本場次擁有該列時寫（`INSERT … SELECT … WHERE EXISTS(owner = 本場次)`）。「已提交」只在交易成功（或標記查到）後才前進，所以失敗重試會再帶 static。讀取以 `static_rev` 相等為條件 join；不相等就不給 static，`boss_restore` 以 `ValueError` 拒絕、Hub 刪列。認領時取回的 static 視為已寫。啟動時，今天分支建立、仍是單段（有 `snapshot` 欄）的 `boss_battles` 直接換成兩段的表（未發布，列不保留）。v1 單段快照（沒有 `static`）照寫在 `state`。

**寫入**（同一筆交易，W6-R2）：擴充房的一次派送（玩家動作、計時器、離島、斷線）之後 `game.boss_dirty` 非空（W6-P1：先看 O(1) 的 `game.boss_active`，為假就不讀 `boss_dirty`、不做任何關主戰的事；每次派送最多讀一次 `boss_dirty`，讀到的集合直接交給提交），Hub 在送出**任何**東西（請求者的 `RESULT`、隊友的推送）之前開一筆交易，內容是：

1. `game.boss_flush()`（LabPlan）：緩衝中的證據事件與 `lesson_attempts`；
2. `take_saves()` 取出的全部存檔；
3. 這個場次還沒寫的 `xp_items`（之後收尾只寫剩下的；`floor` 照舊以全部總和計算）；
4. 每個 dirty 的 `encounter_id`：`over: true` → `DELETE … WHERE battle_id = ? AND owner_session = 本場次`；否則 upsert，`ON CONFLICT (battle_id) DO UPDATE … WHERE owner_session = 本場次`（別的場次已認領的列，舊島不會再蓋掉）。

提交成功後才清 `boss_dirty`、套用 LabPlan、送出 `RESULT` 與推送。失敗（`StorageError`）：記憶體的戰鬥狀態不回滾。存檔、XP 指標、`boss_dirty` 留著，下一次派送（計時器或任何動作）再寫。請求者收到 `STORAGE_RETRY`；這次的推送暫存在房間，下一次提交成功後依序先送。重送時，Hub 先重試這筆提交；成功後送出暫存的推送，並給請求者 `boss_on_reconnect` 的本人戰鬥副本（畫面回到已作答），再交給狀態機（重送的答案得 `ALREADY_SUBMITTED`，表示已收下，不是錯誤）。`boss_flush` 與 `boss_snapshot` 在提交失敗後的下一次呼叫必須交出同樣的內容（緩衝只在 apply 清除、快照是純函式）。所以玩家在作答寫入資料庫之前看不到判定，崩潰後也不能看過判定再答一次。`boss_dirty` 為空的派送與一般房照舊。

**提交標記（通知遺失，同 §4.2 的帳本）**：每次嘗試在同一筆交易寫一列 `exp_lab_actions (session_id, username = '', action_id = 'boss-<序號>', lab_id = 'boss', action = 'boss_commit')`，序號每次嘗試加一，所以重試不會撞鍵。`StorageError` 時 Hub 查這一列：有 → 其實已提交，照成功處理（XP 與存檔指標前進、套用 flush、清 dirty、送出暫存）；沒有 → 照失敗處理、之後重試；查詢本身失敗 → 未核對：下一次寫入（任何動作、計時器、收尾重試）前先再查，查到結果才繼續，**不盲寫**。`over` 那一筆也一樣（標記與戰鬥列無關）。房間收尾（XP、結束場次）等未核對與未寫入的那一筆處理完才做。計時器的轉移（`on_timer` 交出推送與一個 LabPlan，例如離線倒數、離線額度到期）：關主戰有待寫時，那個 LabPlan 就當作這一筆的 flush，和快照、存檔、XP 同一筆交易提交，推送在提交之後送；不再另外呼叫 `boss_flush`（W6-D1：同一批事件不寫兩次）。標記隨 `exp_lab_actions` 的保留規則清除（§2.5）。

**啟動**：`init()` 之後執行 `UPDATE boss_battles SET owner_session = NULL`。上一個行程的戰鬥全部變成可認領，包含「認領後、還原前」當掉的那一場。

**登島與認領**（擴充房、本人 `add_player` 之後，持有房鎖；`fresh`「重新開始」登島不認領、不還原，列留給其他成員）：

1. 房間已還原過、本人是那場的成員 → 以同一份快照呼叫 `boss_restore(snapshot, user)` 重新接上（W6-R3：其他成員只能進這座島）。
2. 否則查 `owner_session IS NULL`、`pack_id` 相同、本人在 `members_json` 內的列（最多一列，取 `updated_at` 最新）。`started_at` 超過 24 h 或 `pack_revision` 與本島主題包不同 → 刪除，不扣不給（W6-R3）。
3. 認領：`UPDATE boss_battles SET owner_session = 本場次 WHERE battle_id = ? AND owner_session IS NULL`，影響 1 列才算成功。SQLite 寫入是序列的，兩座島同時認領只有一座成功；失敗的那座什麼都不做。
4. 認領成功 → `boss_restore(snapshot, user)`，回傳的推送只給本人，在 `add_player` 的推送之後送出。`ValueError`（版本、主題包、成員不符；本島沒有那個關主遭遇、概念不同，或已經開戰）→ 刪除該列，不扣不給。`BossRestoreRefused`（這位已離開、被擊倒或在別的遭遇；正常情況）→ 放回 `owner_session = NULL`、保留該列，記 info。其他例外 → 放回 `owner_session = NULL`，只記例外型別。
5. 進了別座島的成員：沒有任何還原訊息，可正常開新戰（新戰鬥有新的 `battle_id`）。

**關閉與維護**：戰鬥在遊戲中結束（贏、撤退、全員離開）時，`over: true` 的快照在同一筆交易刪除該列。遊戲已結束（最後一人離開）而最後那一筆沒寫進去：同 `_final_retry`，每 `storage_retry_s` 重試、最多 `storage_retry_max` 次，存檔與刪列不隨房間丟掉。安全網：啟動時（清成 NULL 之前）與每小時清除，刪掉擁有者場次已有 `ended_at` 的列。**正常關機（SIGTERM）不刪**：關機不經過遊戲內的結束，計時器與寬限 task 被取消，最後一次提交的快照留著等認領。每小時的清除（§2.5）刪掉 `owner_session IS NULL` 且 `started_at` 超過 24 h 的列。

**負載**：每次戰鬥轉移多一條小 upsert（`state`），static 約一回合一次；存檔、證據、提交標記併成同一筆交易（一次轉移一筆交易，不另開）。§11.3 門檻不變；每回合（4 人）的交易數、寫入位元組與 CPU 由壓測量測並記錄。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-45 | 擴充房，甲、乙在關主戰；甲已選方式並送出第一個答案 | 以同一個資料庫重建 Hub，甲登上新的擴充島 | 交易在甲收到 `RESULT` 前已提交；`boss_battles` 1 列、`owner_session` = 新場次；甲收到 `boss_restore` 的本人副本；乙沒有收到任何含甲題目或答案的訊息 |
| AC-SYNC-46 | 同一列等待認領；甲、乙各在不同的新島 | 兩座島同時認領 | 恰好一座成功；另一座沒有還原訊息、可開新戰 |
| AC-SYNC-47 | 認領已提交，`boss_restore` 前行程被殺 | 重新啟動、甲再登島 | 該列可再被認領並還原 |
| AC-SYNC-48 | 列的 `started_at` 為 25 h 前，或 `pack_revision` 不同 | 甲登島 | 列被刪；沒有還原、沒有扣分或燈火 |
| AC-SYNC-49 | 戰鬥轉移的交易注入 `StorageError` | 甲送出答案 | 甲收到 `STORAGE_RETRY`，沒有 `RESULT`；隊友沒有推送；下一次提交成功後才送出 |
| AC-SYNC-50 | 實際的 Server 行程，在關主戰中 | 分別以 SIGTERM 與 SIGKILL 停止，再啟動 | 兩種情況該列都還在，登島後還原 |
| AC-SYNC-51 | 戰鬥在遊戲中結束 | — | 同一筆交易刪除該列（兩段都刪） |
| AC-SYNC-52 | v2 快照，同一回合內數次轉移 | 甲、乙依序作答 | static 只在第一次寫；之後每次只寫小列；寫入失敗後的重試再帶 static；查到標記的那次算已寫 |
| AC-SYNC-53 | 沒有關主戰的擴充房 | 移動、互動 | 不讀 `boss_dirty`，沒有關主戰的交易 |
| AC-SYNC-54 | 今天分支建立的資料庫（單段 `boss_battles`） | 啟動 | `init()` 成功，換成兩段的表 |

## 10. AI 背景任務上限

P0 不新增 LLM 呼叫，但現有 `verify_repair`、`generate_fog` 也要有上限。現況：`_after_dispatch` 對每個請求直接 `create_task`，只有每小時額度，沒有並行或排隊上限（`main.py:163-169`）；房間銷毀時不取消，任務照樣跑完才被 `room.game is not game` 丟棄（`main.py:229`）；只有關閉 Server 時才取消（`main.py:503-504`）。

| 設定鍵 | 預設 | 依據 |
| --- | --- | --- |
| `ai_concurrency` | 8 | 全站額度 3000 次／小時 ≈ 0.83 次／秒（[ai.md §11.2](ai.md)）；`verify_repair` 最長 15 秒，滿載時平均同時進行約 12.5 個，平時約 4 個 |
| `ai_queue_max` | 32 | 全站「進行中＋排隊」上限。8 間 4 人房同時開島會一次產生 32 個 `generate_fog`（ai.md §11.1：每房 ≤ 4） |
| `ai_room_pending_max` | 8 | 每房「進行中＋排隊」上限 = 開島 `generate_fog` 4 個 + 4 位玩家各 1 個 `verify_repair` |
| `ai_queue_wait_s` | 3 | 玩家在等的請求（`verify_repair`）排隊超過即走備案；背景請求（`generate_fog`）不設等待 |

- **准入**（`_after_dispatch` 取出請求時）：先查額度（現行）；本房已達 `ai_room_pending_max` 或全站已達 `ai_queue_max` → 立即走備案。全站滿載時，玩家在等的請求可淘汰一個**排隊中、尚未開始**的背景請求。
- **備案原因**沿用 [ai.md §8.4](ai.md) 的 `reject_reason`：佇列滿記 `queue_full`；排隊逾時記 `timeout`；房間銷毀取消記 `stale`。`queue_full` 在 P0 就會出現（ai.md 該表需由 AI Agent 改為「是」）。
- **取消**：Hub 以房間為單位記錄任務；房間銷毀（最後一人離開被 `lobby.leave_room` 移除、`close_room`、`game.finished`）時取消該房所有排隊與進行中的 AI 任務與 §8 的計時器。已取消的結果不套用、不退額度。
- **`AI_STATUS`**：擴充房只送請求者（`meta.user`），不再以 ALL 廣播（現行 `base.py:157-159`；ai.md §9.1）。背景請求照舊不送。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-35 | FakeAI 暫停回應；`ai_room_pending_max = 8` | A 房產生 9 個請求；B 房同時產生 1 個 `verify_repair` | A 房第 9 個立即走備案、記 `queue_full`；B 房的請求在 FakeAI 恢復後以 AI 結果套用 |
| AC-SYNC-36 | `ai_queue_max = 4`，已有 4 個排隊中的 `generate_fog` | 某玩家送出講解（`verify_repair`） | 一個 `generate_fog` 被淘汰（記 `queue_full`）；`verify_repair` 進入佇列 |
| AC-SYNC-37 | A 房有 3 個進行中的 AI 任務 | 最後一位玩家離開，房間被移除 | 3 個任務在下一次事件迴圈內被取消；之後沒有該場次的 `AI_RESULT` 事件；`hub.ai_tasks` 不含它們 |
| AC-SYNC-38 | `ai_concurrency = 1`、`ai_queue_wait_s = 3`，FakeAI 每次 10 秒 | 兩位玩家先後送講解 | 第二位在 3 秒時走自動比對，記 `timeout`；第一位照常 |
| AC-SYNC-39 | 擴充房，甲、乙同島；FakeAI 先失敗一次再成功 | 甲送講解 | `AI_STATUS {state: retrying}` 只送甲；乙沒有收到任何 `AI_STATUS` |

## 11. 混合負載壓測

現有 `tools/loadtest.py` 只有 `harbor`、`expedition`、`mixed`（`tools/loadtest.py:241`），沒有作答、交易或重送。

### 11.1 規模與環境

| 項目 | 值 |
| --- | --- |
| 房數 × 人數 | 50 間擴充房 × 4 人 = 200 條連線 |
| 每房 | 2 人一組反覆做日影實驗；另 2 人以每秒 10 次移動 |
| 時間 | 10 分鐘（另有 1 分鐘暖身不計） |
| Server | Docker `--cpus 0.5 --memory 512m`，與 Render Starter 相同；SQLite 在本機磁碟；同一個映像檔 |
| 網路 | 本機或同區網路，報告分列網路往返與 Server 處理時間 |
| AI 模式 | 分別跑：關閉、FakeAI 快速（50 ms）、FakeAI 逾時、FakeAI 滿載（不回應，佇列填滿） |

### 11.2 實驗循環與故障注入

每組重複：`EXP_INTERACT {path: group_lab}` → `join` → `start` → 兩人 `predict`（其中一人延遲 0–25 秒，10% 改 `observe`）→ `take`、`move` 3–6 次（每秒 1 次）→ `move` 到正午 → `evidence` → `leave`。

| 故障 | 比例 |
| --- | --- |
| 同一 `action_id` 同內容重送 | 5% 的動作 |
| 同一 `action_id` 換內容 | 1% |
| 舊 `rev` 的 `move` | 3% |
| 斷線重連 | 每組每 2 分鐘一次 |
| REST 重新登入（被踢） | 全場每 5 分鐘一次 |

### 11.3 門檻（全部成立才算通過）

| 指標 | 門檻 |
| --- | --- |
| 一般訊息（`LIST_ROOMS`、`EXP_CHAT`）往返 p95 | < 300 ms（NFR-8） |
| `EXP_LAB` 的 `RESULT` p95／p99 | < 500 ms／< 1 s |
| 交易時間 p95 | < 50 ms |
| 房鎖等待 p95 | < 100 ms |
| 非注入的錯誤、斷線 | 0 |
| 重複結算 | 0（每個 `(username, attempt_id)` 的 `predicted` ≤ 1 筆） |
| 遺漏結算 | 0（每個已鎖首答都有 `predicted`） |
| 記憶體（RSS） | < 400 MB |
| 長時間記憶體（30 分鐘，AI 關閉，其他同 §11.1，W3 裁定） | RSS 全程 < 400 MB，且最後 10 分鐘的成長 < 1 MB／分鐘 |
| FakeAI 滿載時其他房的 `EXP_LAB` p95 | 仍 < 500 ms（AC-EXT-07a） |
| 報告但不設門檻 | 每 100 組的資料庫成長、各 `reject_reason` 的備案比例、佇列深度 |

### 11.4 工具需求

- `tools/loadtest.py` 新增 `--scenario lab`、`--rooms`、`--faults`（關閉故障注入用 `none`）、`--json <檔案>`（輸出所有指標）、`--check-db <路徑>`（跑完後對 SQLite 執行 §11.3 的重複與遺漏結算查詢；只用於自架 Server）。
- FakeAI 模式只能在自架 Server 以環境變數設定，不對正式環境開放。
- Server 在 `FEYNRUTA_STATS_TOKEN` 有設定時提供 `GET /debug/stats`（Bearer 驗證）：房鎖等待、交易時間 p50／p95、AI 佇列深度、各 `reject_reason` 次數、`STORAGE_RETRY` 次數。沒設就回 404。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-40 | §11.1 的環境，AI 關閉 | `python tools/loadtest.py --scenario lab --rooms 50 --duration 600 --json out.json --check-db feynruta.db` | `out.json` 的每項指標都符合 §11.3；`--check-db` 回報重複與遺漏結算皆為 0 |
| AC-SYNC-41 | 同上，FakeAI 滿載 | 同上並加 `--fake-ai saturate` | 同上；另有 `queue_full` 的備案次數 > 0 |

### 11.5 Server 端的負載規則（W3 效能裁定）

| 項目 | 規則 |
| --- | --- |
| 非權威的 `events` 紀錄 | 聊天、一般探險房訊息、`AI_RESULT`／`AI_FALLBACK` 的 `events` 列不在房鎖內等資料庫：排進一個批次寫入佇列（最多 10 000 筆），一個背景 task 一次取走佇列裡的全部、寫成一筆交易，寫的期間進來的下一輪再寫。佇列滿了丟掉新的一筆、計數、記 ERROR，絕不阻塞房間。寫入失敗放回佇列、1 秒後再試。同一場次的 `seq` 依寫入先後遞增。關閉時最多等 5 秒寫完。`GET /debug/stats` 加 `events: {queued, dropped, batches}`。`EXP_LAB`、帶 `path` 的 `EXP_INTERACT` 的 `events` 列、結算、已處理動作與證據不變：仍在動作的交易內（§4、ADR-0001） |
| 學習報告 | 交出後由背景 task 依序寫入（§2.3 的佇列、重試與上限不變），不在房鎖內等 `record_report`。`LEARNING_UPDATE` 仍在寫入成功後才送 |
| 收件佇列 | 每條連線讀取與處理分開，連續的 `EXP_MOVE` 只處理最新一則（protocol §3「收件佇列」） |
| 推送 | 每則推送只序列化一次，所有收件人送同一份文字 |
| 資料庫 | WAL＋`synchronous=NORMAL`（deployment.md「資料庫的耐久性」）；只讀的方法用另一條連線，不排在寫入後面 |
| WebSocket 壓縮 | 關閉（`--ws-per-message-deflate false`，deployment.md「WebSocket 壓縮」） |
| 索引（W3 效能第二輪） | 每筆動作交易與 `events` 批次都要取「本場次目前最大的 `seq`」；`events` 原本沒有索引，這個查詢隨總列數線性變慢（30 分鐘長跑 9.4 萬列時每次約 7 ms，0.5 CPU 下加倍），是延遲隨時間上升的主因。新增 `ix_events_session_seq ON events (session_id, seq)`，另加 `ix_session_members_session ON session_members (session_id)`、`ix_xp_ledger_user ON xp_ledger (username)`（每場結束、每份報告都查）。都是 `CREATE INDEX IF NOT EXISTS`，每次啟動的 `_SCHEMA` 建立：只新增索引，符合 §2.4 第 6 點，舊版可直接執行 |

## 12. 設定鍵

| 設定鍵 | 預設 | 用途 |
| --- | --- | --- |
| `exp_ai_enabled` | `false` | §5 |
| `lab_predict_window_s` | 30 | 多人組（2–4 人）共用預測窗口（SPEC-EXP-LAB） |
| `lab_control_idle_s` | 15 | 控制閒置多久可被接手 |
| `lab_start_open_s` | 15 | 第二位組員加入後多久任一在線組員可開始（SPEC-EXP-LAB L04） |
| `lab_departed_hold_s` | 120 | 個人提前揭曉後全島貢獻的最長保留（SPEC-EXP-LAB §2.5） |
| `lab_noon_any_s` | 45 | 進入 `operate` 多久後任一組員可直接轉到正午（SPEC-EXP-LAB §4） |
| `lab_group_max` | 4 | 一組人數上限（PM 第二輪修訂 A1）；滿員 `join` 回 `BUSY` |
| `lab_evidence_tries` | 2 | 挑證據次數，用完展示答案（SPEC-EXP-LAB P18） |
| `lab_variant_max_per_island` | 2 | 每島變式上限，`private.variant_left` 的起始值，隨 `eai_v1` 存檔 |
| `boss_invite_timeout_s` | 30 | §9.3 |
| `lab_reconnect_grace_s` | = `grace_sec`（60，`backend/config.py:13`） | 斷線寬限，沿用現行 |
| `storage_retry_s`／`storage_retry_max` | 1／30 | ADR-0001 §5.4 |
| `storage_min_free_mb` | 100 | §2.5 |
| `action_ledger_keep_h` | 24 | §2.5 |
| `evidence_keep_days` | 365（PM Q10 暫定上限） | §2.5 |
| `session_event_keep_days` | 30（PM Q10 暫定上限） | §2.5 |
| `evidence_max_rows` | 250,000 | §2.5 |
| `ai_concurrency`／`ai_queue_max`／`ai_room_pending_max`／`ai_queue_wait_s` | 8／32／8／3 | §10 |
| `session_actions_per_sec` | 20 | §4.3：每位玩家每場次每秒的探險動作（token bucket，最多累積 20）；0 表示不限 |
| `lab_move_coalesce_ms` | 100 | §4.3：同一位組員的 `move` 推送合併間隔 |
| `report_queue_max` | 1000 | §2.3：報告重試佇列上限 |
| `FEYNRUTA_STATS_TOKEN` | 未設定 | §11.4：設定時才提供 `GET /debug/stats` |
| `cross_pack_recall` | `false` | W4 P1-A：跨包回想。開啟時 lab-engine 可讀同一位玩家**來源包自己的** `eai_v1.npc`；來源存檔不存在（`fresh` 清除過）就當來源已消失 |
| `lab_roles` | `false` | W4 P1-A：實驗角色（`role_set_id`、`members[].role`、`role_yield`） |
| `lab_continue_solo` | `false` | W4 P1-A：組員離開後一人續做（`continue_solo`） |
| `strategy_registry_enabled` | `false` | W4 P1-A：導演／學徒改走策略登錄器（`EXP_DIRECTOR`、`EXP_GUIDE`） |
| `port_cards` | `false` | W5 G10：回港卡、登島目標與回顧（protocol「EAI W5（G10）」）；放進 `game.flags`。關閉時不出卡、不送 `EXP_PORT_CARD`，`EXP_PORT_CHOICE` 回 `WRONG_STEP` |
| `boss_explain_modes` | `false` | W5 G08：關主「講」回合的作答方式（`mode_offer`、`EXP_BOSS_MODE`、組句題）；放進 `game.flags` |
| `boss_phases` | `false` | W5 G08：關主選題階段（提取 → 矛盾 → 應用）；放進 `game.flags` |
| `fog_followups` | `false` | W5 G08：迷霧怪證據追問（`asker: monster`）；放進 `game.flags` |
| `boss_mode_timeout_s` | 30 | W5 G08：多人房選擇作答方式的時限（每人各自；單人不限時）；放進 `game.lab_cfg` |
| `boss_mode_ready_grace_s` | 5 | W5 G08：送出 `mode_offer` 後這麼久仍沒收到 `ready`，Server 自行起算；放進 `game.lab_cfg` |
| `history_reads_per_min` | 0（正式啟動 30） | 讀個人歷程的 GET（`/me/profile`、`/me/history`、`/me/review`、`/sessions/{id}/replay`）每位玩家、每個路由每分鐘最多幾次（token bucket，依帳號不依 IP：一班共用一個 IP）；超過回 429 `{code: RATE_LIMITED, message}`，與登入、註冊的限次同形。Client 每次回港口、進圖書塔各讀一次。`/packs`（記憶體）、`/healthz` 不限；`/debug/stats`、`/sessions/{id}/boss_report` 只給營運端 token，不限 |
| `trial_teams_path` | 未設定 | W5-7：試玩隊伍登錄表（protocol「固定分組」）；未設定時所有場次都是未登錄 |

**跨包回想的讀取（W4 P1-A，`cross_pack_recall`）。** 只讀不寫。登島前（房鎖外，同 §2.6）Hub 依內容包的跨包映射
`active_travels(packs) -> {(pack_id, npc_id): TravelLink}`（w4-content §4.2，雙方宣告才啟用）找出目的包的每條映射，
讀本人來源包 `src = link.partner_pack_id` 的存檔，只取 `eai_v1.npc[src][link.partner_npc_id].facts`（來源包**自己的**分區；
別包分區、`pending` 與其他欄位一律不讀），把其中仍在目前來源包裡的活動換成它們的 `effect_id`（核可成果 ID），放進
`learning_ctx[user]["travel_sources"] = {story_id: [成果 ID…]}`（排序、去重）。來源存檔不存在（從沒玩過，或以 `fresh`
清除過）或沒有任何有效成果 → **沒有這個 `story_id`**（目的包用初見台詞）。開關關閉時不讀任何來源存檔，
`travel_sources` 鍵不存在。開關也傳給狀態機：建立探險狀態機時 Hub 設 `game.flags`（§12 的四個 W4 鍵、`port_cards` 與三個 G08 鍵）。

所有鍵照 `backend/config.py` 的慣例，可用 `FEYNRUTA_<名稱大寫>` 覆寫；布林鍵接受 `1`／`true`／`yes`／`on`（不分大小寫），其他值都是 `false`。
