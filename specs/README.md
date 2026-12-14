# 規格（Spec-Driven Development）

> 索引修訂 1.3（2026-12-14）· EAI 與 EXT 均待審閱

本專案採**規格驅動開發**：規格是唯一依據，程式依規格實作。要改功能，先改規格、再改任務、最後寫程式。

先讀[完整遊戲交付與模組依賴](game-delivery.md)。P0、P1、P2 表示開發先後，完整交付需涵蓋全部模組及跨模式驗收。另見[登島、節奏、AI 互動與回訪驗收](player-journey.md)。

## 島嶼探險 AI 擴充（2026-12-14，待審閱）

先讀 [需求 §5.11](requirements.md) 與下列兩份草案，再依 [任務表 EAI](tasks.md) 執行 TDD。以下草案描述後續工作，未啟用時沿用現行契約。協定實作時須將測試、共享模型及兩端行為一起交付。

| 規格 | 範圍 |
| --- | --- |
| [SPEC-EXP-LAB](expedition-lab.md) | **P0 權威規格**：日影委託、個人與小組狀態機、雙人情境推演及驗收案例 |
| [SPEC-EXP-SYNC](expedition-sync.md) | **P0**：鍵表、重送與版次、版本協商、延後結算、關主隱私、重連順序、壓測門檻 |
| [ADR 0001](../docs/adr/0001-expedition-unit-of-work.md) | **P0**：探險動作的交易模型（plan → commit → apply） |
| [SPEC-EXP-AI](expedition-ai.md) | P1 為主：3D 委託、AI 學徒與村民、任務導演、迷霧怪、關主、1–4 人同島及驗收案例 |
| [SPEC-EXP-LEARN](expedition-learning.md) | 個人與團隊歸因、航海日誌、圖書塔、複習與驗收數值 |

## 島嶼探險擴展性（EXT，待審閱）

[需求 §5.12](requirements.md) 與 [EXT 任務表](tasks.md) 定義實作範圍。先讀第一份規格的自然與歷史對照案例。P0 沿用單程序和單檔教材，P1 在首版之後分批驗證。

| 規格 | P0 首版 | P1 後續 |
| --- | --- | --- |
| [SPEC-ACT](activity-system.md) | 日影盤與教具介面 | 活動登錄、共用證據卡與港史島 |
| [SPEC-PACK](content-pack.md) | 教材驗證、版本與舊檔相容 | 分檔匯入及教師編輯器的匯出格式 |
| [SPEC-STRATEGY](teaching-strategies.md) | 學習摘要與規則回饋 | 導演、策略、生成敘事與成效比較 |
| [SPEC-EVENT](learning-events.md) | 行為、評量、分母與版本相容 | 跨科資料驗證 |
| [SPEC-COOP](cooperation-modes.md) | 1–4 人自由探索與單一控制權 | 動態分工、線索、同步、互教及集體決策 |
| [SPEC-WORLD](world-progression.md) | 本島、本人與存檔邊界 | 雙方主題包認可的角色回憶 |

儲存及背景服務見[架構 §12](architecture.md)與[介面 §16](interfaces.md)。新增活動若超出現有訊息能力，須先修訂協定並補齊兩端測試。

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
