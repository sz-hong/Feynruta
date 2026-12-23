# 遷移情境盤點（W5-5，回港「已獨立成功」卡）

給 PM 審核。依據：SPEC-JOURNEY §3「已獨立成功」列、`docs/plans/w4-rulings.md` W5-5、SPEC-PACK §1.12。

遷移卡要一個玩家**沒見過**的第二情境，要從「比較影長」換成「反推時刻」，而且**不得**用留給試玩比較的探針。Server 用 `Pack.transfer_contexts(concept_id, point_id, seen)` 查詢。查不到就不出遷移卡，**不臨時生成內容**。下表缺的部分只列為待補，content-model 沒有自行編寫。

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
| `jh-science-seasons` | `solar-altitude` | `p2` | 一天中的變化 | 是（`sa-p2-flagpole`） | `sa-p2-bamboo`（reverse，反推哪次最接近正午）、`sa-p2-two-poles`（control，不是反推時刻） | 已核可（包為 reviewed） |
| `jh-science-seasons` | `solar-altitude` | `p3` | 季節變化 | 否 | 無 | 待補 |
| `jh-science-seasons` | `solar-altitude` | `p4` | 高度角與能量 | 否 | 無 | 待補 |
| `harbor-history` | `harbor-chronology` | `p1` | 有日期可排先後 | 是（`hh-p1-harbor`） | 無（`hh-p1-other-port` 是 reverse，但包仍待審） | 待審：包改為 reviewed 後自動可用 |
| `harbor-history` | `harbor-chronology` | `p2` | 無日期不定先後 | 否 | 無 | 待補 |
| `harbor-history` | `harbor-chronology` | `p3` | 先後不等於因果 | 否 | 無 | 待補 |

排除項：`sa-p2-probe-mast`（兩根等高船桅的兩張照片，反推哪張接近正午）是 PM 指定的試玩**探針**（SPEC-PACK §1.10），`transfer_contexts` 永不回傳它。

## 2. 現有可用情境的內容（季節包 `solar-altitude / p2`）

| variant_id | 種類 | 題目 | 正解與更正 |
| --- | --- | --- | --- |
| `sa-p2-bamboo` | reverse、numeric | 曬穀場的同一根竹竿，同一天量了三次影長：0.9 公尺、1.6 公尺、2.4 公尺。哪一次最接近正午？ | `b_09`；同一根竹竿，影子越短表示太陽越高，越接近正午。 |
| `sa-p2-two-poles` | control、numeric | 同一時刻，高 1 公尺的旗桿影長 0.58，高 2 公尺的燈柱影長 1.15。小安說：「燈柱的影子比較長，所以燈柱那邊的太陽比較低。」這樣說對嗎？ | `t_height`；兩根桿子高度不同，影長不同可能只是因為桿高，不能拿來比太陽高低。 |

這兩題原本是答錯者的修正變式。玩家若已在修正時做過，lab-engine 要把它的 `variant_id` 放進 `seen`，查詢就會排除。

## 3. 需要 PM 決定

1. **卡片文字與內容對不上。** SPEC-JOURNEY 的卡片文字「船匠留下兩張影子的照片，能推回拍攝時刻嗎？」描述的正是探針 `sa-p2-probe-mast` 的情境，但探針不得使用。能用的 `sa-p2-bamboo` 是「同一根竹竿量了三次影長」。請擇一：(a) 卡片改用不綁定情境的文字，例如「換個新情境，能從影子推回是什麼時候嗎？」；(b) 另寫一題「船匠兩張照片」的新 reverse 變式，交審後加入季節包（需審稿，不由 content-model 自行編寫）。
2. **修正變式兼作遷移卡可以嗎？** `sa-p2-bamboo` 是已核可的修正變式。獨立成功的玩家通常沒做過它；拿它當遷移卡算不算「未見情境」，請確認。
3. **`sa-p2-two-poles` 是 control，不是「反推時刻」。** 它在 `sa-p2-bamboo` 已看過時才會被回傳。要不要讓遷移卡只接受 reverse？若要，lab-engine 依 `variant_kind` 過濾即可，資料不必改。
4. **其他 14 個重點沒有遷移情境**（見 §1「待補」）。在補齊前這些重點不出遷移卡。需要的話請指定優先補哪些重點，再交審稿。
5. **港史 dev 包**：`hh-p1-other-port` 在包審完（`status: reviewed` 加 `review_record`）之前不提供。
