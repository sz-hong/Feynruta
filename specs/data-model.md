# 規格：資料模型

> 規格編號：SPEC-DATA · 版本：1.0（2026-11-30）· 狀態：**已核可**

## 目錄

1. [記憶體中的狀態](#1-記憶體中的狀態)
2. [SQLite 資料表](#2-sqlite-資料表)
3. [主題包 JSON 格式](#3-主題包-json-格式)

---

## 1. 記憶體中的狀態

Server 只開 1 個 worker，進行中的場次放在記憶體；每次狀態改變同時寫入事件紀錄（§2），Server 重啟時進行中的場次結束、紀錄保留。

| 物件 | 主要欄位 |
| --- | --- |
| `Room` | `code`、`creator`、`settings`（鎖定）、`teams: {A: [Seat], B: [Seat]}`、`status`（`LOBBY`／`PLAYING`／`ENDED`）、`game: Game | None`、`lock: asyncio.Lock` |
| `Seat` | `user`（或 `AI_APPRENTICE`）、`connected`、`disconnected_at` |
| `Game` | `concept_index`、`step`、`concepts: [ConceptPlay]`、`hints_used: {user: n}`、`appeals_used`、`pending_judge: request_id | None`、`paused` |
| `ConceptPlay` | `concept_id`、`assignments: {user: [point_id]}`、`stages: {user: stage}`、`bets`、`stones: {team: [Stone]}`、`submitted: set`、`questions`、`fog: {user: FogInstance}`、`flags`、`verdicts`、`marks` |
| `Stone` | `stone_id`、`author`、`kind`、`text`、`is_chain`、`pasted` |
| `ConnectionManager` | `user → WebSocket`、`user → send_queue`、`user → room_code` |
| `tokens` | `token → user`、`user → token` |

## 2. SQLite 資料表

| 資料表 | 欄位 | 說明 |
| --- | --- | --- |
| `users` | `id`、`username`（唯一）、`password_hash`、`created_at` | 不存真實姓名 |
| `sessions` | `id`、`room_code`、`pack_id`、`settings_json`、`started_at`、`ended_at`、`end_reason` | 一場一筆 |
| `session_members` | `session_id`、`user_id`、`team`、`is_ai` | |
| `events` | `id`、`session_id`、`seq`、`ts`、`user_id`、`type`、`payload_json` | **完整事件紀錄**，可重建整場流程（FR-STATE-2） |
| `stones` | `id`、`session_id`、`concept_id`、`author_id`、`team`、`kind`、`text`、`is_chain`、`pasted`、`verdict`、`point_id`、`verdict_source`（`ai`／`self`／`disputed`） | |
| `questions` | `id`、`session_id`、`concept_id`、`asker_id`、`target_stone_id`、`line`、`card`、`text`、`answer_text`、`answerer_id`、`depth_ok` | |
| `bets` | `session_id`、`concept_id`、`user_id`、`point_id`、`stage`、`level`、`outcome`、`needs_help` | |
| `flags` | `id`、`session_id`、`concept_id`、`user_id`、`target`（`opponent`／`fog`）、`ref_id`、`initial_ref_id`、`moved`、`result` | |
| `repairs` | `session_id`、`concept_id`、`user_id`、`point_id`、`text`、`why_wrong`、`verdict` | |
| `xp_ledger` | `id`、`user_id`、`session_id`、`amount`、`reason_code`、`ts` | 只新增不修改 |
| `user_badges`（M3） | `user_id`、`badge_code`、`tier`、`earned_at` | |
| `concept_mastery`（M3） | `user_id`、`pack_id`、`concept_id`、`stage`、`interval_level`、`next_due` | 間隔複習與階段 |
| `lesson_book`（M3） | `id`、`user_id`、`concept_id`、`point_id`、`quote`、`correction`、`bet_level`、`due_d1`、`due_d7`、`resolved_at` | 錯題本 |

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
      "primer": "1 分鐘重點短文（速橋第一次學時顯示）",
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
      "interleave": [{ "item_id": "i1", "prompt": "為什麼赤道附近一年四季溫差不大？" }]
    }
  ]
}
```

| 欄位 | 規則 |
| --- | --- |
| `points` | 3–6 條；`name` 為中性名稱，不得包含答案 |
| `chain` | 因果段，用於判定因果鏈句 |
| `misconceptions` | 2–4 張，提供更正卡內容 |
| `fog` | M1：每個概念每個階段至少 2 段（手寫）；M2 起可由 AI 依題庫產生 |
| `interleave` | 至少 2 題，不重複本概念重點內容 |
