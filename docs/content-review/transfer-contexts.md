# 遷移情境盤點（W5-5，回港「已獨立成功」卡）

給 PM 審核。依據：SPEC-JOURNEY §3「已獨立成功」列、`docs/plans/w4-rulings.md` W5-5、SPEC-PACK §1.12。

遷移卡要一個玩家**沒見過**的第二情境，要從「比較影長」換成「反推時刻」，而且**不得**用留給試玩比較的探針。只取 `reverse` 變式；卡片的邀請句用變式的 `invite`（SPEC-PACK §1.12），未經核可時是空字串，卡片用範本句。Server 用 `Pack.transfer_contexts(concept_id, point_id, seen)` 查詢。查不到就不出遷移卡，**不臨時生成內容**。下表缺的部分只列為待補，content-model 沒有自行編寫。

## 1. 逐包逐重點

| 包 | 概念 | 重點 | 名稱 | 有教具活動 | 可用的遷移情境（`transfer_contexts`，依回傳順序） | 狀態 |
| --- | --- | --- | --- | --- | --- | --- |
| `jh-science-seasons` | `seasons-cause` | `p1` | 地軸傾斜 | 否 | 無 | 待補 |
| `jh-science-seasons` | `seasons-cause` | `p2` | 地軸方向固定 | 否 | 無 | 待補 |
| `jh-science-seasons` | `seasons-cause` | `p3` | 入射角與能量 | 否 | 無 | 待補 |
| `jh-science-seasons` | `seasons-cause` | `p4` | 距離的角色 | 否 | 無 | 待補 |
| `jh-science-seasons` | `day-length` | `p1` | 晝夜長短變化的原因 | 否 | 無 | 待補 |
| `jh-science-seasons` | `day-length` | `p2` | 夏至與冬至 | 否 | 無 | 待補 |
| `jh-science-seasons` | `day-length` | `p3` | 春分與秋分 | 否 | 無 | 待補 |
| `jh-science-seasons` | `day-length` | `p4` | 極區的永晝與極夜 | 否 | 無 | 待補 |
| `jh-science-seasons` | `solar-altitude` | `p1` | 定義 | 否 | 無 | 待補 |
| `jh-science-seasons` | `solar-altitude` | `p2` | 一天中的變化 | 是（`sa-p2-flagpole`） | `sa-p2-bamboo`（reverse，反推哪次最接近正午）。`sa-p2-two-poles` 是 control，只當練習，不回傳 | 題目已核可；邀請句待審（pending） |
| `jh-science-seasons` | `solar-altitude` | `p3` | 季節變化 | 否 | 無 | 待補 |
| `jh-science-seasons` | `solar-altitude` | `p4` | 高度角與能量 | 否 | 無 | 待補 |
| `harbor-history` | `harbor-chronology` | `p1` | 有日期可排先後 | 是（`hh-p1-harbor`） | 無（`hh-p1-other-port` 是 reverse，但包仍待審） | 待審；但港史包只限開發／測試（`dev_only: true`），審完也不上線 |
| `harbor-history` | `harbor-chronology` | `p2` | 無日期不定先後 | 否 | 無 | 待補 |
| `harbor-history` | `harbor-chronology` | `p3` | 先後不等於因果 | 否 | 無 | 待補 |

排除項：`sa-p2-probe-mast`（兩根等高船桅的兩張照片，反推哪張接近正午）是 PM 指定的試玩**探針**（SPEC-PACK §1.10），`transfer_contexts` 永不回傳它。

## 2. 現有可用情境的內容（季節包 `solar-altitude / p2`）

| variant_id | 種類 | 題目 | 正解與更正 |
| --- | --- | --- | --- |
| `sa-p2-bamboo` | reverse、numeric | 曬穀場的同一根竹竿，同一天量了三次影長：0.9 公尺、1.6 公尺、2.4 公尺。哪一次最接近正午？ | `b_09`；同一根竹竿，影子越短表示太陽越高，越接近正午。 |
| `sa-p2-two-poles` | control、numeric | 同一時刻，高 1 公尺的旗桿影長 0.58，高 2 公尺的燈柱影長 1.15。小安說：「燈柱的影子比較長，所以燈柱那邊的太陽比較低。」這樣說對嗎？ | `t_height`；兩根桿子高度不同，影長不同可能只是因為桿高，不能拿來比太陽高低。 |

邀請句（`invite`，PM 提供，**待自然科教材審查者與 PM 核可**，目前 `invite_status: pending`，玩家看不到）：

| variant_id | 用途 | 邀請句 | 審查 |
| --- | --- | --- | --- |
| `sa-p2-bamboo` | 修正變式兼遷移卡 | 換個地方量影子，哪一次最接近正午？ | ☐ |
| `sa-p2-two-poles` | 只當練習，永不當遷移卡 | 兩根桿子高度不同，能直接比較影長嗎？ | ☐ |

審查時請注意：`sa-p2-two-poles` 的邀請句已點出「高度不同」，這正是它要學生自己發現的控制變因。它只用在練習卡，是否算提示太多，請審查者判斷。

玩家若已在修正時做過 `sa-p2-bamboo`，lab-engine 會把它的 `variant_id` 放進 `seen`，查詢就排除它。

## 3. PM 裁示紀錄（PR #82）

原 §3 的問題已裁示，問題本身移除。**這些裁示沒有核可任何內容**：新寫或改寫的部分一律 pending，先由自然科教材審查者、再由 PM 核可，未核可者不會出現在正式包給玩家。

1. 遷移卡的邀請句用變式的選填欄位 `invite`（已加入 schema、規格與驗證；不得寫出正解）。`sa-p2-bamboo`：「換個地方量影子，哪一次最接近正午？」；`sa-p2-two-poles`（只當練習，永不當遷移卡）：「兩根桿子高度不同，能直接比較影長嗎？」。兩句都是 pending。
2. `sa-p2-bamboo` 可以同時當修正變式與遷移情境。
3. 遷移卡只用 `reverse` 變式；`control` 變式只當練習。
4. 港史包只限開發／測試，即使改成 reviewed 並填 `review_record` 也不上線。檢查結果：Server 的 `_servable_packs` 只看 `status`，所以把載入目錄指到開發目錄時會上線。已加明確開關 `dev_only: true`（港史包與測試包都已標，SPEC-PACK §1.15），待 backend-core 讓 `_servable_packs` 改用 `Pack.shippable`。
5. 依序起草三個重點的活動與新情境 reverse 變式：`seasons-cause / p4`、`day-length / p2`、`solar-altitude / p4`，只用現有模型。草稿與審核表見 [transfer-drafts.md](transfer-drafts.md)。
6. 其餘重點維持待補清單，不產生填充內容。
