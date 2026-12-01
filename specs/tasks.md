# 規格：實作任務

> 規格編號：SPEC-TASKS · 版本：1.1（2026-11-30）
> 每個任務對應需求編號；**完成條件**通過才能打勾。修改規格時，同步更新這份任務表。

狀態：⬜ 未開始 · 🟨 進行中 · ✅ 完成

## M0：專案骨架

| 任務 | 對應 | 完成條件 | 負責 | 狀態 |
| --- | --- | --- | --- | --- |
| T0.1 建立 `backend/`、`client/`、`shared/`、`content/` 目錄與 `pyproject.toml`（或 requirements） | ARCH §8 | 兩邊都能啟動空白程式 | 雙方 | ✅ |
| T0.2 `shared/protocol.py`：外層格式、全部訊息模型、錯誤碼 | PROTO §3–7 | Server 與 Client 都匯入同一份；單元測試驗證範例訊息 | 後端 | ✅ |
| T0.3 `config.py` 與 `.env` 範本 | ARCH §3 | 參數集中、`.env` 不進版本控制 | 後端 | ✅ |
| T0.4 測試框架（pytest、pytest-asyncio、pytest-qt） | NFR-5 | CI 或本機一鍵跑測試 | 雙方 | ✅ |

## M1：期末必做（不需 AI）

### Server

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| T1.1 SQLite 與帳號：使用者存 DB、bcrypt 雜湊、`asyncio.to_thread` | FR-ACC-1、2 | 現有 `auth/router.py` 的記憶體明文密碼改為 DB＋雜湊；測試通過 | ✅ |
| T1.2 登出、同帳號重複登入踢除（`KICKED`） | FR-ACC-3、4 | 測試：新登入後舊連線收到 `KICKED` | ✅ |
| T1.3 `/ws` 依協定改寫：`AUTH {token}` 放在 payload、回 `RESULT`；5 秒逾時 | PROTO §3 | 現有 `realtime/ws.py`（以 username＋token、回 `AUTH_OK`）改為協定格式 | ✅ |
| T1.4 ConnectionManager：送出佇列、依 audience 分送 | ARCH §5.1 | 單元測試 | ✅ |
| T1.5 主題包載入與驗證；完成「季節」主題包 3 個概念 | FR-PACK-1、2 | 啟動時驗證；格式錯誤無法啟動 | ✅ |
| T1.6 大廳：建立、加入、選隊、離開、缺額、清單、開始 | FR-LOB-1～6 | 兩個 Client 可配對並開始 | ✅ |
| T1.7 狀態機：8 步、步驟通知、合法性、石頭全隊送出後公開 | FR-GAME-1～5 | 純邏輯單元測試涵蓋每一步與每種錯誤碼 | ✅ |
| T1.8 插旗與討論、私有迷霧講法 | FR-GAME-7、8 | 測試：隊友收不到彼此的迷霧標示 | ✅ |
| T1.9 對照模式判定：答案卡、自評、質疑、揭曉 | FR-JUDGE-1、FR-GAME-6 | 不經 AI 跑完一場 | ✅ |
| T1.10 交錯、修復、結算 | FR-GAME-9、10、12 | 結算畫面數字與手算相符 | ✅ |
| T1.11 計分模組（純函式） | FR-SCORE-1～3 | 單元測試涵蓋 game-rules §7 每一列與期望值檢查 | ✅ |
| T1.12 斷線、暫停、重連、`SESSION_SYNC` | FR-CONN-1～4 | 測試：斷線 60 秒內重連可繼續；逾時處理正確 | ✅ |
| T1.13 事件紀錄寫入 SQLite | FR-STATE-2 | 可從 `events` 重建一場流程 | ✅ |
| T1.14 燈塔（主題包內建提示）、貼上偵測處理 | FR-GAME-11、13 | 貼上的石頭不給講的光點 | ✅ |

### Client

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| T1.20 PySide6 主程式、畫面切換、規則卡 | FR-UI-1、6 | 啟動後顯示登入畫面 | ✅ |
| T1.21 登入、註冊、登出 | FR-UI-2 | 錯誤碼顯示白話說明 | ✅ |
| T1.22 `QWebSocket` 網路層：AUTH、`req_id`、送出佇列、ping、自動重連 | FR-UI-5、FR-CONN-5 | 關掉 Server 再開，Client 自動恢復 | ✅ |
| T1.23 Store：依 Server 訊息更新狀態、發 signal | ARCH §5.4 | 單元測試：餵入訊息序列得到正確狀態 | ✅ |
| T1.24 大廳與場次大廳（缺額顯示） | FR-UI-3 | 另一 Client 加入後 1 秒內更新 | ✅ |
| T1.25 遊戲工作台各步驟畫面 | client-ui §2 | 兩個 Client 可完整玩完一場 | ✅ |
| T1.26 合法性檢查 `validate.py` | FR-UI-4 | 單元測試涵蓋 client-ui §3 每一列 | ✅ |
| T1.27 2D 揭曉動畫、結算畫面 | FR-UI-7 | 依 `order` 逐句揭曉 | 🟨（結算畫面與逐句上色已完成；推車動畫待做） |
| T1.28 中文輸入法與字體放大檢查 | FR-UI-8 | 注音可輸入 | ✅ |

### 整合

| 任務 | 完成條件 | 狀態 |
| --- | --- | --- |
| T1.30 兩台電腦在同一區網完整跑 2 對 2（或 1 對 1）一場 | 課程 Server 1–8、Client 1–5 全部可展示 | 🟨（自動化端對端測試 `client/tests/test_e2e.py` 已通過；兩台實體電腦的展示待做） |
| T1.31 異常測試：拔網路線、關閉 Client、同帳號重複登入 | FR-CONN 全部通過 | 🟨（斷線、重連、寬限逾時、重複登入已有自動化測試；實體拔網路線待做） |

### M1 實作說明

- 判定採**對照模式**（作者自評、對手可質疑）；修復內容在 M1 視為修好（M2 由 AI 判定）。
- M1 的問題不判深度，每個被回答的問題 +1 光點。
- 新手迷霧講法以「選擇錯誤原因」作答，選對算插中（亮度 +1、光點 +2）。
- 3D 揭曉屬 M2；M1 以 2D 清單逐句上色呈現揭曉結果。

## M2：AI 特色

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| T2.1 `ai/client.py`：逾時、3 次重試、`AI_STATUS`、假 AI | ai §2、§3；IFACE §4.2 | 測試：假 AI 失敗 3 次後切換對照模式 | ✅ |
| T2.2 `verify_bridge`、`verify_repair` 與提示詞 | FR-JUDGE-2；IFACE §4.3 | 5 組測試輸入結果合理 | 🟨（程式、提示詞與每份 5 組測試輸入已完成；需金鑰以 `python -m backend.ai.eval_prompts` 實跑檢查） |
| T2.3 背景驗證（石頭送出即開始） | game-rules §13.1 | 討論結束時結果已到則直接揭曉 | ✅ |
| T2.4 `judge_question`、`generate_fog`（`hint` 維持主題包） | ai §1 | 有備案 | ✅ |
| T2.5 AI 學徒補位（寫、問、答；範本實作） | game-rules §5.10；IFACE §4.5、§4.7 | 1 對 1 加學徒補成 2 對 2 可完成一場 | ✅ |
| T2.6 3D 揭曉：`reveal.html` + `QWebChannel` | client-ui §5；IFACE §4.9 | 離線可播放；可切回 2D | ✅ |
| T2.7 申訴 `APPEAL` | FR-JUDGE-4；IFACE §4.6 | 第三次回 `APPEAL_LIMIT` | ✅ |

### M2 實作說明

- 判定模式：Server 設定了 AI（`FEYNRUTA_AI=claude` 或有 `ANTHROPIC_API_KEY`）時所有場次採 AI 驗橋，否則維持對照模式。AI 失敗一律退回對照模式。
- 燈塔提示維持主題包內建；AI 學徒以範本實作（ai.md §1）。
- 3D 揭曉在沒有 WebGL 的電腦上顯示文字說明，可切回 2D。

## M3：課後學習

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| T3.1 學習紀錄：`learning_report`、`replay_data`、新資料表 | FR-HIST；IFACE §5.3、§5.5 | 場次結束後可從資料庫重播 | ✅ |
| T3.2 速橋單人模式（學徒對手、單一押注與抽查、預習短文） | FR-SOLO；game-rules §3.5 | 一個人可玩完一場 | ✅ |
| T3.3 過渡、熟練階段與升降、無提示探測 | FR-STAGE；game-rules §10 | 測試涵蓋三階段的迷霧計分與升降條件 | ✅ |
| T3.4 錯題本、第 1／7 天再挑戰、固定間隔複習 | FR-REVIEW；game-rules §6 | 注入時鐘的測試：到期再挑戰給光點 | ✅ |
| T3.5 12 枚獎章 | game-rules §8 | 每枚的門檻有測試 | ✅ |
| T3.6 REST：歷史、重播、學習歷程、複習 | protocol §2 | 重播不顯示對手作者；非成員 403 | ✅ |
| T3.7 Client：速橋、學習歷程頁、階段相關畫面 | IFACE §5.7 | 冒煙測試與端對端測試 | ✅ |
| T3.8 AI 燈塔提示、AI 版學徒、更正卡朗讀、語音輸入 | ai §1；client-ui §5 | — | ⬜（延後） |

### M3 實作說明

- 速橋：學徒當對手、建立後立即開始；玩家只需回答學徒的 2 題。「明天提醒你再挑戰」改為自動寫入錯題本，在學習歷程頁「複習」分頁顯示（沒有推播通知）。
- 階段以場次第一個概念所在章節為準；探測場以熟練條件遊玩，兩條抽查都講對才算通過。
- 主題包新增熟練用的迷霧段落（0 句錯與 2 句錯各一段）。

## 3D 遊戲化 Client（2026-12-02）

對應 requirements §8 2026-12-02、FR-UI-1、client-ui 2.0、interfaces §3.3。

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| T5.1 `GameBridge`、新 `MainWindow`（全視窗 3D 頁面）、`GameState.to_dict()`；移除舊 Qt 畫面 | IFACE §3.3 | slot 與事件有 pytest-qt 測試；e2e 仍可玩完整場 | ✅ |
| T5.2 3D 場景骨架、HUD 元件、mock bridge；開場、登入、註冊 | client-ui §1 | 瀏覽器 `index.html?mock` 可操作 | ✅ |
| T5.3 大廳群島、建立場次、速橋設定、場次大廳 | client-ui §1 | 兩個 Client 可配對並開始 | ✅ |
| T5.4 遊戲 8 步、AI 判定中、暫停與斷線、揭曉、結算 | client-ui §2、§5 | 兩個 Client 在 3D 畫面玩完一場 | ✅ |
| T5.5 學習歷程、重播、規則卡 | client-ui §1；IFACE §5.7 | 可重播歷史場次、再挑戰 | ✅ |

## M4

依 [requirements.md](requirements.md) §5.10 展開，M3 完成後再細分任務。

## 開發流程（規格驅動）

1. 需要改功能時，**先改規格**（requirements → protocol／architecture／game-rules），在 PR 說明中寫出改了哪些需求編號。
2. 更新本任務表。
3. 先寫測試（依驗收條件），再寫程式。
4. PR 標題或說明註明任務編號（如 `T1.7`）。
