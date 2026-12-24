# 主題包、版本與教材驗證

> SPEC-PACK · 0.2 草案 · 2026-12-14 · FR-EXT-02 · 尚未實作 · 0.2：補 `solar_shadow` 完整 schema、台詞範本、迷霧來源欄位與洩答排除（P0）

[資料模型 §3–4](data-model.md) · [活動](activity-system.md) · [跨島進度](world-progression.md) · [SPEC-EXP-LAB](expedition-lab.md) · [SPEC-AI §1.1](ai.md)

## 1. 首版沿用單檔

沿用 `content/packs/*.json`、`load_packs(directory)`、Pydantic 的嚴格欄位（`extra="forbid"`，`backend/packs/schema.py:10`）及現行 `Pack` 必填內容。舊檔無 `format_version` 視為 1。版本 2 新增概念層的 `activities`、包層的 `rubrics` 與 `variants`（三者預設空陣列），以及迷霧段落的來源欄位（§1.8）。舊 Server 不認識新欄位，須先更新載入器再部署新版教材。舊 Client 進一般房仍走舊流程。

### 1.1 擴充欄位片段

每筆活動沿用 SPEC-DATA §4 的識別、預測、證據、變式、演出及出處。下列是活動的**共用擴充欄位**，不可單獨當作完整主題包。

```json
{
  "model": "solar_shadow",
  "model_version": 1,
  "interactions": ["manipulate", "simulate", "compare", "sequence"],
  "strategy_ids": ["inquiry"],
  "cooperation": "single_control",
  "rubric_id": "shadow_comparison_v1"
}
```

- `model` 與 `model_version` 必須是已實作的模型。P0 只有 `solar_shadow` 版本 1，P0 不做登錄表（P1）。`evidence_cards` 屬 P1（EXT-08），下方港史片段僅供參考。
- `interactions`、`strategy_ids` 為非空、不重複的核可 ID 清單。至少一種策略須能在關閉 AI 時完成。`cooperation` 引用[合作模式](cooperation-modes.md)；P0 只接受 `solo` 與 `single_control`。
- `rubric_id` 指向包層 `rubrics` 中有版本的判準，含預測正解、證據集合與順序、部分正確規則、變式正解與更正。**判準是答案的唯一來源**：活動、變式、台詞、提示都不得寫正解。給分規則只能引用既有判定，不可指定獎勵。公開題目只含操作所需資訊。
- 題號在包內唯一。重點在所屬概念內解析。變式必須同概念、同重點，且符合 §1.6 的「實質變式」。變式可引用獨立的終端題，不能遞迴產生變式。引用需存在、唯一且與活動相容。

港史案例（P1）可改用以下設定。卡片 ID 指向該活動的公開資料，在操作階段翻閱（共用控制 `page`），全部翻過才揭曉（W4 裁定，與 SPEC-ACT §3 一致）。

```json
{
  "model": "evidence_cards",
  "model_version": 1,
  "parameters": {"card_ids": ["log_a", "log_b", "drawing_c"]},
  "interactions": ["compare", "sequence"],
  "strategy_ids": ["inquiry"],
  "cooperation": "roles",
  "rubric_id": "port_chronology_v1"
}
```

### 1.2 `solar_shadow` 完整範例（P0）

以現有 `content/packs/jh-science-seasons.json` 的 `solar-altitude / p2`（「一天中的變化」）為例。`…` 表示原有欄位照舊。流程與狀態機見 [SPEC-EXP-LAB](expedition-lab.md)。

```json
{
  "format_version": 2,
  "pack_id": "jh-science-seasons",
  "title": "國中自然：季節與太陽",
  "status": "reviewed",
  "chapters": ["…"],
  "concepts": [
    {
      "concept_id": "solar-altitude",
      "chapter_id": "ch1",
      "…": "title、primer、points、fog、quiz、scenarios 等原有欄位不變",
      "activities": [
        {
          "item_id": "sa-p2-flagpole",
          "point_id": "p2",
          "context_id": "flagpole-box",
          "npc_id": "builder",
          "model": "solar_shadow",
          "model_version": 1,
          "cooperation": "single_control",
          "interactions": ["manipulate", "simulate", "compare", "sequence"],
          "strategy_ids": ["inquiry"],
          "prompt": "我想在正午把箱子放進旗桿的影子裡。地上的圈是早晨影子的長度。正午時，影子的尖端會在哪裡？",
          "parameters": {
            "poles": [
              {"pole_id": "std", "label": "旗桿", "height": 1},
              {"pole_id": "tall", "label": "高桿", "height": 2, "show_from": "revealed"}
            ],
            "angles": [
              {"angle_id": "a15", "deg": 15},
              {"angle_id": "a30", "deg": 30},
              {"angle_id": "a45", "deg": 45},
              {"angle_id": "a60", "deg": 60},
              {"angle_id": "a75", "deg": 75}
            ],
            "subject_pole": "std",
            "morning": "a30",
            "noon": "a60",
            "path": ["a15", "a30", "a45", "a60"],
            "on_tolerance": 0.05
          },
          "predict_choices": [
            {"choice_id": "inside", "text": "晨線內"},
            {"choice_id": "on", "text": "剛好在晨線上"},
            {"choice_id": "outside", "text": "晨線外"}
          ],
          "evidence": {
            "item_id": "sa-p2-ev",
            "prompt": "挑兩次可以公平比較的觀察，再排出「原因 → 結果」。",
            "observation_ids": ["std@a30", "std@a60", "tall@a30", "tall@a60"],
            "cards": [
              {"card_id": "c_sun_higher", "text": "太陽比較高"},
              {"card_id": "c_shadow_shorter", "text": "影子比較短"},
              {"card_id": "c_pole_taller", "text": "桿子比較高"},
              {"card_id": "c_shadow_longer", "text": "影子比較長"}
            ]
          },
          "variant_ids": ["sa-p2-bamboo", "sa-p2-two-poles"],
          "rubric_id": "shadow_comparison_v1",
          "hint_pre": "比較影子前，先確認量的是同一根桿子，並從桿底量到影子尖端。",
          "spoiler_refs": {"scenario_ids": ["s1"], "quiz_ids": [], "fog_ids": ["f2"]},
          "spoiler_terms": ["短", "長", "內", "外", "正午最高"],
          "lines": [
            {"template_id": "locked", "event": "locked", "after_reveal_only": false, "text": "旗插好了。先看看早晨的影子停在哪裡。"},
            {"template_id": "reveal_ok", "event": "reveal_ok", "after_reveal_only": true, "text": "跟你想的一樣，影子縮進晨線裡了。"},
            {"template_id": "reveal_wrong", "event": "reveal_wrong", "after_reveal_only": true, "text": "咦，影子縮進晨線裡了。太陽變高了呢。"},
            {"template_id": "observe_reveal", "event": "observe_reveal", "after_reveal_only": true, "text": "正午的影子在這裡，下次換你先放旗。"},
            {"template_id": "ev_confounded", "event": "ev_confounded", "after_reveal_only": true, "text": "兩次量的是同一根桿子嗎？"},
            {"template_id": "ev_same_angle", "event": "ev_same_angle", "after_reveal_only": true, "text": "這兩次太陽一樣高，看得出太陽的影響嗎？"},
            {"template_id": "ev_sequence", "event": "ev_sequence", "after_reveal_only": true, "text": "先改變的是太陽，還是影子？"},
            {"template_id": "ev_ok", "event": "ev_ok", "after_reveal_only": true, "text": "同一根桿子、太陽變高，影子就變短。"},
            {"template_id": "variant_ok", "event": "variant_ok", "after_reveal_only": true, "text": "換成竹竿你也看得出來！"},
            {"template_id": "variant_wrong", "event": "variant_wrong", "after_reveal_only": true, "text": "沒關係，下一座島再試一次。"}
          ],
          "effect_id": "builder-awning",
          "source": "課本 第 2 章"
        }
      ]
    }
  ],
  "rubrics": [
    {
      "rubric_id": "shadow_comparison_v1",
      "version": 1,
      "item_id": "sa-p2-flagpole",
      "predict": {
        "answer": "inside",
        "partial_rule": null,
        "correction": "正午太陽比早晨高，同一根桿子的影子比較短，尖端落在晨線內。",
        "source": "課本 第 2 章"
      },
      "evidence": {
        "item_id": "sa-p2-ev",
        "fair_pairs": [["std@a30", "std@a60"], ["tall@a30", "tall@a60"]],
        "sequence": ["c_sun_higher", "c_shadow_shorter"],
        "partial_rule": "fair_pair_only",
        "distractors": [
          {"pair": ["tall@a60", "std@a30"], "kind": "confounded", "template_id": "ev_confounded"},
          {"pair": ["tall@a30", "std@a60"], "kind": "confounded", "template_id": "ev_confounded"},
          {"pair": ["std@a30", "tall@a30"], "kind": "same_angle", "template_id": "ev_same_angle"},
          {"pair": ["std@a60", "tall@a60"], "kind": "same_angle", "template_id": "ev_same_angle"}
        ]
      },
      "variants": {
        "sa-p2-bamboo": {"answer": ["b_09"], "correction": "同一根竹竿，影子越短表示太陽越高，越接近正午。", "source": "課本 第 2 章"},
        "sa-p2-probe-mast": {"answer": ["m_a"], "correction": "桅杆一樣高時，影子越短表示太陽越高，越接近正午。", "source": "課本 第 2 章"},
        "sa-p2-two-poles": {"answer": ["t_height"], "correction": "兩根桿子高度不同，影長不同可能只是因為桿高，不能拿來比太陽高低。", "source": "課本 第 2 章"}
      }
    }
  ],
  "variants": [
    {
      "variant_id": "sa-p2-bamboo",
      "concept_id": "solar-altitude",
      "point_id": "p2",
      "variant_kind": ["reverse", "numeric"],
      "prompt": "曬穀場的同一根竹竿，同一天量了三次影長：0.9 公尺、1.6 公尺、2.4 公尺。哪一次最接近正午？",
      "choices": [
        {"choice_id": "b_09", "text": "0.9 公尺那次"},
        {"choice_id": "b_16", "text": "1.6 公尺那次"},
        {"choice_id": "b_24", "text": "2.4 公尺那次"}
      ],
      "source": "課本 第 2 章"
    },
    {
      "variant_id": "sa-p2-two-poles",
      "concept_id": "solar-altitude",
      "point_id": "p2",
      "variant_kind": ["control", "numeric"],
      "prompt": "同一時刻，高 1 公尺的旗桿影長 0.58，高 2 公尺的燈柱影長 1.15。小安說：「燈柱的影子比較長，所以燈柱那邊的太陽比較低。」這樣說對嗎？",
      "choices": [
        {"choice_id": "t_yes", "text": "對"},
        {"choice_id": "t_height", "text": "不對，兩根桿子不一樣高，不能這樣比"},
        {"choice_id": "t_noon", "text": "不對，因為現在不是正午"}
      ],
      "source": "課本 第 2 章"
    },
    {
      "variant_id": "sa-p2-probe-mast",
      "probe": true,
      "concept_id": "solar-altitude",
      "point_id": "p2",
      "variant_kind": ["reverse", "numeric"],
      "prompt": "港口兩根一樣高（1 公尺）的船桅，同一天不同時刻拍了兩張照片。甲照片的桅影長 0.8 公尺，乙照片的桅影長 1.5 公尺。哪一張比較接近正午？",
      "choices": [
        {"choice_id": "m_a", "text": "甲（0.8 公尺）"},
        {"choice_id": "m_b", "text": "乙（1.5 公尺）"},
        {"choice_id": "m_same", "text": "看不出來"}
      ],
      "source": "課本 第 2 章"
    }
  ]
}
```

由 `project_shadow(height, deg) = height / tan(deg)` 算出的影長（判定用原值，畫面四捨五入到 0.01）：

| 桿 | `a15` | `a30`（早晨） | `a45` | `a60`（正午） | `a75` |
| --- | --- | --- | --- | --- | --- |
| `std`（h = 1） | 3.73 | 1.73 | 1.00 | 0.58 | 0.27 |
| `tall`（h = 2） | 7.46 | 3.46 | 2.00 | 1.15 | 0.54 |

### 1.3 `solar_shadow` 欄位與載入檢查

| 欄位 | 規則（違反即 `PackError`，含欄位路徑） |
| --- | --- |
| `item_id`、`context_id`、`npc_id` | 包內唯一的 ID；`point_id` 屬所屬概念 |
| `parameters.poles` | 1–3 根；`pole_id` 唯一；`height` 為有限正數；`show_from ∈ {predict, revealed}`，預設 `predict`；`subject_pole` 必須 `show_from: predict` |
| `parameters.angles` | 非空；`angle_id` 唯一；`deg` 嚴格遞增且在 (0, 90)。P0 教材建議 15–75 每 15 度一檔 |
| `morning`、`noon`、`path` | 都屬 `angles`；`path` 遞增、含 `morning`，最後一個是 `noon`；`morning` < `noon`。`path` 以外的角度（如 `a75`）只供變式或後續活動，日影盤上不能轉到 |
| `predict_choices` | P0 固定為 `inside`、`on`、`outside` 三個 ID，文字可改 |
| `evidence.observation_ids` | 每個都是 `pole_id@angle_id`，且兩者都存在；2–8 個 |
| `evidence.cards` | 2–8 張；`card_id` 唯一 |
| `variant_ids` | 至少 1 個，指向包層 `variants`；同概念、同重點；符合 §1.6 |
| `hint_pre`、`lines[]` | 見 §1.7、§1.9 |
| `rubric_id` | 指向 `rubrics`，其 `item_id` 等於本活動 |
| 判準一致性 | Server 用模型重算 `predict.answer`（§1.4），與判準不同即拒絕；`fair_pairs`、`distractors` 只能引用 `observation_ids`；`sequence` 只能引用 `cards`；`variants` 必須涵蓋每個 `variant_ids` |

`EXP_STATE.private.item` 只送 `prompt`、`parameters`（揭曉前去掉 `show_from: revealed` 的桿）、`predict_choices`、`evidence` 的公開部分與變式的 `prompt`、`choices`。判準與更正只在 Server。

### 1.4 晨線、選項與部分正確

- **晨線**：以桿底為圓心、半徑 `R` 等於 `subject_pole` 在 `morning` 的影長的圓。**只比長度，不畫方位**：不畫影子朝哪個方向，也不畫太陽方位，避免讓玩家把方位變化當成答案。
- **判定**：令 `L` 為 `subject_pole` 在 `noon` 的影長，`ε = on_tolerance × height(subject_pole)`。`L < R − ε` 為 `inside`；`|L − R| ≤ ε` 為 `on`；`L > R + ε` 為 `outside`。範例 `R = 1.73`、`L = 0.58`，正解 `inside`。
- **容差的用途**：「線上」只在題目真的設計成等長時成立。為避免畫面上看起來模糊，答案不是 `on` 時，載入器要求 `|L − R| ≥ 3ε`。
- **部分正確**：P0 的預測**沒有**部分正確，`predict.partial_rule` 必須為 null；三個選項只判 `ok` 或 `wrong`。部分正確只出現在證據（下節），且不影響燈火與體力。文字入口的 `verify_repair` 仍可能判 `partial`，依 SPEC-EXP-LAB §2.4 要做變式。

### 1.5 證據判準與誘答組合

`evidence {item_id, choice_ids}` 的 `choice_ids` 依序為 2 個觀察 ID（不計順序）與 2 張卡片（計順序）。

| 判準欄位 | 意義 |
| --- | --- |
| `fair_pairs` | 只有一個變因不同的配對。範例：同一根桿、早晨對正午 |
| `sequence` | 正確的「原因 → 結果」卡片順序 |
| `partial_rule` | `fair_pair_only`：配對正確但順序錯為 `partial`，保留已選對的配對。其餘錯誤皆為 `wrong` |
| `distractors` | 每個誘答配對的類型與回饋台詞 ID。範例 4 個觀察共 6 種配對：公平 2、混了變因 2、同角度 2 |

| 配對 | 類型 | 為什麼不能當證據 | 台詞 |
| --- | --- | --- | --- |
| `std@a30`＋`std@a60`、`tall@a30`＋`tall@a60` | 公平 | — | `ev_ok` |
| `tall@a60`＋`std@a30`（1.15 對 1.73） | 混了變因 | 太陽與桿高同時不同；結論方向剛好對，最容易誤選 | `ev_confounded` |
| `tall@a30`＋`std@a60`（3.46 對 0.58） | 混了變因 | 同上，差距被桿高放大 | `ev_confounded` |
| `std@a30`＋`tall@a30`、`std@a60`＋`tall@a60` | 同角度 | 只能看出桿高的影響，看不出太陽 | `ev_same_angle` |

### 1.6 實質變式

變式要能提供新的獨立證據，必須在**推理**上與原題不同，而不只是換外觀。`variant_kind` 為非空、不重複的清單，**至少含 `reverse` 或 `control`**：

| `variant_kind` | 意義 | 範例 |
| --- | --- | --- |
| `reverse` | 推理方向相反：由結果反推原因 | 由同一根竹竿的三次影長反推哪次最接近正午（`sa-p2-bamboo`） |
| `control` | 換掉被比較或需要控制的變因 | 兩根不同高的桿子，判斷能不能比太陽高低（`sa-p2-two-poles`） |
| `numeric` | 使用原題沒出現過的數值，須用數值比較才能作答 | 0.9、1.6、2.4 |

- 只有 `numeric`，或只換場景、名詞、桿子、模型外觀（例如旗桿改碼頭旗幟），**不算**實質變式，載入時拒絕（PM Q3：換數字、換桿、換場景都不算遷移；只有反推或改控制變因才算）。這與 [AC-EXT-01a](activity-system.md)「只換外觀不記遷移」一致。
- 原題的船桅變式（「改看船桅，判斷哪個影子更接近太陽正午」）改寫為數值版 `sa-p2-probe-mast`：兩根桅杆等高，只給影長 0.8 與 1.5，要反推時刻。因為 PM 指定以這一題比較文字版與操作版，它改當**探針題**（§1.10），不再當變式，以免答錯的人先練過而汙染比較；變式改用同為 `reverse` 的竹竿題。
- 變式的選項 ID 不得與活動的 `predict_choices` 相同，題幹不得與活動或原包題目逐字相同。

### 1.7 回饋台詞範本（P0）

活動的 `lines[]` 每筆 `{template_id, event, after_reveal_only, text}`：

- `event ∈ {locked, reveal_ok, reveal_wrong, observe_reveal, ev_confounded, ev_same_angle, ev_sequence, ev_ok, variant_ok, variant_wrong}`。每個 `event` 至多一筆；沒有就不顯示。
- `text` 1–40 字，純文字，不含佔位符。Server 在判定的同一則訊息帶 `line: {template_id, text}`；不呼叫 LLM（[SPEC-AI §7](ai.md)）。
- `after_reveal_only: false` 的台詞只能用在揭曉前的事件（P0 只有 `locked`），且不得含 `spoiler_terms` 的任何詞。揭曉後的事件可用 `true`。
- 台詞屬活動，判準不引用台詞文字；台詞不得寫出預測正解或變式正解的選項文字。

P1 的句框、槽位與詞庫白名單 schema 見 [SPEC-AI §8.1](ai.md)，P0 不載入。

### 1.8 迷霧段落的來源、審核與精英

`FogSegment` 新增下列選填欄位，舊檔缺欄位時用預設值：

| 欄位 | 值與預設 | 規則 |
| --- | --- | --- |
| `origin` | `"pack"`（預設） | 主題包檔案只能是 `"pack"`。寫 `"ai"` 時載入失敗並指出 `fog_id`（AC-AI-04）。`"ai"` 只由 Server 在開島時加給 `generate_fog` 的段落（[SPEC-AI §1.1](ai.md)） |
| `review` | `"approved"`／`"pending"`；預設跟隨包的 `status`：`reviewed` → `approved`，其他 → `pending` | 只有 `approved` 可上正式島 |
| `source` | 字串，預設 `""` | 新攻防、反例與證據攻防只可引用 `origin: "pack"`、`review: "approved"` 且 `source` 非空的段落 |
| `elite` | 布林（嚴格，不接受字串），預設 `false`；不序列化差異：預設值照舊輸出 | 迷霧怪證據追問上限：`elite: true` 最多 2 次，未標一律 1 次（[w5-g08-contract §C](../docs/plans/w5-g08-contract.md)）。查詢：`Pack.fog_followup_limit(concept_id, fog_id) -> int`（未知段落 `KeyError`）。精英怪不額外發燈火或圖鑑（PM-12） |

### 1.9 提前洩答的排除規則

`jh-science-seasons` 的 `solar-altitude` 有兩處會提前給出本題答案：寶箱情境 `s1`（「同一天裡，早上和中午的影子哪個比較長？」答「早上」），以及重點 `p2` 的提示（「一天中什麼時候影子最短？」）。迷霧段落 `f2` 同時寫了「高度角越大，影子越短」與正解理由「一天中是正午的高度角最大」，兩句合起來就是答案。

1. **放置**：只在擴充房、且這座島有 `ref.point_id` 等於活動 `point_id` 的村民時，該村民掛上活動（`world.py:286`）。沒抽到就不放，排除規則也不套用。
2. **題庫排除**：活動放上島時，`spoiler_refs` 列出的題目在**這整座島**都不出現：寶箱輪替（`world.py:270`、`:288`）、奇花輪替、迷霧怪輪替，以及關主回合題庫（`questions.py:220-227`）。只依島判定，不依個人，結果可由種子重現。
3. **題庫用盡**：排除後某種遭遇在該區沒有題目時，該區此類遭遇上限為 0（同 `world.py:271-276` 的 `caps`），改抽其他類型。
4. **提示改寫**：`predicting` 階段用提示卷時顯示 `hint_pre`（問觀察方法），不顯示重點的 `hint`。`hint_pre` 不得含 `spoiler_terms`。文字入口照舊用重點 `hint`。
5. **場景成果**：`effect_id` 的美術不得畫出正午影長與早晨影長的對照（例如改成點亮遮陽棚的燈）。
6. **AI 迷霧段落**（PM Q9）：擴充房在本人對某重點第一次作答之前，排除同重點會洩答的生成段落：含任一 `spoiler_terms` 的 AI 段落不出現在該重點活動所在的島。若無法可靠判定（AI 關閉時無需判定；判定程式失敗或逾時時），該島該重點的迷霧**退回主題包段落**，不冒險出題。看過解法後才作答的一律記受助。計分見 [SPEC-AI §1.1](ai.md) 第 6、8 條。

### 1.10 探針題（`probe: true`）

PM 要用「同一個無提示新情境」比較文字版與操作版（[SPEC-EXP-LEARN](expedition-learning.md) 的探針正確率）。包層 `variants` 的項目可標 `probe: true`（預設 false）：

| 規則 | 內容 |
| --- | --- |
| 內容 | 同概念、同重點；`variant_kind` 含 `reverse` 或 `control`；`context_id` 與題幹不得與任何活動、變式或原包題目相同。答案與更正照樣只放判準 |
| 不得重用 | 不得出現在任何活動的 `variant_ids`、寶箱、奇花或關主題庫；載入時檢查 |
| 出現時機 | 本人在這座島上**第一次**對該重點的委託走到 `done` 或 `retry_later` 時，在**原回饋卡**上提供一次可選的「換個情境試試」（PM Q4），文字入口與操作入口相同。可直接回島；略過不算錯，記為未作答，另報作答率 |
| 作答 | 沒有日影盤、沒有提示卷、沒有台詞；三選一加信心 1–3，以單人實例的 `EXP_LAB predict` 送出，立即判定 |
| 計分 | 不改燈火、體力、錯題與 `done`，不占修正變式次數（`lab_variant_max_per_island`），只寫學習事件（`predicted`，`item_id` 為探針）。兩組用同一題、無提示。每人每個探針終身一次，跨島不再出現 |

### 1.11 虛構練習標示與審稿紀錄（PM-3、I-9）

虛構的練習教材（例如港史練習包）必須在包層**明確宣告**，載入器不從出處文字猜測。

| 欄位 | 內容與檢查 |
| --- | --- |
| `fictional` | 布林，預設 `false`（不序列化）。`true` 表示本包含虛構練習內容 |
| `practice_notice` | `{kind: "fictional_practice", label: "虛構練習", text}`，`text` 1–80 字。只有 `fictional: true` 的包可以寫，否則 PackError（路徑 `fictional`）。`fictional: true` 而沒寫時，補預設文字「本島內容為虛構練習資料，不作史實引用。」。Server 在進場題目、卡片畫面與揭曉後回顧的投影都附上 `notice: {label, text}`，Client 必須顯示 |
| `review_record` | `{reviewer, reviewed_on: "YYYY-MM-DD", scope}`。`fictional: true` 的包要以 `status: reviewed` 載入，必須有這筆紀錄，否則 PackError（路徑 `review_record`） |

三個欄位未使用時都不序列化，既有包的 `pack_revision` 不變。審稿包範例見 [docs/content-review/harbor-history.md](../docs/content-review/harbor-history.md)。

### 1.12 遷移情境（回港「已獨立成功」，W5-5）

回港卡「從比較影長換成反推時刻」（[SPEC-JOURNEY §3](player-journey.md)）要給玩家**未見過**的第二情境，且不得用留給試玩比較的探針。符合下列條件的包層變式就是遷移情境；卡片的邀請句用變式的選填欄位 `invite`（見下）。同一題可以同時當修正變式與遷移情境（PM，PR #82）。

| 條件 | 內容 |
| --- | --- |
| 已核可 | 包為 `status: reviewed`。待審包的變式不算（不提供遷移卡） |
| 反推 | `variant_kind` 含 `reverse`。只含 `control` 的變式只當練習（例如 `sa-p2-two-poles`），永不當遷移卡（PM，PR #82） |
| 不是探針 | `probe: false`。探針（§1.10）一律不當遷移情境 |
| 有判準 | 由同概念、同重點的活動 `variant_ids` 引用；判準在該活動 `rubric_id` 的 `variants[variant_id]` |
| 未見 | 情境鍵（`context_id`，沒有時用 `variant_id`）與 `variant_id` 都不在玩家看過的集合裡，也不等於該活動自己的 `context_id` |

Server 查詢（lab-engine 用）：

```python
Pack.transfer_contexts(concept_id: str, point_id: str, seen: Iterable[str] = ()) -> list[TransferContext]
# TransferContext(variant_id, context_key, concept_id, point_id, item_id, rubric_id, variant_kind: tuple[str, ...], prompt, invite: str)
```

- `seen` 放玩家在該重點看過的 `context_id` 與 `variant_id`（例如 `port.last_context` 的值，以及修正變式已出過的 `variant_id`）。
- 回傳順序依包內 `variants` 順序。
- `invite` 是已核可的邀請句；沒有核可句時是空字串，卡片改用範本句。

**邀請句 `invite`**（變式的選填欄位）：

| 欄位 | 規則 |
| --- | --- |
| `invite` | 1–40 字純文字（不得含 `{}<>$%`）。不得寫出該變式任何正解選項的文字（載入時以判準檢查，路徑 `variants[i].invite`）。探針不得有 |
| `invite_status` | `approved`／`pending`；有 `invite` 而未寫時視為 `pending`。沒有 `invite` 時不得寫 |
| `invite_reviewer` | `approved` 必填，1–40 字 |

- `approved` 只能出現在 `status: reviewed` 的包。`pending` 的邀請句先照上表驗證，通過後移除：不序列化、不改 `pack_revision`，**玩家拿不到**。
- 練習卡（修正變式）也可以用同一欄位；是否顯示由 lab-engine 決定。
- 沒有符合者、或概念與重點不存在，回空清單。這時不出遷移卡，改走「同目標的可行任務」或無建議（W5-5），不得臨時生成內容。
- 各包各重點目前有無遷移情境、缺的待補項目，見 [docs/content-review/transfer-contexts.md](../docs/content-review/transfer-contexts.md)。

### 1.13 組句判準（關主「講」回合，G08）

依 [w5-g08-contract §A.4、§G.2](../docs/plans/w5-g08-contract.md)。每個重點可選填 `compose`，給關主「講」回合的組句作答方式用（`EXP_BOSS_MODE` 選 `compose`）。

```json
"compose": {
  "goal": "說明燈塔的燈怎樣讓船看得到",
  "evidence": [
    {"evidence_id": "oil",  "text": "燈裡加滿油", "source": "…"},
    {"evidence_id": "bell", "text": "敲鐘三下",   "source": "…", "distractor_reason": "敲鐘和燈亮不亮無關"}
  ],
  "answers":  [["oil", "wick", "fire", "shutter"], ["wick", "oil", "fire", "shutter"]],
  "examples": {"ok": [["oil", "wick", "fire", "shutter"]], "wrong": [["fire", "oil", "wick", "shutter"]]},
  "status": "approved",
  "reviewer": "…"
}
```

| 欄位 | 規則（違反即 PackError，路徑如 `concepts[0].points[0].compose.answers[1]`） |
| --- | --- |
| `goal` | 1–60 字純文字，題目要玩家說明的事 |
| `evidence` | 3–8 張卡，`evidence_id` 不重複；`text` 1–60 字純文字；`source` **必填**非空。帶 `distractor_reason`（1–80 字）者是干擾卡，至少 1 張；非干擾卡至少 2 張，且每張都要出現在答案裡 |
| `answers` | 1–6 個**等價**的正確順序，任一個都判 `ok`。每個答案只引用已知卡、不含干擾卡、同一張不重複、長度相同（＝`slots`，即全部非干擾卡的一種排列），任兩個答案不得相同。多種順序都合理卻列不完時先改題 |
| `examples` | `ok` 至少 1 個且每個都在 `answers` 裡；`wrong` 至少 1 個且都不在 `answers` 裡，只引用已知卡。供審稿與測試 |
| `status` | `approved`／`pending`（預設）。`approved` 必須有 `reviewer`，而且只能在 `status: reviewed` 的包裡 |

- **只有核可的算數**：`pending` 先照上表驗證，通過後當作不存在（同 PM-8），不序列化，`pack_revision` 不變。未核可時全隊在抽題時就改抽非文字題型（§G.2）。
- **共用閘門**：`Pack.compose_for(concept_id, point_id) -> Compose | None`。lab-engine 判斷要不要送 `mode_offer`、改抽，與免打字檢查（§1.14）都只用這個查詢。
- **判定**：`Compose.grade(answer) -> "ok" | "partial" | "wrong"`。等於任一答案為 `ok`；恰好選了全部非干擾卡、沒有干擾卡但順序不在答案中為 `partial`（選對證據、順序錯）；其餘（含干擾卡、張數不對、重複、非字串清單）為 `wrong`。`Compose.slots` 是要排的張數，`Compose.distractors()` 是干擾卡。
- 題面只送 `{evidence_id, text}` 並打亂順序；`source`、`distractor_reason`、`answers`、`examples` 不送 Client（揭曉後才可給 `source`）。
- 正式包未經自然科教材審查者與 PM 逐條核可前不得標 `approved`；程式與端對端測試用 `content/packs/test/compose-test.json`（虛構、不在預設載入目錄）。季節包候選與審核清單見 [docs/content-review/boss-compose.md](../docs/content-review/boss-compose.md)。

### 1.14 開局免打字路徑檢查（AC-JNY-04，G08 §D、§G.5）

開局建島後，Server 用**當次種子建出的 world、實際主題包與實際開啟的功能**檢查能否不打字、不用麥克風、不靠 AI 走完全島。純函式，不改 world、不耗亂數、**不影響遊戲**；結果只寫入開局紀錄與教材報告，並給教材頁。不新增訊息。

```python
from backend.packs.typing_free import typing_free, teacher_notes, REASONS
typing_free(pack, world, features: Iterable[str]) -> {"ok": bool, "gaps": [{"zone": int, "reason": str, "scope": "seed" | "pack"}]}
teacher_notes(report, world) -> list[str]
```

| 檢查 | 通過條件 | 不通過的 `reason` |
| --- | --- | --- |
| 每區開門 | 排除洩答題後（建島時已排除）的非文字遭遇：迷霧怪、遺跡、奇花、寶箱；`exp_ai` 開啟時再加掛了活動的村民。至少 `BOSS_MIN_DONE`（3）個 | `zone_nontext_short` |
| 關主講解回合 | `boss_explain_modes` 開啟（有核可組句就能組句，否則全隊改抽，§1.13） | `boss_talk_needs_text`（`scope: pack`） |
| 關主可輪替 | 每個概念排除本島洩答後仍有題的非文字題型（`quiz`、`fog`、`chain`、`scenario`；組句開啟且有核可組句時另加 `talk`）至少兩種，才能不連續同型 | `boss_material_shortage` |

- `zone` 是區索引；`-1` 是山頂守塔者（檢查全部概念）。
- `scope: "seed"`：同一包、同一組功能，換種子可能就夠。`scope: "pack"`：怎樣都不夠（整包缺題，或需要的功能沒開）。
- **先試已審核的替代再報缺口**：講解回合的改抽、核可組句、其他已審核迷霧段落都算。AI 迷霧段落、`pending` 的組句或段落、沒開的功能（組句、擴充房活動）與語音**一律不算**。
- `teacher_notes`：不通過時第一行是「本局不支援全程免打字」，其後每個缺口一行（區名、原因、範圍）。通過時回空清單：要標「支援」須另有無 AI、無麥克風、無必填文字的全程測試佐證（§G.5），這個檢查不宣稱支援。

### 1.15 只限開發／測試的包（`dev_only`，PM PR #82）

港史包等練習或測試資料，即使改成 `status: reviewed` 並填 `review_record`，也**不得自動上線**。

| 欄位 | 規則 |
| --- | --- |
| `dev_only` | 布林（嚴格），預設 `false`，`false` 時不序列化（既有包的 `pack_revision` 不變）。`true` 表示只給開發／測試島 |

- `Pack.shippable` ＝ `status == "reviewed"` 且 `dev_only` 為 false。正式房只能用 shippable 的包。
- 現況：預設載入目錄 `content/packs` 不讀 `content/packs/dev` 與 `content/packs/test`；但 Server 的 `_servable_packs` 只看 `status`，所以把 `FEYNRUTA_PACKS_DIR` 指到開發目錄或把檔案搬進根目錄時，reviewed 的港史包會上線。**待 backend-core**：`_servable_packs` 改用 `shippable`（`dev_only` 只在 `allow_pending_packs` 時放行）。
- `content/packs/dev/harbor-history.json` 與 `content/packs/test/compose-test.json` 都標 `dev_only: true`。

## 2. 後續分檔與編輯器

分檔是編輯方式，執行時只讀同一份正規化資料。後續載入器同時掃描根目錄單檔及下一層的 `manifest.json`。固定對應如下。

| 目錄內檔案 | 合併方式 |
| --- | --- |
| `manifest.json`、`concepts.json` | 前者含 `format_version, pack_id, title, status, chapters`，後者含概念陣列及現有必填教材 |
| `misconceptions.json`、`activities.json` | 依 `concept_id` 填回同名陣列。禁止同一欄位同時在兩處宣告 |
| `quests.json`、`characters.json`、`environments.json` | 選填的任務、NPC 與場景表，依 ID 解析，展開成活動所需設定，不改題目判準 |
| `assessment.json`、`assets/` | 前者提供 `rubrics`、`variants`。素材只可引用包內經審核的資產 ID，缺少裝飾用內建替代 |

日後的教師編輯器只負責組合已登錄能力、預覽單人及多人流程、顯示錯誤位置和匯出待審包。與 Server 共用驗證規則。延續 [需求 §7](requirements.md)，未經審核不進正式題庫，本期不提供公開上傳或執行教材腳本。

## 3. 驗證與相容

先檢查格式及版本，再合併、套預設、解析引用及能力，最後計算內容摘要。重複包名、未知版本、未授權模型、越界控制值、缺少出處、外部 URL 素材、越界路徑及可執行設定一律回 `PackError`，含檔案與欄位位置。啟動失敗且不發布部分包。合法包在本次遭遇沒有候選才回 EAI 原題。

`pack_revision` 為正規化後可執行教材的 SHA-256。以 UTF-8、固定鍵序、無多餘空白序列化，保留陣列順序與模型版本，不計實體檔名及分檔方式。開房固定摘要，重連沿用原版。新版本另開房生效。存檔相容見 [SPEC-WORLD](world-progression.md)。

| 案例 | 操作 | 預期 |
| --- | --- | --- |
| AC-EXT-02a | 載入原版 `jh-science-seasons.json`、新版單檔及等價分檔 | 原版三區與舊房行為不變。兩種新版的活動、摘要與固定種子選題一致，修改判準會改變摘要。 |
| AC-EXT-02b | 分別注入同名包、錯誤重點、循環變式、未知模型、越界路徑與未知格式 | 各自報出相應位置，沒有半份題庫、舊存檔寫入或未審核內容執行。 |
| AC-EXT-02c | 載入 §1.2 範例；再分別注入：判準 `answer: outside`、`|L − R|` 落在 (ε, 3ε)、`predict.partial_rule` 非 null、只有 `numeric` 的變式、變式換了重點、`fair_pairs` 引用不存在的觀察、揭曉前台詞含「短」、`hint_pre` 含「內」、迷霧段落寫 `origin: "ai"`、探針出現在 `variant_ids` | 範例載入成功，`std@a30`、`std@a60` 影長與 `1/tan` 誤差 ≤ 0.01，未寫 `elite`、`review` 的段落為 `false`、`approved`。每個注入各自 `PackError` 並指出欄位路徑，伺服器不以該包開房。 |
| AC-EXT-02d | 擴充房固定種子，島上有掛活動的村民；同種子的一般房 | 列出 `solar-altitude` 區所有寶箱、迷霧怪輪替與每回合關主題；在 `predicting` 用提示卷 | 擴充房不出現 `s1`、`f2`，提示為 `hint_pre`；一般房題目與現行完全相同。沒抽到該村民的種子兩邊也相同。 |
