# 規格：資料模型

> 規格編號：SPEC-DATA · 版本：1.1（2026-12-13，記憶體狀態與資料表改成目前的程式）· 狀態：**已核可**
> 文件修訂 1.4（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。§4 依 PM 回覆收斂為 P0，鍵與 DDL 見 [SPEC-EXP-SYNC](expedition-sync.md)。

## 目錄

1. [記憶體中的狀態](#1-記憶體中的狀態)
2. [SQLite 資料表](#2-sqlite-資料表)
3. [主題包 JSON 格式](#3-主題包-json-格式)

---

## 1. 記憶體中的狀態

Server 只開 1 個程序，大廳、港口、進行中的場次、token、限流都放在記憶體；每則遊戲訊息同時寫入事件紀錄（§2），Server 重啟時進行中的場次結束、紀錄與探險存檔保留。

| 物件 | 位置 | 主要欄位 |
| --- | --- | --- |
| `Hub` | `backend/main.py` | `connections: {user → Connection}`、`lobby`、`harbor`、`tokens`、`ai`（`AIRunner`）、`ai_budget`、登入／註冊限流、`grace_tasks`（斷線寬限計時）、`tick_tasks`（砲戰 ticker）、`ai_tasks` |
| `Connection` | `backend/main.py` | `ws`、`user`、送出用的 `lock`、`kicked`、`bucket`（每條連線的訊息限流）、`dropped` |
| `TokenStore` | `backend/auth/tokens.py` | `token → (user, 發出時間)`、`user → token`；`ttl` 秒後失效 |
| `Room` | `backend/game/lobby.py` | `code`、`creator`、`mode`（`expedition`／`daily`／`fib`／`naval`）、`pack_id`、`concept_ids`、`team_size`、`teams: {A: [...], B: [...]}`、`status`（`LOBBY`／`PLAYING`／`ENDED`）、`game: BaseGame | None`、`session_id`、`ai_fill`；Hub 另掛一把 `asyncio.Lock`（`_room_lock`） |
| `Harbor` | `backend/game/harbor.py` | `boats: {user → Boat}`（位置、船頭方向、上次移動時間）、`dirty`（等著合併廣播的船）、`last`（離開港口時的船位，回港時用） |
| `BaseGame` | `backend/game/base.py` | `teams`、`creator`、`humans`、`active`、`disconnected`、`paused`、`finished`、`step`、`judge`（`manual`／`ai`）、`xp_items`、`score_public`；AI：`_ai_queue`、`_ai_open: {request_id → (kind, meta)}`、`_deferred`（暫停中收到的 AI 結果） |
| `ExpeditionGame` | `backend/game/expedition/game.py` | `world`（地圖、區域、遭遇、種子）、`players: {user → Player}`、`busy`（遭遇 → 正在使用的玩家）、全島燈火、合作關主戰與遺跡、互問、聊天、`ai_fogs`（AI 產生的迷霧講法，expedition §12.1）、待寫入的存檔與學習紀錄 |
| `Player`（探險） | 同上 | 位置、`hp`、`lights`、`peak`、`items`、`done`、`bosses`、`attempts`、`zone_lights`、`mistakes`、`log`（航海日誌）、`cleared`、`island`、這一趟的統計（`visit`、`counts`、`talks`）、`current`（進行中的遭遇） |
| `NavalGame` | `backend/game/naval.py` | 兩艘船（位置、血量）、船長、每人的砲位狀態（題目、裝填、信心）、齊射計時、戰績、剩餘時間 |
| `FibGame` | `backend/game/fib.py` | 每輪的題目、AI 船長（`bots`）與他們的吹牛、選項、投票、每人的得分 |
| `DailyGame` | `backend/game/daily.py` | 題目（`items`）、每題的結果與方塊 |

## 2. SQLite 資料表

建立語法在 `backend/store/db.py` 的 `_SCHEMA`。玩家一律以 `username` 關聯（帳號建立後不能改名）；時間欄位是 `REAL`（Unix 秒）或 ISO 8601 字串（`TEXT`）。

| 資料表 | 欄位 | 說明 |
| --- | --- | --- |
| `users` | `id`、`username`（唯一）、`password_hash`、`created_at` | 不存真實姓名；密碼為 PBKDF2-SHA256 |
| `sessions` | `id`、`room_code`、`pack_id`、`settings_json`、`started_at`、`ended_at`、`end_reason` | 一場一筆；探險是每次開島一筆 |
| `session_members` | `session_id`、`username`、`team`、`is_ai` | |
| `events` | `id`、`session_id`、`seq`、`ts`、`username`、`type`、`payload_json` | **完整事件紀錄**：玩家送出的訊息（移動除外）、AI 結果與備案，可重建整場流程（FR-STATE-2） |
| `xp_ledger` | `id`、`username`、`session_id`、`amount`、`reason_code`、`ts` | 只新增不修改 |
| `session_results` | `session_id`、`username`、`mode`、`report_json`、`stars`、`xp`、`ended_at` | 每人每場的個人報告（歷史紀錄、航海日誌） |
| `session_replays` | `session_id`（主鍵）、`replay_json` | 重播資料（依模式不同，見各模式規格） |
| `concept_results` | `username`、`session_id`、`pack_id`、`chapter_id`、`concept_id`、`assigned`、`first_ok`、`played_at` | 每個概念的結果，用來判斷階段升降 |
| `concept_mastery` | `username`、`pack_id`、`concept_id`、`interval_level`、`next_due`（主鍵：前三欄） | 間隔複習（1 → 3 → 7 → 14 → 30 天） |
| `chapter_stage` | `username`、`pack_id`、`chapter_id`、`stage`（`novice`／`expert`）、`probe_passed`（主鍵：前三欄） | 每章的新手／熟練階段 |
| `lesson_book` | `id`、`username`、`pack_id`、`concept_id`、`point_id`、`quote`、`correction`、`bet_level`、`created_at`、`due_d1`、`due_d7`、`d1_done`、`resolved_at`；〔EAI 草案〕`d1_end` | 錯題本（第 1、7 天再挑戰）。〔EAI 草案，修正 sz-hong/Feynruta#73〕`due_d7` **維持現行語意**（本輪 D7 到期，D7 失敗時延後），舊版 Server 讀到的值不變；新增 `d1_end`（建立後不改，= `created_at + 7 天`）作為 D1 窗口上界。`d1_done`、`resolved_at`、`due_d7` 都是 `lesson_attempts` 的快取，可以重算。見 [§2.1](#21-複習輪次eai-草案) |
| `expedition_saves` | `username`、`pack_id`、`state`（JSON）、`updated_at`（主鍵：前兩欄） | 探險存檔（每人每個主題包一份，expedition §10） |
| `user_badges` | `username`、`badge_code`、`tier`、`earned_at`（主鍵：前兩欄） | 獎章（game-rules §8） |

築橋對戰時代的 `stones`、`questions`、`bets`、`flags`、`repairs` 五張表已隨 v9 移除，沒有建立。

### 2.1 複習輪次（EAI 草案）

> 草案 · 2026-12-14 · 修正 sz-hong/Feynruta#73 · 規則見 [SPEC-EXP-LEARN §4](expedition-learning.md) · 尚未實作

**選擇：獨立的 `lesson_attempts` 表**，不在 `lesson_book` 加 `round_no`、`window`。理由：

- 一筆錯題會先後經過多個輪次與窗口。把 `window` 放在錯題列上只能存「目前」狀態，D7 失敗的那次結果會被下一輪覆蓋，違反「保留該次結果，不能以後來成功洗掉」。
- 主鍵 `(lesson_id, round_no, window)` 讓「每日一橋與探險命中同一輪只計一次」與重送冪等由資料庫保證，不靠程式判斷。
- `d1`、`d7` 指標的分子與分母直接來自這張表，探險與每日一橋共用，不必從兩種報告反推。

```sql
CREATE TABLE IF NOT EXISTS lesson_attempts (
    lesson_id   INTEGER NOT NULL REFERENCES lesson_book(id),
    round_no    INTEGER NOT NULL,              -- 1 起算
    window      TEXT    NOT NULL CHECK (window IN ('d1', 'd7')),
    success     INTEGER NOT NULL,              -- 1＝ok；0＝wrong 或 partial
    occurred_at TEXT    NOT NULL,              -- 作答事件的時刻（UTC ISO 8601），窗口依此判定
    source      TEXT    NOT NULL CHECK (source IN ('daily', 'expedition', 'naval', 'bluff')),
    source_key  TEXT    NOT NULL,              -- 探險：event_id；每日一橋：見 SPEC-EXP-SYNC
    xp          INTEGER NOT NULL,
    recorded_at TEXT    NOT NULL,
    PRIMARY KEY (lesson_id, round_no, window),
    UNIQUE (source, source_key)
);
```

| 狀態 | 窗口 | 寫入規則 |
| --- | --- | --- |
| 第 1 輪 | D1：`[due_d1, d1_end)`，上界是不變的 `d1_end` | 第一筆合格作答寫 `(1, 'd1')`：成功 +4 XP；`d1_done = 1` |
| 第 1 輪 | D7：`[due_d7, ∞)` | 寫 `(1, 'd7')`：成功 +4 XP 並寫 `resolved_at`；失敗 0 XP，`due_d7 = occurred_at + 7 天`，**並設 `d1_done = 1`**（退版保護，見下） |
| 第 k 輪（k ≥ 2） | 只有 D7：`[due_d7, ∞)` | 寫 `(k, 'd7')`，規則同上。`k` = 1 + 已有的 D7 失敗筆數 |
| 窗口之外 | 例如 D7 失敗後、本輪未到期前 | 不寫嘗試、不發 XP |

- 合格作答：本人、同重點、`origin = pack`、無提示的結算事件，每日一橋的錯題題目，或海上砲戰、吹牛大會報告 `lesson_checks` 中同重點的結果（PM Q12 保留現行行為；`session_results.report_json` 多這個欄位，見 SPEC-IFACE `learning_report()`，舊報告沒有）。窗口一律以 `occurred_at` 判定（砲戰、吹牛大會為各筆的作答時刻）。
- 同一主鍵已存在時不覆寫，後到者只算一般練習。每日一橋與探險同時提交時，以先提交的交易為準。
- 與 `xp_ledger` 及事件寫入同一交易（[ADR 0001](../docs/adr/0001-expedition-unit-of-work.md)）。
- **遷移**（PM：保留原到期資料）：只新增 `d1_end` 欄並回填 `created_at + 7 天`（現行建立時固定寫 `created_at + 1／+7 天`，`backend/learning/service.py:107-109`）。**不改寫**任何既有欄位，所以不需可逆備份也能退版。舊列不補嘗試紀錄；舊的 D7 失敗沒有紀錄，所以這類錯題的下一筆嘗試仍記為第 1 輪，報告標示「含舊版紀錄」。`d1_end IS NULL`（退版期間舊版新增的列）讀作 `created_at + 7 天`。
- **退版保護**：新版在 D7 失敗時同時延後 `due_d7` 與設 `d1_done = 1`。退回舊版後，舊 `challenge()` 讀到的 `due_d7` 就是本輪到期（不會提早出題），而 `d1_done = 1` 使舊版的 D1 分支回 0 XP（不會補發 4 XP）。驗收見 SPEC-EXP-SYNC AC-SYNC-06c。
- 讀取：`daily_items` 與 `review()` 判斷到期，改用「未結案，且（`now ∈ [due_d1, d1_end)` 且 `d1_done = 0`），或 `now ≥ due_d7`」（現行 `service.py:34`、`:285`）。`challenge()` 的新契約由後端寫入 SPEC-IFACE（現行 `backend/learning/review.py:31-41`、`specs/interfaces.md:478-482`）。

## 3. 主題包 JSON 格式

檔案：`content/packs/<pack_id>.json`。Server 啟動時以 pydantic 驗證，格式錯誤即無法啟動（FR-PACK-1）。

```json
{
  "pack_id": "jh-science-seasons",
  "title": "國中自然：季節",
  "status": "reviewed",
  "chapters": [{ "chapter_id": "ch1", "title": "地球的運動", "order": 1 }],
  "concepts": [
    {
      "concept_id": "seasons-cause",
      "chapter_id": "ch1",
      "title": "季節成因",
      "primer": "1–2 句入門說明（吹牛大會每輪題目上方顯示）",
      "points": [
        { "point_id": "p1", "name": "地軸傾斜", "content": "地軸相對公轉軌道面傾斜約 23.5 度", "source": "課本 p.42",
          "hint": "想想地球的自轉軸是不是直立的？" }
      ],
      "chain": [["p1", "p3"], ["p2", "p3"], ["p3", "p4"]],
      "acceptable": ["近日點約在 1 月"],
      "misconceptions": [
        { "id": "m1", "wrong": "夏天熱是因為地球離太陽比較近", "correct": "季節與日地距離關係不大", "why": "決定冷熱的是陽光入射角度", "source": "課本 p.43" }
      ],
      "fog": [
        { "fog_id": "f1", "stage": "novice",
          "sentences": [
            { "id": "s1", "text": "地軸傾斜約 23.5 度。", "is_error": false },
            { "id": "s2", "text": "夏天比較熱是因為地球離太陽比較近。", "is_error": true, "misconception": "m1" },
            { "id": "s3", "text": "南北半球的季節相反。", "is_error": false }
          ],
          "reason_choices": ["距離不是主因，入射角度才是", "地軸沒有傾斜", "南北半球季節相同"],
          "correct_choice": 0 }
      ],
      "interleave": [{ "item_id": "i1", "prompt": "為什麼赤道附近一年四季溫差不大？" }],
      "causal_steps": [["地軸傾斜", "太陽直射點南北移動", "入射角與晝長改變", "各地接收的熱量改變", "形成季節"]],
      "quiz": [{ "quiz_id": "q1", "prompt": "夏天比較熱主要是因為？", "choices": ["離太陽比較近", "陽光比較直", "太陽變大"],
                 "answer": 1, "explain": "陽光直射時單位面積接收的能量較多", "source": "課本 p.42" }],
      "scenarios": [{ "scenario_id": "sc1", "prompt": "南半球的澳洲在 12 月是什麼季節？", "choices": ["夏天", "冬天"],
                      "answer": 0, "explain": "南北半球季節相反", "source": "課本 p.43" }]
    }
  ]
}
```

| 欄位 | 規則 |
| --- | --- |
| `points` | 3–6 條；`name` 為中性名稱，不得包含答案 |
| `chain` | 因果段，用於判定因果鏈句 |
| `misconceptions` | 2–4 張，提供更正卡內容 |
| `fog` | 至少 1 段；每段 3–4 句、最多 2 句錯句；`novice` 段落恰好 1 句錯句，且要有 `reason_choices` 與 `correct_choice`。有 AI 時，探險開島時會依答案卡與迷思卡多產生一段（`generate_fog`，expedition §12.1），和這裡的段落輪流出 |
| `interleave` | 至少 2 題，不重複本概念重點內容 |
| `causal_steps` | 選填；每組是正確順序的 3–5 句，彼此不重複（探險的遺跡、砲戰的因果鏈題）。沒有時由 `chain` 串成 |
| `quiz` | 選填；快問快答：2–4 個選項，`answer` 是正確選項的索引（奇花、砲戰）。沒有時由 `points`／`misconceptions` 自動產生 |
| `scenarios` | 選填；應用情境題，格式同 `quiz`（寶箱、砲戰） |

驗證規則在 `backend/packs/schema.py`；違反任何一條，Server 無法啟動。

## 4. EAI 草案　教具、同島狀態與個人證據

- **教材**　[主題包格式](content-pack.md)定義版本、模型參數、判準及舊檔相容。版本 2 的 `Concept` 選填 `activities`，預設空陣列。每項有唯一 `item_id`、`point_id`、`context_id`、`npc_id`、`model`、可操作刻度、預測選項、證據順序、變式題參照、`effect_id`、出處及核可台詞句框與詞庫。迷霧段落可標 `elite`，預設 false。載入時檢查重點、變式與證據 ID、模型白名單、合法刻度、非空出處及反例對應的迷思卡。變式須同重點、不同情境。主題包版本以內容摘要區分。公開題目僅含必要操作資訊，不含標準答案與私有評量。
- **島內記憶體（P0）**　擴充房的 `ExpeditionGame` 另有 `labs: {lab_id → Lab}`、`effects: set[effect_id]`、`action_ledger: {(username, action_id) → (payload_hash, result 的 JSON 文字)}`（W5.16：一個字串，不是 dict 副本）。`Lab` 保存 `lab_id`、`encounter_id`、`phase`、凍結的名單與每人狀態（公開投影 `joined / predicting / locked / observing / working`，SPEC-EXP-LAB §3.1）、`initiator` 與加入順序、`start_open_at`、`departed`（已離組、首答未結算者）、`departed_shared`（離組者提前揭曉後暫緩發布的共享變化與凍結位置，SPEC-EXP-LAB §2.5）、`predict_deadline`、`operate_since`、`controls = {sun: {holder, value_id, rev, idle_since}}`（版次按控制項分開，沒有整組或場景共用版次）、`settled`；個人續做實例另有 `continues`（原組的 `attempt_id`）。控制權只在記憶體，重啟即消失。共用效果按 `(session_id, effect_id)` 只套用一次。私人答案只在本人的 `Player` 與存檔，禁止直接序列化整個狀態機。演出、鎖與 AI 快取不跨島。鍵的定義見 [SPEC-EXP-SYNC §1](expedition-sync.md)。
- **個人存檔（P0）**　沿用 `expedition_saves` 的本人與主題包鍵，加選填 `eai_v1 = {v: 1, pending}`。`pending` 以 `"{session_id}:{island_seed}:{pack_revision}"` 為鍵，存已鎖首答、階段、`attempt_id`、`root_id`、`seq`、`settled` 與已給獎標記；只在第一次鎖定或觀摩後寫入。`Player.save` 原樣寫回不認得的頂層鍵與 `eai_v1` 子鍵（一般房也適用）。換島、重啟後的舊項處理、`fresh` 與退版行為見 [SPEC-EXP-SYNC §3](expedition-sync.md)。選填 `eai_v1.items_shown`（W5v）：本人在這個主題包被出過的主題包題目 `item_id` 清單（依第一次出題的順序、不重複；上限＝主題包題目總數，超過丟最舊；AI 迷霧段落不記），只在擴充房寫，跟著既有存檔時機寫，`fresh` 保留，舊存檔沒有就當空的，僅本人可見（SPEC-EXP-AI §3.4）。`companion`、`npcs`（角色記憶）屬 P1，依[跨島進度](world-progression.md)。
- **證據（P0）**　新增 SQLite `expedition_evidence`，主鍵 `(username, event_id)`；`event_id` 依事件類別組成（有 attempt：`{attempt_id}:{verb}:{seq}`，唯一結算動詞 `seq` 固定 1；沒有 attempt：`{visit_id}:{verb}[:{seq}]`、`{visit_id}:gate_reached:{zone}`、`{lab_id}:{verb}`，SPEC-EXP-SYNC §1）。欄位對齊[學習事件 §2](learning-events.md)：`schema_version, session_id, visit_id, verb, occurred_at, t_ms, settled_at, pack_id, pack_revision, encounter_id, lab_id, group_size, path, concept_id, point_id, item_id, context_id, origin, attempt_id, root_id, qtype, modality, stage, stage_after, choice_ids, confidence, assistance, verdict, judge, repair_offered, covers_item_ids, model, model_version, rubric_id, strategy_id, effect_id, detail`；`attempt_id`、`root_id` 可為 NULL；陣列存 JSON 文字，動詞專屬欄位放 `detail`。以 `(username, session_id, visit_id)`、`(username, pack_id, concept_id, point_id, occurred_at)`、`(username, item_id, occurred_at)` 與 `occurred_at` 建索引。列只新增、不更新。完整 DDL 見 SPEC-EXP-SYNC §2.2。不同人的同一實驗不得共用個人鍵。多人結果只記事實和本人的狀態。
- **已處理動作（P0）**　新增 `exp_lab_actions`，主鍵 `(session_id, username, action_id)`，存 `lab_id, action, payload_hash, result_json, created_at`。只記成功動作，供重送回原結果與交易 guard（SPEC-EXP-SYNC §2.1、§4）。
- **每趟報告去重（P0）**　`session_results` 加 `visit_id TEXT NOT NULL DEFAULT ''`，部分唯一索引 `(session_id, username, visit_id) WHERE visit_id <> ''`。探險用登島時核發的 `visit_id`，其他模式用 `s{session_id}`。舊列維持空字串（SPEC-EXP-SYNC §2.3）。
- **遷移**　`db.py` 以 `PRAGMA user_version` 記版本，現有資料庫為 0，P0 為 1。遷移 1 新增 `exp_lab_actions`、`expedition_evidence`、`lesson_attempts`（§2.1）、`session_results.visit_id`、`lesson_book.d1_end`，並回填 `d1_end`。遷移只新增表、欄位與索引，不改寫既有值，舊版 Server 仍能啟動（SPEC-EXP-SYNC §2.4、§2.6）。
- **一致性**　正式首答以本人與 `attempt_id` 唯一，關主另含回合。擴充房的實驗動作：事件、已處理動作、存檔（含 `pending`）與證據同一筆交易寫入，成功後才改記憶體與通知；延後結算在揭曉或全組關閉時以單一交易完成（[ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)、SPEC-EXP-SYNC §7）。每趟報告的存檔、XP 與學習紀錄合成一筆交易，依本人和 `visit_id` 去重，失敗重試不能重記 XP 或複習。`session_results.report_json` 存版本化摘要及日誌，歷史查詢按 [分析規格](expedition-learning.md) 去重。無版本報告保留原義。不得將舊資料補為獨立首答。
- **隱私與保留**　角色記憶、分析事件與快取不存原始回答或聲音，個人航海日誌照原規則保存必要答題文字。M4 前個人分析僅本人可讀（PM A7）。`exp_lab_actions` 於場次結束 24 小時後清除；`expedition_evidence` 保留 `evidence_keep_days`（≤ 365 天）、一般場次事件 ≤ 30 天（PM Q10 暫定上限；確認學校政策前只用測試資料，SPEC-EXP-SYNC §2.5），並有列數上限與磁碟低水位保護（正式環境 1 GB，SPEC-EXP-SYNC §2.5）。分析證據與個人報告適用相同的授權、保留與刪除規則。
