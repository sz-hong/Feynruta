# W5 G08 迷霧與關主：兩端契約草案（送 PM 確認）

> 技術主管起草 · 2026-12-23 · 依 [SPEC-JOURNEY §2](../../specs/player-journey.md)「G08 開工前先補兩端題型、回覆格式及重連契約」、[SPEC-EXP-AI §3.3、§3.4](../../specs/expedition-ai.md)、[SPEC-DELIVERY G08](../../specs/game-delivery.md)、AC-EAI-06、07、AC-JNY-04。
> 全部只在擴充房（`exp_ai = 1`）且新旗標開啟時出現；一般房、舊 Client 與旗標關閉時行為不變（原版房回歸）。標〔PM〕者待 PM 裁定，其餘為技術主管建議。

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
