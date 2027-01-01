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
- **開戰判定**（審查修正，取代先前的「撤退」讀法）：戰鬥中可用題型不變，所以開戰時判定一次。任一概念在新規則下
  （`boss_phases` 的階段，或 `boss_explain_modes` 因沒有核可組句而排除 `talk`）可用題型少於兩種 → 沒有合法輪替：
  記教材不足（房間 `material_shortages` 一列 `{encounter_id, round: 0, concept_id, last_type: null}`、事件
  `boss_material_shortage` 每人每趟每關主一筆），**這一場照原規則**：原 `boss_round_type`（含自由講解 talk）、不送
  `mode_offer`、不分階段。原輪替一定有 talk＋quiz，不會同型連出，答對的隊伍一定打得贏；仍不重抽。
- 安全網：回合中仍抽不到題（開戰判定之外的情況）→ 撤退，公開 `battle` 帶 `retreat: true, reason: "material_shortage"`
  （不帶玩家或重點資料）；回合用完或全員離開的撤退不帶 `reason`。
- 與 `pick_boss_items` 共存：先定 (概念, 題型)，再照舊產生候選並按人挑。
- 旗標關或一般房：完全走原 `boss_round_type`，亂數用量不變。

〔裁讀〕「兩種以上可用題型就有合法輪替」：階段輪替下任兩種不同題型都能交替出現（`pick_phase_type` 會跳到下一個有
可用題型的階段），所以判定只看種類數。PM 的「回報不足、不無限重抽」照舊成立。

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
- 選方式之前不洩題（§G.2）：提示卷 → `WRONG_STEP`、不扣卷（選 free／compose 後可用；skip／逾時後拒絕）；`pick_reason`
  （本人副本帶 `point_id`）不與 `mode_offer` 同送，選定後以本人 `EXP_BATTLE` 補送；重連副本的題面仍收起來。
  互問（`EXP_PEER_*`）在遭遇中不能開始、學徒求助只對實驗、`EXP_STATE` 不帶題目，都碰不到藏起來的題。
- 已選未答就斷線：~~隊友等到他重連或離線寬限期滿~~（W6-R7 取代）：擴充房改照 SPEC-EXP-SYNC §9.4.1，隊友每回合合計最多再等 `boss_offline_wait_s`。
- 全員每回合跳過到第 8 回合：一般撤退（不帶 `reason`），不扣血、不給燈火、不進日誌與錯題，可再挑戰。
- 選方式階段離開或被擊倒：移出 `modes`，不留倒數，之後不補未作答。
- 重啟：~~關主戰只在記憶體，伺服器重啟即結束~~（W6-R1 推翻）。改照 contract §A.5 與 SPEC-EXP-SYNC §9.5：選前、選後、已交未結算、結算後重啟都還原原題、方式、首答與剩餘時間，結算只生效一次。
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
  關主題沒有情境（w4-rulings §1.3），`context_id` 以 `item_id` 代（技術主管已採納，記於 specs/learning-events.md）。
- `unanswered {round, unanswered_reason, mode_open_ms}`：skip／逾時／到期離線，每人每回合一筆（狀態改變時寫）；
  `mode_open_ms` 算到截止（計時器晚跑不多算）；單人或尚未起算時不帶。
- `boss_material_shortage {round}`：開戰判定（或安全網）教材不足，每位在場參戰者每趟每關主一筆（房間層 `material_shortages` 保留）。
- `followup_offered {asker: monster, point_id: ""}`：companion 的 `close_followup`。
- 本趟紀錄：組句的作答列 `qtype: talk`＋`answer_kind: compose`（build_stats 只進 by_concept；`_visit_report` 不當講解重點，
  押 2–3 答錯進錯題本）。未作答**不**寫本趟作答列（技術主管已採納）（不影響校準、作答數、星等、回饋句）；事件已足以報告。
- 重啟：~~關主戰在記憶體，重啟即結束，不補寫事件~~（W6-R1 推翻）。還原見 SPEC-EXP-SYNC §9.5；還原後的事件照常寫，結算只寫一次。

## 6. 關主組句的揭曉、洩答與指標（W5h，PM PR #82 補充：關主組句 §5.1、§5.3、§5.4）

- **揭曉**：`compose` 作答的 `RESULT.result.compose_reveal`（`shared.protocol.ComposeReveal`；specs/protocol.md 組句揭曉）：`order` 顯示玩家排對的那一種合法順序，沒排對就是最接近的一種（同位置相同最多，平手取主題包順序）；`one_of_several` 標多種合法排法；`difference` 是由左到右第一個不同的格子（干擾卡 → `distractor`＋審核過的干擾理由，否則 `misplaced`）。規則式，不生成文字。作答前任何訊息都沒有；只給本人。
- **洩答**：因果鏈（遺跡拼圖、懸崖）結算會把完整順序給本人看，記進 `eai_v1.solutions_seen`（句子集合的摘要，打亂順序同一個摘要；跨趟，≤ 64）。組句的真因果句子集合和看過的一樣 → 照常判分，但 `answered.assistance` 含 `answer`（不是未見的正式證據）。〔裁讀〕只比對句子集合，換句話說的等值題算新題。
- **同趟優先換題**：該回合的組句已看過解法，而同一概念另有核可、沒看過的組句 → 換那一題（自由講解題一起換成同一重點，`pick_reason` 不再附）。都看過才用原題。季節包目前組句都還是 pending，所以實際上是測試夾具驗證。
- **兩種合法排法**照舊都判 ok。
- **指標**：`answered.choice_ids` 記排出的證據 ID；`compose_excluded_distractors`／`compose_order_ok` 是 `answered` 的選填布林（只在組句）。
