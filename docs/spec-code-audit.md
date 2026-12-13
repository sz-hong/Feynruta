# 規格與程式碼對照檢查（2026-12-13）

比對基準：`main` @ `921b82f`（#70 合併後）。逐份檢查 `specs/` 的規格與目前程式碼，分成三類：

- **差異**：規格與程式寫的不一樣。
- **未完成**：規格寫了，程式沒有做（或做了但沒接上）。
- **未出現於 spec**：程式有，規格沒寫。

整體來看，**目前在用的玩法規格（expedition、naval、protocol 的訊息表、deployment、資安）和程式碼一致**。問題集中在**舊玩法（築橋對戰、速橋、抓冒牌句）移除後沒有清乾淨的段落**：architecture、data-model、requirements、interfaces 前半、ai.md。

嚴重度：🔴 會誤導讀者或審查（描述的東西已不存在）· 🟡 小落差 · ⚪ 只是沒寫進文件。

---

## 1. architecture.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §1 架構圖、說明 | 圖中的 Client 還是「2D 介面 Qt 元件＋3D 揭曉 QWebEngineView＋Store」。實際上是全視窗 QWebEngineView＋`GameBridge`＋`GameState`。「回合制：Server 以 `STEP` 控制每一步」也不符合現況：探險和砲戰是即時移動，不送 `STEP`。 | 🔴 |
| 差異 | §3 Server 子模組 | 列了不存在的模組：`realtime.ws`、`realtime.connections`、`game.machine`、`game.presence`。WebSocket 端點、連線管理和斷線寬限都在 `backend/main.py`（`Hub`、`Connection`）和 `backend/game/base.py`（`BaseGame`）。`game.judge` 存在，但只有自動比對，沒有「AI 驗橋」。 | 🔴 |
| 未出現 | §3 | 沒列出 `game.base`（BaseGame）、`game.expedition`、`game.naval`、`game.fib`、`game.daily`、`learning`（review／stages／badges／service）、`packs.schema`。 | 🔴 |
| 差異 | §4 Client 子模組 | `state.store` 應該是 `state.game_state`（`GameState`）。`web/` 一列寫「8 步、揭曉」，這些畫面已移除。 | 🟡 |
| 差異 | §5.1、§5.2、§5.4 | `GameMachine` 介面、`ManualJudge`／`AIJudge`、`Store(QObject)` 的 signal 都已移除。實際是 `BaseGame.handle()` 回傳 `Outbound`；AI 由 `Hub._after_dispatch` 建 task，結果交給 `on_ai_result`／`on_ai_failed`。 | 🔴 |
| 差異 | §6 Server 流程 | 「取場次 lock → GameMachine.handle」。實際是單執行緒 asyncio，沒有每場的 lock（ai.md §2 第 2 條也這樣寫）。requirements NFR-4 同樣有問題。 | 🟡 |
| 差異 | §7 Client 流程 | 「收到 STEP → 切換到該步驟的畫面」「3D 場景中逐句揭曉」都是舊流程。 | 🟡 |
| 差異 | §8 目錄結構 | `auth/router.py`、`auth/deps.py`、`realtime/`、`game/machine.py`、`presence.py`、`models.py`、`ai/verify.py`、`fog.py`、`hint.py`、`apprentice.py` 都不存在。`state/store.py` 應該是 `state/game_state.py`。少了 `learning/`、`game/expedition/`、`ai/schemas.py`、`ai/claude.py`、`ai/redact.py`、`client/web/js/screens/`、`tools/loadtest.py`、`Dockerfile`。 | 🔴 |

## 2. interfaces.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §2.1 | `Settings` 列了 `hints_per_game=2`、`appeals_per_game=2`，程式已沒有這兩個欄位。§4.1、§13.1 新增的欄位沒有回寫到 §2.1。 | 🟡 |
| 差異 | §4.2 | `TIMEOUTS` 範例是 `{"verify_bridge": 15, "verify_repair": 15, "judge_question": 10, "generate_fog": 30}`。程式是 `{"verify_repair": 15, "generate_fog": 30, "fib_bluff": 20}`。`AIRequest.kind` 的註解也還列著已移除的種類。 | 🟡 |
| 差異 | §6.9 | `client/rules/validate.py` 的步驟表還寫 `BET`、`EXPLAIN`、`CHALLENGE`、`MARK`。`GameState` 欄位還寫 `hunt_round`、`hunt_results`。 | 🟡 |
| 未出現 | §3.1 | `validate_expedition`、`validate_naval`、`_peer` 的檢查規則（互問、集合、拼遺跡）只在 expedition.md 零星提到，interfaces 沒有。 | ⚪ |
| 說明 | §2.7、§4.3–4.9、§5.2、§6.3–6.5 | 已標「已移除」，保留作為歷史紀錄，沒有問題。 | — |

## 3. data-model.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §1 記憶體狀態 | `Room`、`Seat`（`AI_APPRENTICE`）、`Game`（`hints_used`、`appeals_used`）、`ConceptPlay`（`stones`、`bets`、`flags`）、`Stone`、`ConnectionManager` 都是築橋時代的結構。現在是 `Lobby` 的房間、`BaseGame` 子類別（`ExpeditionGame`、`NavalGame`、`FibGame`、`DailyGame`）、`Hub.connections`、`Harbor`。 | 🔴 |
| 差異 | §2 資料表 | 欄位寫 `user_id`。實際的 `session_members`、`events`、`xp_ledger`、`user_badges`、`concept_mastery`、`lesson_book` 都用 `username`。`concept_mastery` 沒有 `stage` 欄位（階段在 `chapter_stage`）。`lesson_book` 實際多了 `pack_id`、`created_at`、`d1_done`。 | 🔴 |
| 未完成 | §2 資料表 | `stones`、`questions`、`bets`、`flags`、`repairs` 五張表**沒有建立**（築橋移除後不需要）。 | 🔴 |
| 未出現 | §2 資料表 | 程式有 `session_results`、`session_replays`、`concept_results`、`chapter_stage`、`expedition_saves` 五張表，data-model 沒列（只在 interfaces §5.5 和 expedition.md 提到）。 | 🔴 |
| 未出現 | §3 主題包格式 | `causal_steps`、`quiz`、`scenarios`（探險的遺跡、奇花、寶箱題）和 `fog[].sentences` 必須 3–4 句、新手段恰好 1 句錯句等驗證規則，只寫在 expedition.md，data-model 的 JSON 範例和欄位規則表沒有。 | 🟡 |

## 4. ai.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 未完成 | §1 `generate_fog` | AI 層（`schemas.py`、`fake.py`、`claude.py`、`TIMEOUTS`、提示詞、評估案例）都做好了，但**沒有任何遊戲呼叫它**。原本由已移除的 `GameMachine.start()` 呼叫，探險和砲戰的迷霧題都只用主題包內建的 `fog`。需要決定：接回探險（開島前預先產生），或在規格中標成「保留、未使用」。 | 🔴 |
| 差異 | §1 `hint`、§4 `hint.md`、`apprentice_*.md` | `hint` 沒有標成已移除或延後（程式沒有這個函式，燈塔提示一律用主題包的 `hint`）。§4 的 `hint.md`、`apprentice_*.md` 檔案不存在。 | 🟡 |
| 差異 | §1 下方說明 | 「`confidence < 0.6` 時 Server 將該句標為暫定」：`verify_repair` 的輸出沒有 `confidence` 欄位，程式也沒有「暫定」。 | 🟡 |
| 差異 | §2 第 1 條 | 「需要等待時切到 `AI_PENDING`」：沒有任何模式會進入 `AI_PENDING` 步驟。探險、每日一橋等 AI 時不換步驟，只廣播 `AI_STATUS`。protocol.md §4 和 client-ui §2 的「AI 判定中」也有同樣的落差。 | 🟡 |
| 一致 | §2 第 4–9 條、§3 | 3 次嘗試、重試的例外類別、`max_retries=0`、`with_options(timeout)`、`server-side-fallback` beta、`effort`（verify medium／其他 low）、`max_tokens=16000`、答案卡 `cache_control`、結構化輸出、遮蔽個資、AI 額度，都和 `backend/ai/` 一致。 | — |

## 5. protocol.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 一致 | §2 REST、§3 WS 規則、§5 訊息表 | 10 個端點、body 16 KB、限流、64 KB 訊框、1008／1009 關閉、ping 15／30 秒、`AUTH` 5 秒，和程式一致。所有程式中的訊息類型與錯誤碼都有寫在某份規格裡。 | — |
| 差異 | §4 | 「等待 AI 時的步驟是 `AI_PENDING`」（同 ai.md §2）。`Step.AI_PENDING` 只剩定義和檢查，沒有地方會設成這個步驟。 | 🟡 |
| 差異 | §7 錯誤碼 | `AI_UNAVAILABLE` 列在錯誤碼表，但 Server 從不回這個錯誤（AI 失敗一律改用備案）。 | 🟡 |
| 差異 | §6 時序圖、§8 | 築橋的時序圖（`STONES_REVEALED`、`REPAIR_TODO`、`MARK_REQUEST`…）還在。§8 雖然寫明已移除，時序圖本身沒有標示。 | 🟡 |
| 未出現 | §3 | 被同帳號登入踢掉時，Server 送 `KICKED` 後以關閉碼 **4000** 關閉連線，規格沒寫這個關閉碼。 | ⚪ |

## 6. requirements.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異／未完成 | FR-LOB-2、FR-LOB-5 | 「每隊人數 1 或 2」「AI 學徒補滿」：實際上吹牛大會和砲戰是 1–3 人、探險 1–4 人；AI 學徒已移除，吹牛大會改成 AI 船長。 | 🟡 |
| 未完成 | FR-GAME-1～8、10～13 | 築橋 5 步、石頭、紅旗、燈塔每場 2 次（`HINT_LIMIT`）、自評聊天、修復、開卷偵測（貼上標示），都已隨築橋移除。決策紀錄寫了「改由探險的遭遇取代」，但各列**沒有標成已移除**，驗收條件仍引用不存在的錯誤碼（`HINT_LIMIT`）和訊息（`ASSIGNMENT`、`HUNT_ROUND`）。 | 🔴 |
| 未完成 | FR-JUDGE-1、FR-JUDGE-4 | 對照模式的自評／質疑已移除（v11.2、v11.3）。申訴和 `APPEAL_LIMIT` 錯誤碼已移除（v9）。 | 🔴 |
| 差異 | FR-SCORE-1、3 | 「亮度、光點、校準」「插錯扣分」是築橋計分。現在的分數是燈火、星等、經驗值。 | 🟡 |
| 差異 | FR-STATE-2 | 「石頭、問題、押注、紅旗…寫入 SQLite」：現在寫入的是 `events`、`session_results`、`session_replays`。 | 🟡 |
| 差異 | FR-CONN-2 | 「逾時則改由 AI 學徒接手」：AI 學徒已移除，逾時後是空位。 | 🟡 |
| 差異 | FR-UI-1、3、4、7 | 「8 步」「石頭」「紅旗數量、燈塔次數」「揭曉動畫」是舊介面。 | 🟡 |
| 未出現 | FR-PACK-2 | 主題包確實有 3 個概念（一致），但沒提到探險需要的 `quiz`、`scenarios`、`causal_steps`。 | ⚪ |
| 差異 | FR-SOLO（§5.10） | 速橋已在 v9 移除，但這一列沒有標示。 | 🟡 |
| 差異 | NFR-4 | 「每個場次一把 `asyncio.Lock`」：程式沒有這把 lock（單執行緒、狀態機同步執行，ai.md §2 的說法才是對的）。 | 🟡 |
| 差異 | NFR-8、NFR-9 | 「AI 驗橋 15 秒」「每塊石頭 ≤ 80 字」都是築橋用語。現在是 `verify_repair` 15 秒，作答文字 1–160 字。 | 🟡 |
| 差異 | §7 不做的事 | 「VR、**可走動的 3D 世界**」：島嶼探險就是可走動的 3D 世界。 | 🟡 |
| 差異 | §8 決策紀錄 | 2026-10-17 寫「LLM 為 Claude Sonnet 5.5」，目前預設是 Opus 5.5（可用環境變數改）。這是歷史紀錄，可以保留，但需要補一列說明。 | ⚪ |

## 7. game-rules.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §6 錯題本 | 「在築橋類模式中押 2–3 箱卻講錯的重點」：現在的錯題來源是探險選信心 2–3 答錯（expedition §5、§9）。 | 🟡 |
| 差異 | client-ui §1「規則卡」 | client-ui 寫「game-rules v8 §1 的三種規則卡」，game-rules §1 現在是探險、吹牛大會、砲戰、每日一橋四種（築橋、抓冒牌句已標移除）。 | ⚪ |
| 一致 | §5.5、§7.3.1、§7.4、§8 | 吹牛大會、每日一橋計分（✔ +2／◐ +1／✖ 0、複習 +4）、12 枚獎章，和程式一致。 | — |
| 說明 | §3、§5、§7.1–7.3 | 已標「已移除」，沒有問題。§11.2 全班模式自己標了「M4，尚未依 v8 精簡」。 | — |

## 8. expedition.md

和程式高度一致（區域、事件抽選、信心與燈火表、體力 10、道具上限 3、關主 3／4 格血與 8 回合、全島燈火 20／50／100、聊天 0.8 秒與 30 則、日誌 200 題、互問距離 4、協定訊息表）。只有兩處容差：

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §3 互動距離 | 規格是 ≤ 2.5，程式 `REACH = 3.5`。程式註解寫明「留一點延遲的餘裕」，規格沒寫。 | ⚪ |
| 差異 | 合作集合距離 | 規格是 6，程式 `RALLY_REACH = 6.5`（同上）。 | ⚪ |

## 9. naval.md

一致：海域 45、開場 ±20、射程 30、射界 40°、血量 10 × 對方人數、8 分鐘、裝填 3 秒、作答 30 秒、齊射 5 秒 +2、題型權重 45／30／15／10、炸膛 0／1／3。沒有發現落差。

## 10. client-ui.md

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 差異 | §2「AI 判定中」 | 「迷霧滾入、顯示嘗試次數或**改用對照模式**」：對照模式已移除，`AI_PENDING` 也不會出現（見 ai.md）。 | 🟡 |
| 未出現 | §3 合法性檢查 | 表格只有通用、`RECALL`／`FIB_*`、`EXP_*` 三列。程式另有 `validate_naval`（`SEA_HELM`、`SEA_DRAW`、`SEA_ANSWER`）和互問、集合、拼遺跡的檢查（`_peer`）。 | ⚪ |
| 未出現 | 全文 | `client/web/js/feedback.js` 和 `client/web/js/explore/`（`island.js`、`lantern.js`）沒有被任何規格提到（§1.6「手感與回饋」講的應該就是 `feedback.js`）。 | ⚪ |

## 11. deployment.md

一致：安裝、啟動、mock 參數、AI 設定、壓力測試（`tools/loadtest.py`）、資安與防濫用、CI／CD、Render（Starter 方案、`/data` 磁碟、映像檔部署）。Supabase 已標「規劃中，尚未實作」。

| 類型 | 位置 | 內容 | 嚴重度 |
| --- | --- | --- | --- |
| 未出現 | 全文 | `client/tools/` 裡的 `build_terrain_atlas.py`、`fetch_textures.py`、`pack_polyhaven.py`、`reduce_tree.py` 沒有使用說明（`build_ui_textures.py`、`gen_mock_expedition.py`、`glb_to_js.py` 有寫）。 | ⚪ |

## 12. tasks.md、README.md、report-outline.md

- tasks.md：只剩 T3.8（AI 燈塔提示、AI 版學徒、朗讀、語音）標「⬜ 延後」。其中「AI 版學徒」已隨 v9 移除，應該改標為取消。T2.4 寫 `generate_fog` ✅，但目前沒有遊戲呼叫它（見 ai.md）。
- specs/README.md：tasks.md 的狀態寫「進行中」，可以確認是否改成「完成（M4 以外）」。
- report-outline.md：只是報告章節大綱，不需要對照程式。

---

## 建議的處理順序

1. **🔴 architecture.md §1、§3、§5、§8**：改成現在的模組與目錄（Hub、BaseGame 與四種模式、learning、security）。這份最常被拿來看架構，落差也最大。
2. **🔴 data-model.md**：§1 改成現在的記憶體結構；§2 改成 `db.py` 實際的 13 張表與欄位（`username`）；§3 補上 `causal_steps`、`quiz`、`scenarios`。
3. **🔴 requirements.md §5**：築橋類的 FR 標成「已移除（v9）」並指向替代的探險需求，或改寫成探險、砲戰、吹牛大會、每日一橋的需求。順便修 NFR-4、NFR-8、NFR-9、§7。
4. **🔴 `generate_fog` 要決定**：接回探險，或在 ai.md、tasks.md 標成「保留、未使用」。
5. 🟡 清掉 `AI_PENDING` 步驟和 `AI_UNAVAILABLE` 錯誤碼的說明，或在程式中移除它們。
6. 🟡、⚪ 其他小落差一次在各規格中修正。
