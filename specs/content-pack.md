# 主題包、版本與教材驗證

> SPEC-PACK · 0.1 草案 · 2026-12-14 · FR-EXT-02 · 尚未實作

[資料模型 §3–4](data-model.md) · [活動](activity-system.md) · [跨島進度](world-progression.md)

## 1. 首版沿用單檔

沿用 `content/packs/*.json`、`load_packs(directory)`、Pydantic 的嚴格欄位及現行 `Pack` 必填內容。舊檔無 `format_version` 視為 1，各概念的 `activities` 預設空陣列。版本 2 新增活動。舊 Server 不認識新欄位，須先更新載入器再部署新版教材。舊 Client 進一般房仍走舊流程。

每筆活動沿用 SPEC-DATA §4 的識別、預測、證據、變式、演出及出處。下列是該筆活動的**擴充欄位片段**，不可單獨當作完整主題包。

```json
{
  "model": "solar_shadow",
  "model_version": 1,
  "parameters": {"height": 1, "angles": [30, 60]},
  "interactions": ["manipulate", "simulate", "compare", "sequence", "teach"],
  "strategy_ids": ["inquiry", "teach_back"],
  "cooperation": "roles",
  "rubric_id": "shadow_comparison_v1"
}
```

- `model` 與 `model_version` 必須已登錄。`solar_shadow` 只接受有限正高度與非空、不重複且落在 (0, 90] 的角度。`evidence_cards` 的 `parameters` 改用 `card_ids`，引用本題有出處的卡片。選項沿用 [通訊限制](protocol.md)，不傳私有答案。
- `interactions`、`strategy_ids` 為非空、不重複的核可 ID 清單。至少一種策略須能在關閉 AI 時完成。`cooperation` 引用[合作模式](cooperation-modes.md)，分工模式必須涵蓋每個必要控制項。`rubric_id` 指向包內有版本的判準，含預測正解、證據集合或順序及給分規則 ID。給分規則僅能引用既有判定，不可指定獎勵。判準是正解與證據順序的唯一來源，活動以 ID 參照，不能另寫第二份答案。
- 題號在包內唯一。重點在所屬概念內解析，變式必須同概念、同重點且換實質情境。變式可引用獨立的終端題，不能遞迴產生變式。判準存於包層 `rubrics`，終端題存於 `variants`，兩者預設空陣列。引用需存在、唯一且與活動相容。

同一套欄位在[港史案例](activity-system.md)可改用以下設定。卡片 ID 指向該活動的公開資料，揭曉後才可翻閱。多人角色由登錄的模型與模式共同決定。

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
