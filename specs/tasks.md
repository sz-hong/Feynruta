# 規格：實作任務

> 規格編號：SPEC-TASKS · 版本：1.2（2026-12-13）
> 文件修訂 1.6（2026-12-14）· [島嶼探險 AI](expedition-ai.md) 與[擴展性設計](activity-system.md)為待實作規格，原有版本與核可範圍不變。
> M0–M3 的任務表是當時的紀錄；築橋對戰、速橋、AI 學徒、申訴與 3D 揭曉已在 v9 移除（expedition.md §15），對應任務保留 ✅ 作為歷史。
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
| T2.4 `judge_question`、`generate_fog`（`hint` 維持主題包） | ai §1 | 有備案 | ✅（v9 起 `judge_question` 移除；`generate_fog` 在 S1 接回島嶼探險） |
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
| T3.6 REST：歷史、重播、學習歷程、複習 | protocol §2 | 重播不顯示對手作者；非成員 403（探險場次的非成員沒有自己的 visits，實際先回 404 `ROOM_NOT_FOUND`，見 `backend/main.py:608-616`） | ✅ |
| T3.7 Client：速橋、學習歷程頁、階段相關畫面 | IFACE §5.7 | 冒煙測試與端對端測試 | ✅ |
| T3.8 AI 燈塔提示、更正卡朗讀、語音輸入 | ai §1；client-ui §5 | — | ⬜（延後；v9 取消的是補位用的 AI 學徒，2026-12-14 的教學用學徒另列 EAI-01，屬 P1） |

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

## R1：規則 v8 精簡改版與多模式（第一階段）

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| R1.1 規格：規則 v8、協定 3.0、介面 §6 | game-rules v8 | 規格核可 | ✅ |
| R1.2 協定與築橋類狀態機（5 步、挑戰、速橋藏錯） | IFACE §6.1–6.4 | 測試涵蓋每一步與每種錯誤碼 | ✅ |
| R1.3 抓冒牌句 `HuntGame`（v10 移除） | IFACE §6.5 | 三種難度的計分有測試 | ✅ |
| R1.4 每日一橋 `DailyGame` 與題目產生 | IFACE §6.6、§6.8 | 注入時鐘的測試：到期錯題與概念 | ✅ |
| R1.5 大廳與 Hub 的四種模式 | IFACE §6.7 | 每種模式都能透過 WebSocket 玩完一場 | ✅ |
| R1.6 學習紀錄與獎章更新（新手／熟練、迷霧獵人、每日一橋） | IFACE §6.8 | 每枚獎章的門檻有測試 | ✅ |
| R1.7 Client：大廳模式按鈕、挑戰／抓冒牌句／每日一橋畫面、規則卡 | IFACE §6.9 | 冒煙測試與端對端測試 | ✅ |
| R1.8 第二階段：真假大考驗 `FibGame`、大廳、Client | game-rules v8 §5.5；IFACE §7 | 2–6 人透過 WebSocket 玩完一場；擋下太接近的說法 | ✅ |
| R1.9 群島大廳：每個模式與功能一座島，看板顯示即時資訊 | client-ui §1 | 瀏覽器預覽與 3D Client 都能點島進入各模式 | ✅ |
| R1.10 卡片引導作答（第一階段）：押、講、修、結算改成一張一張的卡片 | client-ui §2.1 | 瀏覽器預覽可用卡片走完押→講→修→結算，協定不變 | ✅ |
| R1.11 卡片引導作答（第二階段）：挑戰、自評、抓冒牌句、每日一橋、真假大考驗 | client-ui §2.1 | 同上 | ✅ |
| R1.12 港口裡的船：每個在大廳的玩家一艘船，可以開船、登島；場次小島移到主群島外圍 | protocol §5.1；client-ui §1.1 | 兩個 Client 互相看得到船並同步移動；進場次後船消失 | ✅ |

## E：島嶼探險（RPG 爬塔，取代築橋對戰與速橋）

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| E1 規格：島嶼探險、協定、主題包格式、存檔 | SPEC-EXP | 確認 | ✅ |
| E2 Server：島的產生、`ExpeditionGame`、判定與信心計分、關主戰、存檔、學習紀錄 | SPEC-EXP §3–§13 | 單元測試涵蓋每種遭遇、關主戰、通關；WebSocket 建立、加入、移動同步、存檔接續 | ✅ |
| E3a Client：探險港與外圍探險島、3D 探險島、遭遇場景、題目卡、HUD、小地圖、過場 | SPEC-EXP §14、client-ui §1.2 | 瀏覽器預覽從登島玩到打倒關主；PySide Client 連真的 Server 建立、加入、作答、離開後從存檔接續 | ✅ |
| E3b 移除 bridge／solo（Server、協定、AI 提示詞、Client、測試） | SPEC-EXP §15 | 其他模式與學習紀錄的測試全過；學習紀錄的 API 測試改用探險；真的 Server＋PySide Client 兩人同島 | ✅ |
| E4 多人：位置同步、遭遇占用、互問、隊友名單 | SPEC-EXP §7、§11 | 兩個 Client 同島完成一次互問 | ✅ |
| E5 收尾：航海日誌、獎章對應、README、數值調整 | SPEC-EXP §9、§13 | 完整試玩一座島 | ✅ |

## K：競爭模式

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| K1 寶藏競速島（各自為戰搶寶箱） | — | 已由海上砲戰取代並移除；舊的歷史紀錄仍可在圖書塔查看 | ✅ |
| N1 Server：`NavalGame`、協定、大廳（選船）、Hub 時鐘、學習紀錄 | SPEC-NAVAL §2–§7 | 單元測試涵蓋射界、開船限速、掌舵、開砲／修船／炸膛、齊射、打沉、時間到、斷線、棄權；WebSocket 建立到結束 | ✅ |
| N2 Client：砲戰海域、兩艘船的等候室、3D 砲戰畫面、砲位面板、特效、結算、瀏覽器預覽 | SPEC-NAVAL §7–§8 | 瀏覽器預覽從建立玩到結算；兩個 PySide Client 連真的 Server 開船、作答 | ✅ |
| N3 規格、README、規則卡 | SPEC-NAVAL | 文件與實作一致 | ✅ |

## UX：體驗重整（2026-12）

主軸：把一個概念講到別人懂（講 → 被問 → 修）。只改 Client 的項目照 client-ui §1.5；村民反問與當場修會改 Server，照 expedition 與 protocol 的對應章節。

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| G1–G12 第一次 5 分鐘：主軸句、引導航線、下一步提示列、港口減字、情境式按鍵提示、村長泡泡、HUD 分階段、吹牛大會減字、Esc／Enter、用詞表、規則卡瘦身、沿用修正 | client-ui §1.5 | 新帳號從登入到在探險島送出第一個答案：必讀文字 ≤ 120 字、確認鍵 ≤ 2 次；港口第一次 ≤ 8 個文字區塊、探險第一次登島 ≤ 6 個 HUD 區塊；單人進吹牛大會 ≤ 1 次點擊就能打字 | ✅ |
| C1–C6 主軸重整：下一步指向村民、村民反問、當場再講一次、信心按鈕標得失、吹牛大會 primer／錯在哪／概念紀錄、規格清理 | expedition §4.2、§11；protocol（FIB、`EXP_TALK`）；game-rules §1；client-ui §1.2 | 單元測試：反問有迷思與沒有迷思兩種、重講寫入學習紀錄（API）、吹牛大會 primer／錯在哪／概念紀錄、重連回到同一步；既有的開門、權重、計分測試不改就通過；真 Server 走查 | ✅ |
| uxredesign Rework 1（R1–R13）：反問加成每位村民每次登島一次且不算區域燈火、AI 結果比對請求 id、反問自動比對要命中關鍵、判定中可先離開、Enter 不按到刪除、吹牛大會自動換座位、標籤避讓與按鍵提示、答錯卡背景、講對了橫幅、靜音與減少動態 | expedition §3、§4.2、§11；client-ui §1.5.1 | 單元測試（同一村民 8 輪燈火最多 +1 且開門不變、舊 AI 結果丟掉、R5 例句不判 ok、判定中 skip、interact 失敗保留下一步、紀錄依時間排序、吹牛大會換座位）；mock 走查截圖 | ✅ |
| uxredesign RUN-004（M1–M6、D1）：聽眾的反應、講懂了計量、下一步講／修／拆、出航目的、HUD 分階段、概念・重點；D1 每區村民數 ≥ min(3, 重點數) | expedition §3、§11；client-ui §1.5.1；requirements §8 | 200 個 seed 的村民數與保底上限、舊存檔讀取、`EXP_STATE.understood`；first_run 量測；mock 走查 | ✅ |
| uxredesign RUN-005（P1–P7）：畫質預設低、每日一橋準備中、回港位置、左上角對齊、講懂了分母、出航框佔位字、反問加成存檔 | client-ui §1.3、§1.5.1、§1.5.2；protocol §5.1；expedition §4.2、§11 | 回港位置單元測試（每座島、遠離島、第一次進港、離線、伺服器重啟）與 WebSocket 測試；每日一橋狀態順序測試；`talk_bonus` 存檔測試；講懂了 n/n；1280×720、1366×768 左上角截圖；first_run 量測 | ✅ |
| uxredesign RUN-006（F1–F3）：引導中船在畫面中間偏下、邊緣箭頭指向探險港 | client-ui §1.5 G2、§1.5.3 | mock 與真 Server：4 個出生點（西、中、東、最東）× 1280×720、1366×768 的船螢幕座標；引導中從每日一橋、獎章島回港；非引導帳號不變；first_run | ✅ |
| F1–F6 手感與回饋：依鏡頭方向開船與停船距離、走路加減速與鏡頭、音效與環境音樂、答題回饋、升等與獎章演出、結算先講講對了什麼、樹葉邊緣與島岸 | client-ui §1.6 | 任何方向開船按鍵與畫面方向一致、放開後滑行 ≤ 3.2；7 種音效＋2 首音樂可觸發、有靜音且記住、素材 CC0 且大小符合；減少動態設定下不播動畫；低畫質 draw calls 與三角形數 ≤ +10% | ✅ |

## S：規格與程式對齊（2026-12-13）

| 任務 | 對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| S1 `generate_fog` 接回島嶼探險：開島時每區請求一段，和主題包段落輪流出，背景進行、失敗不通知 | expedition §12.1；ai §1；IFACE §14 | `backend/tests/test_expedition_ai_fog.py`：請求內容、檢查不合格丟掉、重試換 AI 段落、關主戰可用、失敗不廣播 | ✅ |
| S2 Client 互問問題卡與協定一致（加上比較、如果） | expedition §7；IFACE §3.1 | `client/tests/test_expedition_client.py`：`PEER_CARDS` 等於協定的 `card` | ✅ |
| S3 規格對齊目前程式：architecture、data-model、requirements、interfaces §1–§3、ai、protocol、client-ui、game-rules §6、expedition、deployment | — | 每份規格描述的模組、資料表、訊息、需求都在程式中存在 | ✅ |

## EAI：島嶼探險 AI 擴充、同島合作與學習分析（待審閱）

### P0 驗收範圍（2026-12-14 PM 決定；尚未排程）

PM 回覆後，P0 收斂為「一位村民、一個日影盤，每組 1–4 人」（PM 第二輪修訂），權威規格為 [SPEC-EXP-LAB](expedition-lab.md)、[SPEC-EXP-SYNC](expedition-sync.md)、[ADR 0001](../docs/adr/0001-expedition-unit-of-work.md)。本段只列 P0 必須通過的驗收案例，**不是實作排程**；規格複審並經產品負責人核可後，才另訂開發計畫。

| 範圍 | P0 驗收案例 | 對應任務 | 承接模組與剩餘驗收（[SPEC-DELIVERY](game-delivery.md)） |
| --- | --- | --- | --- |
| 日影委託、個人與小組狀態機、1–4 人情境與參數化矩陣、發起人遞補、探針 | AC-LAB-01–18、20–37（P0 版取代 AC-EAI-03、AC-EAI-12） | EAI-03、EAI-12、EXT-05（僅單一控制權） | G02、G04 → G09：動態四角色、分流與原 AC-EXT-05a、05b；AC-FLOW-01 |
| 鍵、重送與版次、版本協商、延後結算、重連、關主隱私、注入時鐘、壓測 | AC-SYNC-00a、00b、01–06、06a–06d、07–31、31a、31b、32–43 | EAI-04（僅場景成果）、EAI-07（關主隱私與集合，AC-SYNC-32–34、34a）、EAI-10、EXT-07a/b | G01 → G06：村民與支線；G08：關主個人化；G09：可替換儲存 |
| 交易模型 | ADR 0001 §9（AC-SYNC-00a、00b，並由 AC-SYNC-04、10、16、17、26、30、31 驗證） | EXT-07 | G01 → G09：第二種儲存 |
| AI（P0 不新增 LLM 呼叫） | AC-AI 中標為 P0 者（含迷霧來源 AC-AI-01–04、`queue_full`） | EAI-10 | G01 → G05 學徒、G07 導演、G08 精英追問、G10 回顧的生成路徑；其餘 AC-AI 保留 |
| 教材 | AC-EXT-02a–02d | EXT-02 | G02 → G09：第二種模型、分檔、港史教材（EXT-08） |
| 學習事件與分析 | AC-EXT-04a–04d、AC-EAI-10、11a–11c、13a、13b、13c-1～13c-3、13d-1、13d-2、13e、13f、13g（P0 部分） | EXT-04、EAI-11、EAI-13 | G03 → G10：〔P1〕標示、圖書塔與回訪；G11：語音分列；AC-FLOW-02、04 |
| 規則策略 | AC-EXT-03p | EXT-03（僅規則） | G02 → G07：可替換策略與導演 |

- **不以 P0 結案**：P0 通過只勾選已驗收的部分；EAI-03、EAI-12、EXT-05 等整列要等承接模組的剩餘驗收與 AC-FLOW-01–04 都通過才打勾（PM 第三輪）。
- **前置缺陷**：sz-hong/Feynruta#73（D1／D7 輪次）、sz-hong/Feynruta#74（`learner_model` 讀截斷日誌）納入學習分析的回歸，應在 EAI-13 之前修正。
- **P1／P2，不在 P0**：AC-EAI-01、02、05、06、08（P1）、09（P2）；AC-EXT-03a/b、05a/b、06a/b、08a/b；以及 ai.md §8 的 `exp_dialogue` 前置條件。
- 編號 AC-LAB-19 保留未用。（AC-AI-22 已於 [AI 契約](ai.md) 定義，屬 P1。）


規格見 [玩法與 AC-EAI-01 至 10、12](expedition-ai.md)、[分析與 AC-EAI-11、13](expedition-learning.md) 和 [介面 §15](interfaces.md)。本表列將來的實作任務，尚未撰寫新測試或實作。每項先提交會因缺少指定行為而失敗的測試，再實作至通過，最後重構並重跑回歸。測試檔名可在實作時按模組拆分。

| 任務 | 需求與驗收 | 先寫的測試及完成條件 | 狀態 |
| --- | --- | --- | --- |
| EAI-01 隨行學徒 | FR-EAI-01 / AC-EAI-01 | `test_expedition_companion.py` 驗證未學、練習中、可示範，收起、換人、求助及無模型通關。 | ⬜ |
| EAI-02 反問 | FR-EAI-02 / AC-EAI-02 | 擴充 `test_expedition_talk.py`，測三種意圖、跳過、加成上限、備案及遲到回覆。 | ⬜ |
| EAI-03 日影委託 | FR-EAI-03 / AC-EAI-03 | `test_expedition_lab.py` 先測角度邊界、預測鎖定、修正、替代文字途徑、道具與歸零。Client 測低畫質、鍵盤、離開復原、無文字完成。 | ⬜ |
| EAI-04 NPC 與世界 | FR-EAI-04 / AC-EAI-04 | `test_expedition_memory.py` 讀舊檔、同時完成、晚到、重連、新島與 fresh。伺服器重啟不帶回失效的鎖。 | ⬜ |
| EAI-05 支線變化 | FR-EAI-05 / AC-EAI-05 | `test_packs.py` 與 `test_expedition_quests.py` 驗證錯誤引用、無候選、種子重現、情境去重與題目凍結。 | ⬜ |
| EAI-06 證據攻防 | FR-EAI-06 / AC-EAI-06 | 擴充 `test_expedition_ai_fog.py`，保留初次用原題、重試換段，驗證反問上限、更正、跳過及單次結算。 | ⬜ |
| EAI-07 合作關主 | FR-EAI-07 / AC-EAI-07 | `test_expedition_coop.py` 參數化一般房和擴充房，測同型異題、提前勝利、重連投影、退出與回合上限。舊房保留原斷言。 | ⬜ |
| EAI-08 導演 | FR-EAI-08 / AC-EAI-08 | `test_expedition_director.py` 用假時鐘與固定種子，測優先序、閒置例外、候選空集合、同島不同建議與關卡不變。 | ⬜ |
| EAI-09 語音選用 | FR-EAI-09 / AC-EAI-09 | `client/tests/test_expedition_voice.py` 注入假裝置，測拒絕、取消、斷線、靜音、確認及只傳一次文字，CI 無麥克風可跑。 | ⬜ |
| EAI-10 AI 及版本相容 | FR-EAI-10 / AC-EAI-10 | `test_protocol.py`、`test_api_ai.py`、`test_security.py` 測版本協商、清檔前拒絕、跨玩家快取、注入與限額。背景逾時仍可從登入走到通關。 | ⬜ |
| EAI-11 節奏與試玩 | FR-EAI-11 / AC-EAI-11a、11b | `test_expedition_metrics.py` 驗證計時、接觸人次去重、自發與指定回訪。實際試玩另存報告，不以 CI 代替。 | ⬜ |
| EAI-12 多人教具 | FR-EAI-12 / AC-EAI-12 | `test_expedition_lab_coop.py`、`test_expedition_api.py`、`client/tests/test_e2e.py` 覆蓋 1–4 人、搶占、舊版次、重送、接手、分流、觀摩、離線、復原及兩組同時操作。檢查每人實收訊息。 | ⬜ |
| EAI-13 學習分析 | FR-EAI-13 / AC-EAI-13a–13e | `test_expedition_analysis.py`、`test_learning_review.py` 及 Client 測試覆蓋數值、空值、跨趟去重、部分正確、雙來源複習、舊檔、越權及結算一致性。 | ⬜ |

**交付次序**　依[完整遊戲交付表](game-delivery.md)安排。跨批次任務逐項保留驗收，通過第一批不代表整列完成。

**回歸**　CI 沿用 `QT_QPA_PLATFORM=offscreen FEYNRUTA_AI=fake pytest -q`。另以 AI 關閉、正常、逾時三種環境驗收同一委託；單人、雙人真 Client 及四人 WebSocket 各走一次。三種環境都要能完成並產生個人報告。一般房、其他模式、舊存檔與原有學習歷程不可退化。

## EXT：島嶼探險擴展性（待審閱）

對應 [需求 §5.12](requirements.md)。EXT 是 EAI 實作時要驗證的共用行為，不另建第二套房間、導演或計分。每一階段先補會失敗的案例，再做最小實作，重構後重跑 EAI 回歸。下列為規劃中的測試，未實作維持 ⬜。

| 任務 | 需求與驗收 | 先寫的測試及完成條件 | 狀態 |
| --- | --- | --- | --- |
| EXT-01 活動 | FR-EXT-01 / [AC-EXT-01a、01b](activity-system.md) | `test_activity_registry.py` 用替身測登錄、重複、非法狀態及模型隔離，沿用 EAI-03 的雙端回歸。 | ⬜ |
| EXT-02 教材 | FR-EXT-02 / [AC-EXT-02a、02b](content-pack.md) | `test_packs.py` 對照原包、版本 2、參照失敗與摘要。P1 再加入分檔等價及目錄隔離測試。 | ⬜ |
| EXT-03 策略 | FR-EXT-03 / [AC-EXT-03a、03b](teaching-strategies.md) | `test_expedition_director.py` 注入不同策略和假模型，固定種子與時鐘，比對選擇、回退及計分。 | ⬜ |
| EXT-04 事件 | FR-EXT-04 / [AC-EXT-04a、04b](learning-events.md) | `test_learning_events.py` 驗證分母、異質判準、未知事件、重送及舊重播，重跑 EAI-13。 | ⬜ |
| EXT-05 分工 | FR-EXT-05 / [AC-EXT-05a、05b](cooperation-modes.md) | `test_expedition_lab_coop.py` 以兩套角色設定跑 1–4 人、離線、接手、分流與可見範圍。後續模式分別補單人替代測試。 | ⬜ |
| EXT-06 記憶 | FR-EXT-06 / [AC-EXT-06a、06b](world-progression.md) | `test_expedition_memory.py` 測換島、同名隔離與舊檔。P1 才啟用雙向映射，測來源清除後不可再讀。 | ⬜ |
| EXT-07 服務 | FR-EXT-07 / [AC-EXT-07a、07b](architecture.md) | `test_expedition_services.py` 對兩種儲存注入交易失敗與重送，以受控佇列驗證兩房互不阻塞。另留壓測紀錄。 | ⬜ |
| EXT-08 跨科 | FR-EXT-08 / [AC-EXT-08a、08b](activity-system.md) | `test_expedition_cross_pack.py` 及 Client 端到端測試使用同一建置跑自然與港史教材，核對獨立首答、合作、遷移與無 AI 完成。 | ⬜ |

### 完整遊戲整合任務

依[模組依賴與案例](game-delivery.md)先寫失敗測試，個別模組完成後仍須通過下表。時程調整要列出移往哪一批和剩餘驗收條件，不能直接刪除功能或演出。

| 任務 | 模組與需求 | 驗收 | 狀態 |
| --- | --- | --- | --- |
| FLOW-01 同島委託 | G01–G04，FR-EAI-03、12、FR-EXT-05 | AC-FLOW-01 | ⬜ |
| FLOW-02 探索到回訪 | G01–G10，FR-EAI-01、04、06、07、08、13 | AC-FLOW-02 | ⬜ |
| FLOW-03 跨科及語音 | G05、G09–G11，FR-EAI-09、10、FR-EXT-08 | AC-FLOW-03 | ⬜ |
| FLOW-04 全模式回歸 | G01、G03、G10，FR-EAI-13、FR-EXT-04、07 | AC-FLOW-04 | ⬜ |

### 玩家體驗驗收

[案例、指標與測試條件](player-journey.md)對應下表。各批先寫失敗測試，使用假時鐘、固定教材與 FakeAI，再以真人試玩核對實際節奏。沒有試玩資料時只報規格驗證。

| 任務 | 批次與對應 | 完成條件 | 狀態 |
| --- | --- | --- | --- |
| JNY-01–03 | P0 · G02–G04 · EAI-03、07、11、12 | AC-JNY-01、02、03 與 AC-SYNC-34a，驗證登島分母、四人同島、集合、回饋不疊加 | ⬜ |
| JNY-04 | P1 · G08、G09 · EAI-07、EXT-08 | AC-JNY-04 各區及關主有免打字通關路徑，先補雙端契約及舊房回歸 | ⬜ |
| JNY-05 | P0 · G03 · EAI-11、13 | AC-JNY-05 跨趟去重，次日與第七日窗口另測左右邊界 | ⬜ |
| JNY-06–08 | P1 · G05–G10 · EAI-01、02、04、05、08、10、13 | AC-JNY-06、07、08 與 AC-AI-19，驗證個別回應、回訪及三類生成各自的正常與備援流程 | ⬜ |

## M4

依 [requirements.md](requirements.md) §5.10 展開，M3 完成後再細分任務。

## 開發流程（規格驅動）

1. 需要改功能時，**先改規格**（requirements → protocol／architecture／game-rules），在 PR 說明中寫出改了哪些需求編號。
2. 更新本任務表。
3. 先寫測試（依驗收條件），再寫程式。
4. PR 標題或說明註明任務編號（如 `T1.7`）。
