# 規格：資料模型

> 規格編號：SPEC-DATA · 版本：1.1（2026-12-13，記憶體狀態與資料表改成目前的程式）· 狀態：**已核可**
> 文件修訂 1.3（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。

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
| `lesson_book` | `id`、`username`、`pack_id`、`concept_id`、`point_id`、`quote`、`correction`、`bet_level`、`created_at`、`due_d1`、`due_d7`、`d1_done`、`resolved_at` | 錯題本（第 1、7 天再挑戰） |
| `expedition_saves` | `username`、`pack_id`、`state`（JSON）、`updated_at`（主鍵：前兩欄） | 探險存檔（每人每個主題包一份，expedition §10） |
| `user_badges` | `username`、`badge_code`、`tier`、`earned_at`（主鍵：前兩欄） | 獎章（game-rules §8） |

築橋對戰時代的 `stones`、`questions`、`bets`、`flags`、`repairs` 五張表已隨 v9 移除，沒有建立。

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
- **島內記憶體**　每個 `ExpeditionGame` 有獨立的 `scene_revision, effects, labs`。每組保存身分、名單、角色、版本、鎖定狀態和控制值。共用效果按 `(session_id, effect_id)` 去重。私人答案另存本人，禁止直接序列化整個狀態機。演出、鎖與 AI 快取不跨島。
- **個人存檔**　沿用 `expedition_saves` 的本人與主題包鍵，加選填 `eai_v1`。`companion` 按概念及重點存習得階段，`npcs` 按穩定角色 ID 存最後情境、成果 ID 與已教重點。`pending` 保存本島未完成的題號、內容版本、已鎖首答、階段及已給獎標記。換島重設 pending，保留角色記憶。教材變更時捨棄無法解析的未完成題、保留已結算紀錄。記憶隔離與跨包引用見[跨島進度](world-progression.md)。舊存檔缺欄位用空值，`fresh` 行為見 SPEC-EXP-AI §4。
- **證據**　預計新增 SQLite `expedition_evidence`，主鍵 `(username, event_id)`；以 `(username, session_id, visit_id)` 及 `(username, pack_id, concept_id, point_id, occurred_at)` 查詢。每筆有 `schema_version=1, attempt_id, root_id, item_id, context_id, stage, qtype, modality, role, assistance[], verdict?, level?, judge?, occurred_at`。計時使用相對毫秒，另存必要的到期窗口與操作類別。另帶[學習事件 §1](learning-events.md)的動詞、教材、模型、策略與判準版本。不同人的同一實驗不得共用個人鍵。多人結果只記事實和本人的角色。
- **一致性**　正式首答以本人、場次、遭遇與題目實例唯一，關主另含回合。事件、已處理動作鍵、個人進度及待結算標記同交易寫入。每趟報告依本人和 `visit_id` 去重，失敗重試不能重記 XP 或複習。`session_results.report_json` 存版本化摘要及日誌，歷史查詢按 [分析規格](expedition-learning.md) 去重。無版本報告保留原義。不得將舊資料補為獨立首答。
- **隱私**　角色記憶、分析事件與快取不存原始回答或聲音，個人航海日誌照原規則保存必要答題文字。分析證據與個人報告適用相同的授權、保留與刪除規則。
