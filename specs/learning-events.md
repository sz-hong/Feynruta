# 跨活動的學習事件

> SPEC-EVENT · 0.3 草案 · 2026-12-14 · FR-EXT-04、FR-EAI-11、FR-EAI-13 · 尚未實作
>
> 0.2 依 PM 回覆（PR 72，2026-12-14）改寫：補事件 schema、曝光類事件與列舉；`level` 改名 `confidence`；「遷移」改為依 `context_id` 衍生的旗標；訂定新舊資料的讀取優先序。鍵的格式（`visit_id`、`attempt_id`、`event_id`、`lab_id`、`root_id`）一律見 [SPEC-EXP-SYNC](expedition-sync.md)，本文件只引用，不另定義。

[資料模型 §4](data-model.md) · [分析與計分](expedition-learning.md) · [日影實驗](expedition-lab.md) · [同步與鍵](expedition-sync.md) · [AI 契約 §1.1](ai.md) · [活動](activity-system.md)

## 1. 原則

借用 xAPI 的「誰、做了什麼、對象、結果、情境」概念。首版只用內部事件，不宣稱符合 xAPI，也不增加外部資料傳輸。

- **只由 Server 寫**　Server 在動作被接受或結算的同一交易寫入 `expedition_evidence`（[ADR 0001](../docs/adr/0001-expedition-unit-of-work.md)）。Client 不能直接送事件。
- **一筆事件，一次有效行為或一次曝光**　不記游標路徑、每個影格、非必要個資、原始對話或聲音。自由文字不進事件；文字講解只記判定，原文照既有規則留在本人航海日誌。
- **只追加，不修改**　首答鎖定時先存進個人存檔的 `pending`（SPEC-DATA §4）。揭曉或全組關閉時才寫**一筆**結算事件，`occurred_at` 取鎖定時刻，`settled_at` 取結算時刻。
- **曝光在本人實際收到時才寫**　離線期間發生的揭曉，在重連補送快照時才寫。寬限期滿仍未回來就不寫。
- **版本**　事件有 `schema_version`，報告摘要有 `summary_version`，兩者分開。讀取端遇到未知動詞或不支援的主版本：保留原紀錄，略過該筆評量，並在報告標示涵蓋範圍。已結算的重播保持原快照。
- **AI 段落不當評量**　題目內容 `origin = ai` 的作答（[AI 契約 §1.1](ai.md)）照樣列在航海日誌並標示來源；若寫成事件也帶 `origin = ai`。這類作答不進任何個人指標、錯題、D1／D7、校準或掌握度，見 SPEC-EXP-LEARN §2。

## 2. 共用欄位

去重鍵：PK＝主鍵 `(username, event_id)`；U＝同一 `(username, attempt_id, verb)` 的結算事件只能有一筆。`event_id` 的組成能保證這件事，見 SPEC-EXP-SYNC。

| 欄位 | 必填 | 型別 | 列舉／格式 | 去重鍵 | 說明 |
| --- | --- | --- | --- | --- | --- |
| `schema_version` | 是 | int | `1` | — | 主版本不支援就略過 |
| `username` | 是 | text | 帳號 | PK | |
| `event_id` | 是 | text | 見 SPEC-EXP-SYNC | PK | 重送沿用原值 |
| `session_id` | 是 | int | `sessions.id` | — | |
| `visit_id` | 是 | text | 見 SPEC-EXP-SYNC | — | 一趟＝登島到離開或寬限期滿 |
| `verb` | 是 | text | §3 | U | |
| `occurred_at` | 是 | text | ISO 8601 UTC，毫秒 | — | Server 注入的時鐘。結算事件取鎖定或送出的時刻。**到期窗口一律用這個欄位判定** |
| `t_ms` | 是 | int | ≥ 0 | — | 距本趟 `visit_started` 的毫秒，用同一個時鐘；同一趟內不遞減 |
| `settled_at` | 條件 | text | ISO 8601 UTC | — | 結算事件必填 |
| `pack_id`、`pack_revision` | 是 | text | [SPEC-PACK](content-pack.md) | — | |
| `encounter_id` | 條件 | text | 世界的遭遇 ID | — | 遭遇內的事件必填 |
| `lab_id` | 條件 | text | 見 SPEC-EXP-SYNC | — | 實驗內的事件必填 |
| `group_size` | 條件 | int | 1–4 | — | 實驗開始後必填，開始時凍結，集合前及文字路徑留空。續做依新實例記 1，按原題追溯首次組別 |
| `path` | 條件 | text | `solo_lab`、`group_lab`、`talk`、`boss`（W5 G08：關主「講」回合的作答） | — | `encounter_entered` 與結算事件必填 |
| `concept_id`、`point_id` | 條件 | text | 主題包 ID | — | 和題目有關的事件必填 |
| `item_id`、`context_id` | 條件 | text | 主題包 ID | — | 同上。只換外觀、台詞或選項順序時 `context_id` 不變 |
| `origin` | 條件 | text | `pack`、`ai` | — | 題目內容來源（[AI 契約 §1.1](ai.md)），題目事件必填 |
| `attempt_id` | 條件 | text | 見 SPEC-EXP-SYNC | U | 結算事件必填 |
| `root_id` | 條件 | text | 原題的 `attempt_id` | — | `provided_evidence`、`revised` 必填 |
| `qtype` | 條件 | text | 見下 | — | 題目事件必填 |
| `modality` | 條件 | text | `operate`、`text`；`voice` 不使用：語音輸入仍是 `text`，另以 `answered`／`revised` 的 `input_mode` 區分（W5 G11，ADR-0002 §7） | — | 結算事件必填 |
| `stage` | 條件 | text | `private.stage` | — | 事件被接受**之前**的個人階段。實驗外為空 |
| `stage_after` | 條件 | text | `private.stage` | — | 造成階段轉移的事件必填 |
| `choice_ids` | 條件 | text[] | 主題包選項 ID | — | 結算事件必填；預測只有 1 個 |
| `confidence` | 條件 | int | `1`、`2`、`3` | — | `predicted`、`answered` 必填。原草案的 `level`；協定欄位 `predict.level` 寫入時改名 |
| `assistance` | 條件 | text[] | `hint`、`answer`、`peer`、`reveal`、`apprentice`（P1，W4 裁定 X-5） | — | 結算事件必填，可為空陣列。去重後排序 |
| `verdict` | 條件 | text | `ok`、`partial`、`wrong` | — | 結算事件必填，其他事件為空 |
| `judge` | 條件 | text | `rule`、`auto`、`ai` | — | 結算事件必填 |
| `covers_item_ids` | 條件 | text[] | 主題包題目 ID | — | 曝光事件必填：這次曝光揭露了哪些題的解答 |
| `model`、`model_version`、`rubric_id` | 條件 | text | SPEC-PACK | — | 教具與判準事件必填 |
| `strategy_id` | 否 | text | 策略登錄 ID | — | P1：W4 只在 `suggested` 填寫；其他動詞在 `strategy_registry_enabled` 開啟前一律為空，P0 一律為空。不切分任何指標分母（AC-EXT-03b） |

**列舉說明**

- `stage`：`idle | predicting | locked | observing | evidence | variant | done | retry_later`，轉移規則見 [SPEC-EXP-LAB](expedition-lab.md)。
- `qtype`：P0 教具為 `predict`、`evidence`、`variant`；文字入口為 `talk`、`retell`、`followup`。既有的 `fog`、`chain`、`quiz`、`scenario`、`peer` 在 P0 不寫事件，只進報告的 `stats` 摘要。首個行動與區域首答仍產生不含評量的參與事件（SPEC-EXP-LEARN §7.2）。
- `judge`：`rule` 是 Server 規則判定，用於教具與封閉式題型；`auto` 是文字自動比對（`judge_talk`，`backend/game/expedition/game.py:516-521`）；`ai` 是 `verify_repair` 判定（`game.py:640-641`）。
- SPEC-EXP-LAB 的 `assist` 寫入事件時對應如下：`hint` → `hint`；`peer`（預測關閉後收到本組成員造成的共享變化，SPEC-EXP-LAB §2.5）→ `peer`；`evidence_shown` 只標在 `provided_evidence`，不影響首答的 `assistance`；`seen_solution` 來自本趟的揭曉 → `reveal`，來自更早的趟次 → 不寫入 `assistance`，由讀取端的 `seen_before`（§4）判定。
- `assistance` 由 Server 在鎖定或送出時，依**本趟**記憶體與 `pending` 中的協助狀態算出（不回讀證據表；曝光列可能延後寫入，見 SPEC-EXP-SYNC §1），對應的曝光事件是 `covers_item_ids` 含本題的 `hint_used`、`answer_seen`、`peer_result_seen`、`revealed`，依序對應 `hint`、`answer`、`peer`、`reveal`；`hint_used` 的 `hint_source = apprentice`（向學徒求內容提示，成本與上限照提示卷）對應 `apprentice`（W4 裁定 X-5）。鎖定之後的曝光不回頭改寫。

## 3. 動詞

P1 私人台詞的試玩事件見 [SPEC-AI §8.7](ai.md)，沿用曝光事件授權及保存規則。

| 動詞 | 類別 | 何時寫 | 專屬欄位 | 每人唯一性 | 可採用的證據 |
| --- | --- | --- | --- | --- | --- |
| `visit_started` | 趟次 | `add_player` 接受登島（`game.py:220`） | `entry_source ∈ {self, assigned, unknown}`，**M4 之前一律 `unknown`**；`arm ∈ {lab, text}`、`team_size`（試玩登錄隊伍人數 1–4，非房間容量）、`team_key`（試玩內假名隊號）、`mixed`（臨時混隊）；`features`（W4 PM-2：本趟房間開啟的 P1 旗標，⊂ {`lab_roles`, `lab_continue_solo`, `strategy_registry_enabled`, `cross_pack_recall`}，去重排序，全關時為空陣列；由 lab-engine 依房間設定寫入）。存 detail，未登錄者不進主要比較；沒有 `features` 的趟次（P0、舊資料）讀為「未知」，不當作關閉 | 每個 `visit_id` 一筆 | 計時起點、回訪、SPEC-EXP-LEARN §7.7 的旗標分列 |
| `first_action` | 參與 | Server 首次接受本人有效操作或正式提交的當下，含奇花、遺跡等僅有摘要的題型 | detail 只存 `action_kind`（遭遇種類 `villager`／`monster`／`cliff`／`flower`／`chest`／`boss`，或 `lab_control`、`lab_submit`），不存內容 | 每趟至多一次 | 只用於[第一分鐘與有效回訪](player-journey.md)，不計分 |
| `first_zone_submit` | 參與 | 各區首次接受本人正式首答，含非教具，排除關主、探針、追問、重試 | `zone` | 每趟每區一次 | 區域參與，只計作答深度，不重算成績 |
| `visit_ended` | 趟次 | `remove_player`，即主動離開或寬限期滿（`game.py:244`） | `end_reason ∈ {leave, grace_expired, room_closed}` | 每個 `visit_id` 一筆 | 缺漏時（Server 重啟），讀取端以本趟最後一筆事件截尾，並標示 `ended: unknown` |
| `encounter_entered` | 曝光 | Server 接受 `EXP_INTERACT`，或重連後回到未完成的實驗 | `resume`（bool） | 可多筆 | 每趟每村民第一筆 `resume = false` 即「接觸」 |
| `encounter_left` | 曝光 | 關閉面板、走遠、`leave`、斷線、體力歸零、離島 | `left_reason ∈ {close, leave, disconnect, knocked_out, visit_ended}` | 可多筆 | 停留時間 |
| `gate_reached` | 曝光 | 本人在線時，所在區第一次達到關主門檻（`_boss_ready`，`game.py:403-408`） | `zone` | 每 `(visit_id, zone)` 一筆 | 「已可過關後自願再接一題」的分母 |
| `hint_used` | 曝光 | 在遭遇內用提示卷（`game.py:562-569`），或作答前向學徒求內容提示（P1） | `covers_item_ids`；`hint_source ∈ {card, apprentice}`（選填，缺省為 `card`） | 可多筆 | 該題記 `hint`；`apprentice` 來源記 `apprentice` |
| `answer_seen` | 曝光 | 收到含正解的更正卡或答案卡，揭曉本身除外；P1 含學徒在作答後的示範 | `answer_kind ∈ {correction, answer_card, apprentice_demo}` | 可多筆 | 該題記 `answer` |
| `peer_result_seen` | 曝光 | 收到他人對同一題的選項或結果 | 不記對方帳號 | 可多筆 | 該題記 `peer` |
| `revealed` | 曝光 | 本人收到正午揭曉 | `revealed_as ∈ {locked, observing}`、`ready_at`（全組都已表態的時刻） | 每個 `lab_id` 一筆 | 該題記 `reveal`；等待隊友秒數 |
| `skipped` | 參與 | 選「這輪先看」，或預測窗口到時仍未提交 | `skip_reason ∈ {chose_observe, predict_timeout, restart_closed}` | 每個 `lab_id` 一筆 | `chose_observe`、`predict_timeout` 只計觀摩；`restart_closed`（PM Q7，已鎖但重啟前未結算）不帶選項與信心、不算首答、不算觀摩。三者都不進任何分母，不算答錯 |
| `probe_offered` | 曝光 | 回饋卡出現「換個情境試試」（PM Q4，SPEC-PACK §1.10） | `item_id`（探針）、`probe_outcome ∈ {answered, skipped}`（離開回饋卡時補寫；作答的結果另見 `predicted`） | 每人每探針一筆 | 探針作答率 = `answered` / 本筆數 |
| `predicted` | 結算 | 揭曉或全組關閉時，結算本人已鎖定的首答 | `confidence`、`choice_ids`、`verdict`、`assistance`、`judge = rule` | U | 首答、受助、信心校準 |
| `answered` | 結算 | 文字入口的判定送達本人；W5 G08 起含關主「講」回合（`path = boss`、`qtype = talk`） | `confidence`、`verdict`、`assistance`、`judge ∈ {auto, ai}`、`repair_offered`（bool，Server 是否啟動重講）；detail（選填）：`answer_kind ∈ {explain, compose}`、`input_mode ∈ {text, voice}`，見下方「作答方式」 | U | 同上 |
| `provided_evidence` | 結算 | `evidence` 被接受並判定 | `choice_ids`、`verdict`、`root_id` | 可多筆，分析只取第一筆 | 推理證據；不重記首答 |
| `revised` | 結算 | 變式（`transfer` 動作）或重講取得判定 | `root_id`、`verdict`、`assistance`；detail（選填）：`input_mode ∈ {text, voice}`（只在 `modality = text`） | U | 修正；可衍生遷移（§4） |
| `manipulated` | 參與 | 控制者的 `move` 被接受。回 `STALE_REVISION` 的不記 | `control_id`、`value_id` | 可多筆 | 只算參與，看過畫面不能證明理解 |
| `observed` | 參與 | 本人的晨影標記 `mark` 被接受 | `value_id` | 可多筆 | 只算參與 |
| `suggested` | 導演（P1） | 導演在觸發點產生與本趟上一筆不同的個人建議，或關主回合依本人歷程換題（SPEC-EXP-AI §3.4） | `concept_id` 必填；`point_id`、`encounter_id`（建議的目標）、`item_id`（關主換到的題）、`strategy_id` 選填；detail：`source ∈ {director, boss}`、`reason_key`（必填；關主為 `boss.sure_wrong_new_context` 或 `boss.sure_wrong_new_item`，SPEC-EXP-LEARN §3.6）、`trigger ∈ {zone_entered, encounter_done, peer_ended, free_explore, boss_round}`、`intent ∈ {counterexample, scaffold, no_typing, vary_context}`、`template_id`、`basis`（event_id，≤ 10） | 可多筆 | 本人日誌的「選題原因」。不評量 |
| `followup_offered` | 曝光（P1） | 學徒或村民的文字反問卡關閉時補寫（同 `probe_offered`）。只由明確跳過記 `skipped`，離開記 `left`（W4 裁定 3） | `encounter_id`、`concept_id`、`point_id` 必填，`item_id` 選填；detail：`asker ∈ {apprentice, villager, monster}`（`monster`：W5 G08 迷霧怪證據追問，`followup_kind = counterexample`。迷霧段落屬於概念：`asker = monster` 時 `concept_id` 必填、`point_id` 一律為空字串 `""`，不得對應到編出來的重點；其他提問者仍必須是真正的 `point_id`。事件沒有適合放迷思 ID 與 `fog_id` 的欄位，所以不記）、`followup_kind ∈ {original, counterexample, causal_link, new_condition, observe}`（`observe`：PM-8 只描述觀察的追問，診斷未核可或多種合理錯因時用；W4 整合裁定 I-8）、`followup_outcome ∈ {answered, skipped, left}`；選填 `followed_explanation: bool`（W6-3／W6-R9：伺服器在這次遭遇已送給本人同一重點的更正或說明之後才答的反問；只在 `true` 時寫，代表**有協助的練習**，不是獨立掌握） | 可多筆 | 導演第 3 列；反問的判定仍記 `answered {qtype: followup}`。不評量（`followed_explanation` 也不進任何指標、掌握或下一步） |
| `unanswered` | 關主（W5 G08） | 關主「講」回合結束時本人沒有作答：選方式階段按「這回合先跳過」、選方式倒數到期、到期時本人離線 | `encounter_id` 必填；`concept_id`、`point_id`、`item_id` 選填（`mode_offer` 不揭露題目，Server 知道時才填）；detail：`round`（0–99）、`unanswered_reason ∈ {skipped, timeout, disconnected}`（必填）、`mode_open_ms`（選填，int ≥ 0：選擇畫面倒數起算到結束的毫秒；單人不限時或尚未起算時為空） | 每人每回合至多一筆 | 不評量：不算 `wrong`、不推定自由講解、不記迷思、不進掌握、任何答對率分母與校準。SPEC-EXP-LEARN §7.8 分列三種原因 |
| `boss_waited` | 關主（W6-2 lab-engine；W6-5 b） | 回合結算時，這一回合全隊用掉了離線等待額度：每位在線、正在等的隊友一筆（本人實際多等的時間）。沒有等待的回合不寫。離線者本人仍是 `unanswered {unanswered_reason: disconnected}` | `encounter_id` 必填；`concept_id` 選填；detail：`round`（必填，0–99，與 `unanswered` 相同從 1 起算）、`offline_wait_ms`（必填，int 1–600000） | 每人每回合至多一筆 | 不評量：不進任何分母、D1／D7、錯題、掌握、校準。SPEC-EXP-LEARN §7.8 `offline_wait` |
| `boss_material_shortage` | 關主（W5 G08） | 開戰時判定某概念在新規則（階段、或沒有核可組句而排除講）下沒有合法輪替，這一場改照原規則出題；或回合中仍抽不到題而撤退（安全網）（contract §G.3） | `encounter_id` 必填；`concept_id` 選填；detail：`round` | 每趟每關主至多一筆 | 不評量。SPEC-EXP-LEARN §7.8 報告可見 |
| `taught` | 角色記憶（P1） | 學徒狀態轉移（SPEC-EXP-AI §3.1） | `concept_id`、`point_id` 必填；detail 只放 `state_from`、`state_to` ∈ `{unlearned, practicing, can_demo}` 與 `basis`（event_id，≤ 10）（W4 裁定 X-6） | 可多筆 | 示範可追溯（AC-FLOW-02）。學徒狀態不是掌握，不評量 |
| `identified_error`、`assisted_peer` | P1 | 迷霧攻防、受邀協助 | 啟用前補欄位（W4 範圍外） | — | P1 才寫 |

- 原草案的 `transferred` 動詞**刪除**，改用 §4 的衍生旗標。
- **作答方式**（W5 G08 contract §A.3、§G.1；G11 ADR-0002 §7）：
  - `answer_kind = compose`（組句：依序排出證據卡）必須 `modality = operate`、`qtype = talk`，記為**操作推理**：只進依作答方式分列的 `operate`，不算「講懂了」，不進文字講解、題型雷達「講」或任何講解類掌握；`input_mode` 不得出現。
  - 組句的 `answered`（W5h，PM PR #82 補充：關主組句 §5.3）：`choice_ids` 記排出的證據 ID 順序（不記文字）；detail 另記兩個布林、不記任何自由文字：`compose_excluded_distractors`（沒有選任何干擾卡）與 `compose_order_ok`（選到的真因果卡，照玩家的先後是某一種合法順序的子序列）。試玩分開看「能排除干擾卡」與「能排出因果關係」。兩欄是 `answered` 的選填欄位，只在 `answer_kind = compose` 時出現，其他動詞與其他作答方式都不得帶。已看過同組句子的遺跡（因果鏈）完整解法時，`assistance` 含 `answer`（既有洩答規則；打亂卡片不算未見）。
  - `answer_kind = explain`（自由講解，即現行 talk）必須 `modality = text`。沒有 `answer_kind` 的舊事件依 `modality` 讀：`text` 即講解。
  - 關主「講」回合（`path = boss`）沒有情境（w4-rulings §1.3），`context_id` 填該題的 `item_id`（技術主管裁定，W5 G08）；同一題重做 `context_id` 相同，因此不會成立 `is_transfer`。
  - `input_mode ∈ {text, voice}` 只在 `modality = text` 的 `answered`、`revised`；沒有此欄的事件讀為 `text`。判定與指標不因輸入方式改變，只在報告分列（SPEC-EXP-LEARN §7.8）。
  - 迷霧怪追問只寫 `followup_offered {asker: monster}`（答題的判定若寫，仍是 `answered {qtype: followup}`，不是首答、不進任何分母）；原迷霧怪遭遇不再結算第二次。報告只計追問次數（SPEC-EXP-LEARN §7.8 `monster_followups`）；不進任何重點的掌握、再提取、到期清單、迷思追蹤或校準，也不進導演第 3 列；空的 `point_id` 不得在任何報告或老師頁產生重點。
- **不評量的動詞**（W4 裁定 X-7；W5 G08 加 `unanswered`、`boss_material_shortage`）：`suggested`、`followup_offered`、`taught`、`unanswered`、`boss_material_shortage` 由讀取端認得（不列入「未納入」），但不進任何指標分母、錯題、D1／D7、試玩指標，也不算 SPEC-EXP-LEARN §3.5 第 4 列的「參與或觀摩」。`event_id` 依 SPEC-EXP-SYNC §1 的 `{visit_id}:{verb}:{seq}`。是否採納建議由讀取端衍生，不另設動詞。
- 正式文字講解以 `answered` 加 `modality = text` 記錄。延宕提取由錯題的到期窗口判定，不為 D1、D7 另造答案。

## 4. 衍生旗標（讀取端計算，不入庫）

| 旗標 | 定義 |
| --- | --- |
| `seen_before` | 本人在**更早的趟次**對同一 `item_id` 已有結算事件，或曾有 `covers_item_ids` 含該題的曝光事件。觀摩者在揭曉時收到的 `revealed {observing}` 就是這種曝光：之後重做同題不算未見首答（W4 PM-6；同一趟由寫入端的 `assistance = [reveal]` 處理） |
| `independent` | `assistance` 為空，且不是 `seen_before` |
| `is_first` | 本人對該題**首答鍵**的第一筆 `predicted` 或 `answered`。首答鍵預設是 `item_id`；同一村民在村民表（SPEC-PACK `villagers`）列出的各情境活動共用首答鍵 `npc:{npc_id}`，換情境不新增首答、不增加分母（SPEC-EXP-AI §3.2「不得因換皮增加事件分母」，W4 G02 待決 3）（跨場次，依 `occurred_at` 排序；同一時刻依序比 `settled_at`（先結算者在前，沒有則視同 `occurred_at`）、`t_ms`、動詞（`predicted` → `answered` → `revised` → `provided_evidence` → 其他），以上都相同才依 `event_id` 字典序。`attempt_id` 是隨機 uuid，不得作為一般情況下的先後依據（技術主管裁定 R-1）） |
| `is_transfer` | 結算事件（`predicted`、`answered`、`revised`）同時符合：本人第一次在這組 `(point_id, context_id)` 結算；`independent`；本人更早已在同一 `point_id` 的**其他** `context_id` 有結算紀錄；**且該題的 `variant_kind` 含 `reverse`（反推，例如由影長推太陽高度）或 `control`（改變控制變因）**（PM Q3）。活動本身的預測題不帶 `variant_kind`，因此不成立；只換數字、桿子或場景（只有 `numeric` 或外觀不同）不算遷移，只換外觀時 `context_id` 相同，也不會成立 |
| `ai_item` | `origin = ai`。所有指標先排除這些事件 |

## 5. 新舊資料的讀取優先序

以「一趟」為單位，只走一條路徑，**不得把 evidence、摘要和 log 加總**。

| 該趟的資料 | 概念與題型統計的來源 | `log` 的用途 |
| --- | --- | --- |
| 報告有 `summary_version`，或該 `visit_id` 有 evidence | 教具與文字入口讀 evidence；其他題型讀報告的 `stats` 不截斷摘要 | 只供顯示 |
| 報告沒有版本 | 讀 `log`（排除 `retell`、`followup`）；沒有 `log` 時讀 `concepts[].points` | 同時是統計來源；超過 200 筆的部分無法回補 |

舊資料照原義呈現，標示「含舊版紀錄，協助狀態不詳」，不補成獨立首答。

## 6. P0 日影委託各步驟產生的事件

流程與階段名稱同 [SPEC-EXP-LAB](expedition-lab.md)。表中只列本人的事件。每列的「事件」都帶 §2 的共用欄位。

| 步驟 | 協定動作 | `lab.phase` | `private.stage` 前 → 後 | 本人事件 | 備註 |
| --- | --- | --- | --- | --- | --- |
| 登島 | `add_player` | — | — | `visit_started {entry_source: unknown}` | 計時起點 |
| 靠近村民 | `EXP_INTERACT {path: solo_lab\|group_lab}` | 多人組為 `forming` | `idle` | `encounter_entered {resume: false}` | 每趟每村民第一次即接觸 |
| 加入、開始 | `EXP_LAB join`、`start` | `forming → predict` | `idle → predicting` | — | 名單凍結見 SPEC-EXP-LAB |
| 預測前用提示卷（選用） | 既有提示卷 | `predict` | `predicting` | `hint_used` | 之後的首答記 `hint` |
| 預測（三個選項加信心）→ 鎖定 | `predict {choice_id, level, use_charm?}` | `predict`；全員已鎖定或觀摩、且至少一人鎖定 → `operate` | `predicting → locked` | 不寫事件；存進 `pending` 並記鎖定時刻 | 畫面只顯示「已放旗」 |
| 這輪先看 | `observe` | 同上 | `predicting → observing` | `skipped {chose_observe}` | |
| 預測窗口到時（多人組 2–4 人） | Server，`lab_predict_window_s` | 同上；無人鎖定 → `closed` | `predicting → observing` | `skipped {predict_timeout}` | 不判錯、不扣體力 |
| 標記晨影 | `mark` | `predict`、`operate` | `locked` | `observed` | 只送本人 |
| 操作太陽 | `move {control_id: sun, value_id, rev}` | `operate` | 不變 | 控制者寫 `manipulated` | 舊版次回 `STALE_REVISION`，不記 |
| 讓出、接手 | `yield`、`take` | `operate` | 不變 | — | 控制權狀態不是學習證據 |
| 轉到正午：共同揭曉並結算 | Server | `operate → revealed` | `locked → evidence`；觀摩者的轉移見 SPEC-EXP-LAB | 鎖定者先寫 `predicted`，再寫 `revealed {locked}`；觀摩者只寫 `revealed {observing}` | 若揭曉畫面顯示隊友落點，另寫 `peer_result_seen`。離線者在重連補送時才寫 `revealed` |
| 全組關閉但沒有揭曉 | Server（SPEC-EXP-LAB 情境 2） | `→ closed` | 見 SPEC-EXP-LAB | 已鎖定者照樣寫一筆 `predicted` | 結算畫面若顯示正解，同樣寫 `revealed` |
| 挑選證據 | `evidence {item_id, choice_ids}` | `revealed` | 證據通過：首答 `ok` → `done`，首答 `wrong` → `variant`；證據未過 → 仍為 `evidence` | `provided_evidence`（每次一筆） | P0 預測沒有 `partial`；重選次數見 SPEC-EXP-LAB |
| 實質變式 | `transfer {item_id, choice_ids}` | `revealed`、`closed` | `variant → done` 或 `retry_later` | `revised {qtype: variant}`；失敗時另寫 `answer_seen {correction}` | `root_id` 為首答；可衍生遷移 |
| 離開或斷線 | 走開、`leave`、斷線 | 不變 | 不變，已鎖的首答保留 | `encounter_left` | 回到實驗時寫 `encounter_entered {resume: true}`，不算新接觸 |
| 文字入口 | 既有 `talk` | — | `idle → done`（`ok`）或 `variant`（`wrong`、`partial`） | `answered {modality: text}` | 與教具共用首答鍵，見 SPEC-EXP-LAB P25 |
| 本區可挑戰關主 | Server | — | — | `gate_reached` | |
| 離島 | `remove_player` | — | — | 先補 `encounter_left {visit_ended}`，再寫 `visit_ended` | |

## 7. 可比較的範圍

依 `pack_id / concept_id / point_id` 定位能力，只比較相同判準、相同協助條件與相同階段，並列各作答方式的分子與分母。判準變更時換新 ID。不同判準或主題包，不得只因標籤相似就宣稱能力等價。概念頁仍依 SPEC-EXP-LEARN §3 顯示整體練習表現。

報告分開呈現知識掌握、推理證據、遷移、信心校準、合作與長期記憶。未經評量的推理只列行為。提交率、放棄、等待與回訪屬於試玩指標，不進掌握度。本人授權、保存與刪除沿用 SPEC-DATA §4。

## 8. 驗收案例

測試注入時鐘、種子與 FakeAI，分層見 SPEC-EXP-LEARN §9。

| 案例 | 操作 | 預期 |
| --- | --- | --- |
| AC-EXT-04a | 同一重點、同一判準：一題無提示操作答對（`predicted`），一題無提示文字答錯（`answered`）；另有三筆 `manipulated`、一筆 `observed`；另一主題包有同名重點 | 獨立首答 1/2；依作答方式分列 `operate` 1/1、`text` 0/1。參與不加分。另一主題包不併入。 |
| AC-EXT-04b | 重送正答事件（同 `event_id`），混入未知動詞、`schema_version = 2` 的事件與一份無版本舊報告後重播 | 已支援的首答仍為 1/2；報告列出「2 筆未納入」；舊報告照原統計可讀；XP 與複習排程不變。 |
| AC-EXT-04c | 甲在 `predicting` 用提示卷後鎖定；乙鎖定後才收到隊友落點；丙鎖定後斷線，揭曉發生在離線期間，10 秒後重連 | 甲的 `predicted.assistance = [hint]`；乙為 `[]`，`peer_result_seen` 的 `occurred_at` 晚於乙的鎖定時刻；丙的 `predicted` 在揭曉時寫入，`revealed` 在重連補送時才寫，`occurred_at` 等於重連時刻。 |
| AC-EXT-04e（W4） | 在 AC-EAI-13a 甲的事件中混入 `suggested`、`followup_offered {skipped}`、`taught` 各一筆（同一重點），另有一筆 `answer_seen {apprentice_demo}` 在乙鎖定前涵蓋乙的題，丙用 `hint_used {hint_source: apprentice}` 後預測 | 報告「未納入」為 0；甲的五項指標、下一步與錯題與未混入時相同；乙的首答 `assistance = [answer]`；丙的 `assistance = [apprentice]`，`supported` 1/1，來源 `apprentice` 1。 |
| AC-EXT-04d | 同一趟：迷霧怪重試抽到 `origin = ai` 的段落，押 3 答錯；日影委託有 1 筆 `predicted` 無提示答對 | `first` 1/1，`sure_wrong` 0/0；報告 `stats` 的概念與題型分母不含 AI 段落，另列 `stats.ai_practice = 1`；錯題本筆數與 D1／D7 排程不變；航海日誌照列該題並標 `origin: ai`。 |
