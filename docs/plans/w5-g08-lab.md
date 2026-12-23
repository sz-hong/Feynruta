# W5 G08 lab-engine 設計與裁讀（G04 列）

> lab-engine · 2026-12-23 · 依 [w5-g08-contract.md](w5-g08-contract.md)（§G 優先）。這裡只記 lab-engine 的狀態機與
> 保守裁讀；訊息形狀以契約與 `shared/protocol.py`（G01）為準。標〔裁讀〕者是可回退的最保守讀法，待技術主管確認。

## 1. 閒置指路順序（§G.8，永遠生效於擴充房）

`EXP_IDLE` 的 `landmark` 依序找：

1. **可續做**：本島已有首答、尚未完成的活動（`locked`／`evidence`／`variant`／`retry_later`），需已解鎖；可在別區。
2. **本區可達、已解鎖、免打字、未完成**：先奇花與可操作教具（有活動的村民），再遺跡、寶箱、教材迷霧。
   正在被他人佔用（`busy`）的不指。
3. 沒有候選 → `null`（SPEC-JOURNEY §1 回退：不推、不催）。

不指要打字的村民、學者、關主；回覆只帶 `EXP_WORLD` 已公開的遭遇 ID 與區號，不帶座標、不揭露未探索區。
作答／集合／實驗中照舊 `WRONG_STEP`；同一趟同一區只回一次。

〔裁讀〕契約「本區可達」讀為「玩家所在區、且該區已解鎖」；可續做的活動不限本區（「先找可續做的」）。

## 2. 關主階段（§B、§G.3，旗標 `boss_phases`）

- 階段：`quiz/talk → fog → scenario/chain`，循環。每回合從上一回合的下一階段起找；該階段沒有可用題型
  （同 `boss_round_type` 的可用性與洩答排除）或只剩上一回合的題型，就跳下一階段。
- 同一回合全隊同階段、同題型；概念仍依 `concept_ids[round % n]` 輪替；最多 8 回合、提前勝利不變。
- 階段內有兩種可用題型時用房間亂數挑一種；只有一種就不耗亂數。
- 三個階段都沒有合法題型（例如只剩上一回合的題型）→ **停止抽題**：回合狀態記 `shortage`，房間的
  `material_shortages` 記 `{encounter_id, round, concept_id, last_type}`（教材報告來源），走現行結束規則：
  以撤退（`retreat`）結束，和打滿回合相同。不重抽、不換概念。
- 與 `pick_boss_items` 共存：先定 (概念, 題型)，再照舊產生候選並按人挑。
- 旗標關或一般房：完全走原 `boss_round_type`，亂數用量不變。

〔裁讀〕「走現行的結束規則」讀為撤退（不判勝、不扣血）。開戰第一回合就沒有題型時，同樣立刻撤退。
〔待辦〕`boss_material_shortage` 要進教材報告／事件：事件動詞屬 learning（G03），報告欄位屬 content-model（G02）；
lab-engine 先保留房間層紀錄供取用。

## 3. 關主「講」回合作答方式（§A、§G.1，旗標 `boss_explain_modes`）

- 抽題：該回合概念沒有任何核可組句（`Point.compose`，`status: approved`；content-model 的 `Pack.compose_for` 同一閘門）
  → 本回合排除 `talk`，全隊改抽（有階段時沿階段，否則同 `boss_round_type` 的輪替）；都沒有 → §2 的教材不足。
- 講的回合只用有核可組句的重點；`pick_boss_items` 照舊在這些候選上按人挑。每人的 cur 收著 free 題、組句題與等價答案，
  題面先收起來（`encounter.question = null`），本人副本帶 `mode_offer`。
- `EXP_BOSS_MODE`：`ready` 記第一次（寬限內），重複不重計；`free`／`compose` 鎖定並回題面；`skip` 記未作答。
  已定、已答、已到期 → `ALREADY_SUBMITTED`；回合不符、非方式回合、旗標關 → `WRONG_STEP`。
- 計時：多人房（開戰名單 ≥ 2）截止 = （第一次 ready，或送出 + 寬限）+ 時限；單人不限時。`next_deadline`／`on_timer`
  到期時在線記 `timeout`、離線記 `disconnected`。到期但計時器還沒跑時到的選擇一律拒絕（只有一個結果）。
- 未作答：`answered` 記 `damage 0`、不呼叫 `_apply`（不扣血、不給燈火、不進日誌與錯題）；全員未作答照常結算。
  回合的 `unanswered_log` 記 `{user, round, reason, mode_open_ms}`。
- 組句：`check_compose_answer` 後，等於任一等價順序 → ok；同一組卡、順序錯 → partial；其餘 wrong。日誌／本趟紀錄的
  `qtype` 記 `compose`（不算講解掌握、不進題型雷達的 talk 軸）。
- 斷線：方式回合中、本回合還沒定的人斷線時留在戰鬥（倒數照走）；重連拿回 `mode_offer`（剩餘秒數）或 `my_mode`＋題面。
  回合結算時仍離線者照現行離線規則退出戰鬥，不卡住下一回合；已選未答者在寬限期滿時退出。

〔裁讀〕截止讀為「起算 + 時限」；`mode_open_ms` 從倒數起算時刻算。
〔待辦〕戰鬥狀態現行只在記憶體（關主戰本來就不存檔）：「伺服器重啟後還原」需要 backend-core 決定關主戰的持久化；
本批 `EXP_BOSS_MODE` 回 `(reply, outs)`，不回 LabPlan。事件 `unanswered_reason`／`mode_open_ms`／`answer_kind: compose`
待 learning（G03）的事件模型；目前只在回合狀態。

## 4. 迷霧追問（§C、§G.4，旗標 `fog_followups`）

- 迷霧怪（非關主）遭遇結算並釋放後（答對或答錯都算結算），若 companion 的 `monster_followup` 有可問的，
  就開 `p.talk`（stage `followup`、`asker: monster`），走 I-12 的 `EXP_TALK`。關主的 fog 不追問。
- 不給燈火（不吃 `TALK_BONUS`）、不扣血、不重算原遭遇；文字回應一律自動比對（不叫 AI）。
- 答完：精英怪再問一次（`asked` 依序交給 companion，上限由 `MONSTER_MAX` 決定）；略過或離開即結束。
- 收尾：`talk_result.correction` 一律用 `monster_closing` 的句子（推翻錯句的證據、正解、出處）。

〔裁讀〕略過或離開會結束整串追問（不再給精英的第 2 則）。
〔待辦〕`FollowupView` 尚未收 `allow_text`（G01）：先從公開檢視拿掉，文字回應照收。`followup_offered {asker: monster}`
沒有 `point_id`，事件模型（G03）未放行前會被丟棄並記錄。

## 5. 事件（SPEC-EVENT §2–3、SPEC-EXP-LEARN §7.8；g03-w5g）

旗標關沒有任何新事件。舊路徑 `_buffer_event`（經 validate_event，併入下一筆交易）。

- `answered {path: boss, qtype: talk}`：講的回合選 free（`answer_kind: explain`、`modality: text`、`input_mode`）或 compose
  （`answer_kind: compose`、`modality: operate`，不帶 `input_mode`）後作答時寫一筆；`attempt_id` 每次作答新發。
  〔裁讀〕關主題沒有情境（w4-rulings §1.3），而 `answered` 必填 `context_id`：先以 `item_id` 代，待 learning 確認。
- `unanswered {round, unanswered_reason, mode_open_ms}`：skip／逾時／到期離線，每人每回合一筆（狀態改變時寫）；
  `mode_open_ms` 算到截止（計時器晚跑不多算）；單人或尚未起算時不帶。
- `boss_material_shortage {round}`：每次教材不足，每位在場參戰者本趟一筆（房間層 `material_shortages` 保留）。
- `followup_offered {asker: monster, point_id: ""}`：companion 的 `close_followup`。
- 本趟紀錄：組句的作答列 `qtype: talk`＋`answer_kind: compose`（build_stats 只進 by_concept；`_visit_report` 不當講解重點，
  押 2–3 答錯進錯題本）。〔裁讀〕未作答**不**寫本趟作答列（不影響校準、作答數、星等、回饋句）；事件已足以報告。
- 重啟：關主戰在記憶體，重啟即結束，不補寫事件（backend-core 裁定）。
