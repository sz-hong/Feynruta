# 規格（Spec-Driven Development）

本專案採**規格驅動開發**：規格是唯一依據，程式依規格實作。要改功能，先改規格、再改任務、最後寫程式。

## 島嶼探險 AI 擴充（2026-12-14，待審閱）

先讀 [需求 §5.11](requirements.md) 與下列兩份草案，再依 [任務表 EAI](tasks.md) 執行 TDD。以下草案描述後續工作，未啟用時沿用現行契約。協定實作時須將測試、共享模型及兩端行為一起交付。

| 規格 | 範圍 |
| --- | --- |
| [SPEC-EXP-AI](expedition-ai.md) | 3D 委託、AI 學徒與村民、任務導演、迷霧怪、關主、1–4 人同島及驗收案例 |
| [SPEC-EXP-LEARN](expedition-learning.md) | 個人與團隊歸因、航海日誌、圖書塔、複習與驗收數值 |

## 規格清單

| 檔案 | 編號 | 內容 | 狀態 |
| --- | --- | --- | --- |
| [requirements.md](requirements.md) | SPEC-REQ | 需求：課程規定對照、範圍分層、功能與非功能需求 | 已核可 |
| [game-rules.md](game-rules.md) | SPEC-RULES | 遊戲規則 | 已核可 |
| [architecture.md](architecture.md) | SPEC-ARCH | 系統架構：子模組、介面、Client／Server 運作流程、部署與資安防護 | 已核可 |
| [protocol.md](protocol.md) | SPEC-PROTO | REST 與 WebSocket 協定、錯誤碼、循序圖 | 已核可 |
| [data-model.md](data-model.md) | SPEC-DATA | 記憶體狀態、SQLite 資料表、主題包格式 | 已核可 |
| [client-ui.md](client-ui.md) | SPEC-UI | PySide6 畫面、合法性檢查、連線狀態 | 已核可 |
| [ai.md](ai.md) | SPEC-AI | AI 模組（M2） | 已核可 |
| [expedition.md](expedition.md) | SPEC-EXP | 島嶼探險（RPG 爬塔），取代築橋對戰與速橋（v9 已移除） | 已確認 |
| [naval.md](naval.md) | SPEC-NAVAL | 海上砲戰（競爭模式，兩隊各一艘船，答對才能開砲；取代寶藏競速島） | 已確認 |
| [tasks.md](tasks.md) | SPEC-TASKS | 實作任務與完成條件 | 進行中 |
| [deployment.md](deployment.md) | SPEC-DEPLOY | 安裝、部署與操作：Server／Client 啟動、多台電腦連線、AI 設定、主題包、壓力測試、資安與防濫用、測試、CI／CD 與 Docker、正式環境（Render） | 已確認 |
| [report-outline.md](report-outline.md) | SPEC-REPORT | 書面報告對照 | — |

## 不可違反的原則

1. **符合課程規定**（`docs/期末專題.pdf`）：Server 與 Client 以 Python 撰寫；Server 8 項、Client 5 項、書面報告 6 章都要能對應到規格（對照表見 requirements §2）。
2. **學習方法優先**：每條遊戲規則都要服務一個學習步驟；不能對應學習步驟的遊戲元素不做。
3. **複雜度預算**：玩家需要記住的規則不超過 12 條（game-rules §1）。
4. **第一層不依賴 AI**：M1 不用 AI 就能完整遊玩並滿足課程規定；AI 永遠有備案。
5. **Server 權威**：狀態、判定、計分都在 Server；狀態機與計分是不依賴網路的純邏輯。
6. **心理安全與個資**：不公開是誰講錯；個人押注只有本人可見；最少蒐集。

## 修改流程

1. 在對應的規格檔修改，並在檔頭更新版本。
2. 若影響需求編號，更新 [requirements.md](requirements.md) 與 [tasks.md](tasks.md)。
3. 協定有變動時，同步修改 `shared/protocol.py`。
4. PR 說明列出修改的規格與需求編號。

## 其他文件

| 檔案 | 內容 |
| --- | --- |
| `docs/期末專題.pdf` | 課程規定（原始文件） |
| `docs/第5組 期末專題企劃書.docx` | 企劃書（原始文件） |
| `docs/literature-review.md` | 學習研究與遊戲設計文獻整理（APA），書面報告「文獻」與「參考文獻」來源 |
| `docs/evaluation-final.md` | 規則經七輪多角色模擬評估的結果與限制 |
