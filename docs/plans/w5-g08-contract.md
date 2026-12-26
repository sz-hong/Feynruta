# W5 G08 迷霧與關主：兩端契約（PM 已核可，2026-12-23）

> 技術主管起草 · 2026-12-23 · 依 [SPEC-JOURNEY §2](../../specs/player-journey.md)「G08 開工前先補兩端題型、回覆格式及重連契約」、[SPEC-EXP-AI §3.3、§3.4](../../specs/expedition-ai.md)、[SPEC-DELIVERY G08](../../specs/game-delivery.md)、AC-EAI-06、07、AC-JNY-04。
> 全部只在擴充房（`exp_ai = 1`）且新旗標開啟時出現；一般房、舊 Client 與旗標關閉時行為不變（原版房回歸）。標〔PM〕的問題已由 [PM 決策](https://github.com/sz-hong/Feynruta/pull/82#issuecomment-8005112207)定案，見 §G；**§G 與前文不同時以 §G 為準**。

## 0. 範圍與旗標

| 部分 | 內容 | 旗標（SYNC §12，預設關） |
| --- | --- | --- |
| A | 關主「講」回合的作答方式：自由講解或證據組句 | `boss_explain_modes` |
| B | 關主選題順序：基礎提取 → 找出矛盾 → 應用 | `boss_phases` |
| C | 迷霧怪證據追問（一般 ≤ 1、精英 ≤ 2） | `fog_followups` |
| D | 開局免打字路徑驗證（每區可開門、關主可通關） | 永遠執行，只產生報告與 `typing_free` 標記 |

## A. 關主「講」回合：作答方式

### A.1 流程

1. 回合抽到 `talk` 時，`EXP_BATTLE.next_question` **先不帶題目**，改帶 `mode_offer: {round, options: ["free", "compose"]}`（只送本人）。
   - 該重點沒有已審核的組句判準（content §A.4）時，**全隊**在抽題時就改抽相容的非文字題型（`quiz`／`scenario`／`chain`／`fog` 中可用者），仍遵守「不可連續同型」；不送 `mode_offer`。
2. 本人送 C→S `EXP_BOSS_MODE {encounter_id, round, mode: "free" | "compose"}`。
   - 成功 `RESULT {next_question}`：`free` 為現行 talk 題；`compose` 為組句題（A.2）。
   - 同一回合第二次送 → `ALREADY_SUBMITTED`（選定後不可切換）。`round` 不是目前回合 → `WRONG_STEP`。
3. 作答沿用 `EXP_ANSWER`：`free` 照舊文字；`compose` 的 `answer` 為證據 ID 的順序（同 `chain` 形狀：`list[str]`，長度等於 `slots`）。
4. 同隊各人可選不同方式；結算時間、首答、信心、難度、傷害規則都不變。

### A.2 組句題 `next_question`（`mode = compose`）

```
{qtype: "talk", mode: "compose", point_id, point_name, prompt,
 evidence: [{evidence_id, text}],   // 已審核的證據卡，含干擾卡，順序已打亂
 slots: int}                        // 要排出的張數
```

不得含正確順序、哪張是干擾、判準或任何人的答案。

### A.3 判定與紀錄

- 依已審核的 `evidence_id` 與排列判準判 `ok`／`partial`／`wrong`（部分正確：選對證據但順序錯，對應現有 `chain` 規則）。傷害照原規則。
- 事件：`answered` 的 `answer_kind = compose`、`modality = operate`（記為操作推理）；**不得**記為「講懂了」，不更新講解類掌握。`free` 照舊 `explain`。
- 沒有 AI、AI 逾時：`free` 走自動比對（現行），`compose` 不需要 AI。單人同樣可完成。

### A.4 內容需求（G02）

每個重點可選填 `compose: {evidence: [{evidence_id, text, source}], answer: [evidence_id…], status}`，只有 `status: approved` 才算「有等價判準」。未核可即視為缺席（同 PM-8 的處理）。〔PM〕誰撰寫、誰審核、季節包是否先補。

### A.5 重連

- 已選方式：重連的 `EXP_BATTLE` 本人副本帶 `my_mode` 與該方式的 `next_question`，不再送 `mode_offer`。
- 未選：重送 `mode_offer`。
- 已作答：同現行，等待結算；不可改方式重答（`ALREADY_SUBMITTED`）。
- 選定方式寫入回合狀態（同首答鎖定的工作單元），重連、伺服器重啟後都能還原。

## B. 關主選題順序

| 階段 | 題型（依可用性） |
| --- | --- |
| 基礎提取 | `quiz`、`talk` |
| 找出矛盾 | `fog`（關主使用迷霧題時不追加辯論，SPEC-EXP-AI §3.3） |
| 應用 | `scenario`、`chain` |

- 回合依「提取 → 矛盾 → 應用」循環；階段內沒有可用題型就跳到下一階段；仍遵守不可連續同型、守塔者跨概念輪替、最多 8 回合與提前勝利。〔PM〕這個對應是否同意。
- 與 W4 的 `pick_boss_items`（個人化情境、`pick_reason` 只在本人副本）共存：先定階段與題型（全隊一致），再按人挑情境。

## C. 迷霧怪證據追問

- 迷霧怪遭遇結算（揭曉正確說法與出處、驅散、扣血）**之後**才提供追問，不延後原遭遇釋放。
- 走 W4 I-12 的追問通道：`EXP_STATE.talk.followup`，`asker: "monster"`，`intent: "counterexample"`；玩家可點教具或知識卡（`choice_id`）、或文字回應，可隨時 `skip`。
- 次數：一般怪最多 1 次；主題包把該迷霧怪標 `elite: true` 者最多 2 次；未標一律一般。
- 只用已審核、有出處的段落；`origin: ai` 段落不得作為反例或評量依據。最後一張卡重申正解（`talk_result.correction`）。
- 不新增未審核錯句、不重算傷害；追問答對不發燈火（同 I-19）。〔PM〕精英怪要不要有額外獎勵。
- 事件：`followup_offered {asker: monster}`，結果 `answered`／`skipped`／`left`；原怪只結算一次。

## D. 開局免打字路徑驗證（AC-JNY-04）

- 開局用當次種子，對每一區計算「排除洩答題後的非文字題」能否達到開門門檻，關主是否存在全程非文字回合（`talk` 有核可組句判準，或可改抽非文字題型）。
- 不足時換用已審核候選；仍不足 → 該包本局標 `typing_free: false`，寫入開局紀錄與教材報告。標記只用於報告與教材頁，不影響遊戲。
- 不新增訊息。

## E. 協定變更摘要

| 方向 | 訊息 | 變更 |
| --- | --- | --- |
| S→C | `EXP_BATTLE`（本人副本） | `mode_offer`、`my_mode`；`next_question` 的組句形狀 |
| C→S | `EXP_BOSS_MODE`（新） | `{encounter_id, round, mode}` |
| C→S | `EXP_ANSWER` | `compose` 時 `answer: list[str]` |
| S→C | `EXP_STATE.talk.followup` | `asker` 加 `monster` |

## F. 送 PM 的問題

| # | 問題 | 技術主管建議 |
| --- | --- | --- |
| PM-9 | 「講」回合方式選擇有沒有時限？沒選就逾時算未作答，還是預設自由講解？ | 沿用回合逾時，逾時算未作答，不代選 |
| PM-10 | 組句判準由誰撰寫與審核？季節包要不要先補，還是先只在測試包驗證？ | content-model 依審核清單產出，PM 逐條核可；先在季節包補 3–5 個重點 |
| PM-11 | B 節題型與階段的對應是否同意？ | 如上表 |
| PM-12 | 精英迷霧怪要不要額外獎勵（燈火或圖鑑）？ | 不加，避免刺激刷怪 |
| PM-13 | 免打字不足的教材，要不要在教材頁對老師顯示「不支援全程免打字」？ | 顯示，只給教材頁與報告 |

## G. PM 決策與實作裁定（取代上文相衝突處）

### G.1 選擇作答方式的時間（PM-9）

`boss_invite_timeout_s` 只管集合，不管這裡。現行關主作答沒有期限，所以：

- **多人房**：選擇階段 `boss_mode_timeout_s`（新設定，試玩值 30 秒），伺服器管理、每人各自計時。選定後取消倒數，之後沿用原答題規則（無期限）。日後該模式若有作答期限，選方式和答題共用原截止點。
- **單人**（開戰名單只有 1 人）：不限時。
- **起算點**：「本人收到選擇畫面可操作時」。Client 畫面可操作時送 `EXP_BOSS_MODE {encounter_id, round, mode: "ready"}`；Server 從收到第一次 `ready` 起算。送達後 5 秒仍沒收到就由 Server 起算，不讓 Client 拖住全隊。重複的 `ready` 不重計。
- C→S `mode` 定案：`"ready" | "free" | "compose" | "skip"`。`skip` 是「這回合先跳過」。
- `mode_offer` 定案：`{round, options: ["free", "compose"], can_skip: true, left_s: int | null}`；`null` 表示不限時或尚未起算。
- **重連**：未選者拿回 `mode_offer` 與剩餘時間；已選者拿回題面。都不重新計時。斷線期間倒數照走；寬限期內回來若已到期，就看到本回合未作答。
- **未作答分開記錄**：`unanswered_reason: "skipped" | "timeout" | "disconnected"`。三者都不推定自由講解、不記概念錯誤、不影響掌握、不當成 `wrong`；對戰鬥的影響沿用現行「未作答」規則。到期時本人離線記 `disconnected`。事件另記選擇畫面開啟後經過的毫秒數，供觀察是否有人還在讀就被跳過。
- 全員未選或都跳過：回合照常結算並進入下一回合，不得卡住、不得無限重抽。
- `skip`／逾時後才到的 `free`、`compose`、`EXP_ANSWER` 一律拒絕。截止同時送達時，以房鎖內先處理者為準，只有一個結果。

### G.2 組句內容（PM-10）

- `compose` 欄位：`{goal, evidence: [{evidence_id, text, source, distractor_reason?}], answers: [[evidence_id…], …], examples: {ok: […], wrong: […]}, status}`。`answers` 可列**多個等價順序**，任一個都判 `ok`；若多種順序都合理卻列不完，先改題。
- 季節包先寫 3–5 個重點，涵蓋季節成因、晝夜長短、太陽高度角；`status: pending`，附 `docs/content-review/boss-compose.md` 供自然科教材審查者核對，再由 PM 逐條核可。**未核可前正式包不得標 `approved`**；程式與端對端測試用測試包驗證。
- 未核可時全隊在抽題時就改抽。
- 兩種方式在畫面上同樣容易找到，先選再看題；`mode_offer` 不得透露題目、重點或證據。組句只記操作推理。

### G.3 階段（PM-11）

`quiz/talk → fog → scenario/chain`。同一回合全隊同階段、同題型。缺題就跳階段，禁止連續同型。沒有任何合法輪替時停止抽題，記 `boss_material_shortage`（報告可見）並走現行的結束規則，不得無限重抽。關主的 `fog` 不追加辯論。

### G.4 迷霧追問（PM-12）

不額外發燈火或圖鑑。追問結束（答完、略過、離開前的收尾）用一句話指出**哪條證據推翻了錯句**，保留出處與正解；資料不足以指出證據時只說正解與出處，不編造。可直接離開，原遭遇只結算一次。

### G.5 免打字標示（PM-13）

- 給老師看：教材頁與報告列出「本局不支援全程免打字」、缺口區域與原因。
- 依**實際種子與實際開啟的功能**驗證；沒啟用的組句或選用語音不得算入。
- 分清 `scope: "seed"`（這次種子不足）與 `scope: "pack"`（整包缺題）。形狀：`typing_free: {ok: bool, gaps: [{zone, reason, scope}]}`。
- 要標「支援」，須有無 AI、無麥克風、無必填文字的全程測試佐證。

### G.6 驗收（PM 指定）

1–4 人同島同輪。四人案例：一人組句、一人自由講解、一人選前斷線重連、一人選後重連。另測截止同時送達、全員未選、重送。確認不洩題、不重領、下一回合可繼續。旗標關閉與一般房行為不變。

### G.7 分工

| 角色 | 範圍 |
| --- | --- |
| backend-core（G01） | `shared/protocol.py` 模型、`main.py` 路由與計時、旗標與設定、protocol／SYNC 規格 |
| lab-engine（G04） | 回合狀態機、階段、改抽、迷霧追問行為、重連還原、閒置指路順序 |
| content-model（G02） | `compose` 欄位與驗證、季節包候選與審核清單、免打字路徑檢查、報告資料 |
| companion（G05） | `asker: monster` 的追問內容、推翻錯句的那一句、觀察邀請句 |
| learning（G03） | `answer_kind: compose`、未作答原因、掌握與報表 |
| client | 選方式、組句、倒數、跳過、迷霧追問畫面、教材頁標示 |
| QA | G.6 驗收與資安 |

### G.8 W4 補充（同一則 PM 決策）

- 迷思診斷本批只做預測題。`outside` 可能源自 m2 或影長關係顛倒，兩項都留作候選，**不核可單一診斷**；`on` 不建檔。變式與探針先不加錯因欄位，探針維持無提示。
- 觀察邀請改用通用句「你想用哪一筆觀察來檢查剛才的想法？」；有教具時優先用核可題幹；保留日後逐重點覆寫的能力。
- 閒置指路：先找可續做的，再選本區可達、已解鎖、免打字且未完成的目標；沒有候選就依 SPEC-JOURNEY §1 回退。不洩露未探索位置，不打斷作答。地標仍在交付清單。
