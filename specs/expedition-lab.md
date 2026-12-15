# 日影委託（P0）：個人與小組狀態機

> SPEC-EXP-LAB · 0.2 草案 · 2026-12-14 · FR-EAI-03、10、12；FR-EXT-01、05 的 P0 部分 · 尚未實作
>
> [PM 決定的分期](requirements.md) · [鍵、重送、版次與延後結算（SPEC-EXP-SYNC）](expedition-sync.md) · [交易 ADR](../docs/adr/0001-expedition-unit-of-work.md) · [教材 schema（SPEC-PACK）](content-pack.md) · [Client（SPEC-UI §7）](client-ui.md) · [現行探險規則](expedition.md) · [P1 構想（SPEC-EXP-AI）](expedition-ai.md)

本文件是 P0 日影委託的**權威規格**。與 SPEC-EXP-AI 衝突時以本文件為準。訊息名稱、階段、錯誤碼與計時參數依技術部共用命名約定。鍵格式、重送、版次衝突、交易與離線延後結算見 SPEC-EXP-SYNC，本文件只引用。

## 1. 範圍

**一句話**　玩家走近村民，放旗預測、選信心、轉太陽到正午一起揭曉，再挑兩次公平的觀察當證據。答錯就做一題實質變式。整條路徑必填文字 0 字。

| 項目 | P0（本文件） | P1 以後 |
| --- | --- | --- |
| 教具 | 一位村民、一個 `solar_shadow` 日影盤 | 其他模型、證據卡、跨科 |
| 人數 | 同島 1–4 人；同一組實驗 **1–4 人**（`lab_group_max` 4，PM 第二輪修訂 A1） | — |
| 合作 | 一個可讓出的教具控制權 `sun`（[SPEC-COOP](cooperation-modes.md) 的 `single_control`） | 四角色分工（`roles`）、私人副本、揭曉前分流 |
| 台詞 | 既有回饋區一句可略過的範本台詞 | 學徒、反問、村民記憶、`exp_dialogue` |
| AI | 不新增 LLM 呼叫；文字入口沿用 `verify_repair` | 見 [AI §6–§8](ai.md) |

**SPEC-EXP-AI 中屬 P1 的段落**（依 [SPEC-DELIVERY](game-delivery.md) 的承接模組分批交付，原驗收保留）：

- §2 表格「問與拆」列的學徒拿高桿、「回訪」列的學徒提醒；§2「兩種講解」中「已示範者可從日誌再自由講解」。
- §2「計分邊界」中「單人立即結算」「本人分流」兩句，P0 改為本文件 §2.3。
- §3.1 學徒與反問、§3.2 村民記憶與支線、§3.3 證據攻防（含精英追問）、§3.4 關主個人化選題與導演。§3.4 的關主隱私屬 P0，見 SPEC-EXP-SYNC。
- §4 開頭「甲能轉太陽，乙能標記晨線」、§4.1 第 3 步「自己繼續」、第 4 步四角色輪派、第 5 步「隨時可分流」、第 6 步「私人副本」。
- §5 語音屬 P2。
- AC-EAI-01、02、05、06、08 屬 P1；AC-EAI-09 屬 P2；AC-EAI-04、07 只有關主隱私與場景成果屬 P0。AC-EAI-03、12 由本文件 §6 取代。

**名詞**

| 名詞 | 定義 |
| --- | --- |
| 委託 | 一座島上、一位玩家、一個活動 `item_id`。換島重來（同 `Player.move_to_island`，`backend/game/expedition/game.py:180`）。 |
| 首答 | 該委託**第一次正式提交**：`EXP_LAB predict` 鎖定，或文字入口的 `EXP_ANSWER`，先到者為準。觀摩、證據、變式都不是首答。 |
| 「首次選錯」 | 指首答（預測）的判定為 `wrong`，或文字入口判定為 `wrong`／`partial`。證據挑錯不算。 |
| 首答鎖 | 持久化在本人存檔（SPEC-EXP-SYNC 的 `pending`）。重啟、斷線、退出都不撤銷。 |
| 控制鎖 | `lab.controls.sun.holder`，只在記憶體。重啟或斷線即釋出，與首答鎖無關。 |
| 結算 | 首答的燈火、體力、護符、錯題、校準、全島燈火一次套用。在揭曉、全組關閉，或離組者自己提前揭曉（P30）時發生；P30 的共享部分另依 §2.5 發布（§2.3）。 |
| 受助 | 首答前用過提示卷，或首答前已看過本題正午結果（觀摩後再做）。 |

## 2. 個人狀態機（`private.stage`）

### 2.1 狀態

| `stage` | 意義 | 是否持久 |
| --- | --- | --- |
| `idle` | 尚未首答（可能在 `forming` 組中等開始）。可帶 `seen_solution` 旗標。 | 旗標持久 |
| `predicting` | 已看到題目，尚未提交 | 否（斷線重連回到同一題） |
| `locked` | 首答已鎖，等揭曉或全組關閉 | 是 |
| `observing` | 這輪先看，不提交 | 是：寫入本人存檔的 `pending`（同 SPEC-EXP-SYNC §3.1），重連或重啟後仍是觀摩，不會退回 `predicting` |
| `evidence` | 首答已結算，挑證據 | 是 |
| `variant` | 需要通過一題實質變式 | 是 |
| `retry_later` | 變式未通過，本島暫停 | 是 |
| `done` | 完成，`encounter_id` 進 `Player.done` | 是（沿用 `done`） |

`EXP_STATE.private` 依 SPEC-PROTO 草案為 `{lab_id, attempt_id, stage, item, locked, result, guide}`。P0 另需 `assist: ["hint"|"seen_solution"|"evidence_shown"]` 與 `variant_left: int`，`guide` 在 P0 恆為 null。

`assist` 是本人畫面與計分用的狀態；寫入學習事件時依 [SPEC-EVENT](learning-events.md) 的 `assistance` 列舉對應：`hint` → `hint`；`seen_solution` 來自本趟揭曉 → `reveal`，來自更早趟次 → 不寫入，由讀取端的 `seen_before` 判定；`evidence_shown` 只記在該次證據事件的 `assistance`（→ `answer`），不回頭改首答的 `predicted.assistance`。

### 2.2 轉移表

守衛條件不成立時回括號內的錯誤碼，狀態不變。收件人：**本人** = `RESULT` 或 `to_user`；**組員** = 同組其他人的 `EXP_LAB`；**全島** = `ALL`。「—」表示不變。

| # | 狀態 × 事件 | 新狀態 | 守衛（錯誤碼） | 燈火／體力／`done`／獎章／錯題 | 收件人 |
| --- | --- | --- | --- | --- | --- |
| P01 | `idle` × `EXP_INTERACT {path: solo_lab}` | `predicting` | 距離 ≤ `REACH` 3.5（`TOO_FAR`）、區域已解鎖（`LOCKED`）、不在其他遭遇或互問（`BUSY`）、未完成（`ALREADY_SUBMITTED`） | — | 本人 `RESULT {lab, private}`；全島 `EXP_SCENE.labs` |
| P02 | `idle` × `EXP_INTERACT {path: group_lab}` 或 `EXP_LAB join` | `idle`（成為組員） | 同 P01；距離用 `RALLY_REACH` 6.5（`coop.py:22`）；組在 `forming` 且未滿 `lab_group_max` 4 人（`BUSY`） | — | 本人；組員；全島 `EXP_SCENE` |
| P03 | `idle`（組員）× 組 `start` | `predicting` | §3 L04 | — | 本人 `EXP_STATE.private`（題目）；組員 |
| P04 | `predicting` × `predict {choice_id, level, use_charm?}` | `locked` | `choice_id` 屬本題、`level` 1–3（`INVALID_MESSAGE`）；`use_charm` 時護符 ≥ 1（`INVALID_MESSAGE`）；未有首答（`ALREADY_SUBMITTED`） | **全部不變**。`use_charm` 時護符先預扣 1，結算時未用到就退回 | 本人 `RESULT {private.locked}`；組員只見 `status: locked` |
| P05 | `predicting` × `observe` | `observing` | 多人組（≥ 2 人；單人回 `WRONG_STEP`） | — | 本人；組員 `status: observing` |
| P06 | `predicting` × 預測窗口到期（伺服器轉移） | `observing` | 僅多人組（≥ 2 人） | **不判錯、不扣體力、不記錯題** | 本人；組員 |
| P07 | `predicting` × `leave` | `idle` | — | — | 本人；組員 |
| P08 | `predicting` × 斷線 | `predicting`（組員、離線） | — | 窗口照走；到期轉 `observing` | 組員 `online: false` |
| P09 | `locked` × `leave`、加入關主集合、寬限期滿離島 | `locked`（離組，掛在 `lab.departed`） | — | **不撤銷**，等該組揭曉或關閉才結算；或本人回到村民自己提前揭曉（P24、P30） | 組員 |
| P10 | `locked` × 斷線 | `locked`（組員、離線） | — | 若是控制者，控制立即釋出（§3.3） | 組員 |
| P11 | `locked` × 該組揭曉或關閉 | `evidence` | 本題尚未結算（重送不再結算，見 SPEC-EXP-SYNC） | 依 §2.3 一次結算 | 本人 `EXP_STATE`（含 `private.result`）；全島一則 `EXP_SHARED` |
| P12 | `locked` × 結算後體力 = 0 | `evidence` | — | 照 P11，再呼叫 `_knock_out`（`game.py:924`）：釋放目前遭遇、回區域入口、體力回滿、離組 | 本人；全島 `EXP_PLAYERS` 位置 |
| P13 | `observing` × 該組揭曉 | `idle` + `seen_solution` | — | 無獎懲 | 本人；組員 |
| P14 | `observing` × 該組未揭曉就關閉 | `idle` | — | 無獎懲，不加 `seen_solution`（沒看到正午） | 本人 |
| P15 | `evidence` × `evidence {item_id, choice_ids}` 判 `ok`，首答 `ok` | `done` | 次數 ≤ `lab_evidence_tries` 或已展示 | `done` +1、提示卷 +1（沿用村民獎勵，`game.py:892-896`）。首答獨立且是本題第一次作答時 `points_first_ok` +1 | 本人；本人 `EXP_ENCOUNTER_UPDATE {completed}` |
| P16 | `evidence` × `evidence` 判 `ok`，首答 `wrong`／`partial` | `variant` | 同上 | — | 本人（帶第一題變式） |
| P17 | `evidence` × `evidence` 判 `partial`／`wrong`，未達次數 | `evidence` | — | — ；回饋一句**提示比較方法**的台詞（§2.4，PM Q2） | 本人 |
| P18 | `evidence` × 第 `lab_evidence_tries` 次仍未判 `ok` | `evidence`（示範模式） | — | 展示正確配對、順序與理由，玩家**依示範點選完成**（PM Q2）；`assist` 加 `evidence_shown`（受助）；不影響 `points_first_ok` | 本人 |
| P18a | `evidence`（示範模式）× 依示範送出 `evidence` 判 `ok` | 依首答走 P15 或 P16 | 只接受示範的配對（`INVALID_MESSAGE`） | P15 時**不給** `points_first_ok` | 本人 |
| P19 | `variant` × `transfer {item_id, choice_ids}` 判 `ok` | `done` | `item_id` 為本人目前變式（`INVALID_MESSAGE`） | `done` +1、提示卷 +1。**不給**燈火、`points_first_ok`；不修錯題、不改 D1／D7 | 本人 |
| P20 | `variant` × `transfer` 判 `wrong` | `retry_later` | 同上 | 燈火、體力不變；顯示更正與出處；`variant_left` −1 | 本人 |
| P21 | `retry_later` × `EXP_INTERACT`（任一 path） | `variant`（換下一題未見過的變式） | `variant_left` > 0 | — | 本人 |
| P22 | `retry_later` × `EXP_INTERACT`，`variant_left` = 0 | `retry_later` | — | — ；畫面「換一座島再試」 | 本人 |
| P23 | `evidence`、`variant` × `EXP_INTERACT`（任一 path） | 不變，開單人續做實例（`phase: revealed`） | 距離、解鎖同 P01 | — | 本人 |
| P24 | `locked`（已離組、原組未揭曉）× `EXP_INTERACT` | `locked` + 個人續做實例（`path: solo_lab`、`phase: operate`、`continues: attempt_id`，本人是 `holder`） | 距離、解鎖同 P01 | — ；畫面「原組還沒揭曉，你可以自己轉到正午看結果」（§5.5） | 本人 |
| P30 | `locked`（個人續做實例）× `move` 到正午 | `evidence` | 同 L09 | **個人提前揭曉**：本人的燈火、體力、錯題、日誌立即結算，只送本人；本人對**全島燈火、區域燈火與開門**的貢獻暫存，在**收尾點**推送（§2.5）。原組之後結算時以 `attempt_id` 跳過本人。若體力歸零，`_knock_out` 的位置跳回在本人**離開續做實例時**執行，不會在別的任務中途發生；期間本人可繼續證據與變式，但不能進其他遭遇 | 本人 |
| P31 | 個人續做實例 × 收尾點（§2.5） | 不變 | 本人尚未收尾 | 推送暫存的全島貢獻（一則 `EXP_SHARED`）；原組仍可預測時依 §2.5 發布閘門延到預測關閉，本人行動不延後。若體力歸零且本人正離開實例，同一筆交易執行 `_knock_out`：回入口、體力回滿 | 本人；全島 |
| P25 | `idle` × 文字入口 `EXP_ANSWER`（`talk`） | `ok` → `done`；`wrong`／`partial` → `variant` | 沿用 `_on_exp_answer`（`game.py:479`） | 沿用 §5 立即結算（`_apply`，`game.py:778`）。這就是首答 | 沿用 |
| P26 | 非 `idle` × 文字入口 `EXP_ANSWER` | 不變 | `ALREADY_SUBMITTED` | — | 本人 |
| P27 | `predicting` × `EXP_USE_ITEM {item: hint}` | `predicting` | 本題未用過（`WRONG_STEP`，同 `game.py:562-566`） | 提示卷 −1；`assist` 加 `hint`；顯示活動的 `hint_pre`，不顯示重點原 `hint` | 本人 |
| P28 | `evidence`、`variant`、`retry_later` × `leave`、斷線、離島 | 不變（存檔） | — | — | 本人 |
| P29 | 任何非 `done` × 換島 | `idle`（清 `pending`） | — | 已結算紀錄保留 | — |

### 2.3 結算（揭曉或全組關閉時，每個已鎖首答一次）

| 項目 | 規則 |
| --- | --- |
| 判定 | `rubric.predict.answer` 與 `choice_id` 相同為 `ok`，否則 `wrong`。P0 預測**沒有** `partial`（SPEC-PACK §1.2）。 |
| 燈火 | `lights_delta(level, verdict)`（`game.py:68`）。`assist` 含 `hint` 或 `seen_solution` 時上限 `HINT_CAP` = 2（`game.py:35`）。 |
| 體力 | 答錯扣 `HP_LOSS[level]`（`game.py:33`）。 |
| 護符 | 鎖定時已預扣。答錯時抵銷本題燈火與體力扣減；答對則退回。 |
| 錯題 | 答錯且 `level` ≥ 2 時 `add_mistake`（`game.py:95`）。 |
| 區域燈火與開門 | 經 `_award`（`game.py:826`）計入村民所在區域。 |
| 全島燈火 | 同一次揭曉的所有結算合計後只推**一則** `EXP_SHARED`（現行 `_shared_add` 每次 `_award` 各推一則，`game.py:848`，需改為批次）。 |
| `done` | 結算**不**給 `done`。`done` 在 P15、P19 才給。 |
| 日誌、校準 | 一筆首答日誌與 `visit` 校準。欄位與動詞見 [SPEC-EVENT](learning-events.md)。 |
| 冪等 | 每個 `attempt_id` 只結算一次；離組或離島者的結算方式見 SPEC-EXP-SYNC「延後結算」。 |
| 個人提前揭曉（P30、P31） | 個人部分立即結算；對全島的貢獻掛在原組的 `departed_shared`，在收尾點推送（§2.5）。原組若在收尾點之前揭曉或關閉，就併入那一則 `EXP_SHARED`；原組若已不存在，在 P30 的同一筆交易推送。 |

### 2.4 規則補充

- **觀摩**　多人組（2–4 人）都可選「這輪先看」。觀摩者可以轉太陽、看揭曉，但沒有燈火、體力、`done`、錯題。看過揭曉後再做同題（P13 → P01）記為受助：燈火上限 2，不給 `points_first_ok`（PM Q1）。只加入但沒看過解法的人（例如組在揭曉前關閉，P14）**不**列受助。
- **退出保留首答**　鎖定後退出、斷線或去打關主，首答都保留，等原組揭曉或關閉時結算一次（P09、P11）。退出者在原組揭曉前回到村民，可開**個人續做實例**自己轉到正午（P24、P30），不必等其他人；首答仍是原本鎖定的那一筆，不能改答。
- **證據可重試**（PM Q2）　挑錯不扣燈火與體力。第 1 次錯：提示比較方法。第 2 次錯：展示理由，玩家依示範完成，標記受助（P18、P18a）。每次回一句台詞：配對混了兩個變因回 `ev_confounded`（「兩次量的是同一根桿子嗎？」），兩次太陽一樣高回 `ev_same_angle`，配對對但順序錯回 `ev_sequence`（判 `partial`，保留已選對的配對）。`lab_evidence_tries` 次後直接展示，避免卡關。
- **變式**　需要變式的條件是首答 `wrong`，或文字入口 `wrong`／`partial`。變式不結算燈火與體力。失敗進 `retry_later`；同島可再試**另一題未見過的變式**，同島每人每委託最多 `lab_variant_max_per_island` 2 道（PM Q2）。用完可回探索，**不鎖主線**：`retry_later` 不影響開門與關主門檻。
- **體力歸零**　只可能在結算時發生（鎖定與操作都不扣）。若本人當下在關主戰或其他遭遇，`_knock_out` 經 `_release` 一併處理（關主戰走 `_coop_detach`）。
- **文字與操作共用首答**　兩條入口寫同一個首答鎖。先走文字就不能再預測（P26 的反向：`predict` 回 `ALREADY_SUBMITTED`）；先預測就不能再走文字。文字入口答對直接 `done`，不要求證據；原有的再講一次與反問（`p.talk`）照舊。
- **單人也是先操作再揭曉**　單人沒有預測窗口。鎖定後自己就是控制者，轉到正午才揭曉並結算。
- **探針與 `retry_later`**（技術主管補，W2）：「走到 `retry_later`」指同島已無可用變式（`variant_left = 0`）而停在 `retry_later`；仍有變式時依 P21 接下一題變式，不提供探針。
- **探針的文字版入口**（技術主管補，W2）：走文字入口的人，回饋卡的「換個情境試試」送 `EXP_INTERACT {encounter_id, path: "solo_lab"}`；Server 開單人實例，本人 `stage` 直接為原本的 `done`／`retry_later`（不建新 `attempt_id`、不進 `predicting`），`private.probe` 帶探針；以 `EXP_LAB predict {choice_id, level}` 作答（不得帶 `use_charm`），離開實例即 `probe_outcome: skipped`。與操作版共用「每人每島每重點一次」。
- **探針**（PM Q4）　本人在這座島第一次對此重點走到 `done` 或 `retry_later` 時，在**原回饋卡**提供一次可選的「換個情境試試」（SPEC-PACK §1.10），可直接回島。文字版與操作版兩組用同一題、無提示、不計分、不占修正變式次數；略過不算錯，另報作答率。
- **台詞**　每個回饋事件至多一句範本台詞（`template_id`，SPEC-PACK §1.2），放在既有結果卡的回饋區。可略過（點擊或 `Esc`），略過不送任何訊息。揭曉前只能用 `after_reveal_only: false` 的範本。

### 2.5 離組續做的收尾（PM 第三輪）

原組可能長期掛機，個人提前揭曉（P30）的暫存項目不能一直懸著。**收尾點**取下列最早者，到了就一次處理完，之後與原組再無關聯。收尾點只決定**本人**何時恢復正常遊玩；必要的共享變化何時發布，另受下方「發布閘門」限制（PM 第三輪決策）。

| 收尾點 | 觸發 |
| --- | --- |
| ① 原組揭曉或關閉 | L15、L16。暫存貢獻併入原組那一則 `EXP_SHARED` |
| ② 本人離開續做實例 | 完成證據或變式後離開、按離開、走遠、去打關主、體力歸零後離開。**位置跳回只在這裡發生** |
| ③ 本人離島 | 主動離開、斷線寬限期滿（`remove_player`）。體力歸零時，存檔直接寫成回到入口、體力回滿 |
| ④ 掛機上限 | P30 後 `lab_departed_hold_s` 120 秒，本人仍停在實例內：只推送暫存的全島貢獻，**不**跳回位置（位置仍等 ②） |

| 暫存項目 | 收尾時的處理 | 本人提示 |
| --- | --- | --- |
| 全島燈火、區域燈火、開門 | 推送一則 `EXP_SHARED`；若因此達到門檻，照常觸發 `boss_ready` | 結果卡：「你的燈火已記下，隊友還能預測時，島上進度會稍後更新。」收尾後不再提示 |
| 體力歸零 | ② 或 ③ 時執行 `_knock_out`：回區域入口、體力回滿。實例內不能進其他遭遇（P30），所以**不會在下一個任務中途被送回** | 結果卡：「體力耗盡：離開這位村民時會回到區域入口並回滿體力。」離開按鈕改為「回到入口」 |
| 原組結算 | 原組之後揭曉或關閉時以 `attempt_id` 跳過本人，不重算、不再推送 | 無 |

**發布閘門：以原組是否還能作答為界**（PM 第三輪決策）

P30 **可能早於**原組預測關閉：甲第 3 秒鎖定、第 4 秒離組，P24 讓他第 8 秒就能自己看正午，這時其他人可能還在讀題。所以下列閘門必要，AC-LAB-37 以測試證明這個時序確實會發生。

| 原組狀態 | 本人（離組者） | 必要的共享變化（全島燈火、區域燈火、開門） | 本人位置對原組成員 |
| --- | --- | --- | --- |
| **仍可預測**：原組在 `predict`，且至少一位組員是 `predicting`（含離線、仍在窗口內者） | **不延後**：可立即離開、回入口、回滿體力、接新任務 | **暫緩**：留在 `departed_shared`，任何人都看不到，重連快照也不含 | 對原組**所有**仍在組內的成員（含觀摩者），本人的位置**凍結**在離組當下（`EXP_PLAYERS` 不送新位置，重連快照也用凍結值）；組外的人照常看到 |
| **已不能預測**：原組離開 `predict`（全員表態提前結束、30 秒窗口到期、或組關閉） | 同上 | 在預測關閉的那一刻，以及之後的收尾點，照常發布 | 預測關閉時補送目前位置，之後照常 |

- 優先沿用既有截止點：全組共用的 30 秒窗口，全員表態就提前解除。不新增計時器，暫緩最長 30 秒。
- 只延後資訊，不延後玩家行動。
- 發布時只顯示**全島合計、門的狀態與正常位置**。不新增具名得分、對錯標記或通知。選項、信心、提示與判定始終只送本人。
- **觀摩者的線索**：原組的觀摩者（含逾時轉觀摩）若在預測關閉後收到本組任何成員（含離組者）造成的共享變化（燈火、開門，或離組者回到入口的位置），在該題的 `assist` 加 `peer`。之後重做同題時不列為獨立首答（同 P13 的 `seen_solution`）。

**預測關閉後的間接推知（PM 第三輪接受）**　預測關閉後，原組成員可能從燈火增加或位置跳回，推知離組者答對或答錯。PM 接受這種必要場景變化造成的間接推知。原組**仍可預測**時不接受，因為朋友可能事先說過自己把旗放在哪裡，燈火一變就等於提示答案，所以由上面的閘門擋住。

**重連**

- 收尾前斷線、寬限內回來：回到續做實例，`stage` 與暫存項目不變，提示再顯示一次；仍依 ② 收尾。
- 寬限期滿：依 ③ 收尾，暫存貢獻在 `remove_player` 的同一筆交易推送。
- 重啟：P30 已 commit 的個人結算原樣保留。暫存的全島貢獻尚未推送，在本人存檔的 `pending.shared_hold` 中，登島時依 SPEC-EXP-SYNC §3.2 套用一次（以 `effect_id` 去重），不另提示。

## 3. 小組狀態機（`lab.phase`）

### 3.1 結構與公開投影

Server 內部：`lab = {lab_id, encounter_id, path, phase, members, controls, created_at, predict_deadline, operate_since, departed}`，`controls = {sun: {holder, value_id, rev, idle_since}}`。`departed` 是已離組但首答未結算的人。

推送給組員的 `EXP_LAB.lab` 只帶下列欄位（白名單，SPEC-EXP-SYNC 為準）：

| 欄位 | 內容 | 限制 |
| --- | --- | --- |
| `lab_id, encounter_id, path, phase` | — | — |
| `members[]` | `{user, status, online}`，`status ∈ joined / predicting / locked / observing / working`（前四個同 SPEC-EXP-SYNC §7） | **不得**帶 `choice_id`、`level`、`use_charm`、判定、`stage`、燈火、`assist`。揭曉後一律 `working`，避免由「在做變式」反推答錯。 |
| `controls.sun` | `{holder, value_id, rev, idle_ms, idle_limit_ms, noon_any}`（`idle_limit_ms` = `lab_control_idle_s` × 1000，技術主管補，W2：讓 Client 不必寫死門檻） | `idle_since` 只留 Server。快照帶 `idle_ms`，Client 自行倒數「可接手」（SPEC-EXP-SYNC §8，閒置不設計時器）。`noon_any` 由截止時間計時器在跨過門檻時推送 |
| `predict_left_s` | 預測窗口剩餘秒數 | 只在多人（2–4 人）`predict` |
| `start` | `{initiator, open_in_ms}`：目前發起人，與距離任一組員可開始的毫秒數（0 = 已開放；`null` = 只有 1 人） | 只在 `forming`。Client 依快照倒數並顯示「甲可以開始；12 秒後大家都能開始」，不另推送 |
| `shadows[]` | 目前角度下各桿 `{pole_id, length}` | `predict` 只有 `std` 的早晨影子；高桿揭曉後才出現 |
| `observations[]` | `{obs_id, length}`，如 `std@a30` | 只在 `revealed`，供挑證據 |
| `chat` | `[{user, text}]`，島上最近 `CHAT_KEEP` 30 則 | 只在進入 `revealed` 或 `closed` 的那一則（§3.5） |

### 3.2 轉移表

| # | `phase` × 事件 | 新 `phase` | 守衛（錯誤碼） | 收件人 |
| --- | --- | --- | --- | --- |
| L01 | （無）× `EXP_INTERACT {path: group_lab}` | `forming` | 該遭遇沒有 `forming / predict / operate` 的組；否則轉 L02 自動加入 | 本人；全島 `EXP_SCENE` |
| L02 | `forming` × `join` 或 `EXP_INTERACT group_lab` | `forming` | 未滿 `lab_group_max` 4 人（`BUSY`）；個人守衛見 P02 | 本人；組員；全島 |
| L03 | `predict / operate / revealed` × `join` | — | `BUSY`（名單已凍結）；Client 提示「自己試」 | 本人 |
| L04 | `forming` × `start`（**發起人**，PM 第二輪） | `predict` | 是目前的發起人，或已過開放時刻 `start_open_at` 且本人在線（否則 `NOT_YOUR_TURN`）。`start_open_at` = 第二位組員加入、可以開始的時刻 + `lab_start_open_s` 15 秒（PM 第三輪同意）；人數回到 1 人時清除，再有人加入時重新起算。到時**不自動開局**，由在線組員主動按開始。多人同時 `start` 時先被處理的成功、名單**只凍結一次**，其餘回 `WRONG_STEP`（組已在 `predict`，Client 以已收到的 `EXP_LAB` 為準）。凍結名單與題目；2–4 人時全組共用一個 `predict_deadline = now + lab_predict_window_s`，全員表態即提前結束；開始時只有 1 人則照單人規則（無窗口、無 `observe`）。名單凍結後到的人可「自己試」 | 組員；全島 `EXP_SCENE`（`joinable: false`） |
| L05 | `forming` × 組員 `leave` 或斷線 | `forming`；沒人時 `closed` | 發起人離開或斷線時，依**加入順序**遞補發起人 | 組員；全島 |
| L06 | `predict` × `predict`／`observe`／窗口到期／組員離組 | 見右 | 全部組員都是 `locked` 或 `observing` 時：至少一人 `locked` → `operate`；沒有人 `locked` → `closed`（不結算任何人，`departed` 除外） | 組員 |
| L07 | `predict` × 組員斷線 | `predict` | 窗口照走 | 組員 |
| L08 | `operate` 進入 | `operate` | `holder` = 最早鎖定且在線的組員；沒有就最早在線的組員；都不在線為 null。`value_id` = 早晨角度，`rev` = 0，`operate_since = now` | 組員 |
| L09 | `operate` × `move {control_id: sun, value_id, rev}` | `operate`；`value_id` 是正午 → `revealed` | 是 `holder`（`NOT_YOUR_TURN`），`noon_any` 且 `value_id` 是正午時任一組員皆可；`rev` 相符（`STALE_REVISION {control_id, rev}`）；`value_id` 在 `path` 內（`INVALID_MESSAGE`）。成功 `rev` +1、`idle_since = now` | 本人；組員 |
| L10 | `operate` × `yield` | `operate` | 是 `holder`（`NOT_YOUR_TURN`）。`holder = null`、`rev` +1 | 本人；組員 |
| L11 | `operate` × `take {control_id, rev}` | `operate` | `holder` 為 null、離線，或閒置 ≥ `lab_control_idle_s`（否則 `BUSY`）；`rev` 相符（`STALE_REVISION`）。`holder = 本人`、`rev` +1 | 本人；組員 |
| L12 | `operate` × `holder` 斷線或離組 | `operate` | 立即 `holder = null`、`rev` +1（不等 15 秒） | 組員 |
| L13 | `operate` × 閒置達 `lab_control_idle_s` | `operate` | 不推送；Client 依快照的 `idle_ms` 倒數後亮「接手」，`take` 時 Server 再驗 | — |
| L14 | `operate` × `now − operate_since ≥ lab_noon_any_s` | `operate` | `noon_any = true` | 組員 |
| L15 | `operate` × 最後一位組員離組（含寬限期滿） | `closed` | 對所有 `locked`（含 `departed`）結算；仍在線的名單成員收到的 `EXP_LAB` 附 `chat`（§3.5） | 有在線者各自本人；全島 `EXP_SHARED` |
| L16 | `revealed` 進入 | `revealed` | 結算全部 `locked`（含 `departed`）；`holder = null`；送 `observations`；`EXP_LAB` 附最近 `CHAT_KEEP` 則聊天（§3.5） | 組員；本人各自 `EXP_STATE`；全島一則 `EXP_SHARED` |
| L17 | `revealed` × `evidence`／`transfer` | `revealed` | 個人轉移見 §2 | 本人 |
| L18 | `revealed` × `move / take / yield` | — | `WRONG_STEP` | 本人 |
| L19 | `revealed` × 最後一位組員離開實例 | `closed` | — | 全島 `EXP_SCENE` |
| L20 | `closed` × 任何 `EXP_LAB` | — | `WRONG_STEP` | 本人 |

單人實例走同一張表：建立即 `predict`（無窗口、無 `observe`），鎖定後 L06 → `operate`，自己是 `holder`。`move` 沿用 `rev` 檢查，雙擊或網路重送不會跳過正午。

### 3.3 控制權

- 只有 `sun` 一個控制，只在 `operate` 計時。`predict` 階段太陽不動，任何人都不能 `move`（`WRONG_STEP`），以免未提交者看到其他角度的影子。
- 讓出（`yield`）、斷線、離組都**立即**釋出。在線且未讓出的控制者閒置 15 秒後，其他組員才能接手。
- 接手與移動都要帶目前的 `rev`。多人（2 或 3 人）同時接手，先被 Server 接受者成功，後者收到 `STALE_REVISION` 並附最新快照。舊控制者用舊 `rev` 移動也回 `STALE_REVISION`；用新 `rev` 但已不是控制者回 `NOT_YOUR_TURN`。
- 同帳號被踢分兩種，依 SPEC-EXP-SYNC §6.2 處理：
  - **以 WebSocket 重新登入**（`main.py:273-286`）：新連線立即接上，視同重連，控制者仍是同一使用者，閒置規則照舊。
  - **以 REST `/auth/login` 踢掉舊連線**（`main.py:314-322`、`:568-570`）：舊連線被移除，而 `on_disconnected` 因 `kicked` 提早返回，遊戲不會收到離線通知。此時**視同斷線**：立即釋出控制、啟動寬限計時，直到新的 WebSocket 連上為止。現行程式缺這一步，實作時要補（AC-SYNC 斷線案例涵蓋）。

### 3.4 揭曉與一次結算

- **揭曉時機**　`operate` 中，控制者（或 `noon_any` 時任一組員）把 `sun` 轉到該題的正午角度 ID（範例為 `a60`）。
- **全組關閉時的結算**　`predict` 中無人鎖定就關閉，沒有結算。`operate` 中最後一位組員離組也關閉，對全部已鎖首答照 §2.3 結算，結果只送本人。
- 一次揭曉的所有寫入在同一筆交易（ADR 0001）。交易失敗回 `STORAGE_RETRY`，記憶體不變。

### 3.5 揭曉前的隔離

| 管道 | 規則 |
| --- | --- |
| 聊天 | 依 SPEC-EXP-SYNC §7.5：實例在 `predict / operate`（含單人）時，**任何人**的 `EXP_CHAT` 都不送給仍在組內的成員；成員自己送的聊天只廣播給組外的人，組內同伴收不到。揭曉或關組時，那則 `EXP_LAB` 的 `chat` 附島上最近 `CHAT_KEEP` 30 則（`game.py:46`），不逐則補送；重連快照的 `EXP_WORLD.chat` 同樣過濾為空陣列。Client 照舊收起聊天室（`explore.js:1584`）。互問邀請回 `BUSY`。 |
| 燈火與開門 | 結算延後，揭曉前沒有任何 `EXP_SHARED`、`zone_lights`、`boss_ready` 因本組**組員**改變。唯一例外是離組者的個人提前揭曉，依 §2.5 發布閘門：原組仍可預測時一律暫緩。 |
| 組員投影 | 只用 §3.1 白名單。 |
| 已知、可接受的揭曉後推論（PM Q8） | 揭曉時 `EXP_SHARED.total` 的增量是全組正增量之和；兩人組時對方可由自己的增量推回，3–4 人時只能推知合計。體力歸零者的位置跳回入口。比照關主 `alive`，列為已接受的有限推知。**揭曉前**不得從燈火、就緒、重連或重播推回答案；**揭曉後**也不公開個人信心、選項與判定。個人提前揭曉（P30）的共享變化與位置，在原組仍有人能預測時一律暫緩（§2.5 發布閘門）。預測關閉後依收尾點發布，PM 接受由此間接推知離組者的對錯；選項、信心、判定始終只送本人。 |

### 3.6 占用規則與 `busy`

現行 `busy` 是「遭遇 → 單一使用者」（`game.py:201`），`_interact` 遇到他人占用回 `BUSY`（`game.py:440-441`），由 `EXP_WORLD.busy` 與 `EXP_ENCOUNTER_UPDATE {busy_by}` 公開。P0 在擴充房改成下列規則：

| 項目 | 規則 |
| --- | --- |
| 同一村民 | 可同時有多個單人實例（每人至多一個）與**至多一個** `forming / predict / operate` 小組。`revealed` 的組不占名額，後到者可另開新組。 |
| `busy` | 有活動的村民**不寫入** `busy`，也不送 `EXP_ENCOUNTER_UPDATE {busy_by}`；文字入口也不占用。其他遭遇的 `busy` 照舊。 |
| 公開占用 | 改由 `EXP_WORLD.labs` 與 `EXP_SCENE.labs` 的 `{lab_id, encounter_id, path, members: [user], joinable}` 表示。Client 據此標「某某 實驗中」與「可加入」。不含題目、階段細節或答案。 |
| 一人一處 | 同一人同時只在一個實例、遭遇或互問中（沿用 `p.current`）。實例中不能移動（沿用 `game.py:392`）。 |

### 3.7 關主邀請

擴充房所有未到場者沿用同一截止時間，以下列出實驗成員的操作。現行集合要等所有在線者（`coop.py:61`、`:108`）。

| 時間 | 實驗成員的選項與結果 |
| --- | --- |
| 收到 `EXP_RALLY` | 卡片「加入（離開實驗）」與「先不參戰」。按「先不參戰」送 `EXP_RALLY_SKIP {encounter_id}`，立即列入 `excused`、從 `need` 排除（SPEC-EXP-SYNC §9.3）。揭曉後閱讀或查證中也可略過，不中斷作答。 |
| `boss_invite_timeout_s` 30 秒未回應 | 從本次首次集合公告起算，到期列入 `excused`。T−1 秒仍列在 `need`。 |
| 開戰前 | 被排除者隨時可離組、走過去加入。排除只對這一次集合有效。 |
| 加入 | 先 `leave`（依階段走 P07、P09 或 P28），已鎖首答保留並在原組結算。 |
| 關主回合中 | 不逐人廣播燈火增量，取消 `battle.last`（SPEC-EXP-SYNC）。 |

## 4. 計時與可調參數

時間以注入時鐘判定。伺服器端轉移（窗口到期、閒置、正午按鈕、關閉）需要探險房也有定時呼叫，現行只有海上砲戰有 `_ticker`（`main.py:240-256`），見 ADR 0001 階段 1。

| 設定鍵 | 預設 | 依據 |
| --- | --- | --- |
| `lab_predict_window_s` | 30 | PM A3、第二輪。從多人組（2–4 人）`start` 起算，全組共用一次，全員表態即提前結束；單人不限時 |
| `lab_control_idle_s` | 15 | PM A3。只在 `operate` 計時 |
| `lab_start_open_s` | 15 | PM 第三輪。第二位組員加入後多久，任一在線組員都可開始；不自動開局 |
| `lab_departed_hold_s` | 120 | PM 第三輪。個人提前揭曉後，暫存的全島貢獻最長保留秒數（§2.5 收尾點 ④） |
| `boss_invite_timeout_s` | 30 | PM A3 |
| `lab_reconnect_grace_s` | 60 | 沿用 `Settings.grace_sec`（`backend/config.py:13`），由 `main.py:258-269` 計時；不另設值 |
| `lab_noon_any_s` | 45 | **新增（情境 b）**。從 `operate` 起算。轉完 `path` 最多 3 步；45 = 閒置 15 秒的 3 倍，控制者正常操作不會碰到 |
| `lab_group_max` | 4 | PM 第二輪修訂 A1。驗收以 1、2、3、4 人參數化（§5.6），不能只改此值 |
| `lab_evidence_tries` | 2 | PM Q2。第 1 次錯提示比較方法，第 2 次錯展示理由並依示範完成；不影響燈火 |
| `lab_variant_max_per_island` | 2 | PM Q2。同島每人每委託最多 2 道不同的修正變式；用完可回探索，不鎖主線 |
| 互動距離 | 3.5／6.5 | 沿用 `REACH`（`game.py:36`）、`RALLY_REACH`（`coop.py:22`） |

驗收一律用 T−1／T 參數化，不寫死秒數。

## 5. 多人情境推演（1–4 人）

§5.1、§5.2 共同設定：甲、乙在同島，丙在別區。村民 `z2-villager-1`（`solar-altitude / p2`），範例教材見 SPEC-PACK §1.2。開始時甲、乙各燈火 5、體力 10、無護符，全島燈火 40。訊息只列名稱與關鍵欄位；`RESULT` 一律回給送出者。

### 5.1 情境 (a)：甲已放旗，乙還在閱讀，甲斷線，乙想繼續

**結論**

- 乙不必等。預測階段沒有共用控制可接；乙照常作答。乙鎖定後全員表態，組進 `operate`，因為甲離線，控制直接給乙（L08）。若甲是在 `operate` 中當控制者時斷線，控制立即釋出，乙馬上可接手（L12），不必等 15 秒。
- 乙在作答前、作答後到揭曉前，都看不到甲的選項、信心或結果。甲的結果到揭曉才產生，而且只送甲本人。
- 甲回來不用重答、不會重扣。首答鎖持久，結算以 `attempt_id` 冪等。

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 0 | 按 Enter 選「一起試」，等人 | 看到村民頭上「可加入」 | `RESULT {lab: {lab_id: L1, phase: forming, members: [甲 joined]}}` | `EXP_SCENE {labs: [{L1, z2-villager-1, group_lab, [甲], joinable: true}]}` | L1 `forming` |
| 3 | 成員列出現乙 | 加入 | `EXP_LAB {members: [甲, 乙 joined]}` | `RESULT {lab}` | L1 名單 2 人 |
| 5 | 甲按開始；題目卡：三面旗、信心 1–3、「這輪先看」、倒數 30 | 同一張題目卡與倒數 | `RESULT {lab: {phase: predict, predict_left_s: 30}}`、`EXP_STATE {private: {stage: predicting, item}}` | `EXP_LAB {phase: predict, predict_left_s: 30}`、`EXP_STATE {private: {stage: predicting, item}}` | `predict_deadline = 35`；名單凍結；甲乙不再收到任何 `EXP_CHAT` |
| 12 | 放旗「晨線內」、信心 2。顯示「🚩 已放旗，等乙」；可在早晨影子上做練習記號 | 成員列「甲 🚩 已放旗」，倒數 23 | `RESULT {private: {stage: locked, locked: {choice_id: inside, level: 2, use_charm: false}}}` | `EXP_LAB {members: [甲 locked, 乙 predicting], predict_left_s: 23}`（**無** `choice_id`、`level`） | 甲首答鎖寫入存檔；燈火、體力不變 |
| 15 | （斷線） | 成員列「甲 🚩 已放旗・離線」 | — | `EXP_PLAYER_LEFT {user: 甲}`（現行 `game.py:276-277`）、`EXP_LAB {members: [甲 locked online:false]}` | 甲在 `disconnected`；寬限到 75；仍是組員 |
| 24 | — | 放旗「晨線外」、信心 1。畫面變成太陽盤，「你在操作太陽」 | — | `RESULT {lab: {phase: operate, controls: {sun: {holder: 乙, value_id: a30, rev: 0, idle_ms: 0, noon_any: false}}}, private: {stage: locked}}` | 全員表態且有人鎖定 → `operate`；甲離線，控制給乙 |
| 27 | — | 轉到 45°，aria-live「太陽高度 45 度，標準桿影長 1.00，在晨線內」 | — | `RESULT {lab: {controls: {sun: {value_id: a45, rev: 1}}, shadows: [{std, 1.00}]}}` | `rev` 1 |
| 30 | — | 轉到正午。影子 0.58、高桿出現；結果卡「你的旗在晨線外：答錯」，一句台詞，證據卡 | — | `RESULT {lab: {phase: revealed, observations: [std@a30 1.73, std@a60 0.58, tall@a30 3.46, tall@a60 1.15]}, private: {stage: evidence, result: {verdict: wrong, lights: 0, hp_loss: 0, line: {template_id: reveal_wrong}}}}`、`EXP_STATE {lights: 5, hp: 10}`、`EXP_SHARED {total: 42}`（`EXP_LAB` 附最近聊天） | 一筆交易結算兩人：甲 `ok` +2（燈火 7、區域燈火 +2）、乙 `wrong` 信心 1（0、體力不變、不記錯題）。全島燈火 42 只推一則。丙也收到 `EXP_SHARED {total: 42}` |

**分支 (i)：甲在寬限內回來（第 40 秒）**

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 40 | 重連後直接看到結果卡「已揭曉：你的旗在晨線內，答對 +2」，接著是證據卡 | 成員列甲恢復在線（`working`） | 依 SPEC-EXP-SYNC 重連順序：`EXP_WORLD {labs, shared: {total: 42}}` → `EXP_LAB {phase: revealed, observations}` → `EXP_STATE {lights: 7, private: {stage: evidence, locked, result: {verdict: ok, lights: 2}}}` | `EXP_PLAYERS {user: 甲, joined: true}`、`EXP_LAB {members: [甲 working online:true, 乙 working]}` | 不重算。甲若以原 `action_id` 重送 `predict` → 原 `RESULT` 加 `duplicate: true`；以新 `action_id` 送 → `ALREADY_SUBMITTED` |

**分支 (ii)：甲超過寬限（第 75 秒）才回來**

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 75 | — | 成員列移除甲 | — | `EXP_PLAYER_LEFT {user: 甲}`、`EXP_LAB {members: [乙 working]}` | `remove_player`：甲存檔含燈火 7、`pending.stage = evidence`；甲離組 |
| 200 | 重新加入同一場次，走到村民按 Enter，直接是證據卡 | — | `EXP_WORLD`、`EXP_STATE {lights: 7, private: {stage: evidence}}`；`EXP_INTERACT` 回 `RESULT {lab: {phase: revealed, path: solo_lab}}`（P23） | `EXP_PLAYERS {甲 joined}` | 從存檔還原 `pending`；不重答、不重扣。換了島則 P29：清 `pending`，已結算的燈火與日誌保留 |

**分支 (iii)：揭曉晚於甲被移出**　若乙到第 80 秒才轉到正午，甲在 75 秒離島時首答仍未結算，掛在 `lab.departed`。第 80 秒揭曉時，甲的結算依 SPEC-EXP-SYNC「延後結算」寫入甲的存檔，同一筆交易，`EXP_SHARED` 仍只推一則。甲下次登入看到燈火 7、日誌一筆。

### 5.2 情境 (b)：兩人都已鎖定，沒人把太陽轉到正午

**最小處理**　三條，不新增動作：

1. 控制者閒置 `lab_control_idle_s` 後，其他組員可 `take`（L11、L13）。
2. 進入 `operate` 滿 `lab_noon_any_s` 仍未揭曉，**所有組員**都出現「直接看正午」，可直接送 `move` 到正午角度，不檢查 `holder`，仍檢查 `rev`（L09、L14）。這處理「控制者一直在動，但不轉到正午」。
3. 最後一位組員離組或寬限期滿，以關閉結算（L15）。

不做自動揭曉：任何一位想繼續的人都能自己揭曉，因此不會被另一人卡住。兩人都掛機時只占住這位村民的小組名額，其他人仍可「自己試」。

設定：甲第 5 秒鎖定、乙第 10 秒鎖定；第 10 秒進 `operate`，控制給最早鎖定的甲；正午按鈕在第 55 秒出現。

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 10 | 「你在操作太陽」 | 「甲在操作太陽」 | `EXP_LAB {phase: operate, controls: {sun: {holder: 甲, value_id: a30, rev: 0}}}` | `RESULT {lab: 同左, private: {stage: locked}}` | `operate_since = 10` |
| 12 | 轉到 45° | 盤面同步到 45° | `RESULT {lab: {controls: {sun: {value_id: a45, rev: 1}}, shadows: [{std, 1.00}]}}` | `EXP_LAB {controls: {sun: {value_id: a45, rev: 1}}, shadows}` | `idle_since = 12` |
| 26 | 不動 | 按「接手」 | — | `ERROR BUSY` | 閒置 14 秒，未達門檻 |
| 27 | 「乙可以接手了」（本機倒數） | 「接手」按鈕亮起（本機依第 12 秒快照的 `idle_ms` 倒數） | — | — | 閒置達 15 秒；Server 不推送 |

**分支 (b1)：閒置接手**

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 30 | 「乙在操作太陽」 | 「你在操作太陽」 | `EXP_LAB {controls: {sun: {holder: 乙, rev: 2, idle_ms: 0}}}` | `RESULT {lab: 同左}` | `holder` 乙，`rev` 2 |
| 31 | 甲按了方向鍵（Client 送舊 `rev` 1） | — | `ERROR STALE_REVISION {control_id: sun, rev: 2}`，Client 重新同步，不跳錯誤提示 | — | 值不變 |
| 33 | 正午揭曉，自己的結果卡 | 正午揭曉，自己的結果卡 | `EXP_LAB {phase: revealed, observations}`、`EXP_STATE {private: {stage: evidence, result}}`、`EXP_SHARED` | `RESULT {lab: {phase: revealed}, private: {result}}`、`EXP_STATE`、`EXP_SHARED` | 一次結算兩人 |

**分支 (b2)：控制者一直動，但不到正午**　甲每 5 秒在 15°、30°、45° 間來回，`idle_ms` 一直低於 15 秒，乙不能接手。

| 時間 | 甲的畫面 | 乙的畫面 | 甲收到 | 乙收到 | Server 狀態 |
| --- | --- | --- | --- | --- | --- |
| 54 | — | 沒有「直接看正午」 | — | — | 距 `operate` 44 秒 |
| 55 | 出現「直接看正午」 | 出現「直接看正午」 | `EXP_LAB {controls: {sun: {noon_any: true}}}` | 同左 | — |
| 56 | 同一時間把太陽轉到 30° | 按「直接看正午」，送 `move {sun, a60, rev: 9}` | `RESULT {lab: {controls: {sun: {value_id: a30, rev: 10}}}}` | `ERROR STALE_REVISION {control_id: sun, rev: 10}`；Client 自動以 `rev: 10` 重送一次正午 | 甲先到，`rev` 10 |
| 56 | 正午揭曉 | 正午揭曉 | `EXP_LAB {phase: revealed}` 等 | `RESULT {lab: {phase: revealed}}` 等 | 乙不是控制者，但 `noon_any` 且值為正午，接受；一次結算 |

**分支 (b3)：兩人都離開**　甲第 20 秒 `leave`（P09，掛 `departed`），乙第 25 秒斷線、85 秒寬限期滿。85 秒時最後一位組員離組，L1 `closed`，依 L15 對甲、乙的首答各結算一次；甲在線，收到 `EXP_STATE {private: {stage: evidence, result}}`；乙離線，依 SPEC-EXP-SYNC 寫入存檔。全島一則 `EXP_SHARED`。

**分支 (b4)：甲退出後想繼續，乙掛機**（PM Q5）　甲第 20 秒 `leave`，乙在線但一直不動。甲不必等乙：走回村民即開個人續做實例，自己轉到正午提前揭曉（P24、P30，§5.5）。乙仍是 L1 唯一組員，閒置不影響甲。

### 5.3 情境 (c)：三人一組、一人在外探索（PM 第二輪）

設定：甲、乙、丙在 `z2-villager-1` 組成 L1，甲是發起人；丁在第 3 區做別的村民。開始時甲、乙、丙各燈火 5，全島燈火 40。

| 時間 | 事件 | 甲 | 乙 | 丙 | 丁 | Server 狀態 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 甲按開始 | `RESULT {phase: predict, predict_left_s: 30}` | `EXP_LAB` 同左 | `EXP_LAB` 同左 | `EXP_SCENE {labs: [{L1, joinable: false}]}` | 名單凍結 3 人；`predict_deadline = 30`；三人不再收聊天 |
| 6 | 丙按「這輪先看」 | `EXP_LAB {丙 observing}` | 同左 | `RESULT {stage: observing}` | — | — |
| 10 | 甲放旗 `inside`、信心 2 | `RESULT {locked}` | `EXP_LAB {甲 locked}`（無選項） | 同乙 | — | 甲首答鎖寫入存檔 |
| 12 | 甲斷線 | — | `EXP_LAB {甲 locked online:false}` | 同乙 | `EXP_PLAYER_LEFT {甲}` | 甲寬限到 72 |
| 15 | 丁在第 3 區答對另一位村民 +2 | — | — | — | `RESULT`、`EXP_STATE {lights}` | 丁照常即時結算；`EXP_SHARED {total: 42}` 送全島（含甲乙丙）。這只是丁的增量，與 L1 無關 |
| 20 | 乙讀完放旗 `outside`、信心 1 | — | `RESULT {phase: operate, controls: {sun: {holder: 乙}}}` | `EXP_LAB {phase: operate, holder: 乙}` | — | 全員表態（甲 locked、乙 locked、丙 observing）→ 提前結束窗口；甲離線，控制給最早鎖定且在線的乙 |
| 24 | 乙轉到正午 | （離線，寫入存檔） | `RESULT {phase: revealed, private: {result: wrong}}` | `EXP_LAB {phase: revealed, observations, chat}`、`EXP_STATE {private: {stage: idle}}` | `EXP_SHARED {total: 44}` | 一筆交易結算甲（ok +2）與乙（wrong 信心 1，0）；丙無獎懲、`seen_solution`；全島只推一則 |
| 40 | 甲重連 | 第一則私人訊息即 `stage: evidence`、`verdict: ok`、燈火 7 | `EXP_LAB {甲 working online:true}` | 已離開實例則無 | `EXP_PLAYERS {甲 joined}` | 不重算；甲只恢復一次 |

要點：乙提交後立刻能操作，不等甲；丁的進度照常，收不到 L1 的任何私人欄位，第 24 秒的增量是甲乙合計；丙看過正午之後再做同題記受助（AC-LAB-08）。

### 5.4 情境 (d)：四人一組、控制者斷線、兩人同時接手（PM 第二輪）

設定：甲乙丙丁組成 L1，第 15 秒四人都已鎖定，`operate` 控制給最早鎖定的甲，`rev` 0。

| 時間 | 事件 | 甲 | 乙 | 丙 | 丁 | Server 狀態 |
| --- | --- | --- | --- | --- | --- | --- |
| 17 | 甲轉到 45° | `RESULT {rev: 1}` | `EXP_LAB {value_id: a45, rev: 1}` | 同乙 | 同乙 | — |
| 20 | 甲斷線 | — | `EXP_LAB {holder: null, rev: 2}` | 同乙 | 同乙 | L12 立即釋出 |
| 21 | 乙、丙在同一處理輪都送 `take {sun, rev: 2}` | — | 先處理者：`RESULT {holder: 乙, rev: 3}` | `ERROR STALE_REVISION {sun, rev: 3}` 附最新快照，畫面改「乙在操作太陽」 | `EXP_LAB {holder: 乙, rev: 3}` | 只有一人取得控制 |
| 25 | 乙轉到正午 | （離線，寫入存檔） | `RESULT {phase: revealed, private: {result}}` | `EXP_LAB {revealed}`、`EXP_STATE {private: {result}}` | 同丙 | 一筆交易結算四筆首答；全島一則 `EXP_SHARED`，增量為四人正增量之和 |
| 35 | 丙證據完成，離開實例 | — | — | `RESULT {stage: done}` | — | 丙先走；組仍 `revealed` |
| 50 | 丁證據第 2 次仍錯 | — | — | — | 示範模式（P18） | 只影響丁 |
| 90 | 甲寬限期滿 | — | `EXP_LAB {members: [乙, 丁]}` | — | — | 甲 `pending.stage: evidence` 存檔 |

每人各自做證據、各自得結果；先完成的人可先離開，不等其他人。

### 5.5 情境 (e)：已鎖定者退出，其他人掛機（PM Q5）

設定：甲乙丙 L1，`operate`，控制者乙。甲第 20 秒鎖定後 `leave`（P09，掛 `departed`）；乙、丙之後都不動。

| 時間 | 事件 | 甲收到 | 乙、丙收到 | Server 狀態 |
| --- | --- | --- | --- | --- |
| 20 | 甲 `leave` | `RESULT {private: {stage: locked}}`，畫面「原組還沒揭曉」 | `EXP_LAB {members: [乙, 丙]}` | `lab.departed = [甲]` |
| 30 | 甲走回村民按 Enter | `RESULT {lab: {lab_id: S1, path: solo_lab, phase: operate, continues: 甲的 attempt_id, controls: {sun: {holder: 甲}}}}` | **無**（`EXP_SCENE.labs` 多一筆 S1，只有 `members: [甲]`、`joinable: false`） | 甲的首答不變，不能改答 |
| 33 | 甲轉到正午 | `RESULT {phase: revealed, private: {stage: evidence, result}}`、`EXP_STATE {lights}`；結果卡「你的燈火已記下，隊友還能預測時，島上進度會稍後更新」 | **無**；乙、丙仍收不到任何聊天 | P30：甲個人部分結算；全島貢獻掛在 L1 `departed_shared`；L1 結算時跳過甲 |
| 45 | 甲證據完成並離開實例（收尾點 ②） | `RESULT {stage: done}` | 全島一則 `EXP_SHARED`（含甲的貢獻） | P31 |
| 50 | 甲去下一位村民 | 正常 | — | 甲已收尾，與 L1 無關 |
| 600 | 乙終於轉到正午 | — | 各自 `result`；全島一則 `EXP_SHARED`，**只**含乙、丙 | L1 揭曉，跳過甲 |

**分支 (e1)：甲體力歸零**　第 33 秒體力 0，結果卡改顯示「離開這位村民時會回到區域入口並回滿體力」。第 45 秒離開時同一筆交易回入口、體力回滿，再推 `EXP_SHARED`。第 34–44 秒甲送 `EXP_INTERACT` 到別的村民回 `BUSY`。

**分支 (e2)：甲停在實例內不動**　第 153 秒（P30 + 120 秒）推送甲的全島貢獻；甲仍在實例內，位置不變。甲之後離開時不再推送。

**分支 (e3)：甲在收尾前斷線**　寬限內回來：回到 S1、提示再顯示，仍依 ② 收尾。寬限期滿：存檔寫入（體力歸零時直接寫成入口、體力回滿），同一筆交易推送全島貢獻。

**能自己看正午 ≠ 能恢復正常遊玩**（PM 第三輪補充）　兩者分開驗收。看正午靠 P24、P30（AC-LAB-28）。恢復遊玩靠收尾點 ②：離組續做者**任何時候**都能按「離開，繼續探索」，不必等原組、不受 45 秒門檻限制，也**不看對錯**——答對、答錯、體力歸零都提供同一個按鈕（體力歸零時文字改為「回到入口，繼續探索」）。這比「原組進入操作滿 45 秒後才能結束共用操作」更短，而且不動原組：原組的控制、首答與進度完全不受影響，不替任何人判錯，也不會讓尚未看到實測結果的人提前看到正午。離開前結果卡說明影響：「離開後你的證據進度會保留，可以之後回到這位村民接著做；你的貢獻會在離開且隊友完成預測後公布。」回到探索後，原組之後的任何結算都以 `attempt_id` 跳過本人，不會再移動、扣分或中斷本人；全島貢獻只套用一次。

**分支 (e4)：四人組，兩人離組、一人掛機、一人仍操作**

設定：甲乙丙丁 L1，第 10 秒四人都已鎖定進 `operate`，控制者甲。島的區域燈火門檻比目前值高 2（甲答對 +2 即可開門）。

| 時間 | 事件 | 甲 | 乙 | 丙 | 丁 | 全島燈火推送／開門 |
| --- | --- | --- | --- | --- | --- | --- |
| 12 | 甲 `leave` | 「原組還沒揭曉，可以自己轉到正午」 | `holder: null` | 同乙 | 同乙 | — |
| 13 | 乙 `leave` | — | 同甲的提示 | `members: [丙, 丁]` | 同丙 | — |
| 14 | 丙 `take` 後不再動 | — | — | 「你在操作太陽」 | 「丙在操作太陽」，本機倒數接手 | — |
| 20 | 甲開 S1 轉到正午（P30），答對 +2 | 結果卡、證據；「離開，繼續探索」 | — | 無變化 | 無變化 | — |
| 22 | 乙開 S2 轉到正午，答錯、體力歸零 | — | 結果卡；「回到入口，繼續探索」；其他村民 `BUSY` | 無變化 | 無變化 | — |
| 29 | 丁 `take`（丙閒置 15 秒） | — | — | 「丁在操作太陽」 | 「你在操作太陽」 | — |
| 35 | 甲按「離開，繼續探索」（收尾點 ②） | 回到探索，可立刻接下一個任務 | — | — | — | 第 1 則 `EXP_SHARED`（甲 +2）；**開門一次**（`boss_ready`） |
| 40 | 乙按「回到入口，繼續探索」（②） | — | 在區域入口、體力回滿，可接任務；證據進度保留 | 看到乙回到入口 | 同丙 | 乙無正增量，不推 `EXP_SHARED` |
| 55 | `noon_any` | — | — | 出現「直接看正午」 | 同丙 | — |
| 60–149 | 丁來回轉動但不到正午；丙仍不動 | 在別處探索 | 在別處探索 | 等待 | 操作中 | — |
| 150 | 丁轉到正午 | 不受影響 | 不受影響 | 結果卡 | 結果卡 | 第 2 則 `EXP_SHARED`（只含丙、丁）；門已開，不再觸發 |

甲、乙能開始下一個任務的等待秒數分別是 15（20 → 35，本人自己決定何時離開）與 18；兩人都不必等丙、丁。

**分支 (e5)：甲按離開的同一處理輪，原組剛好轉到正午**

Hub 對同一島的訊息依序處理，所以只有兩種順序，結果相同：

| 順序 | 甲 | 原組 | 全島燈火推送／開門 |
| --- | --- | --- | --- |
| 原組的 `move` 先 | 收尾點 ① 先到：甲的暫存貢獻併入原組那一則；接著甲的離開只處理位置（體力歸零時回入口），不再推送 | 揭曉，結算時跳過甲 | 一則 `EXP_SHARED`（含甲）；開門至多一次 |
| 甲的離開先 | 收尾點 ②：推送甲的貢獻 | 接著揭曉，跳過甲 | 兩則 `EXP_SHARED`（甲一則、原組一則），甲的貢獻只出現在第一則；開門至多一次 |

兩種順序下，甲都在按下的那一刻回到探索，之後不會再被移動或扣分；甲的燈火、日誌、全島貢獻各一次。

**分支 (e6)：最早離開——原組還在預測時就離組**（PM 第三輪；AC-LAB-37）

設定：甲乙丙丁 L1，第 0 秒開始預測，窗口到第 30 秒。區域燈火門檻比目前值高 2。A 版甲答對 +2；B 版甲答錯、體力歸零。

| 時間 | 事件 | 甲 | 乙（讀題中） | 丙 | 丁 | 共享變化 |
| --- | --- | --- | --- | --- | --- | --- |
| 3 | 甲鎖定 | `locked` | 成員列「甲 🚩」 | 同乙 | 同乙 | — |
| 4 | 甲 `leave` | 「原組還沒揭曉，可以自己轉到正午」 | `members: [乙, 丙, 丁]` | 同乙 | 同乙 | — |
| 6 | 丙「這輪先看」 | — | 成員列「丙 觀摩」 | `observing` | 同乙 | — |
| 8 | 甲開 S1 轉到正午（P30） | A：結果卡 +2；B：結果卡、「回到入口，繼續探索」 | **無變化** | 無變化 | 無變化 | A：+2 暫緩（原組仍可預測） |
| 10 | 丁斷線 | — | 成員列「丁 離線」 | 同乙 | — | — |
| 12 | 甲按離開（收尾點 ②） | A：回到探索；B：回入口、體力回滿 | **無變化**：甲的位置仍是第 4 秒的位置；沒有 `EXP_SHARED` | 同乙 | — | 仍暫緩 |
| 14 | 甲對另一位村民 `EXP_INTERACT` | 成功，開始新任務 | — | — | — | — |
| 20 | 丁重連（窗口內） | — | — | — | 第一則私人訊息 `stage: predicting`、`predict_left_s: 10`；`EXP_WORLD.shared` 不含甲的 +2、甲的位置為凍結值、`chat: []`、沒有 `boss_ready` | — |
| 24 | 丁鎖定 | — | — | — | `locked` | — |
| 25 | 乙鎖定 → 全員表態，預測提前關閉 | 不受影響，仍在新任務中 | 進 `operate` | 進 `operate`；因右欄的共享變化加 `assist: peer` | 進 `operate` | 預測關閉：A 推一則 `EXP_SHARED`（+2），**開門一次**；B 無正增量不推。所有人收到甲的目前位置 |
| 40 | 丁轉到正午 | 不受影響（不移動、不扣分） | 結果卡 | 觀摩結果 | 結果卡 | 一則 `EXP_SHARED`（只含乙、丁），門已開不再觸發 |

另測乙第 25 秒沒有鎖定：第 30 秒窗口到期，乙轉觀摩，暫緩的共享變化在第 30 秒發布，乙與丙同樣加 `peer`。

為什麼不洩漏：甲已不是 L1 組員，收不到 L1 的 `EXP_LAB`；甲的結果與選項只送本人；L1 組員在 `predict / operate` 期間收不到任何聊天，甲說什麼都傳不到。收尾時的燈火增加或位置跳回只透露甲的對錯，不含選項（§2.5）。

### 5.6 1–4 人參數化矩陣（PM 第二輪）

驗收不能只改 `lab_group_max`。下列每列都對 N = 1、2、3、4 各跑一次（N = 1 時「窗口」「觀摩」欄以單人規則取代）：

| 列 | 劇本 | N = 1 | N = 2–4 必須觀察到 |
| --- | --- | --- | --- |
| M1 | 全員觀摩 | 不適用（無 `observe`，回 `WRONG_STEP`） | 最後一人觀摩時組 `closed`，無人結算，無人 `seen_solution`，無 `EXP_SHARED` |
| M2 | 只有一人預測，其他觀摩 | 單人正常流程 | 該人提交即 `operate`（不等窗口），只結算一人；觀摩者 `seen_solution` |
| M3 | 有人逾時 | 無窗口 | 第 30 秒未表態者轉 `observing`，不判錯、不扣體力；已鎖者照常 `operate` |
| M4 | 控制者斷線、其他人同時接手 | 斷線後實例保留到寬限期滿（L15） | 只有一人取得 `holder`，其他人 `STALE_REVISION` 後看到新狀態 |
| M5 | 關主邀請 | 本人 `skip` 或 30 秒逾時列 `excused` | 本次集合共用截止時刻；未回應者 T−1 仍在 `need`、T 時不在；已鎖者首答保留 |
| M6 | 發起人在 `forming` 離開 | 實例關閉 | 發起權依加入順序遞補；新發起人可 `start` |
| M7 | 揭曉 | 一次結算 | 一筆交易結算 ≤ N 筆首答；`EXP_SHARED` 一則；每位組員只收到自己的 `result` |
| M8 | 隱私金絲雀 | — | 每位組員（逐一當金絲雀擁有者）在揭曉前送出的選項，其他 N−1 人與組外者的訊息都不含 |

## 6. 驗收案例

測試注入時鐘、種子與 FakeAI（AI 關閉亦可），使用 SPEC-PACK §1.2 的範例活動。「金絲雀」指只出現在甲的送出內容中的唯一字串（例如甲 `predict` 的 `action_id = "CANARY-a7f3"`）。

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-LAB-01 | 單人；燈火 5、體力 10、無護符 | `predict {outside, 2}` → `move a45` → `move a60` → `evidence [std@a30, std@a60, c_sun_higher, c_shadow_shorter]` → `transfer` 竹竿變式選 `b_09` | 鎖定後到 `a45` 前：燈火 5、體力 10，沒有 `EXP_SHARED`，任何訊息都沒有 `result`。`a60` 時：`verdict: wrong`、燈火 4、體力 9、錯題 +1、`done` 不含此村民。`std@a30` 與 `std@a60` 的長度和 `1/tan(30°)`、`1/tan(60°)` 誤差 ≤ 0.01。證據後 `stage: variant`；變式後 `done` 含此村民、提示卷 +1、`points_first_ok` 不變、未修錯題數仍為 1。全程必填文字 0 字。 |
| AC-LAB-02 | 單人 | `predict {inside, 3}`，轉到正午，證據一次答對 | 正午時燈火 +3；證據後 `done`、`points_first_ok` +1；沒有變式。 |
| AC-LAB-03 | 單人 | 鎖定前送 `move`；鎖定後送 `observe` | `move` 回 `WRONG_STEP`、`observe` 回 `WRONG_STEP`；`EXP_LAB` 沒有 `predict_left_s`。 |
| AC-LAB-04 | 兩個新玩家 | 甲先送文字入口 `EXP_ANSWER`（判 `wrong`），再送 `EXP_LAB predict`；乙先 `predict`，再送文字 `EXP_ANSWER` | 甲 `predict` 回 `ALREADY_SUBMITTED`、`stage: variant`；乙 `EXP_ANSWER` 回 `ALREADY_SUBMITTED`。兩人 `attempts[z2-villager-1]` 都是 1，日誌各只有一筆首答。 |
| AC-LAB-05 | 單人已揭曉，`stage: evidence` | 依序送 `[tall@a60, std@a30, …]`、`[std@a30, std@a60, c_shadow_shorter, c_sun_higher]` | 第 1 次 `wrong`，台詞 `ev_confounded`「兩次量的是同一根桿子嗎？」；第 1 次的台詞提示比較方法；第 2 次達 `lab_evidence_tries`，進示範模式、展示理由與配對，`assist` 含 `evidence_shown`；送示範以外的配對回 `INVALID_MESSAGE`，依示範送出後進下一階段且不給 `points_first_ok`。燈火、體力全程不變。 |
| AC-LAB-06 | 單人首答錯，`stage: variant` | 變式答錯 → 再 `EXP_INTERACT` → 第二題答錯 → 再 `EXP_INTERACT` → 換島再 `EXP_INTERACT` | 第 1 次後 `retry_later`、看到更正與出處；第 2 次拿到不同的變式 ID；第 3 次仍 `retry_later`、`variant_left: 0`，畫面可回探索；此時開門與關主門檻不受影響；換島後 `stage: idle`，舊日誌仍在。燈火、體力不因變式改變。 |
| AC-LAB-07 | 單人體力 3 | `predict {outside, 3}`，轉到正午；再走回村民 `EXP_INTERACT` | 結算後 `result.knocked_out` 有座標、位置在該區入口、體力回滿、`stage: evidence`、不在任何實例。回村民後直接是證據；燈火只扣一次。 |
| AC-LAB-08 | 雙人，乙 `observe` | 揭曉後乙改開單人實例，`predict {inside, 3}` 並轉到正午 | 揭曉時乙燈火、體力、`done`、錯題都不變，`assist` 含 `seen_solution`。乙單人揭曉時燈火 +2（上限），`points_first_ok` 不變。 |
| AC-LAB-09 | 雙人 `start` 於 t0 | 甲 t0+5 鎖定，乙不動；另一組兩人都不動 | T−1 時乙仍 `predicting`；T 時乙 `observing`、燈火與體力不變、組進 `operate`。另一組 T 時 `closed`，兩人回 `idle` 且無 `seen_solution`，`EXP_SCENE.labs` 不再有該組。 |
| AC-LAB-10 | 甲乙丙丁戊在同一村民旁 | 甲乙丙丁在同一處理輪送 `group_lab`；戊送 `group_lab`，再送 `solo_lab` | 只有一個 `lab_id`，四人都是組員；戊第一次回 `BUSY`（已滿 4 人），第二次成功。組員收到的訊息不含戊的實例 ID；`EXP_WORLD.busy` 沒有這位村民，`labs` 有 2 筆。 |
| AC-LAB-11 | 甲乙已 `start` | 丁 `join`；甲乙揭曉後丁 `group_lab` | `join` 回 `BUSY`；揭曉後丁可建立新組。丁在原組的任何階段都沒收到 `EXP_LAB`。 |
| AC-LAB-12 | 雙人 `operate`，甲為控制者、`rev` 1 | 乙在閒置 T−1 `take`；在 T `take`；甲用 `rev` 1 `move`；甲用新 `rev` `move` | 依序 `BUSY`；成功且 `rev` 2；`STALE_REVISION {control_id: sun, rev: 2}` 且值不變；`NOT_YOUR_TURN`。 |
| AC-LAB-13 | 雙人；甲 `predict` 的 `action_id` 為金絲雀；同一劇本跑兩次，甲分別選 `{inside, 3}`、`{outside, 1}` | 乙閱讀後鎖定、轉到正午 | 乙在本人揭曉前實收的訊息，兩次執行逐則相同（`lab_id`、時間欄正規化後）。乙所有訊息（含重連快照）不含金絲雀；`members[]` 只有 `user, status, online`。揭曉前 `EXP_SHARED.total` 不變。甲在揭曉前送的 `EXP_CHAT` 乙收不到、丙收得到；丙的聊天揭曉前不送給乙，揭曉的 `EXP_LAB` 附有該則。 |
| AC-LAB-14 | 雙人都鎖定且都會得燈火 | 轉到正午；以同一 `action_id` 重送該 `move` | 每位在線的島民只收到一則 `EXP_SHARED`，增量 = 兩人正增量之和；重送回原 `RESULT` 加 `duplicate: true`，燈火、日誌、`EXP_SHARED` 都沒有第二次。 |
| AC-LAB-15 | 甲乙在 `predict`，丙開關主集合 | 甲按「先不參戰」；乙不回應；T 前乙離組並加入集合 | 甲立刻不在 `need`；乙 T−1 仍在、T 時不在；乙加入後 `need` 再含乙。乙的已鎖首答仍在，原組揭曉時結算一次。 |
| AC-LAB-16 | 同一村民 | 甲、乙各開單人，丙丁開一組 | 三個實例同時存在；每人只收到自己實例的 `EXP_LAB`；`EXP_SCENE.labs` 3 筆，不含階段以外的欄位。 |
| AC-LAB-17 | 單人 `predicting` | 用提示卷 | 顯示活動 `hint_pre`，不是重點 `p2` 的 `hint`；揭曉答對燈火上限 2。 |
| AC-LAB-18 | 單人 | 走完全程，每個回饋事件按 `Esc` | 每個事件至多一句台詞，帶 `template_id`；略過不產生任何送出訊息；揭曉前的台詞都是 `after_reveal_only: false`。 |
| AC-LAB-20 | 情境 (a) 至第 30 秒；分支 (i) | 依 §5.1 | 乙在第 24 秒前收到的 `EXP_LAB` 只有甲 `locked`、`online`。第 24 秒乙是控制者，不需等待。第 30 秒甲燈火 7、乙 5，`EXP_SHARED` 一則 42。甲第 40 秒重連的第一則私人訊息已是 `stage: evidence` 與 `result.verdict: ok`；以原 `action_id` 重送 `predict` 得 `duplicate: true`、新 `action_id` 得 `ALREADY_SUBMITTED`；甲燈火仍 7。 |
| AC-LAB-21 | 情境 (a) 分支 (ii) | 依 §5.1 | 第 75 秒甲存檔燈火 7、`pending.stage: evidence`。甲回到同場次後 `EXP_INTERACT` 得 `phase: revealed`、`path: solo_lab`；燈火與日誌筆數不變。 |
| AC-LAB-22 | 情境 (a) 分支 (iii) | 依 §5.1 | 甲離島時存檔燈火 5、`pending.stage: locked`；第 80 秒後存檔燈火 7、日誌一筆；`EXP_SHARED` 只推一則。 |
| AC-LAB-23 | 情境 (b) 分支 (b1) | 依 §5.2 | 第 26 秒 `BUSY`；第 27 秒乙 `take` 成功前沒有任何閒置推送；第 31 秒甲 `STALE_REVISION`；第 33 秒揭曉並一次結算。 |
| AC-LAB-24 | 情境 (b) 分支 (b2) | 依 §5.2 | T−1 時乙的正午 `move` 回 `NOT_YOUR_TURN`；T 時兩人收到 `noon_any: true`；衝突時乙先收 `STALE_REVISION`，自動重送後揭曉，只結算一次。 |
| AC-LAB-25 | 情境 (b) 分支 (b3) | 依 §5.2 | 乙寬限期滿前組仍 `operate`；期滿時 `closed`，兩人各一筆首答結算，甲收到 `stage: evidence`；`EXP_SCENE.labs` 不再有此組。 |
| AC-LAB-26 | 情境 (c) | 依 §5.3 | 第 20 秒窗口提前結束、乙為控制者；第 15 秒丁的 `EXP_SHARED` 增量只含丁的 2；揭曉時一則 `EXP_SHARED`，增量為甲乙合計；丙燈火、體力、錯題不變且 `assist` 含 `seen_solution`；丁全程沒收到 `EXP_LAB`；甲重連只結算一次，燈火 7。 |
| AC-LAB-27 | 情境 (d) | 依 §5.4 | 第 20 秒 `holder: null`；第 21 秒恰一人 `RESULT {holder}`、另一人 `STALE_REVISION` 附快照；揭曉一筆交易四筆結算、一則 `EXP_SHARED`；丙第 35 秒離開不影響乙、丁；丁的示範模式不送給他人。 |
| AC-LAB-28 | 情境 (e) | 依 §5.5 | 甲第 30 秒取得個人續做實例且首答不可改（再送 `predict` 回 `ALREADY_SUBMITTED`）；第 33–44 秒乙丙收到的訊息逐則與「甲未續做」的對照執行相同（正規化後）；第 45 秒恰一則 `EXP_SHARED`，增量為甲的貢獻；第 600 秒 L1 揭曉的 `EXP_SHARED` 不含甲；甲的燈火與日誌各只結算一次；乙丙收到的任何訊息都不含甲的 `choice_id`。 |
| AC-LAB-29 | §5.6 | M1–M8 各 × N = 1–4 | 各列「必須觀察到」全部成立；同一劇本 N 不同時只有人數相關欄位改變。 |
| AC-LAB-30 | 三人 `forming`：甲建立（t=0），乙 t=2 加入，丙 t=4 加入 | 乙 t=16 送 `start`；乙 t=17 送 `start`。另一組同設定：甲 t=5 `leave`；丙 t=6 送 `start`；乙 t=6 送 `start`。第三組：t=17 乙、丙在同一處理輪送 `start`。第四組：乙 t=3 `leave`、丁 t=10 加入 | 第一組：乙 t=2 收到 `start.open_in_ms = 15000`，t=16 收到 `NOT_YOUR_TURN`（T−1），t=17 成功（T）；到 t=17 前組仍 `forming`，不自動開局。第二組：t=5 發起人改為乙（`EXP_LAB.start.initiator = 乙`）；丙 `NOT_YOUR_TURN`；乙成功。第三組：恰一人成功，另一人 `WRONG_STEP`；名單只凍結一次，`attempt_id` 每人恰一個，`predict_deadline` 只設一次。第四組：t=3 人數回到 1 人、`open_in_ms = null`；t=10 重新起算，開放時刻為 t=25 |
| AC-LAB-31 | 單人首答後到 `done` | 回饋卡出現「換個情境試試」；一次略過、一次作答（文字版與操作版各一組） | 每人每島每重點只出現一次；不計分、不改燈火、不占 `variant_left`；略過不記錯；兩組題目 ID 相同、無提示；各有一筆 `probe_offered`，`probe_outcome` 分別為 `skipped`、`answered`（SPEC-EVENT）；作答的那次另有 `predicted`。 |
| AC-LAB-32 | 情境 (e) 分支 (e1) | 依 §5.5 | 第 33 秒結果卡帶「離開這位村民時會回到區域入口」提示，位置不變；第 34–44 秒甲對別的村民 `EXP_INTERACT` 回 `BUSY`；第 45 秒離開時同一筆交易：位置為區域入口、體力回滿、`EXP_SHARED` 一則；之後原組揭曉時甲的位置與體力不再變動。 |
| AC-LAB-33 | 情境 (e) 分支 (e2)；原組到第 900 秒才揭曉 | 甲第 33 秒後停在實例內 | 第 152 秒沒有 `EXP_SHARED`；第 153 秒恰一則，含甲的貢獻，甲位置不變；甲之後離開不再推送；若此貢獻讓區域達門檻，第 153 秒觸發 `boss_ready`；第 900 秒 L1 揭曉不含甲。 |
| AC-LAB-34 | 情境 (e) 分支 (e3)；另測重啟 | 甲第 35 秒斷線，(i) 第 50 秒重連；(ii) 寬限期滿；(iii) 第 35 秒重建 Hub 後甲登島 | (i) 第一則私人訊息即 `stage: evidence` 與相同提示，仍在 S1，尚未推送；(ii) 期滿時同一筆交易存檔（體力歸零時寫為入口、體力回滿）並推送一則 `EXP_SHARED`；(iii) P30 的個人結算保留，`pending.shared_hold` 依 `effect_id` 只套用一次，再登島一次不重複。各分支甲的燈火、日誌、全島增量都恰一次。 |
| AC-LAB-35 | 情境 (e) 分支 (e4) | 依 §5.5 | 每個時間點每人實收的訊息與表列畫面相符；甲第 35 秒、乙第 40 秒起可對別的村民 `EXP_INTERACT` 成功；`EXP_SHARED` 恰 2 則（第 35、150 秒），甲、乙、丙、丁的貢獻各只出現一次；`boss_ready` 恰 1 次（第 35 秒）；第 150 秒揭曉後甲乙的位置、體力、燈火不變。另測乙答對與答錯兩版，按鈕都出現且時機相同。 |
| AC-LAB-36 | 情境 (e) 分支 (e5) | 兩種處理順序各跑一次 | 甲的燈火、日誌、全島貢獻各恰一次；`boss_ready` 至多一次；甲按下後的第一則私人訊息已是探索狀態，之後沒有任何移動或扣分；原組成員的結算不含甲。 |
| AC-LAB-37 | 情境 (e) 分支 (e6)，A、B 兩版；另測乙逾時版 | 依 §5.5 | 第 8 秒確實發生 P30，而原組仍在 `predict`，證明閘門必要。第 8–24 秒乙、丁（含丁第 20 秒的重連快照）實收的訊息與「甲沒有續做」的對照執行逐則相同（正規化後）：沒有 `EXP_SHARED`、`boss_ready`、甲的新位置。甲第 12 秒起可移動，第 14 秒新任務成功。第 25 秒（逾時版為第 30 秒）A 版恰一則 `EXP_SHARED`、`boss_ready` 恰一次，B 版沒有；所有人收到甲的目前位置；丙（逾時版另加乙）`assist` 含 `peer`，之後重做同題 `independent = false`。之後甲沒有任何移動或扣分。甲的燈火、日誌、全島貢獻各恰一次。所有訊息中，甲的選項、信心、判定只出現在甲本人的訊息。 |

**與原案例的對應**

| 原案例 | 處理 | 新案例 |
| --- | --- | --- |
| AC-EAI-03（押 2 選外圈、修正並通過桅杆題、重送） | **取代**。「外圈」改為選項 `outside`；「首答扣 1 燈火及 1 體力」改在揭曉時發生；桅杆題改為竹竿變式，船桅數值版改當探針題（SPEC-PACK §1.10）；重送改用 `duplicate: true` 驗證 | AC-LAB-01（主案例）、AC-LAB-14（重送）、AC-LAB-02、03、05、06、07 補分支 |
| AC-EAI-12（同時開盤、丙不受影響、丁揭曉後加入、接手與舊角度、乙重連不重扣） | **取代**。P0 沒有分流，「甲可獨立完成」改為揭曉後各自在 `evidence` 完成 | 同時建立：AC-LAB-10；丙不受影響：AC-LAB-10、16、26；丁：AC-LAB-11；接手與舊版次：AC-LAB-12、23、27；首人提交時燈火不變：AC-LAB-13；重連不重扣：AC-LAB-20、21、26；1–4 人：AC-LAB-29 |
| AC-EXT-05a、05b（SPEC-COOP） | P0 版改指向本表；四角色與動態分工版本**原案例保留**，由 [SPEC-DELIVERY](game-delivery.md) G09 承接 | AC-LAB-10、12、13、20、23、26–29 |
