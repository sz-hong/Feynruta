# W4 P1-A 設計審查裁定

> 技術主管 · 依據：`w4-lab.md`、`w4-content.md`、`w4-learning.md`、`w4-companion.md`。
> 四份備忘核准為 W4 的實作依據；下列裁定優先於備忘中的「暫定」。標 **〔PM〕** 者已送 PM，回覆前依「暫行」實作，並以設定旗標隔離，PM 改判時只改旗標或資料。

## 1. 技術主管裁定

### 1.1 跨模組

| 編號 | 問題（出處） | 裁定 |
| --- | --- | --- |
| X-1 | 學徒與村民共用一次追問的仲裁者（lab G-9、companion H 系列） | 仲裁在 `game.py`（lab-engine）的 `ask_slot`：每個事件一次。順序：探針 → 迷霧追問（G08，W5）→ 學徒或村民追問。`apprentice.py` 只提供候選，不直接送訊息 |
| X-2 | 文字路徑答對同時送探針與追問（companion G-14 前段、`game.py` ≈988–995） | **現行缺陷**，SPEC-JOURNEY §1 探針優先。lab-engine 在 W4 第一個提交修正，先寫失敗測試 |
| X-3 | 非實驗遭遇提示卷沒有 `hint` 時回 `correction[:12]`（companion G-14） | **現行缺陷（部分洩答）**。改回固定的通用提示句（不含正解內容）；content-model 的載入驗證要求每個可用提示卷的題目都有 `hint`，舊包缺的照通用句。lab-engine 修，先寫失敗測試 |
| X-4 | `peer_result_seen` 從未寫入、AC-EXT-04c 沒有遊戲層整合測試（learning §3） | lab-engine 補整合測試與事件；EXT-04 在此之前不勾完成 |
| X-5 | 學徒求助的 `assistance` 標籤（learning 10、companion G-11） | 用保留的 `apprentice`。成本與上限照提示卷。作答後示範記 `answer_seen`，`answer_kind = apprentice_demo` |
| X-6 | 是否寫 `taught`（companion G-12） | 寫，`detail` 只放 ID 與 `{from, to}`，不入任何指標 |
| X-7 | 新動詞的讀取支援 | learning 先交讀取支援（`suggested`、`followup_offered`、`taught`、`answer_kind = apprentice_demo`），其他人才可寫入 |
| X-8 | 新協定訊息 | 一律只送本人；名稱以 backend-core 為準，訂在 protocol §3：`EXP_DIRECTOR`（導演建議）、`EXP_GUIDE`（學徒雙向）、`EXP_IDLE`（Client 報閒置、Server 回地標，同區同趟一次）；`EXP_BATTLE` 的個人 `pick_reason` 只在本人的副本 |

### 1.2 lab-engine（`w4-lab.md`）

| 編號 | 裁定 |
| --- | --- |
| G-1 | 多人共用情境時排除的「上次」是**開組者**的上次（與 §1.2 第 6 點一致） |
| G-2 | 第二情境在**第一次互動**時選（需要本人歷程），之後凍結 |
| G-6 | `talk_bonus` 新鍵為 `npc_id`；讀舊存檔時以遭遇→`npc_id` 對照轉換，沒有對照的舊鍵保留原樣、照舊生效（不重發加成）。寫測試 |
| G-7 | 三類題型對照由 content-model 在登錄表標記（`boss_category: recall｜contradiction｜apply`），全隊題型不變，只在相容回合內換個人題（同 learning 7） |
| G-8 | 閒置計時在 Client，Server 只驗證並限次（X-8 的 `EXP_IDLE`）。Server 拒絕作答、集合、實驗中與離線時的請求 |
| G-10 | 支線的 `effect_id` 與其他成果共用同一個「每島一次」集合 |

### 1.3 content-model（`w4-content.md`）

| 編號 | 裁定 |
| --- | --- |
| G-1 | 港史卡片在操作階段翻閱，全部翻過才揭曉（SPEC-PACK §1.1 一句由技術主管改寫為一致），PM 知悉 |
| G-3 | 有 `villagers` 表時，活動的 `npc_id` 只需屬於該村民的情境清單；沒有表時維持包內唯一 |
| G-5 | 集合對、順序錯為 `partial`（非 `ok`，符合「排序必須逐項相符」） |
| G-6 | 跨包相容：格式版本相容，且對方宣告的成果 ID 仍存在；不比摘要 |
| 新增 | 登錄表標記 `boss_category`（上表 G-7）；關主題帶 `item_id`、`context_id`（learning 6）；預測選項選填 `misconception_id`（companion G-2）；策略登錄標記涵蓋的意圖與是否需打字（learning 8） |

### 1.4 learning（`w4-learning.md`）

| 編號 | 裁定 |
| --- | --- |
| 1 | 表頭「同概念最近的正式首答」適用第 1、2、4 列；第 3 列改看同概念最近兩次 `followup_offered` 的結果。規格由技術主管補 |
| 2 | 照表逐列，到期複習屬第 5 列的既有下一步提示，不提前 |
| 3 | 只有明確「跳過」算略過；離開不算 |
| 4 | 核准備忘的判定 |
| 9 | AC-EXT-03p 照舊（P0 策略 ID 為空），W4 新增 AC-EXT-03a 的非空測試 |
| 11 | `identified_error`、`assisted_peer` 不在 W4 範圍 |

### 1.5 companion（`w4-companion.md`）

| 編號 | 裁定 |
| --- | --- |
| G-1 | W4 只交規則＋範本路徑，AI 關閉即完整。`exp_dialogue` 學徒改寫與 §7.3 診斷欄位都延到 W4 之後，另案 |
| G-3 | 「新條件」只用 `whatif` 範本，不消耗未見變式 |
| G-7 | 以產生方式判定：由原 `followup_question` 產生的才算原題、可領加成 |
| G-9 | 預測前不主動提醒；確認桿高只在求助時出現，並照提示卷規則 |
| G-10 | 操作路徑只在 `done` 且沒有探針時追問；「連續兩次略過」同包跨趟計數，存在 `companion` |
| G-13 | 同一事件只有一個追問，迷霧追問（W5）優先；W4 以非迷霧遭遇驗收 AC-EAI-01，迷霧部分隨 G08 |

## 2. 送 PM 的問題〔PM〕

| 編號 | 問題 | 暫行 |
| --- | --- | --- |
| PM-1 | 跨包回憶：world-progression §2「首版無跨包讀取」與 AC-EXT-06b、tasks.md 的 P1 矛盾 | 依 AC-EXT-06b 實作（雙方宣告才啟用），旗標 `cross_pack_recall` 預設關 |
| PM-2 | 四角色、「自己繼續」私人副本、策略登錄都寫「啟用前須依 P0 試玩結果重新審查」 | 全部實作並驗收，旗標預設關（`lab_roles`、`lab_continue_solo`、`strategy_registry_enabled`）；試玩審查後由 PM 決定開啟 |
| PM-3 | 港史教材由誰審核為 `reviewed`；虛構練習資料是否可上正式島 | 先標 `review: pending`，只在測試與開發島載入 |
| PM-4 | 查證者、講解者的共用草稿：揭曉前對組員是否可見、算不算協助 | 草稿只在本人提交後對組員可見；看過他人草稿再提交記 `assistance: peer` |
| PM-5 | 學徒「可示範」：示範模式完成、用提示卷或同伴協助的完成算不算；重講講對算不算 | 只認無協助的獨立講對，或無示範模式、無協助、含必要變式的操作完成；重講講對算「練習中」 |
| PM-6 | 觀摩他人示範是否讓學徒進入「練習中」；「靜音」的定義 | 只認本人事件；靜音＝不主動出現示範台詞，求助與追問照常 |
| PM-7 | 證據階段向學徒求助，是否提早進入示範模式（P18） | 是，沿用 P18：該次證據記 `answer`，不給 `points_first_ok` |
| PM-8 | 主題包新增迷思對應與學徒句框（需教材審核） | content-model 先做欄位與驗證；現有季節包只補 PM 核可的內容，沒有就走「不猜錯因」路徑 |

## 3. PM 回覆（2026-12-16，#82 issuecomment-7785557728）

八項都已定案，取代上方 §2 的「暫行」。規格已同步：SPEC-WORLD §2、SPEC-EXP-AI §3.1、§4.1 第 4 步、SPEC-COOP 新增 AC-EXT-05c。

| 編號 | PM 決策 | 與暫行的差異 → 負責 |
| --- | --- | --- |
| PM-1 | W4 實作並驗收 AC-EXT-06b，預設關閉；首版無跨包讀取只限 P0 與旗標關閉 | 無差異 |
| PM-2 | 四角色、自己繼續、策略登錄都做、分別驗收、預設關閉；私人副本旗標不得移除既有離組續做。試玩後看：非操作者有效參與、恢復下一個操作的等待 p90、免打字提交、無提示遷移 | 新增：四項試玩指標可由事件算出 → learning；離組續做回歸 → lab-engine |
| PM-3 | 港史維持 pending、限開發與測試島。需整理來源、虛構段落、答案與理由給審稿人；上正式島前須審核，進場、卡片、回顧都標「虛構練習」 | 新增：審稿包 → content-model；「虛構練習」標示 → content-model（資料）＋ client（畫面） |
| PM-4 | 草稿：作者送出前只本人可見；作者送出**且原組已共同揭曉**後隊友才可展開；個人提前揭曉不解鎖；收到可解題內容後才提交的該步記 `peer`；只看到「有草稿」不算受助 | 比暫行多「原組已共同揭曉」 → lab-engine、client |
| PM-5 | 同暫行 | 無差異 |
| PM-6 | 觀摩不推進學徒狀態，但記錄已看過的證據，重做同題不算未見首答；「靜音」介面寫「關閉主動示範」 | 新增：觀摩的曝光紀錄 → lab-engine＋learning；文字 → client |
| PM-7 | 同暫行；按鈕寫「看示範，這次會記為受助」，不另確認；實際展示才記 `evidence_shown` | 新增：只在實際展示時記 → companion／lab-engine；按鈕文字 → client |
| PM-8 | 先交欄位、驗證與缺資料備案；附季節包選項、可觀察證據、候選迷思、學徒句子與反例供 PM 逐條審核；未核可或多種合理錯因時只描述觀察並邀請驗證 | 新增：審核清單 → content-model；「只描述觀察」備案 → companion |
| 整合 | AC-EXT-05c 四人整合案例（含全員提早表態、自然逾時、1–3 人版本，旗標兩側） | QA 主筆，lab-engine 支援 |

回報 PM 時分三欄：已通過測試／待內容審核／待試玩啟用，並附旗標開關兩側結果與斷線清理 100 次重跑紀錄（f173993：修正前 3/100 失敗，修正後 0/100）。

## 4. 整合期裁定（2026-12-17）

| # | 問題 | 裁定 | 負責 |
| --- | --- | --- | --- |
| I-1 | 草稿的傳輸形狀未定義 | `EXP_LAB` action `draft {text}`（1–200 字、`strip_unsafe`、每人每組一次）與 `draft_view {user}`；內容只經 `RESULT.private.draft` 給單一收件人；`members[].has_draft` 只表示存在。寫入 protocol.md「EAI P1-A」表格 | 模型 → G01；行為 → lab-engine；顯示 → client |
| I-2 | 誰可寫草稿 | 當值角色含查證者或講解者，且 `lab_roles` 開啟；旗標關時一律 `WRONG_STEP` | lab-engine |
| I-3 | `peer` 記在哪裡 | 只記在展開草稿後**下一次**提交的查證或講解步驟列；不回寫已鎖定的獨立預測，不新增事件動詞 | lab-engine |
| I-4 | `EXP_GUIDE`／`EXP_IDLE` 狀態機方法名 | 照 protocol.md「Hub 路由與限次」：`game.handle` → `_on_exp_guide`／`_on_exp_idle`，回 `(RESULT, outbound)` 或 `LabPlan`；RESULT 須通過 `ExpGuideResult`／`ExpIdleResult` | lab-engine |
| I-5 | 對帳失敗後重建玩家 | 狀態機提供 `reload_player(user, save) -> list[Outbound]`，行為同重連重建 | lab-engine |
| I-6 | `continue_solo` 的 `left_reason` | 沿用 `leave`（它就是旗標開時的離組續做）；learning 指標照 `leave` 計 | lab-engine、G03 知悉 |
| I-7 | 跨包回想的「有效成就」 | 確認 G01 定義：來源包夥伴村民記憶中各事實的 `effect_id`，且該活動仍在來源包內；`travel_line` 比對 `partner_achievement_ids`（lab-engine c58a393 已改） | G01、lab-engine |
| I-8 | 只描述觀察的追問類型 | SPEC-EVENT 的 `followup_kind` 新增 `observe`；companion 改記 `observe`，不再借用 `new_condition` | G03 → companion |
| I-9 | 虛構練習的判定 | 包內明確欄位 `fictional: true`，不以「虛構」字串偵測 | content-model |
| I-10 | `OBSERVE_TEMPLATE` 文字 | 列入 PM 內容審核清單（`docs/content-review/`） | content-model |
| I-11 | 診斷只涵蓋預測選項 | 暫行：只涵蓋預測選項；W4 收尾回報時請 PM 確認 | 技術主管 |
| I-12 | 學徒追問、選擇題作答、略過的更正不在協定 | 沿用 `EXP_TALK stage=followup`：`EXP_STATE.talk.followup` 帶 `Followup.public()`；C→S 選擇題用 `choice_id`；`talk_result` 帶 `correction` | 模型 → G01；行為 → lab-engine；顯示 → client |
| I-13 | 探索中示範的通道 | `EXP_GUIDE.line`（`intent_id: demo`，加 `cite`）；實驗 P18 沿用 `EXP_LAB.demo` | G01、lab-engine、client |
| I-14 | `continue_solo` 沒有入口旗標 | `EXP_LAB.private.can_continue_solo: bool` | G01、lab-engine、client |
| I-15 | `draft`／`draft_view` 的 `RESULT.private` 形狀 | 只有 `{draft}`，非完整快照 | G01、client |
| I-16 | `LabView` 缺 `notice`、多出 `current` | 加 `notice: {label, text} \| null`；`view()` 不回 `current` | G01（模型）、lab-engine（移除 `current`） |
| I-17 | 重連後作者取回草稿 | `draft_view {user: 本人}`，作者看自己的不需等共同揭曉；重連 `EXP_LAB` 推播不帶草稿 | lab-engine（已做）、client |
| I-18 | 導演與首領挑題的開關 | 只在 `strategy_registry_enabled` 開啟時運作；關閉時不讀歷史、P0 不變；導演第 5 列送 `intent: "next"` | lab-engine（已做） |
| I-19 | 實驗追問的作答 | 自動判定、不經 AI；實驗追問皆 `bonus_eligible: false`，不發燈火 | lab-engine（已做） |

## 5. W5 裁定（2026-12-23）

G10 設計見 `docs/plans/w5-g10.md`；G08 契約見 `docs/plans/w5-g08-contract.md`（PM-9～13 已定案，見其 §G）。

| # | 問題 | 裁定 | 負責 |
| --- | --- | --- | --- |
| W5-1 | 回港卡在玩家離房後送不到 | Hub 送卡；卡在 `remove_player` 算好寫入存檔，`HARBOR_ENTER` 時由存檔補送 | 計算 → lab-engine；送達與協定 → G01 |
| W5-2 | 什麼算拒絕邀請 | 只有明確的「先不要這個」；直接回大廳不算 | lab-engine |
| W5-3 | 再登島目標的通道 | `EXP_STATE.private.landing_goal`，每趟算一次後凍結；不另加導演觸發點 | lab-engine、G01、client |
| W5-4 | 「已教會學徒」卡沒有互動 API | companion 補「學徒示範、玩家檢查」的純規則 API（換條件、指出缺少的證據），不替玩家增加掌握 | companion |
| W5-5 | 遷移卡需要未見的第二情境 | content-model 確認各包；沒有就不提供遷移卡（不假裝有新內容） | content-model |
| W5-6 | `cross_pack_recall` 是否影響回港卡 | 不影響 | — |
| W5-7 | 固定分組由誰指派 | Hub 在組成小組時指派並存在場次；lab-engine 只讀 | G01 |
| W5-8 | 一般房 | 不出卡、不寫 `port`、沒有新訊息 | 全部 |
| W5-9 | 新旗標 | `port_cards`（SYNC §12，預設關） | G01 |
| W5-10 | AC-JNY-04 開局路徑檢查 | 屬 G08 D 節，待 PM 確認契約後再派 | 技術主管 |
| W5-11 | 遷移卡的文字與「未見」 | SPEC-JOURNEY §3 表中邀請句為示例；卡片以範本加所選 `transfer_contexts` 情境產生，不得描述試玩探針。`seen` = `port.last_context` 加本人已被展示過的更正變式；沒被展示過的更正變式算未見。待 PM 於 W4/W5 回報確認 | lab-engine |
| W5-12 | 學徒檢查卡的兩個選擇 | 「指出缺少的證據」的選擇不記事件（非評量，不新增動詞）；檢查卡與遷移卡共用未見情境，一次只出一張回港卡（依 SPEC-EXP-LEARN §3.5 優先序），展示過的變式都算已見 | lab-engine |
| W5-13 | G10 實作的保守解讀 | 確認：新增存檔 `port.seen_variants`（≤ 64）；學徒檢查卡排在 §3.5 各列之後；只有 `chosen` 的卡產生登島目標；登島後 `teach_check_start` 為 None 時回 `{teach_check: null}`、目標不變；`answer_seen` 用本島承載該活動的遭遇，沒有就略過並記 warning；回顧「畫面關閉」暫以離島計，對照組鍵名與 G01 的固定分組一致 | lab-engine、G01 |

## 6. W4 驗收缺陷裁定（2026-12-23，QA 驗收釘在 4e6c541）

證據與重現見 `docs/security/eai-p0-review.md` W4 節；修正後移除對應的 strict xfail。

| 編號 | 嚴重度 | 裁定 | 負責 |
| --- | --- | --- | --- |
| W4-E2E-1 | 高 | 證據卡活動的追問改由 `card_ids` 對應包內卡片；港口實驗 1–4 人都要能完成 | companion |
| W4-SEC-1 | 中 | 正式環境載入器拒絕 `status: pending` 的包（記 ERROR、不列出）；只有明確的開發設定才載入。Docker 映像不帶 `content/packs/dev` | backend-core |
| W4-SEC-2 | 低 | 標記清理重複到不再變化，最後移除殘留的 `<`、`>` | backend-core |
| W4-SEC-3 | 低 | 事件表不存草稿文字，只記有送出與字數 | lab-engine |
| W4-SEC-4 | 低 | 草稿文字只在 `draft`／`draft_view` 回覆；其他 `EXP_LAB` 回覆與其帳本列不帶（推翻先前「作者自己的 EXP_LAB 回覆都帶」的實作） | lab-engine |
| W4-SEC-5 | 低 | 零寬與方向控制字元（QA 所列各碼位）算控制字元；清理後為空 → `INVALID_MESSAGE` | backend-core |
| W4-SEC-6 | 低 | 追問答案等於剛顯示的更正仍給 +1：屬 P0 既有設計，送 PM | PM |
| W4-SEC-7 | 低 | 模式沒變就不寫存檔 | lab-engine |
| W4-SEC-8 | 資訊 | 已審核教材只有一個 `context_id`，關主題都是 `context_id: None`，挑題理由不會出現，等於 FR-EAI-07 沒有生效。**改裁定（W5v）**：不等新教材。選題分兩級：(1) 同一重點的新情境（現行，`boss.sure_wrong_new_context`）；(2) 沒有新情境時，同一重點、本人沒有結算過的題（以 `item_id` 判定，`boss.sure_wrong_new_item`）。第二級的說明文字不得稱為新情境；`context_id` 仍是 None，不算遷移、不進遷移指標（裁定 6 對指標不變）。單人也適用。文字「這一回合換一題新的，再檢查一次你上次很有把握的那個想法。」送 PM 核可 | learning、lab-engine |
| W4-SEC-9 | 低 | 記錄本專案內最深一層的完整相對路徑與行號 | backend-core |
| 港口角色 | — | 第三、四人共同擔任查證者，不得為 `role: null` | lab-engine |
| 延遲漂移 | 觀察 | 找出原因再決定修法；定位前不宣稱 30 分鐘以上的容量 | qa-security 量測、backend-core 修 |

## 7. G10 Hub 整合裁定（2026-12-23）

| # | 問題 | 裁定 | 負責 |
| --- | --- | --- | --- |
| W5-14 | 進港口時每個包各送一張卡 | 違反「只顯示一張私人卡」（AC-JNY-07）。跨包也只送一張：依 SPEC-EXP-LEARN §3.5 的優先序選（與單包相同），同級依包 ID；離島後送剛離開那個包的卡。拒絕後同一次進港不接著推下一張 | backend-core |
| W5-15 | 訊息名稱 | 定案：`EXP_PORT_CARD`、`EXP_PORT_CHOICE`、`EXP_PORT_CHECK`、`private.landing_goal`、`recap` | 全部 |
| W5-16 | AI 回顧沒有產生端 | 目標是完整功能，要做：companion 出提示、結構與驗證；backend-core 接 AI 佇列。未採用或逾時維持規則版；採用後只在本人仍開著回顧時替換文字，遲到不換畫面 | companion → backend-core → client |
| W5-17 | 登島目標沒有狀態欄，Client 用推的，重新整理會遺失「自由探索」 | `private.landing_goal` 加 `state: "landed" \| "swapped" \| "free"`（必填；`free` 時 `encounter_id`、`zone` 為 null，`text` 仍必填），由 lab-engine 依重查結果填，Client 只讀不推 | backend-core（模型）→ lab-engine → client |
| W5-18 | 先開紀錄就把空回顧凍結整趟；EXP_CLEAR 也是空的、AI 不呼叫 | 空的回顧不凍結；已展示的事實保留 `fact_id`、順序與文字（含已採用的 AI 句）；之後每次展示（EXP_LOG／EXP_CLEAR）依一般順序接上尚未展示的種類，合計 ≤ 3。AI 每趟 ≤ 1 次，由第一次非空的規則回顧觸發，採用依 `fact_id` 套在當下回顧；採用後 `source` 維持 ai，不再觸發 | lab-engine |
| W5-19 | 回顧的「下一步」與不實的「修正」 | `repair` 只在本趟該重點先有答錯／部分對時才有（任何結算動詞），移除「成功後另一筆做對」的退路。`next` 只在 `EXP_CLEAR`、且已有 success 或 repair 時才加；取自與回港卡同一個 §3.5 選擇與核可範本句，`fact_id = {visit_id}:next:{template_id}`；沒有或 `none` → 不加；與緊接著的回港卡不矛盾；不送 AI、不單獨觸發；`port_cards` 關時不變 | lab-engine |

## 8. PM 決策（2026-12-23，G08 與 G11）

- G08（PM-9～13）與 W4 補充：見 `docs/plans/w5-g08-contract.md` §G（#82 issuecomment-8005112207）。
- G11（PM-14～18，#82 issuecomment-8005128895），與 ADR-0002 不同時以此為準：
  - **PM-14** 用多語 `base`；未達 PM-17 才用同一批語料、同一台筆電比較 `small`；不自動下載大模型。
  - **PM-15** 獨立語音套件。安裝前顯示下載量、所需空間、離線處理方式；可取消、移除、由學校預先部署。缺件或下載失敗仍可進遊戲；安裝不要求麥克風權限。
  - **PM-16** 首版驗收 Windows x64、macOS arm64，各含實機的麥克風授權、拒絕、撤回、無中文聲音、離線啟動。其他平台保留文字與操作。
  - **PM-17** 小規模試玩門檻：CER 安靜 ≤ 10%、教室 ≤ 20%；各環境 ≥ 95% 的句子保留關鍵概念、否定與因果方向；暖機後放開到可編輯預覽 p90 ≤ 3 秒；原音上傳、寫檔、未確認送出、重複提交皆為 0。逾時或換題後的舊結果不得送進新回合。需真人錄音與實機，本環境無法完成。
  - **PM-18** 「語音輸入」與「角色朗讀」是兩個獨立開關，預設皆關，字幕常駐。只開朗讀不下載模型、不要求麥克風；收音時暫停朗讀。假裝置測試涵蓋四種開關組合、權限中斷、修訂取消與重送。
