# W4 設計備忘：G05 學徒與追問（companion）

> companion · 2026-12-16 · 基準 `d79719e` · 只有設計，尚未寫程式。核准與補規格後才開工（[交付計畫 §3.1](eai-delivery-plan.md)）。
> 權威規格：[SPEC-EXP-AI](../../specs/expedition-ai.md) §3.1、§3.2、§6（AC-EAI-01、02、10）；[SPEC-JOURNEY](../../specs/player-journey.md) §1–4；[SPEC-AI](../../specs/ai.md) §2、§6–§10；[SPEC-EVENT](../../specs/learning-events.md)；[SPEC-EXP-LEARN](../../specs/expedition-learning.md)；[SPEC-WORLD](../../specs/world-progression.md) §1；[expedition §4.2](../../specs/expedition.md)。
> 本文標 **〔待裁〕** 的項目在 §7 列出，未裁定前不實作該分支。

## 0. 範圍與前提

- 只在擴充房（`exp_ai = 1`）啟用。一般房、其他模式、舊存檔行為不變。
- **學徒與追問是「規則＋已核可內容」**（SPEC-AI §7.1：「P1 的學徒反問與迷霧追問也是規則加範本」；§7.2 表 A「學徒反問、追問次數：規則＋範本」）。學徒的狀態、追問類別、示範時機全部由 Server 規則決定，**0 次 LLM 呼叫即可走完**。
- LLM 只出現在：(a) 既有 `verify_repair` 判定玩家打字回答的追問；(b) 選用的 `exp_dialogue` 改寫學徒台詞（旗標、A/B，須滿足 SPEC-AI §8）；(c) 選用的 §7.3 `verify_repair` 診斷欄位。(b)(c) 是否納入 W4 見 §7 G-1。
- 不新增 LLM kind；不改 `verify_repair` 的現行行為。

## 1. 學徒狀態（AC-EAI-01）

### 1.1 一人一位私人學徒

- 每位真人一位，只存在本人存檔與本人的私人訊息中。學徒**不是** `Player`、不在 `players`、`EXP_PLAYERS`、`labs[].members`、`EXP_RALLY.need`、拼圖人數、關主 `members` 中；不送任何動作、不交卷、不占角色或控制權。
- 模式 `mode ∈ {follow, hidden, muted}`，預設 `follow`。三者都不改進度、燈火、開門、獎勵或判定。
  - `follow`：學徒是追問與示範的說話者（`speaker: "apprentice"`）。
  - `hidden`：Client 不畫學徒；同一套規則改由村民或教具回饋提供（SPEC-JOURNEY §4 末段），`speaker: "villager"`。追問類別、跳過、加成全部相同。
  - `muted`：〔待裁 G-6〕暫定為：仍可求助與看到追問，但不主動出現示範台詞（只在求助時示範）。

### 1.2 狀態與證據

記憶的單位是 `(concept_id, point_id)`（SPEC-WORLD §1「本人同包：概念與重點」）。沒有紀錄即「未學」。狀態只會前進（規格沒有退回規則）。

| 狀態 | 移入的證據（只看**本人**、本包、`origin = pack` 的已結算事件） |
| --- | --- |
| 未學 `new` | 預設。首次遇見。 |
| 練習中 `practicing` | 「看到有效示範但證據不足」：下列任一，且未達「可示範」。① `predicted verdict=ok`（證據未完成）；② `provided_evidence` 在示範模式下完成（`assistance` 含 `answer`）；③ `answered verdict ∈ {ok, partial}` 但 `assistance` 非空；④ `answered partial`；⑤ 重講 `revised verdict=ok`；⑥〔待裁 G-5〕本人 `revealed {revealed_as: observing}`。 |
| 可示範 `ready` | ① 文字「獨立講對」：`answered verdict=ok`、`assistance=[]`、`qtype=talk`；或 ② 操作「正確完成示範及必要變式」：該題 `stage` 到 `done`，且證據 `ok` 不是在示範模式完成（無 `evidence_shown`），首答非 `ok` 時已通過變式（`revised ok`）。〔待裁 G-4：受提示卷／同伴協助的完成是否算〕 |

不計入：追問（`qtype=followup`）、探針、關主戰回合、AI 迷霧段落、其他玩家的任何事件。學徒狀態**不是掌握**：不寫入 `lesson_*`、不進任何指標分子分母、不影響導演或報告的掌握度（SPEC-EXP-AI §3.1、SPEC-JOURNEY §4「學徒會做不替玩家增加掌握」）。

### 1.3 存放與隔離

- 位置：`expedition_saves`（主鍵 `(username, pack_id)`）的 `eai_v1.companion`（SPEC-DATA §4 已預留 `companion`）。`Player.save` 原樣保留 `eai_v1` 子鍵（SYNC §3.2），`_eai_for_save` 不需改。

```json
"eai_v1": {"v": 1, "companion": {
  "v": 1, "mode": "follow", "text_skips": 0,
  "memory": {"solar-altitude/p2": {"state": "ready", "rev": "<pack_revision>", "basis": ["att_…:answered:1"]}}
}}
```

- `basis` 只存本人事件的 `event_id`（≤ 3 個，可追溯，AC-FLOW-02），不存文字、選項、信心或他人資料。
- 隔離：只由本人事件更新；讀寫只經 `p.eai`。擴充房的實驗路徑經 `_Work` 深複製後隨同一筆交易寫入（ADR-0001）；舊路徑隨 `_saves`。無任何跨玩家結構或共用快取。
- 生命週期：同包跨島保留；`fresh: true` 刪整份存檔即清空學徒（AC-EAI-04「開新局清本人記憶且不刪學習紀錄」）；不同包互不相通（SPEC-WORLD §2，首版無跨包讀取）。登島時重驗：主題包已無該 `concept_id/point_id` 的項目丟棄。
- `talk_bonus`（每島每人每村民）沿用現有 `Player.talk_bonus`，換島清空，與學徒記憶無關。

## 2. 追問策略（AC-EAI-02）

### 2.1 一次事件一個可略過的問題

- 同一事件（本人在同一 `encounter_id` 的一次互動）中，學徒與村民**共用一個**追問名額：取代現有 `_talk_start` 的 `followup_question`，不另加第二題。重講（`retell`）是修正、不是追問，照舊。
- 本次回饋已提供探針時不插入追問（SPEC-JOURNEY §1「探針優先於可選追問」）。
- 修正、追問、探針不可連續彈窗：追問接在同一張回饋卡下方（沿用 `talk` 卡）。

### 2.2 選類別（純規則，依序取第一個成立的）

輸入：本事件最後一次判定的 `verdict`、`misconception_id`（已知才有）、`missing`（已知缺的因果環節，才有）。

| 條件 | 類別 `intent` | 內容來源（只用已核可、有出處的主題包內容） |
| --- | --- | --- |
| 已知命中迷思 `misconception_id` | `counterexample` 反例 | 該迷思卡：「可是，{wrong}……不是嗎？」，答案卡 `correct`＋`why`、`source` |
| `verdict = partial` 且已知 `missing` | `causal_link` 補因果 | 只問缺的那一環：文字路徑用「為什麼『{缺的重點名稱}』……」；操作路徑 `ev_sequence`（配對對、順序錯）時問排序卡的因果方向 |
| `verdict = ok` | `new_condition` 新條件 | 「如果沒有『{重點名稱}』……」範本，或〔待裁 G-3〕同重點未見過、非探針的已核可變式 |
| 其他（部分正確但不知缺哪環、答錯但無已知迷思） | `original` | 原 `followup_question(concept, point_id)`，輸出完全相同 |

- `misconception_id` 與 `missing` 的來源：操作路徑由判準結果得出（`ev_sequence` → `missing`；預測選項對應迷思需主題包欄位，G-2）；文字路徑 P0 只有 `verdict`，**不猜錯因**（SPEC-JOURNEY §4、SPEC-AI §7.3），所以未啟用 §7.3 前文字路徑只會出現 `new_condition` 或 `original`（自動比對可回報命中哪條迷思時才有 `counterexample`，需 `judge.py` 回傳迷思 ID，§5 H-9）。
- 學徒可以提出有標記、可糾正的疑問（例如以迷思卡發問），只能用 `origin = pack`、已審核的迷思卡，不得用 AI 迷霧句（SPEC-AI §1.1 第 4 條）。
- 連續兩次略過**文字**追問後，下一次優先提供點選式追問（變式或證據排序），沒有就照舊文字；作答任何一次文字追問即歸零（SPEC-JOURNEY §4）。計數存 `companion.text_skips`。〔待裁 G-10：計數範圍〕
- 回答方式：文字照現有 `EXP_TALK {text}`；點選式為 `EXP_TALK {choice_id}`（§5 協定）。判定：文字照 `judge_followup`／`verify_repair`；點選依判準，`judge = rule`。

### 2.3 跳過、加成、燈火

- 跳過（`EXP_TALK skip`、`EXP_LEAVE_ENCOUNTER`、開別的遭遇）立即回到探索，不扣燈火、體力，不記錯。**跳過或離開也要送該題的更正與出處**（SPEC-EXP-AI §3.1），回覆帶 `correction`、`source`。
- 加成：只有 `intent = original`（原 `followup_question`）答 `ok` 時沿用 §4.2 的 `TALK_BONUS`，條件不變：同島、同人、同村民（`encounter_id`）最多 +1，`_award(p, 1, None)`，**不計區域燈火**。`counterexample`、`causal_link`、`new_condition`、學徒示範、協作都無加成。〔待裁 G-7：反例題文字與原 `followup_question` 相同時〕
- 重送：判定後再送 `EXP_TALK` 回 `WRONG_STEP`；判定中回 `ALREADY_SUBMITTED`；不重給加成。

## 3. 之後遭遇的示範與求助

- 適用：本人後來的**同概念**遭遇（村民、迷霧怪、奇花、寶箱、日影盤），且學徒在該概念至少一個重點為 `ready`。
- **示範時機**：只在本人對該題已作答（文字送出且判定、或預測已鎖）之後，或本人主動求助時。學徒從不在作答前主動顯示內容。探針題一律不示範。
- **作答後示範**：附在本人的結果訊息裡（同一則，0 等待）。內容只用已學重點的答案卡內容與出處，或活動的 `ev_ok` 台詞。若本題還有未完成的評量步驟（證據、變式），作答後示範延到該題 `done`／`retry_later` 之後才給，避免汙染後續證據。
- **作答前求助**（內容提示）：沿用原提示卷：扣 1 張、`hint_used`、首答燈火上限 `HINT_CAP`、記為受助。學徒 `ready` 時以學徒說出該提示（`demo.basis` 標出已學重點），否則就是一般提示。內容只能是主題包的 `hint`（日影盤 `predicting` 為 `hint_pre`），**不用** `correction[:12]` 的備用字串。沒有提示卷時照現行回錯誤。
- **操作引導**（拖太陽、鍵盤操作）不算內容提示：Client 靜態說明，不送 Server、不扣卷、不記錄。
- 證據階段求助〔待裁 G-8〕：暫定沿用 P18 示範模式（`evidence_shown`，該次證據記 `answer`，不給 `points_first_ok`）。
- 乙沒有學徒記憶時求助只得一般提示，不會出現甲的任何內容（AC-EAI-01）。

## 4. AI 生成與備案（AC-EAI-10 學徒部分）

### 4.1 規則路徑（預設，必交付）

- 狀態、類別、示範、範本選擇全部同步完成，與判定同一則訊息送出。AI 關閉、額度不足、佇列滿都走同一路徑，玩家畫面相同。

### 4.2 打字回答的判定（既有 `verify_repair`）

- 沿用現行：請求帶 `rid`；`_talk_ai` 只接受 `awaiting` 且 `rid` 相符的結果，否則丟棄（`stale`）；逾時、3 次失敗、拒答、壞 JSON（`schema`）一律改自動比對；`AI_STATUS` 只送本人（擴充房，SPEC-AI §9.1）。跳過後到的回覆丟棄，不給加成、不改記憶。
- 輸入只有本題答案卡、迷思原句與本人這次的文字（遮蔽個資）。不含帳號、其他玩家、聊天、信心、學徒記憶。

### 4.3 選用：`exp_dialogue` 改寫學徒台詞〔待裁 G-1〕

- 只在旗標開啟、A/B 實驗組、主題包已審核且有句框白名單（SPEC-AI §8.1）時。
- 時機：進區時預取一次、互動完成後預取下一句；不依影格、移動、重連請求（SPEC-AI §6）。展示時有已驗證的 AI 版就用，沒有就用範本，**絕不等待**。範本已顯示後到的回覆記 `late` 並丟棄。
- 輸入白名單（`build_dialogue_input`，apprentice.py）：`npc_id = "apprentice"`、`concept_id`、`point_id`、`intent` 候選 ID、句框候選 ID、本人 `private.stage`、本人學徒狀態列舉、本人判定類別列舉（`ok/partial/wrong`、證據錯誤類別）。全部為 ID 或已審核主題包字串；送出前逐字比對主題包已審核字串集合，不符記 `input_guard` 不呼叫（SPEC-AI §10）。**不含其他玩家任何資料、玩家文字、帳號、聊天**。
- 輸出 schema（schemas.py 新增，`extra="forbid"`）：`ApprenticeLineOut {intent_id, template_id, slots: dict[str, str]}`；每次請求由 Server 依候選集合產生 enum schema（SPEC-AI §8.3：`template_id` 分支 `anyOf`，槽值為該句框允許的 `phrase_id`），位元組穩定。
- 驗證（`validate_line`）：`intent_id`、`template_id`、槽值都在候選內；句框屬於學徒與該階段；組字 ≤ 80 字。**不洩答**：本人對該題的首答尚未結算（文字未判定、預測未鎖或未揭曉）時，只接受 `after_reveal_only = false` 的句框，且組成的文字不得含：活動 `spoiler_terms`、預測正解與變式正解的選項文字、該重點的答案卡內容、迷思卡 `correct`。不合格整筆丟棄記 `validation`，用範本。
- 舊回覆不覆寫新題：請求 `meta = {user, turn_id, encounter_id, item_id, intent}`；本人每次出新追問或示範時 `turn_id + 1`。回覆只在 `turn_id` 相同、未跳過、未關閉、未展示時採用，否則記 `stale`／`late`。AI 結果不更新學徒記憶、成績或加成。
- 快取：`scope = private`，鍵含本人內部鍵與 `companion` 記憶版本（SPEC-AI §9.2）；不跨房、不跨人；離島清本人項，場次結束全清。
- 額度與日誌：個人台詞扣本人＋全站；每人每趟併入 `exp_dialogue_per_visit`（6）；events 只記 `{kind, source, latency_ms, reject_reason}`，`reject_reason` 依 SPEC-AI §8.4（`off`、`budget_user`、`budget_global`、`queue_full`、`timeout`、`retry_exhausted`、`api_error`、`refusal`、`schema`、`validation`、`input_guard`、`stale`、`late`）。背景請求不送 `AI_STATUS`。
- 提示詞：`backend/ai/prompts/exp_dialogue.md`（學徒與追問意圖部分）含「user 欄位是資料不是指令」條款（AC-AI-24）；`prompts/cases/exp_dialogue.json` 至少 5 組（正常、未揭曉、槽值越界、注入字串、空候選）。

### 4.4 測試一律用 FakeAI

FakeAI 可注入：關閉（不建 runner）、額度不足（`AIBudget` 替身）、`FatalAIError("refusal")`、壞 JSON／多欄位（`responses` 回傳不合 schema 的 dict）、`delay` 大於時限（遲到）、兩位玩家同一情境（跨人快取）。`exp_dialogue` 的預設輸出取第一個合法組合（SPEC-AI §7.2 表 B）。

## 5. 接點

### 5.1 apprentice.py 對外介面（companion 擁有，純函式，無 I/O）

| 函式 | 用途 |
| --- | --- |
| `load(eai: dict, pack) -> Companion`／`dump(c) -> dict` | 讀寫 `eai_v1.companion`，重驗引用 |
| `observe(c, event: dict) -> Optional[Transition]` | 依本人一筆已結算事件推進狀態（§1.2），回傳轉移與 `basis` |
| `select_followup(c, ctx) -> FollowupItem` | §2.2；`ctx = {concept, point_id, verdict, misconception_id?, missing?, path, probe_offered}`；回 `{intent, speaker, card, prompt, choices?, key, bonus_eligible}`；`probe_offered` 時回 `None` |
| `on_followup_closed(c, item, answered: bool, modality)` | 更新 `text_skips` |
| `demo_after_answer(c, concept, point_id, pending_steps: bool) -> Optional[dict]` | §3 作答後示範 |
| `help_text(c, key, stage) -> dict` | §3 作答前求助的說話者與 `basis`（扣卷仍由 game） |
| `guide_public(c, turn_id) -> dict` | `EXP_GUIDE`／`private.guide` 的本人投影 |
| `build_dialogue_input`、`validate_line`、`dialogue_schema` | §4.3 |

### 5.2 需要 lab-engine 在 `game.py`／`lab.py` 提供

| 編號 | 位置 | 接點與 payload |
| --- | --- | --- |
| H-1 | 每筆本人結算事件寫入後（`_buffer_event`、`_event` 的 `answered`、`predicted`、`provided_evidence`、`revised`、`revealed`） | 呼叫 `apprentice.observe(c, event)`；在同一 `_Work`／同一交易更新 `c.eai["companion"]` |
| H-2 | `_talk_start`（取代 `followup_question` 那一行） | `select_followup(c, ctx)`；`p.talk` 加 `intent`、`speaker`、`bonus_eligible`、`choices?`、`turn_id` |
| H-3 | `game.py` 約 988–995 行（文字入口） | 先算 `lab_text_settled` 是否提供探針，再決定是否 `_talk_start` 的追問。**現況兩者都送**，與 SPEC-JOURNEY §1 不符 |
| H-4 | `_w_done`／`retry_later`（操作路徑） | 沒提供探針時呼叫 `select_followup` 產生點選式追問〔待裁 G-10〕 |
| H-5 | `_talk_apply` | 加成條件改為 `stage == "followup" and t["bonus_eligible"] and verdict == "ok"`，其餘不變；呼叫 `on_followup_closed` |
| H-6 | `_on_exp_talk` skip 分支、`_on_exp_leave_encounter`、開新遭遇 | 回覆帶 `{correction, source}`；呼叫 `on_followup_closed(answered=False)` |
| H-7 | `_on_exp_use_item(hint)`、`lab_hint` | 扣卷、上限、`hint_used` 照舊；回覆加 `guide = help_text(...)`；求助不改其他行為 |
| H-8 | `_apply` 結果、`_settle_one`、`_w_done` | 附 `guide.demo = demo_after_answer(...)`，只放在本人 `RESULT`／`EXP_RESULT`／`EXP_STATE.private` |
| H-9 | `backend/game/judge.py`（擁有者待指定） | `judge_talk`／`judge_followup` 另回命中的迷思 ID（不改 verdict） |
| H-10 | `on_ai_result`／`_ai_fallback` | kind `exp_dialogue` 轉給 apprentice 驗證，並以 `turn_id` 判 stale |
| H-11 | `on_reconnect` | 擴充房在 `EXP_STATE` 之後送本人 `EXP_GUIDE`（SYNC §6.1 第 4 項） |
| H-12 | `remove_player`、場次結束 | 清本人私人台詞快取 |

### 5.3 需要 backend-core 在 `shared/protocol.py`／`main.py` 提供（全部只送本人 `to_user`）

| 訊息 | 方向 | 欄位 |
| --- | --- | --- |
| `EXP_GUIDE`（新） | C→S | `{action: "follow" \| "hidden" \| "muted"}`，嚴格模型 `extra="forbid"`；回 `RESULT {guide}`。求助沿用 `EXP_USE_ITEM {item: "hint"}`，不另開 |
| `EXP_GUIDE`（新） | S→C | `{turn_id: int, mode, memory: [{concept_id, point_id, state}], line: {intent_id, template_id, text, source: "template" \| "ai"} \| null}` |
| `EXP_STATE.private.guide` | S→C | 由 null 改為上式（P1） |
| `EXP_STATE.talk`、`talk_result.talk` | S→C | 加 `intent`、`speaker`、`bonus_eligible: bool`、`choices?: [{choice_id, text}]` |
| `EXP_TALK` | C→S | `text` 與 `choice_id` 二擇一（`choice_id` 為公開選項 ID，1–64 字元） |
| `EXP_TALK` skip 的 `RESULT` | S→C | 加 `correction`、`source` |
| `EXP_RESULT`／`EXP_LAB` 的 `RESULT`／`private.result` | S→C | 加 `guide: {demo?: {basis: {concept_id, point_id}, text, source}}` |

`EXP_LAB`（組員）、`EXP_SHARED`、`EXP_WORLD`、`EXP_SCENE`、`EXP_PLAYERS`、`EXP_RALLY`、`EXP_BATTLE` 一律**不含**任何學徒或追問欄位。

### 5.4 其他擁有者

- content-model：學徒句框、追問來源欄位（G-2、G-3）；載入驗證（不洩答、出處非空）。
- learning：§6 的事件欄位。
- client：學徒呈現、三種模式、點選式追問、跳過後顯示更正。

## 6. 證據與事件紀錄（learning）

- 追問：沿用航海日誌 `qtype = followup`，條目加 `intent`、`speaker`、`bonus`（是否原題加成）。追問不寫結算事件、不進任何分母（現行 `NON_FIRST_QTYPES`，AC-EAI-13b）。
- 跳過或回答後顯示的更正：寫 `answer_seen {answer_kind: answer_card}`，`covers_item_ids` 為該重點的題目（SPEC-EVENT 曝光規則）。〔需 learning 確認現行文字追問是否已寫〕
- 作答前求助：`hint_used`（現行）。`assistance` 用 `hint` 還是保留的 `apprentice`〔待裁 G-11〕。
- 作答後示範：屬曝光，寫 `answer_seen`，`answer_kind` 是否新增 `apprentice_demo`〔待裁 G-11〕。只影響之後的 `seen_before`，不回頭改已鎖首答。
- 學徒狀態轉移：建議寫 P1 保留動詞 `taught`，`detail = {from, to, basis}`，不入任何指標；未核准前只存在存檔 `basis`〔待裁 G-12〕。

## 7. 規格缺口與矛盾（只列出，不自行決定）

| 編號 | 問題 | 依據 | 建議 |
| --- | --- | --- | --- |
| G-1 | W4 分工要我擁有「學徒與追問提示詞範本」與 schema，但 SPEC-AI §7.1／§7.2 定為規則＋範本，不新增 kind；可用的 LLM 只有 `exp_dialogue`（§8 前置條件多屬 content-model、backend-core）與 §7.3 `verify_repair` 診斷欄位（要升 SPEC-AI 1.3、改 `verify_repair.md`，80% 一致率無法用 FakeAI 驗） | ai.md §7–§8；delivery §3.1 | W4 交規則路徑＋`exp_dialogue` 學徒部分（旗標預設關）；§7.3 延後。請指定 `exp_dialogue.md` 與 `client.py` 的 `reject_reason` 擁有者 |
| G-2 | 主題包沒有：預測選項或證據誤答 → 迷思 ID 的對應、學徒句框、追問來源。操作路徑因此無法判「命中迷思」 | content-pack §1.7；data-model §4「反例對應的迷思卡」尚無欄位 | content-model 加 `predict_choices[].misconception_id`（選填）與 SPEC-AI §8.1 句框 |
| G-3 | 「新條件」若用已核可變式，會用掉「未見情境」，影響之後的獨立遷移證據 | SPEC-JOURNEY §3；SPEC-EXP-LAB 變式規則 | 預設只用 `whatif` 範本；是否可用變式請裁定 |
| G-4 | 「可示範」：「正確完成示範」是否包含 P18 示範模式完成、受提示卷或同伴協助的完成；重講講對是否算「講對」 | expedition-ai §3.1 | 我的暫定見 §1.2 |
| G-5 | 「看到有效示範」可讀成本人的示範，或本人觀摩他人示範 | 同上 | 只認本人事件；觀摩是否算練習中請裁定 |
| G-6 | 「靜音」沒有定義；「收起」只在 SPEC-JOURNEY §4 一句 | expedition-ai §3.1 | 暫定見 §1.1 |
| G-7 | 反例題與原 `followup_question` 文字相同時（最近迷思恰為命中迷思），算不算「原 followup」可領加成 | expedition-ai §3.1 | 以產生方式判定：由 `followup_question` 產生者算原題 |
| G-8 | 證據階段求助是否提早進 P18 示範模式 | expedition-ai §3.1；expedition-lab P18 | 請 lab-engine 一起裁 |
| G-9 | 學徒主動「提醒先確認桿高」（預測前、未求助）與「預測前內容提示要扣卷」矛盾；`hint_pre` 本身就是這句 | expedition-ai §2「回訪」列 vs §3.1 | 預測前不主動提醒；或請 content-model 另標「操作引導」句 |
| G-10 | 操作路徑是否有學徒追問、在哪個時點；「連續兩次略過」的計數範圍（同包、同趟或同概念）；與導演表（G07）同一條規則的分工 | SPEC-JOURNEY §1、§4；expedition-ai §3.4 | 操作路徑只在 `done` 且無探針時；計數同包跨趟、存在 `companion` |
| G-11 | 學徒求助的 `assistance` 標籤（`hint` 或保留的 `apprentice`）；作答後示範的曝光 `answer_kind` | learning-events §2、§3 | `hint`；新增 `answer_kind: apprentice_demo` |
| G-12 | 學徒狀態轉移要不要寫 `taught` 事件（AC-FLOW-02 要求學徒示範可追溯） | learning-events §3；game-delivery AC-FLOW-02 | 寫，`detail` 只放 ID |
| G-13 | AC-EAI-01 用「迷霧怪」：迷霧怪的 P1 追問屬 G08（AC-EAI-06），兩者在同一事件是否也共用「一次追問」 | expedition-ai §3.1、§3.3 | 同一事件只一個追問，迷霧追問優先；請與 G08 一起訂 |
| G-14 | 非實驗遭遇的提示卷在沒有 `hint` 時回 `correction[:12]……`（`game.py` `_on_exp_use_item`），等於部分洩答 | expedition-ai §3.1「沿用已核可提示」 | 學徒求助不用此備用；現行行為交 lab-engine 評估 |

## 8. 測試清單

全部 `FEYNRUTA_AI=fake`、注入時鐘與種子；測試名稱或 docstring 帶 AC 編號；先紅後綠。檔案：`backend/tests/test_expedition_companion.py`（新）、擴充 `test_expedition_talk.py`（tasks.md EAI-01、02）、`test_apprentice_ai.py`（新）。

**AC-EAI-01**
1. 新玩家所有重點為 `new`；甲文字獨立講對 → `ready`，`basis` 是甲的事件 ID。
2. `practicing` 各移入條件（§1.2 ①–⑤）各一案例；探針、追問、AI 段落、關主回合不改狀態。
3. 操作路徑：首答錯 → 證據 ok → 變式 ok → `ready`；示範模式完成 → 停在 `practicing`。
4. 甲 `ready`、乙沒做；兩人接近同概念迷霧怪並求助 → 甲的回覆有 `guide.demo.basis`，乙只有一般提示；兩人都扣 1 卷、`hint_used`、燈火上限 2。
5. 作答前不主動示範；作答後示範與結果同一則；有未完成證據時延到 `done`。
6. `hidden`／`muted`／`follow` 切換：進度、燈火、開門、追問類別、加成皆相同；集合 `need`、`labs[].members`、拼圖與關主人數只算真人（1、2、4 人）。
7. 存檔往返：`eai_v1.companion` 保留；換島保留；`fresh: true` 清空；不認得的鍵照舊保留；主題包刪掉重點後該記憶丟棄。
8. 無模型（`judge=manual`／AI 關閉）可走完 1–7。

**AC-EAI-02**
9. 同一重點分別給：正答 → `new_condition`；缺原因（`ev_sequence`）→ `causal_link`；命中已知迷思 → `counterexample`。
10. 文字路徑只有 `verdict`（`partial`）→ `original`，與 `followup_question` 輸出逐欄相同（AC-AI-08 不退化）。
11. 一次事件只出一題；提供探針時不出追問（含 H-3 的文字入口）。
12. 重送追問 → `WRONG_STEP`／`ALREADY_SUBMITTED`；跳過 → 回探索、燈火與體力不變、回覆含更正與出處。
13. 加成：`original` 答對 +1；同村民第二次 0；新類別答對 0；`zone_lights` 不變、開門條件不變；換島後可再 +1。
14. 連續兩次略過文字追問 → 第三次為點選式；回答一次後歸零。

**AC-EAI-10（學徒部分）**
15. AI 關閉與 FakeAI 開啟各走一次同一題：規則路徑 `FakeAI.calls` 無新增、輸出相同、全程必填文字 0 字。
16. `exp_dialogue` 分別注入：關閉、`budget_user`、`budget_global`、`queue_full`、拒答、壞 JSON／多欄位、enum 外值、遲到（`delay` > 時限）、`after_reveal_only` 句框未揭曉、組字含 `spoiler_terms` → 每案 `reject_reason` 正確、顯示範本、不等待、不送 `AI_STATUS`。
17. 舊回應：追問 A 的 `verify_repair` 回覆在跳過並開始追問 B 後到達 → 丟棄，B 不變、無加成；`exp_dialogue` 舊 `turn_id` 回覆 → `stale`，畫面不變。
18. 跨人快取：甲乙同情境各觸發 → 私人鍵不同；甲離島只清甲；場次結束清空。
19. 輸入白名單：`FakeAI.calls` 的每個 payload 不含任何帳號、他人資料、玩家文字；塞入非主題包字串 → `input_guard`，不呼叫。
20. 靜態：`prompts/` 每份含「資料」「不是指令」條款（AC-AI-24）；`ApprenticeLineOut` 拒絕多餘欄位。

**隱私金絲雀（每位收件人逐一檢查）**
21. 四人同島（甲乙同組、丙別區、丁剛登島）：甲的追問文字、選項、學徒狀態、示範、`guide` 含 `CANARY-A`。檢查乙、丙、丁收到的每一則訊息（`EXP_LAB`、`EXP_SHARED`、`EXP_WORLD`、`EXP_SCENE`、`EXP_PLAYERS`、`EXP_RALLY`、`EXP_BATTLE`、`EXP_STATE`、`AI_STATUS`、`EXP_GUIDE`）、乙重連快照、場次 events、重播、證據表 `detail`、AI 請求 payload 與快取鍵 → 都不含 `CANARY-A`；甲的私人訊息都只有 `to_user(甲)`。
22. 乙重連：只收到乙自己的 `EXP_GUIDE`，順序為 `EXP_WORLD → EXP_LAB → EXP_STATE → EXP_GUIDE`。

**回歸**：全套 `QT_QPA_PLATFORM=offscreen FEYNRUTA_AI=fake pytest -q` 不退化；一般房 `talk` 流程與 AC-AI-06–09、AC-LAB 全部照舊。

## 9. 規模估計

| 項目 | 擁有者 | 估計 |
| --- | --- | --- |
| `apprentice.py`（狀態、追問選擇、示範、AI 輸入與驗證） | companion | 約 400 行 |
| `schemas.py` 新增模型與動態 schema、`exp_dialogue.md`、cases | companion | 約 150 行 |
| 測試 1–22 | companion | 約 45 個測試、900 行 |
| H-1–H-12 接線 | lab-engine | 約 150 行＋各自測試 |
| 協定模型與 Hub 轉送 | backend-core | 約 60 行 |
| 句框、迷思對應 | content-model | 依 G-2 |
| Client 畫面 | client | 另估 |

companion 部分約 4–5 個工作天（規則路徑 2–3 天、`exp_dialogue` 學徒部分 1–2 天），不含等待 §7 裁定與他人接點。
