# 島嶼探險 AI 擴充：實作分工與交付計畫

> 技術部 · 2026-12-14 · 依據：#72 最終規格（含 #75）與 [SPEC-DELIVERY](../../specs/game-delivery.md)、[SPEC-JOURNEY](../../specs/player-journey.md)
> 目標：完成 G01–G11 全部新設計（不是 MVP），功能可用、資安防護、遊戲流程無 bug。

## 1. 開發紀律（所有 Agent 必守）

1. **SDD**：每個變更先找到權威規格條目（檔名 + 條號或 AC 編號）。規格不足或矛盾時**先停下回報技術主管**，不得自行發明行為；技術主管補規格或轉問 PM。
2. **TDD**：每個 AC 先寫失敗測試，確認紅燈，再實作到綠燈，最後重構。測試名稱或 docstring 帶 AC 編號。交付時附「紅燈證據」（第一次執行的失敗摘要）。
3. **不得退化**：每次交付前跑全套 `QT_QPA_PLATFORM=offscreen FEYNRUTA_AI=fake pytest -q`，基線 1278 通過。一般房、其他模式、舊存檔的回歸不可壞。
4. **注入時鐘與種子**：所有計時以注入時鐘測試，不用真的 `sleep`；亂數用固定種子；AI 一律 `FakeAI`。
5. **資安**：所有新輸入以嚴格 pydantic 模型驗證（`extra="forbid"`、長度與列舉上限）；私人欄位（選項、信心、判定、提示、`assist`）只送本人，測試以金絲雀逐一檢查每位收件人；新增 REST 一律驗權且只回本人資料；SQL 一律參數化；不記錄原始回答或密鑰。
6. **提交**：小步提交，訊息寫明 AC 編號。不得修改其他 Agent 擁有的檔案；需要時回報技術主管協調。

## 2. 角色與檔案擁有權

| Agent | 模組 | 擁有的檔案（可修改） |
| --- | --- | --- |
| backend-core | G01 房間、存檔、交易、協定 | `backend/main.py`、`backend/store/db.py`、`backend/game/base.py`、`backend/config.py`、`shared/protocol.py`、`backend/security.py`、`docs/adr/` |
| content-model | G02 教材與日影盤模型 | `backend/packs/*`、`content/packs/*`、新增 `backend/game/expedition/solar.py`、`backend/game/expedition/world.py`（洩答排除） |
| learning | G03 個人證據與分析 | `backend/learning/*`、新增 `backend/learning/metrics.py`、`backend/learning/events.py` |
| lab-engine | G04 同島合作（伺服器） | `backend/game/expedition/game.py`、`coop.py`、新增 `backend/game/expedition/lab.py` |
| client | G04 以後的 Client | `client/**`（含 `client/web/js/**`、`client/rules/validate.py`、`client/app.py`） |
| qa-security | 跨模組驗收、壓測、資安 | `backend/tests/test_flow_*.py`、`tools/loadtest.py`、`docs/security/`；發現的缺陷回報擁有者修 |
| P1 各組 | G05–G11 | 開工前由技術主管依當時程式重新劃分 |

共用檔案（`specs/*`、`tasks.md`）只由技術主管修改。

## 3. 交付批次

| 批次 | 平行工作 | 依賴 | 完成條件 |
| --- | --- | --- | --- |
| **W1 基礎** | backend-core：ADR 0001 交易、遷移 1（含 `d1_end`、`lesson_attempts`、證據表、動作表）、保留與清除、注入時鐘與截止時間 task、寬限計時、REST 踢除視同斷線、版本協商與三個錯誤碼、`EXP_LAB` 嚴格模型與動作去重、AI 佇列上限。content-model：主題包 v2、`solar_shadow` 幾何與判準、變式／探針／台詞／洩答排除、範例活動。learning：`challenge()` 新契約（#73）、五項指標與衍生旗標的純函式、`learner_model` 讀 `stats`（#74）、下一步規則 | 無 | AC-SYNC 中與房間、存檔、時鐘相關者；AC-EXT-02a–d；AC-EAI-13 純計算案例；全套回歸綠燈 |
| **W2 同島實驗** | lab-engine：SPEC-EXP-LAB 全部轉移（P01–P31、L01–L20）、延後結算、發布閘門、聊天隔離、占用、關主邀請與集合（AC-SYNC-32–34a）、事件寫入。client：日影盤、成員列、倒數、證據、變式、探針、續做、鍵盤與播報、錯誤處理。learning：事件與分析接入、`EXP_LOG`／`EXP_CLEAR`／圖書塔 | W1 | AC-LAB-01–37、AC-SYNC 其餘、AC-EAI-10、11、13、AC-JNY-01–03、05 |
| **W3 P0 驗收** | qa-security：多人模擬（1–4 人矩陣、金絲雀）、AC-FLOW-01、壓測 `lab` 情境、資安審查；各擁有者修缺陷 | W2 | P0 全部 AC；資安審查無未處理的高、中風險 |
| **W4 P1-A** | G05 學徒與追問、G06 村民與世界、G07 導演與策略、G09 教材與合作擴充（登錄表、第二種模型、港史教材、動態四角色、可替換儲存） | W3 | 各模組 AC；AC-FLOW-03 的非語音部分 |
| **W5 P1-B** | G08 迷霧與關主（先補雙端題型與重連契約）、G10 回港與再登島 | W4 | AC-FLOW-02、04、AC-JNY-04、06–08 |
| **W6 P2** | G11 選用語音（先立 ADR） | W4 | AC-FLOW-03 全部 |

每批結束：技術主管審查 diff、跑全套測試、合併到 `claude/eloquent-knuth-p5rjii`（PR 目標為 #72 的分支），並在 PR 回報 AC 勾選情形。只有測試真的通過的 AC 才勾選。

### 3.1 W4 P1-A 分工（技術主管，W3 結束後）

W4 先做「設計備忘」再寫程式：各擁有者交一份 `docs/plans/w4-<模組>.md`（每個 AC → 檔案與函式、新增協定訊息與欄位、要碰到別人檔案的接點、資料保留與隱私、測試清單），技術主管核准並補規格後才開工。

| 模組 | 擁有者 | AC | 主要檔案 |
| --- | --- | --- | --- |
| G05 學徒與追問 | companion（新）| AC-EAI-01、02、AC-EAI-10 的學徒部分 | 新增 `backend/game/expedition/apprentice.py`、`backend/ai/prompts/` 的學徒與追問範本、`backend/ai/schemas.py` 的對應模型 |
| G06 村民與世界 | lab-engine（G04） | AC-EAI-04、05、AC-EXT-06a、06b | `game.py`、新增 `backend/game/expedition/villagers.py`；情境資料由 content-model 提供 |
| G07 導演與策略 | learning（G03）負責規則；content-model（G02）負責策略登錄；lab-engine 負責關主選題接線 | AC-EAI-08、AC-EXT-03a、03b、AC-EAI-07 的個人化選題 | 新增 `backend/learning/director.py`（純函式）、`backend/packs/strategies.py`；`coop.py` 接線 |
| G09 教材與合作擴充 | content-model：登錄表、第二種模型、港史教材、分檔；lab-engine：動態四角色與私人副本；backend-core：可替換儲存 | AC-EXT-01a、01b、02a–d 剩餘、05a、05b、07b、08a、08b | `backend/packs/*`、`content/packs/*`、新模型模組、`lab.py`、`backend/store/` |
| 協定與接線 | backend-core（G01） | 各模組新增訊息 | `shared/protocol.py`、`backend/main.py` |
| 畫面 | client | 各模組的畫面、無障礙與錯誤復原 | `client/**` |

跨擁有者的接點一律在設計備忘中列出，由技術主管排定順序；不得直接改他人檔案。

## 4. 風險與待補規格

- **G08**：SPEC-JOURNEY §2 要求開工前先補兩端題型、回覆格式與重連契約。W5 前由技術主管起草並請 PM 確認。
- **G11**：語音屬 P2，需另立 ADR（裝置端轉寫在 QtWebEngine 的可用性待驗證）。
- **G05–G10 的 AI 生成**：依 AI 契約以 FakeAI 驗證規則與備案；真實模型品質只能另以評測報告呈現，不以關閉功能結案（SPEC-DELIVERY §2）。
- 試玩指標需要真人資料；本計畫只能交付量測功能與以測試資料驗證，不得宣稱試玩已通過。

## 5. 技術主管裁定紀錄

W2 起各 Agent 依此實作，不再重開。

**G02（content-model）**
- 擴充房掛上活動後若題目被排除，該區遭遇上限依排除後題數重算並重抽；只保證「沒掛活動時與一般房同佈局」。
- 證據配對須涵蓋所有兩兩組合且每個誘答配對都有台詞；離線可完成的策略目前只認 `inquiry`；分檔包固定五檔，其他檔一律 PackError；v2 ID 限 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`；變式 `context_id` 選填，有寫才查唯一。
- `review: pending` 的迷霧段落不上正式島：由 G02 在 `world.py`／`questions.py` 過濾（W2 G02 小修）。

**G03（learning）**
- AC-EAI-13c-2、13d-1 的規格矛盾已修正（D7 失敗即設 `d1_done = 1`；13d-1 用 250 個不同 `item_id`）。
- `probe_offered` 的 `event_id` 為 `{visit_id}:probe_offered:{seq}`（SYNC §1）；`first_action` 的 detail 欄位為 `action_kind`（SPEC-EVENT）。
- 有版本的報告：talk 只從 `stats` 計，evidence 只加教具獨立首答，避免重複計算。
- 試玩分層：`playtest_summary` 回原始值供驗收，任何對外輸出（REST、報表）必須先經 `suppress_small`。
- 其餘暫定（p90 最近秩、鎖定與曝光同時算受助、`skipped{restart_closed}` 算未提交離開、寶箱以 `answered` 代表提交）照 G03 報告採用。
- `game.py._visit_report` 帶 `summary_version: 1` 與 `stats`、`record_report` 單交易寫 `lesson_attempts`、寫入端 `validate_event`：W2 由 lab-engine 與 learning 分工接入。

**G03 W2（learning 接入）**
- 依報告寫入的探險重點 `source_key` 為 `{sid}:{user}:{visit_id 或 legacy}:{cid}:{pid}`；擴充房的結算事件仍用 SYNC §2.6 的 `event_id`。
- 沒有對應 `source` 的舊模式（一橋以外的 bridge／legacy）不寫 `lesson_attempts`，欄位與 XP 照舊更新。
- 新錯題的 `created_at` 用報告的 `now`；`model_version` 資料庫存整數、讀出轉字串（SPEC-EVENT 為字串）。
- 個人分析沒有分層，不需遮蔽；`playtest_summary` 對外輸出仍須經 `suppress_small`。
- `record_report` 回 None 時不送 `LEARNING_UPDATE`；探險 XP 必須在同一筆交易內（`extra`），由 backend-core 接入 `main.py`。

**G01 W2（報告寫入）**
- 遊戲把本趟事件放在 `report["events"]`、`report["visit_id"]`（ADR-0001 §10）；Hub 取出後傳給 `record_report`，不存進 `report_json`。
- 報告寫入失敗時不送 `STORAGE_RETRY`（玩家已離島、無請求可回），留在佇列重試，成功後才送 `LEARNING_UPDATE`。
- 超過 `storage_retry_max` 只升為 CRITICAL 並持續重試，不丟報告；W3 壓測需確認佇列在持續故障下的記憶體上限。

**G04 W2（lab-engine）**
- AC-SYNC-43 與 SPEC-EXP-LAB §2.5 矛盾：以發布閘門為準，暫緩的 +2 任何人都看不到（組外者只看到位置），已改 AC。
- 擴充房的 `lesson_attempts` 依 SYNC §2.6 寫在結算交易：遊戲以登島時載入的錯題快取規劃，`Conflict` 時 Hub 呼叫 `game.reload_learning(user)` 後重規劃一次；`record_report` 不再為同趟結算事件寫嘗試。離組後才結算者因此不漏（Q5）。
- 文字入口的探針：`EXP_INTERACT path: solo_lab` 開單人實例，`stage` 沿用 `done`／`retry_later`，以 `predict` 作答（SPEC-EXP-LAB 探針文字版入口）。
- `effect_id` 在該活動第一次發布正的全島燈火貢獻時套用（SYNC §1）。
- `model_version` 傳字串 `"1"`；變式無 `context_id` 時以 `variant_id` 代替；Q8（新欄位只在擴充房）、Q9（走去集合是一個 LabPlan）照採。
- `solar-altitude` 的 `spoiler_terms` 為單字，AI 迷霧多半被篩掉並退回主題包段落：符合 §1.9.6 的保守規則，P0 照用。
- TDD 補救：lab 測試多為實作後補，比照 G01 做逐項變異驗證。

**SPEC-AI §1.1（AI 迷霧來源，P0）補漏**
- AC-AI-01–06 原本沒有測試，且 W2 lab-engine 把「關主戰不用 AI 段落」只套在擴充房；依 §1.1「第 2、3 條一般房仍適用」更正為所有房間。
- 分工：content-model 公開題目帶 `origin`、AC-AI-04；lab-engine 結果／日誌／報告帶 `origin`、AC-AI-01–03、06 與擴充房計分；backend-core AC-AI-05（`AI_RESULT` 只在遊戲接受後寫）；learning AC-AI-02；client 顯示「AI 練習段落」。
- 與既有測試衝突的斷言可依 §1.1 修改，須在報告逐條列出。

**Client W2 與相關協定補充**
- 協定補三欄（技術主管補，W2）：擴充房 `EXP_WORLD.encounters[].lab: true`（只布林）、文字入口 `EXP_RESULT.probe_available`（含 `retry_later`）、`controls.sun.idle_limit_ms`。分別由 content-model、lab-engine 實作，Client 不得自行推斷。
- EAI 訊息改為嚴格型別（拒絕 `"2"`、`true` 等轉型）；布林 `req_id` 一律無效（G01）。
- Client 待辦：學習分析顯示（client-ui §7「回港與圖書塔」）、改用上列欄位、目視檢查。每個 `effect_id` 的美術 P0 先用通用燈與提示；提示鈕 Tab 順序由 client 決定並記錄；「3 次仍失敗」指總共 3 次；P30 提示以 Server `private.notices` 為準。
- Client 尚未對真 Server 端到端執行：W3 qa-security 必須以真 Server 跑多人流程。

**G04 W2b**
- 變異驗證 71 個、67 個被抓到、4 個為等價變異（已逐一說明）；新增 7 個測試殺死存活者。
- 裁定：效果在無事件的發布時不另寫證據列；重啟補套 `shared_hold` 只補區域燈火；探針在 `retry_later` 只在無剩餘變式時提供；文字入口的 `answered` 嘗試寫在寫入該事件列的交易。已補入 SYNC §1、SPEC-EXP-LAB。
- 瀏覽器測試（`client/tests/test_lab_web.py`）在多工負載下會逾時失敗，CI 不執行：交給 client 改成可重現且快速，W3 前必須穩定。

### W3 QA 裁定（fecfd08）
- QA W3 已合併：AC-FLOW-01 1–4 人旅程、韌性、隱私 canary、安全、AC-LAB-37、負載 `lab` 情境、資安審查 `docs/security/eai-p0-review.md`。結論：P0 尚不可出貨。
- DEFECT-3（High，計時器忙等）：lab-engine 修 `next_deadline` 回傳穩定時間；backend-core 加 Hub 單次讀鐘與「deadline <= now 必觸發」防護。
- DEFECT-4（High，批次離場互相覆寫、結算遺失）：lab-engine 依序折疊離場計畫。
- DEFECT-1（Medium，chunked body 繞過 16 KB）、DEFECT-2（Low，`/debug/stats`）：backend-core。
- 裁定：每 session 世界/實驗動作上限 20/s（token bucket，burst 20），超限回 RATE_LIMITED 且不寫 ledger/evidence/events；同成員 100 ms 內 move 合併轉發。先寫 SPEC-EXP-SYNC 條文與 AC。
- 裁定：報告重試佇列上限 1000，溢出丟最舊並記錄（僅 visit_id）與計數；正常關機嘗試一次 5 s 清空。
- 裁定：聊天與使用者名稱於輸入時移除 bidi 控制字元與 C0/C1 控制字元（保留 \n）。
- 客戶端 `esc()` 補跳脫 `'`（client）。
- 延後交 PM：同形字/大小寫變體使用者名稱、`events` 表保留期限（SYNC §2.5 開放項）、實驗村民在兩隻 Boss 之後導致負載測試無法遠端重複實驗。
- AC-SYNC-40/41 判定待 DEFECT-3 修復後，以 Docker `--cpus 0.5`、10 分鐘、客戶端分離程序重跑。

### W3 負載驗收裁定（51bc9df）
- AC-SYNC-40/41 在 §11.1 正式條件（Docker 0.5 CPU、512 MB、50 房 × 4 人、10 分鐘、客戶端分離程序）未通過：結算正確（0 重複、0 遺漏、0 卡住），但延遲、交易、房鎖、錯誤目標全部失敗；30 分鐘浸泡 RSS 未持平。報告：`docs/security/eai-p0-load.md`。
- 主因為 0.5 vCPU 下的 Python CPU；SQLite 為次要因素。
- DEFECT-5（High，backend-core）：房鎖內不再等待 DB 寫入（事件紀錄改批次背景寫入）、單一連線的 move 合併、廣播只編碼一次、減少 commit 次數。
- 裁定：核准 SQLite WAL + `synchronous=NORMAL`（程序崩潰與重啟不遺失；斷電可能遺失最後數筆交易但不會損毀）。
- DEFECT-6（Medium，learning + backend-core）：學習統計改為增量彙總，結果必須等於全量重算；learning 先提供 API，backend-core 接線。
- DEFECT-7（Medium，backend-core）：重新加入同一房改為冪等；查明合法客戶端收到 1008／1011 的原因。
- DEFECT-8（Medium，backend-core）：RSS 持續成長。裁定：SYNC §11.3 新增 30 分鐘浸泡門檻（RSS < 400 MB，最後 10 分鐘成長 < 1 MB/min）。
- 門檻不得自行放寬；若 0.5 vCPU 下確實無法達成，附數據交 PM／使用者決定。
- 壓測專用啟動器 `tools/loadserver.py` 不在正式映像內，需 `FEYNRUTA_LOADTEST_SEAM=1` 與 token 才能啟動，正式 app 對其路由回 404（測試已涵蓋）。

### W3 效能第二輪裁定（d9d295c）

G01 第一輪後：AC-SYNC-40/41 的 10 分鐘指標達標（「錯誤」一列是負載工具把注入踢除的 4000 關閉算成非注入錯誤）；30 分鐘長跑的延遲、`tx` 與 RSS 成長不達標。門檻不放寬，裁定如下：

| 編號 | 裁定 | 負責 |
| --- | --- | --- |
| R-1 | `UserHistory` 的記憶體要有上限：每位玩家的常駐量為 O(概念數＋最近幾趟)，較舊的原始列折成彙總；需要重建時回資料庫讀，結果仍須等於全量重算（既有隨機序列測試）。先改 SPEC-EXP-LEARN §6「增量彙總」再實作。另修「first」指標依 `attempt_id` 隨機順序而變的不確定性 | G03 |
| R-2 | `exp_lab_actions.result`（及 `session_results` 的大欄位）改存壓縮後的位元組；`RESULT` 重送的內容與第一次完全相同（AC-SYNC-10 不變），清除規則不變。先改 SYNC §2.6 的資料表說明再實作，含既有資料的遷移 | G01 |
| R-3 | 頻率規則的 1008 改為「同一連線 60 秒內被丟掉 200 則以上」（protocol §2「訊息頻率」） | G01 |
| R-4 | 其餘 RSS 成長：G01 找出來源；可評估 `MALLOC_ARENA_MAX=2`（Dockerfile，需寫進 deployment.md） | G01 |
| R-5 | `tools/loadtest.py` 的 `RoomRunner.loop()` 要看 `expect_close`，注入踢除的 4000 不算非注入錯誤；加測試 | QA |

三項合併後，QA 重跑 AC-SYNC-40/41 與 30 分鐘長跑。

R-1 審查（G03 `g03-w3-bound`，合併於本次）：
- 核准：每位玩家常駐 3 趟原始列，較舊的折成彙總；「first」依 `occurred_at`→`settled_at`→`t_ms`→動詞排序（SPEC-EVENT）。
- 核准（技術主管裁定，PM 知悉）：§3.5 下一步建議的 `basis` 只列最近 10 筆依據；規則是否成立仍以完整歷史判斷。
- 後續（G01）：`analysis()` 同步重建目前以 `file:…?mode=ro` 自開連線讀資料庫，改由 `Database` 提供同步的只讀方法（走既有只讀連線，支援 `:memory:` 測試庫），G03 改呼叫該方法。

W3 效能第二輪審查（G01 `g01-w3perf2`，合併於本次）：
- 港口斷線清理迴歸（取消落在 `pump` finally）修好：`serve()` 以 shield 跑 `on_disconnected`；原測試 100 次 0 失敗。
- R-3、R-1 後續（`Database.evidence_sync`）、`events`／`session_members`／`xp_ledger` 索引（延遲漂移的根因）核准。
- R-2 核准，含 SYNC §2.3「退版」列：§2.4 第 6 點的例外，退版前停機執行 `python -m backend.store.db --decompress <db>`。
- `exp_lab_actions` 的磁碟大小未降（WITHOUT ROWID 溢位頁）：§11.3 不設門檻，本輪不處理。列入待辦，候選為 (b) 精簡 `RESULT`（目前重複後續 `EXP_LAB`／`EXP_STATE`，需協定變更、PM 同意）或 (a) 固定字典壓縮。
- R-4：R-1 後 RSS 持平，不採用 `MALLOC_ARENA_MAX`。
- G01 30 分鐘長跑：§11.3 全部達標，唯 1 筆 `LIST_ROOMS SocketClosed` 疑似負載工具誤判，交 QA 查證後正式重跑。
