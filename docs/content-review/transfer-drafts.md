# 遷移卡草稿：新活動與新情境的反推變式（PM PR #82）

給自然科教材審查者逐項核對，核對後由 PM 逐條核可。依據：[transfer-contexts.md §3](transfer-contexts.md)、SPEC-PACK §1.1–§1.7、§1.12。

## 0. 規則

- 這些都是**草稿**，只寫在本文件，**沒有放進** `content/packs/jh-science-seasons.json`，正式包裡沒有，玩家看不到。測試會把下面的 JSON 放進季節包的複本並載入，確認草稿通過全部驗證。核可後才由 content-model 寫進主題包。
- 只用現有的活動模型：`solar_shadow`（日影盤：同一根桿子不同太陽高度的影長、公平比較）與 `evidence_cards`（史料卡：依日期排先後）。現有模型無法誠實承載的重點不硬寫，列在 §2、§3 說明缺什麼。
- 每個數字都要有可查的真實出處或寫出算式；content-model 無法查證的一律標「**待核對**」，由審查者填上出處（書名、版次、頁碼或網址）。
- 順序依 PM 指定：`seasons-cause / p4`、`day-length / p2`、`solar-altitude / p4`。

## 1. `seasons-cause` / `p4` 距離的角色（`evidence_cards`）

重點內容：季節與日地距離關係不大；北半球夏天時地球反而離太陽較遠（課本 第 2 章）。

活動想法：翻天文年曆，把「近日點」「北半球夏至」「遠日點」依日期排好，看出北半球夏至只比遠日點早兩週左右，也就是北半球夏天時地球接近一年中最遠的位置。之後的反推變式換成南北半球兩座城市：同一天距離幾乎一樣、季節卻相反，推回主因。

| # | 項目 | 內容 | 數字與出處 | 狀態 | 審查 |
| --- | --- | --- | --- | --- | --- |
| 1 | 題目 | 同一年裡，地球過近日點和北半球夏至，哪一個先到？ | — | 新寫 | ☐ |
| 2 | 卡片 `c_peri` 天文年曆甲 | 地球過近日點，日地距離約 1.47 億公里，是一年中最近的時候。（日期 2026-01-03） | 近日點距離約 1.471 億公里（NASA 地球資料表 perihelion 147.09 × 10⁶ km）；2026 年近日點日期 **待核對**（以 UTC 計，臺灣時間可能晚一天） | 新寫，數字待核對 | ☐ |
| 3 | 卡片 `c_solstice` 天文年曆乙 | 北半球夏至，北半球白天最長。（日期 2026-06-21） | 2026 年北半球夏至日期 **待核對**（依中央氣象署天文日曆或同等年曆） | 新寫，日期待核對 | ☐ |
| 4 | 卡片 `c_aph` 天文年曆丙 | 地球過遠日點，日地距離約 1.52 億公里，是一年中最遠的時候。（日期 2026-07-06） | 遠日點距離約 1.521 億公里（NASA 地球資料表 aphelion 152.10 × 10⁶ km）；2026 年遠日點日期 **待核對**（以 UTC 計） | 新寫，數字待核對 | ☐ |
| 5 | 卡片 `c_poster` 海報丁（干擾卡） | 夏天的海邊，太陽好大。（無日期） | 無數字；沒有日期，不能拿來排先後 | 新寫 | ☐ |
| 6 | 預測選項 | `peri_first` 近日點先到、`solstice_first` 夏至先到、`cannot_tell` 看不出來 | 正解 `peri_first`：1 月初早於 6 月下旬（模型依卡片日期重算） | 新寫 | ☐ |
| 7 | 預測更正 | 近日點在 1 月初，北半球夏至在 6 月，北半球夏天時地球反而接近遠日點。 | 依上面三張卡 | 新寫 | ☐ |
| 8 | 證據題 | 挑出有日期的紀錄，依時間由早到晚排好，再看夏至離哪一點比較近。 | 正確排列：近日點 → 夏至 → 遠日點；海報丁不排（沒有日期） | 新寫 | ☐ |
| 9 | 提示 | 翻紀錄時，先看每一筆有沒有寫日期。 | — | 新寫 | ☐ |
| 10 | 反推變式 `sc-p4-two-cities`（reverse，新情境） | 1 月初地球離太陽最近。那時雪梨是夏天、臺北是冬天，兩地和太陽的距離幾乎一樣。由此推論，造成季節的主要原因是什麼？ | 距離差的推算：地球直徑約 12,742 公里，日地距離約 1.47 億公里，12,742 ÷ 147,000,000 ≈ 0.009%，兩地與太陽的距離幾乎一樣（數據 **待核對**） | 新寫 | ☐ |
| 11 | 變式選項與正解 | `v_dist` 日地距離、`v_angle` 陽光入射的角度、`v_unknown` 看不出來；正解 `v_angle` | — | 新寫 | ☐ |
| 12 | 變式更正 | 同一天兩地與太陽的距離幾乎一樣，季節卻相反，主因是陽光入射的角度。 | 同上 | 新寫 | ☐ |
| 13 | 遷移卡邀請句 | 換個地方想想：同一天兩地季節不同，主因是什麼？ | 不含正解文字（載入檢查） | 新寫，pending | ☐ |

台詞（`lines`，揭曉前只有 `locked`）：`locked`「大家都想好了，一起翻年曆吧。」；`reveal_ok`「跟你想的一樣，日期排得出來。」；`reveal_wrong`「看看日期，跟你想的不一樣。」；`observe_reveal`「紀錄都翻過了，下次換你先猜。」；`ev_ok`「夏至離遠日點只差兩週左右。」；`ev_sequence`「再看一次日期，哪筆比較早？」；`ev_undated`「這張有日期嗎？」；`ev_incomplete`「還有一筆有日期的紀錄沒排進來。」；`variant_ok`「換個地方想，你也推得出來！」；`variant_wrong`「沒關係，下一座島再試一次。」。　☐

**請審查者特別確認**：

1. `evidence_cards` 原本是「依日期排先後」的模型。這裡的預測題問的是「近日點和夏至哪個先到」，真正要學的「北半球夏天時地球較遠」要在排完三張卡後才看出來。這樣的連結夠不夠清楚？若不夠，這個重點需要新模型（例如可轉動的公轉軌道圖，直接量距離）。
2. 三個日期都以 UTC 計。近日點、遠日點的時刻接近午夜時，臺灣時間會晚一天；請用年曆核對，必要時改日期（順序不受影響）。
3. 「北半球夏至只比遠日點早兩週左右」（`ev_ok` 台詞）依上面的日期而定，核對日期後請一併確認。

草稿資料（核可後才寫進主題包；`invite` 維持 pending 直到核可）：

```json
{
 "activity": {
  "item_id": "sc-p4-almanac",
  "point_id": "p4",
  "context_id": "almanac-box",
  "npc_id": "astronomer",
  "model": "evidence_cards",
  "model_version": 1,
  "cooperation": "single_control",
  "interactions": [
   "compare",
   "sequence"
  ],
  "strategy_ids": [
   "inquiry"
  ],
  "prompt": "同一年裡，地球過近日點和北半球夏至，哪一個先到？",
  "parameters": {
   "cards": [
    {
     "card_id": "c_peri",
     "title": "天文年曆甲",
     "text": "地球過近日點，日地距離約 1.47 億公里，是一年中最近的時候。",
     "date": "2026-01-03",
     "source": "天文年曆（出版單位、年份待審查者填寫；日期以 UTC 計，待核對）"
    },
    {
     "card_id": "c_solstice",
     "title": "天文年曆乙",
     "text": "北半球夏至，北半球白天最長。",
     "date": "2026-06-21",
     "source": "天文年曆（出版單位、年份待審查者填寫；日期以 UTC 計，待核對）"
    },
    {
     "card_id": "c_aph",
     "title": "天文年曆丙",
     "text": "地球過遠日點，日地距離約 1.52 億公里，是一年中最遠的時候。",
     "date": "2026-07-06",
     "source": "天文年曆（出版單位、年份待審查者填寫；日期以 UTC 計，待核對）"
    },
    {
     "card_id": "c_poster",
     "title": "海報丁",
     "text": "夏天的海邊，太陽好大。",
     "date": null,
     "source": "新寫（干擾卡，無日期）"
    }
   ],
   "predict_claims": {
    "peri_first": "c_peri",
    "solstice_first": "c_solstice",
    "cannot_tell": null
   }
  },
  "predict_choices": [
   {
    "choice_id": "peri_first",
    "text": "近日點先到"
   },
   {
    "choice_id": "solstice_first",
    "text": "夏至先到"
   },
   {
    "choice_id": "cannot_tell",
    "text": "看不出來"
   }
  ],
  "evidence": {
   "item_id": "sc-p4-ev",
   "prompt": "挑出有日期的紀錄，依時間由早到晚排好，再看夏至離哪一點比較近。",
   "card_ids": [
    "c_peri",
    "c_solstice",
    "c_aph",
    "c_poster"
   ]
  },
  "variant_ids": [
   "sc-p4-two-cities"
  ],
  "rubric_id": "sc_distance_v1",
  "hint_pre": "翻紀錄時，先看每一筆有沒有寫日期。",
  "spoiler_refs": {
   "scenario_ids": [],
   "quiz_ids": [],
   "fog_ids": []
  },
  "spoiler_terms": [
   "1 月 3 日",
   "遠日點附近"
  ],
  "lines": [
   {
    "template_id": "locked",
    "event": "locked",
    "after_reveal_only": false,
    "text": "大家都想好了，一起翻年曆吧。"
   },
   {
    "template_id": "reveal_ok",
    "event": "reveal_ok",
    "after_reveal_only": true,
    "text": "跟你想的一樣，日期排得出來。"
   },
   {
    "template_id": "reveal_wrong",
    "event": "reveal_wrong",
    "after_reveal_only": true,
    "text": "看看日期，跟你想的不一樣。"
   },
   {
    "template_id": "observe_reveal",
    "event": "observe_reveal",
    "after_reveal_only": true,
    "text": "紀錄都翻過了，下次換你先猜。"
   },
   {
    "template_id": "ev_ok",
    "event": "ev_ok",
    "after_reveal_only": true,
    "text": "夏至離遠日點只差兩週左右。"
   },
   {
    "template_id": "ev_sequence",
    "event": "ev_sequence",
    "after_reveal_only": true,
    "text": "再看一次日期，哪筆比較早？"
   },
   {
    "template_id": "ev_undated",
    "event": "ev_undated",
    "after_reveal_only": true,
    "text": "這張有日期嗎？"
   },
   {
    "template_id": "ev_incomplete",
    "event": "ev_incomplete",
    "after_reveal_only": true,
    "text": "還有一筆有日期的紀錄沒排進來。"
   },
   {
    "template_id": "variant_ok",
    "event": "variant_ok",
    "after_reveal_only": true,
    "text": "換個地方想，你也推得出來！"
   },
   {
    "template_id": "variant_wrong",
    "event": "variant_wrong",
    "after_reveal_only": true,
    "text": "沒關係，下一座島再試一次。"
   }
  ],
  "effect_id": "astronomer-almanac",
  "source": "課本 第 2 章（書名、版次待審查者填寫）"
 },
 "rubric": {
  "rubric_id": "sc_distance_v1",
  "version": 1,
  "item_id": "sc-p4-almanac",
  "predict": {
   "answer": "peri_first",
   "partial_rule": null,
   "correction": "近日點在 1 月初，北半球夏至在 6 月，北半球夏天時地球反而接近遠日點。",
   "source": "課本 第 2 章（書名、版次待審查者填寫）"
  },
  "evidence": {
   "item_id": "sc-p4-ev",
   "order": [
    "c_peri",
    "c_solstice",
    "c_aph"
   ],
   "exclude": [
    "c_poster"
   ],
   "partial_rule": "set_only"
  },
  "variants": {
   "sc-p4-two-cities": {
    "answer": [
     "v_angle"
    ],
    "correction": "同一天兩地與太陽的距離幾乎一樣，季節卻相反，主因是陽光入射的角度。",
    "source": "推算：地球直徑約 12,742 公里 ÷ 日地距離約 1.47 億公里 ≈ 0.009%（數據待核對）"
   }
  }
 },
 "variant": {
  "variant_id": "sc-p4-two-cities",
  "concept_id": "seasons-cause",
  "point_id": "p4",
  "context_id": "two-cities-box",
  "variant_kind": [
   "reverse"
  ],
  "prompt": "1 月初地球離太陽最近。那時雪梨是夏天、臺北是冬天，兩地和太陽的距離幾乎一樣。由此推論，造成季節的主要原因是什麼？",
  "choices": [
   {
    "choice_id": "v_dist",
    "text": "日地距離"
   },
   {
    "choice_id": "v_angle",
    "text": "陽光入射的角度"
   },
   {
    "choice_id": "v_unknown",
    "text": "看不出來"
   }
  ],
  "source": "推算：地球直徑約 12,742 公里 ÷ 日地距離約 1.47 億公里 ≈ 0.009%（數據待核對）",
  "invite": "換個地方想想：同一天兩地季節不同，主因是什麼？",
  "invite_status": "pending"
 }
}
```

## 2. `day-length` / `p2` 夏至與冬至：現有模型無法承載，未起草

重點內容：北半球夏至白天最長、冬至白天最短（課本 第 2 章）。

| 模型 | 能做什麼 | 為什麼不適合 |
| --- | --- | --- |
| `solar_shadow` | 同一根桿子在不同太陽高度的影長，判斷正午影子尖端與晨線的關係 | 只算影長，沒有日出、日落或白天長短。用它比較夏至與冬至的正午影子，學到的是「季節的太陽高度角」（`solar-altitude / p3`），不是白天長短 |
| `evidence_cards` | 有日期的紀錄依時間排先後 | 預測題只能問「哪張卡的事件先發生」。「哪一天白天最長」不是先後問題，硬套會變成考日期而不是考晝夜長短 |

要做這個重點，需要能顯示日出、日落時刻或一圈緯線受光比例的新模型（例如轉動地球儀並記錄同一地點白天的長度）。這需要新的活動模型規格，不在本次範圍。**未寫任何填充內容。**　☐ 同意列入待補

## 3. `solar-altitude` / `p4` 高度角與能量：現有模型無法承載，未起草

重點內容：高度角越大，單位面積接收的太陽能量越多（課本 第 2 章）。

| 模型 | 能做什麼 | 為什麼不適合 |
| --- | --- | --- |
| `solar_shadow` | 影長 = 桿高 ÷ tan(高度角) | 影子長短不是能量分布。要談「同樣的光照在較小的面積上」，需要光斑面積（與 1 ÷ sin(高度角) 成正比）或單位面積能量（與 sin(高度角) 成正比），模型沒有這兩個量。只用影子推能量，會讓學生把影長當成能量的證據 |
| `evidence_cards` | 依日期排先後 | 與能量分布無關 |

要做這個重點，需要能改變光線斜度並顯示同一束光照到的面積（例如手電筒直照與斜照的光斑）的新模型。**未寫任何填充內容。**　☐ 同意列入待補

## 4. 其他重點

其餘重點維持 [transfer-contexts.md](transfer-contexts.md) §1 的待補清單，不產生填充內容。
