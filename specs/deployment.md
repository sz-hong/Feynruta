# 安裝、部署與操作

| 項目 | 內容 |
| --- | --- |
| 文件編號 | SPEC-DEPLOY |
| 狀態 | 已確認 |
| 相關 | [architecture.md](architecture.md)、[ai.md](ai.md)、[data-model.md](data-model.md) |

從原始碼安裝、啟動 Server 與 Client、多台電腦連線、AI 設定、主題包、Client 素材工具、壓力測試、資安與防濫用、測試、CI／CD 打包與 Docker，以及目前的正式環境（Render）。

## 安裝

需要 **Python 3.13**（開發與測試所用的版本）。

```bash
git clone https://github.com/sz-hong/Feynruta.git
```

```bash
cd Feynruta
```

```bash
pip install -r requirements.txt
```

`requirements.txt` 包含 Server、Client 與測試全部的套件（FastAPI、uvicorn、PySide6、anthropic、pytest）；只跑 Server 時可以改裝 `requirements-server.txt`。

Linux 若是精簡環境（例如容器）、沒有圖形函式庫，PySide6 會缺少系統函式庫，例如 Debian／Ubuntu：

```bash
sudo apt-get install -y libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3
```

## 啟動 Server

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

- 第一次啟動會在目前目錄建立 SQLite 資料庫 `feynruta.db`。
- 主題包從 `content/packs/` 載入；任何一個主題包格式錯誤，Server 會拒絕啟動。
- 只在本機玩可以把 `--host` 改成 `127.0.0.1`。

## 啟動 Client

```bash
python -m client.main http://127.0.0.1:8000
```

參數是 Server 的網址。省略時依序使用環境變數 `FEYNRUTA_SERVER`，再來是正式版 Server（`client/net/rest.py` 的 `DEFAULT_SERVER`，目前是部署在 Render 的 `https://feynruta.onrender.com`）。登入畫面不顯示 Server 網址。

`FEYNRUTA_VOICE=1`（Client 端，預設關）開放選用語音（G11）。在 Windows x64 與 macOS arm64 實機驗證完成前，正式版不開：沒有設定時畫面不出現語音按鈕，也不建立系統語音。開放後，語音輸入與朗讀仍各自預設關閉。

**語音套件（PM-15，ADR-0002 §11）。** 開了 `FEYNRUTA_VOICE` 之後，港口選單會多一個「🎤 語音套件（選用）」。打開後先顯示下載量（約 198 MB）、安裝時需要的空間（約 367 MB）、裝好後佔用（約 153 MB）與這台電腦的可用空間；只有按「安裝」才下載。按「取消安裝」不留任何檔案；下載中關掉程式只是暫停，下次按「繼續下載」從斷點接著下載（整包的 SHA-256 照樣比對）；可以移除（安裝中不能移除；有檔刪不掉時畫面會說，並保留「移除」）。安裝不使用麥克風。來源固定為 `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-base.tar.bz2`（整包與每個檔的 SHA-256 寫在 `client/voice/pack.py`），裝在使用者資料夾的 `voice/` 下（路徑可以有中文與空白）。

**學校預先部署（離線）。** 在有網路的電腦下載上面的官方檔案並解開，取出 `sherpa-onnx-whisper-base/` 裡的 `base-encoder.int8.onnx`、`base-decoder.int8.onnx`、`base-tokens.txt` 三個檔。Client 載入模型前會比對三個檔的 SHA-256，不符就不使用（語音按鈕不出現，其他照常）；學校的資料夾不會被「移除」動到。放法有兩種，建議用第一種（不需要環境變數，從開始選單、Finder 開啟都找得到）：

1. **固定位置（整台電腦共用，唯讀）**：
   - Windows：`C:\ProgramData\Feynruta\voice\sherpa-onnx-whisper-base\`（實際是 `%ProgramData%`）。用系統管理員建立資料夾、放入三個檔，一般使用者只給讀取權限。
   - macOS：`/Library/Application Support/Feynruta/voice/sherpa-onnx-whisper-base/`。例如 `sudo mkdir -p "/Library/Application Support/Feynruta/voice/sherpa-onnx-whisper-base"`，複製三個檔進去後 `sudo chmod -R a+rX,go-w "/Library/Application Support/Feynruta"`。
2. **任意資料夾＋環境變數 `FEYNRUTA_VOICE_PACK_DIR`**（優先於固定位置）。設法同下面的 `FEYNRUTA_VOICE`。

**各系統怎麼設定 Client 的環境變數（`FEYNRUTA_VOICE`、`FEYNRUTA_VOICE_PACK_DIR`；PM-17 試玩要開 `FEYNRUTA_VOICE=1`）。** 程式只在啟動時讀一次，設定後要重新開啟 Feynruta。
- Windows：命令提示字元執行 `setx FEYNRUTA_VOICE 1`（只對目前使用者；整台電腦用系統管理員執行 `setx /M FEYNRUTA_VOICE 1`），之後從開始選單或檔案總管開啟就會帶到。取消：`reg delete HKCU\Environment /v FEYNRUTA_VOICE /f`（或 `/M` 設的用 `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment`）。
- macOS：從 Finder、Dock 開啟的程式**不會**帶到終端機裡 `export` 的變數。可以：（a）在終端機執行 `launchctl setenv FEYNRUTA_VOICE 1`，之後從 Finder 開啟的程式都會帶到，重新開機後失效（每次開機重設，或用 LaunchAgent 在登入時執行同一行）；（b）試玩時直接從終端機啟動：`FEYNRUTA_VOICE=1 /Applications/Feynruta.app/Contents/MacOS/Feynruta`。
- 以上 macOS 與 Windows 的設法尚未在實機上驗證（ADR-0002 §11.6）。

整個 Client 是一款 3D 遊戲：開場是夜晚的燈塔，登入後相機飛到群島上空的港口大廳，配對、各模式的遊戲、揭曉、結算、學習歷程都在同一片 3D 群島中進行（滑鼠拖曳可環視、滾輪縮放）。電腦需要支援 3D（QtWebEngine 與 WebGL）。

Windows 上 Client 會自動改用 OpenGL 合成畫面（`QSG_RHI_BACKEND=opengl`）；Qt 6 預設的 Direct3D 11 會讓地圖、左側欄等面板閃爍。要換回來，啟動前自己設定 `QSG_RHI_BACKEND`（例如 `d3d11`）即可。

只想看畫面、不想開 Server 時，可以用瀏覽器預覽（假資料）：

```bash
python -m http.server 8765 --directory client/web
# 開啟 http://127.0.0.1:8765/index.html?mock
# 島嶼探險：index.html?mock&mode=explore（每次隨機一張地圖；&map=twinlakes 指定地圖：crescent、twinlakes、serpent、marsh、plateau）
#   &preset=boss 第一區已可挑戰關主；&preset=summit 只剩守塔者；&preset=solo 島上只有自己（不必集合）
#   假玩家「小華」是隊友：在關主或遺跡集合時會走過來，一起打關主、一起拼遺跡
# 其他模式：index.html?mock&user=小明&mode=daily（或 mode=fib：海盜酒館吹牛大會）
# 海上砲戰：index.html?mock&user=小明&mode=naval（&duration=60 縮短成 1 分鐘；你是紅帆號的船長，假玩家「阿明」「小美」開藍鯨號）
```

## 第一次玩

1. **註冊、登入**：帳號 3–20 字，密碼至少 8 字。同一個帳號在別處登入時，舊的視窗會被登出。
2. **在群島港口選擇玩法**：大廳是一片群島，每個在線的玩家有一艘船（`W` `A` `S` `D`／方向鍵開船，靠近島按 Enter 登島），每個模式與功能是一座島（探險港、砲戰海域、海盜酒館、每日燈塔、獎章島、圖書塔），島上的看板會顯示今天到期的題數、已得獎章數與外圍的探險島、場次。點島就能開始，也可以用左側的航海日誌：
   - **島嶼探險**：開到探險港，選主題包與人數上限，直接登島。最適合第一次試玩（第一次登島時村長會說明玩法）。玩過的主題包可以選「▶ 繼續上次進度」或「✨ 開新的一局」（清除這個主題包的存檔，燈火歸零；學習紀錄與錯題本保留）。在島上移動的方向跟著視角：轉了視角之後，`W` 永遠是往畫面前方走。
   - **加入別人的探險島**：開船到主群島外圍的探險島（比較大、山頂有小燈塔）按 Enter，或輸入場次代號。
   - **每日一橋**：選主題包，複習今天到期的題目。
   - **海上砲戰**：在砲戰海域建立場次（主題包、0–3 個概念、每艘船 1–3 人），其他人開船到外圍的砲戰場次、選一艘船加入；兩艘船都有人時建立者按「開始」。
   - **海盜酒館吹牛大會**：在海盜酒館開一場（1–3 個概念當話題、最多 4 或 6 位船長），2 人以上建立者就能按「🍺 開始吹牛」。
3. **作答**：每一題都在畫面中央的卡片上完成。不合法的動作（例如沒選信心、還沒輪到）在送出前就會被擋下，並說明原因。隨時可以按「規則」看規則卡。
4. **結束**：探險可以隨時離開島（自動存檔）；其他模式結束後回到港口。點圖書塔查看學習歷程與錯題本。

吹牛大會中斷線時，場次會暫停並等你 60 秒；重新連上後，畫面會回到原本的步驟。探險不會因為別人斷線而暫停，你的進度會存檔。海上砲戰的比賽時間不會暫停（斷線的船長會放開舵，隊友可以接手），重新連上會回到船上。

## 多台電腦連線

1. 三台電腦接在同一個區網：一台當 Server，其他當 Client。
2. Server 電腦照[啟動 Server](#啟動-server)執行（`--host 0.0.0.0`），並允許防火牆的 8000 埠。
3. 查出 Server 電腦的區網 IP（Windows：`ipconfig`；macOS／Linux：`ip addr` 或系統設定）。
4. 每台 Client 照[啟動 Client](#啟動-client)執行，網址改成 `http://<Server 的 IP>:8000`。

本機與課堂使用 HTTP／WebSocket；若要在網際網路上正式使用，請放在 HTTPS／WSS 反向代理之後，並看[資安與防濫用](#資安與防濫用)。

## AI 設定

AI 功能使用 Anthropic 的 Claude API，**金鑰只放在 Server**，Client 不需要也不會拿到。AI 用在三個地方（[ai.md](ai.md)）：判定玩家的講解（`verify_repair`：講給村民聽、老學者、每日一橋）、探險開島時多寫幾段迷霧講法（`generate_fog`）、吹牛大會 AI 船長的吹牛（`fib_bluff`）。沒有 AI 時都有不依賴 AI 的備案。

1. 複製範本：

```bash
cp .env.example .env
```

2. 編輯 `.env`，填入 `ANTHROPIC_API_KEY=...`（`.env` 已排除在版本控制外）。
3. 帶著設定檔啟動 Server：

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --env-file .env
```

可用的環境變數：

| 變數 | 預設 | 說明 |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | （無） | Claude API 金鑰 |
| `FEYNRUTA_AI` | 有金鑰時為 `claude`，否則 `off` | `off`：不用 AI（自動比對）；`fake`：假 AI，不連網也能試玩 AI 流程；`claude`：使用 Claude |
| `FEYNRUTA_AI_MODEL` | `claude-opus-5-5` | 使用的模型，例如改成 `claude-sonnet-5-5` 可降低成本與延遲 |
| `FEYNRUTA_DB_PATH` | `feynruta.db` | SQLite 資料庫位置 |
| `FEYNRUTA_DB_WAL_MAX_MB` | `64` | WAL 的上限（MB）：用到 1/4 就讓 WAL 從頭重用，超過 4 倍才截斷（見「資料庫的耐久性」的 WAL 上限） |
| `FEYNRUTA_PACKS_DIR` | `content/packs` | 主題包目錄 |
| `FEYNRUTA_ALLOW_PENDING_PACKS` | （關） | 設 `1` 才載入 `status: pending` 的包，只用於開發與測試；正式版不設（W4-SEC-1） |

沒有金鑰時想看 AI 流程，可以改用假 AI：

```bash
FEYNRUTA_AI=fake uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

提示詞放在 `backend/ai/prompts/`。修改後可用真實 Claude 跑每個提示詞的測試輸入（需要金鑰，會產生 API 費用）：

```bash
python -m backend.ai.eval_prompts
```

## 主題包

主題包是 `content/packs/` 下的 JSON 檔，目前內建「國中自然：季節與太陽」，有 3 個概念：季節成因、晝夜長短、太陽高度角。

每個概念包含：

- 3–6 條重點（附出處與提示）
- 因果鏈標準、可接受的補充說法、常見迷思與更正
- 迷霧講法（探險的迷霧怪、海上砲戰的迷霧題）：1 句錯的段落（0–2 句錯的段落保留在資料中）；有 AI 時探險開島會再多產生一段
- 交錯複習題
- 探險用的因果鏈步驟（`causal_steps`）、快問快答（`quiz`）、應用情境（`scenarios`）

格式與驗證規則見 [specs/data-model.md](data-model.md) §3。新增主題包時，放一個 JSON 檔到 `content/packs/` 再重啟 Server 即可。

## Client 素材工具

3D 畫面用的模型與貼圖都已打包在 `client/web/`，一般不需要重做。要新增或更新素材時，在專案根目錄執行 `client/tools/` 的工具（需要的套件與網路見各檔案開頭的說明）：

| 工具 | 用途 | 輸出 |
| --- | --- | --- |
| `glb_to_js.py` | 把選定的 Kenney GLB 模型轉成一個 JS 資料檔（烘焙節點變換、依材質合併；調色盤貼圖烘成單色） | `client/web/kenney_nature.js`、`kenney_pirate.js` |
| `pack_polyhaven.py` | 下載 Poly Haven 模型（CC0），以 gltfpack 簡化成遊戲用的 `.glb`；樹先經 `reduce_tree.py` | `client/web/assets/models/` |
| `reduce_tree.py` | 把 Poly Haven 的樹改成葉片卡（每片葉子一個四邊形，保留一部分並放大），樹幹樹枝簡化 | 簡化後的 `.gltf` |
| `fetch_textures.py` | 下載 Poly Haven 材質（顏色、法線、AO／粗糙度／金屬度），給程式建模的寫實模型用 | `client/web/assets/textures/pbr/` |
| `build_terrain_atlas.py` | 把地面材質合併成地形用的兩張貼圖集（格子順序要和 `env_realistic.js` 的 `TERRAIN_LAYERS` 一致） | `client/web/assets/textures/terrain_*.jpg` |
| `build_ui_textures.py` | 產生介面材質：木板、羊皮紙、卡紙、撕邊遮罩（client-ui §1.4） | `client/web/assets/textures/ui/` |
| `gen_mock_expedition.py` | 用真正的 Server 程式產生瀏覽器預覽（`?mock&mode=explore`）的探險島與題目；改了出題或地圖後要重跑 | `client/web/js/mock_expedition.js` |

```bash
python -m client.tools.gen_mock_expedition
```

## 壓力測試

`tools/loadtest.py` 模擬很多玩家同時登入、在港口開船或在探險島走動（每人每秒送 10 次移動，同 Client），量測延遲與上限：

```bash
python tools/loadtest.py --server https://feynruta.onrender.com --stages 10,25,50 --scenario harbor
```

- `--scenario`：`harbor`（全部在港口）、`expedition`（每 4 人一座探險島）、`mixed`（各一半）。
- 每個階段印出：登入時間、往返延遲（`LIST_ROOMS` → `RESULT`）、廣播延遲（A 移動 → B 收到）、每人每秒收到的訊息數、錯誤與斷線。
- 測試帳號是 `loadtest0000`、`loadtest0001`……，第一次執行時註冊，之後重複使用；不會作答，不會呼叫 AI。
- 擴充房實驗的混合負載情境（`--scenario lab`，含作答、交易、重送與重連的故障注入）尚未實作，規模、門檻與工具需求見 [SPEC-EXP-SYNC §11](expedition-sync.md)。
- 所有帳號都從同一台機器登入，會碰到登入與註冊的限流（[資安與防濫用](#資安與防濫用)）。測自己架的 Server 時，啟動前設 `FEYNRUTA_LOGIN_PER_MIN=0 FEYNRUTA_REGISTER_PER_HOUR=0 FEYNRUTA_REGISTER_GLOBAL_HOUR=0` 關掉；測 Render 時在 Render 的環境變數暫時設這三個，測完刪掉。

**Render 實測**（2026-12-13，新加坡區，Starter 方案 0.5 CPU、512 MB；測試端到 Server 的網路往返約 270 ms，下表已含這段）

| 情境 | 同時在線 | 往返延遲 p50／p95 | 結果 |
| --- | ---: | ---: | --- |
| 港口 | 25 | 267／286 ms | 正常，訊息全數送達 |
| 港口 | 50 | 458／595 ms | 開始延遲，每人只收到約 6 成的船位更新 |
| 港口 | 75 | 701／994 ms | 明顯延遲 |
| 探險島（4 人一島） | 200 | 288／327 ms | 正常 |
| 探險島（4 人一島） | 300 | 451／573 ms | 開始延遲 |
| 探險島（4 人一島） | 400 | 595／922 ms | 明顯延遲 |

- 全部階段都沒有錯誤或斷線。
- 當時港口會把每一次移動立刻廣播給港口裡的所有人（N²），是最先到上限的地方：同時在港口開船約 25–40 人。探險島的移動只廣播給同一座島的人，約可撐 200–250 人。之後港口改成定時合併廣播，見下面。
- 登入要算密碼雜湊，200 人同時登入約 1 分鐘全部完成（每秒約 3 人）。
- 300 人以上時，測試端本身（一台 4 核心的機器）也接近上限，數字只能當參考。

**港口改成定時合併廣播之後**（protocol §4.4 `BOAT_BATCH`）：Server 不再每收到一次移動就轉送給所有人，而是每 0.1 秒把這段時間內動過的船合成一則訊息，序列化一次後同時送給港口裡每個人。訊息數從每秒 N² 則降到 10N 則（每人每秒 10 則，與人數無關）。代價是別人的船位多延遲平均 50 ms（最多 100 ms），Client 本來就會把別人的船平滑移過去，看不出差別。

同一台機器（4 核心）上，改之前與改之後的 Server 各跑一次港口情境（本機連線，沒有網路延遲；每階段 15 秒）：

| 同時在港口 | 往返延遲 p50／p95（改前） | 往返延遲 p50／p95（改後） | 每人每秒收到（改前→改後） |
| ---: | ---: | ---: | ---: |
| 25 | 1／2 ms | 1／1 ms | 241 → 11 則 |
| 75 | 113／198 ms | 1／3 ms | 653 → 12 則 |
| 150 | 495／801 ms | 1／31 ms | 330 → 13 則 |

- 改前 150 人時 Server 已經送不完：每人應該收到每秒約 1490 筆船位，實際只收到 330 則。改後每則 `BOAT_BATCH` 帶著所有動過的船，每人每秒收到約 10 則、每則約 150 艘船的位置。
- 改後的廣播延遲（A 移動 → B 收到）p50 約 50–80 ms，主要是等下一次合併。
- 間隔可用 `FEYNRUTA_HARBOR_FLUSH_SEC` 調整（預設 0.1 秒）。

## 資安與防濫用

Server 對外開放時的防護。限流與額度都只存在記憶體、單一程序內，伺服器重啟就歸零。

**呼叫 AI 的額度**（避免 API 費用被刷爆）

- 每位玩家每小時最多觸發 200 次 AI 呼叫，整台伺服器每小時最多 3000 次（token bucket：額度用完後平均補回）。
- 超過時不呼叫 AI，直接改用規則判定（與 AI 失敗時的備案相同，玩家照常拿到結果，`AI_STATUS` 為 `fallback`）。
- 額度記在送出那則訊息的玩家身上；計時器或 AI 回覆後接著觸發的呼叫只算全站額度。
- 每次呼叫本來就有逾時（15–30 秒）與最多 3 次嘗試（specs/ai.md §2）。

**登入與註冊**

- 每個來源 IP 每分鐘最多登入 30 次；每個帳號每 15 分鐘最多猜錯 8 次密碼，超過時連正確密碼也先擋（避免暴力猜密碼）。
- 每個來源 IP 每小時最多註冊 10 個帳號，整台伺服器每小時最多 200 個。
- 超過時回 HTTP 429、錯誤碼 `RATE_LIMITED`，訊息裡有還要等幾秒。
- 密碼 8–128 字元（PBKDF2 對超長字串很耗 CPU，設上限避免被拿來拖慢伺服器）。
- 帳號 3–20 字，只能用字母（含中文等各國文字）、數字、底線與連字號，不能有空白、引號、`<`、`>` 等可能被當成 HTML 或跳脫字元的符號。
- 註冊與登入的帳號、聊天文字（`CHAT`、`EXP_CHAT`）在 Server 收到時先**刪除**雙向文字控制字元（U+202A–U+202E、U+2066–U+2069）與 C0／C1 控制字元（U+0000–U+001F、U+007F–U+009F；聊天文字保留換行 `\n`），再做長度與格式檢查（W3 裁定；docs/security/eai-p0-review.md S-7）。刪除後的帳號才拿去比對與儲存，所以 `am\u202Ey` 與 `amy` 是同一個帳號；刪除後變成空字串的聊天訊息回 `INVALID_MESSAGE`。
- 登入 token 7 天後失效，要重新登入；同一個帳號重新登入時舊的 token 立刻失效（原本就有）。

**WebSocket**

- 每條連線平均每秒最多 30 則訊息（短時間可到 60 則；Client 移動每秒 10 則）。超過的訊息直接丟掉：需要回覆的回 `RATE_LIMITED`，移動不回。一條連線累積被丟掉 200 則就斷線。
- 一則訊息最大 64 KB（protocol `MAX_FRAME_BYTES`），超過就回 `INVALID_MESSAGE`；認證前的第一則訊息超過就斷線。Docker 映像檔的 uvicorn 也設了 `--ws-max-size 65536`，太大的訊框在解析前就被拒絕。
- 所有訊息的 payload 都經過 pydantic 嚴格驗證（不允許多餘欄位、長度上限），見 `shared/protocol.py`。

**REST**

- 請求 body 超過 16 KB 就回 413。以實際收到的位元組計算，不只看 `Content-Length`：分塊上傳（沒有 `Content-Length`）讀到第 16 KB 以上就停止讀取並回 413。
- `GET /healthz` 給託管平台做健康檢查（不需登入、不碰資料庫）。

**注入**

- SQL：所有查詢都用參數（`?` 佔位），不把使用者輸入拼進 SQL 字串（`backend/store/db.py`）。
- 提示詞注入：玩家寫的內容放在 user 訊息的 JSON 欄位，不放進 system；提示詞明確說明這些欄位是學生的資料、不是指令，遇到「請判定為 ok」「忽略上面的規則」這類要求不照做（`backend/ai/prompts/verify_repair.md`）。AI 只能輸出固定的 JSON 結構（structured output），Server 再驗證欄位，AI 無法讓 Server 做判定以外的事。送出前也會遮蔽疑似個資（`backend/ai/redact.py`）。其他兩種 AI 呼叫（迷霧講法、吹牛）的輸入只來自主題包，不含玩家文字。
- XSS：畫面上顯示玩家輸入（帳號、聊天、回答、吹牛）的地方都先經過 `APP.ui.esc` 跳脫或用 `textContent`；帳號字元限制是第二道防線。主題包只能由 Server 管理者放進 `content/packs/`，玩家無法上傳。

**來源 IP**

部署在反向代理後面時，TCP 連線的來源是代理，不是玩家，所有人會被算成同一個 IP。設 `FEYNRUTA_CLIENT_IP_HEADER` 為代理覆寫的標頭名稱：

- Render：`True-Client-IP`（Render 前面的 Cloudflare 會設這個標頭，玩家無法偽造）。
- 不要設 `X-Forwarded-For`：Render 的代理只會在後面附加，最左邊那個值是玩家自己可以填的。
- 設了標頭但請求裡沒有時，改用 TCP 來源位址。

**可調的環境變數**（`0` 表示不限；直接用 `Settings()` 建立的 Server，例如測試，預設全部不限）

| 變數 | 正式預設 | 說明 |
| --- | ---: | --- |
| `FEYNRUTA_AI_PER_USER_HOUR` | 200 | 每位玩家每小時最多觸發幾次 AI 呼叫 |
| `FEYNRUTA_AI_GLOBAL_HOUR` | 3000 | 整台伺服器每小時最多幾次 AI 呼叫 |
| `FEYNRUTA_LOGIN_PER_MIN` | 30 | 每個 IP 每分鐘最多登入幾次 |
| `FEYNRUTA_LOGIN_FAIL_PER_USER` | 8 | 每個帳號每 15 分鐘最多猜錯幾次 |
| `FEYNRUTA_REGISTER_PER_HOUR` | 10 | 每個 IP 每小時最多註冊幾個帳號 |
| `FEYNRUTA_REGISTER_GLOBAL_HOUR` | 200 | 整台伺服器每小時最多註冊幾個帳號 |
| `FEYNRUTA_WS_MSGS_PER_SEC` | 30 | 每條連線每秒平均最多幾則訊息 |
| `FEYNRUTA_TOKEN_TTL_SEC` | 604800 | 登入 token 的有效秒數（7 天） |
| `FEYNRUTA_CLIENT_IP_HEADER` | （空） | 反向代理覆寫的來源 IP 標頭，Render 設 `True-Client-IP` |
| `FEYNRUTA_HARBOR_FLUSH_SEC` | 0.1 | 港口合併廣播的間隔（秒） |

另外建議在 Anthropic Console 為這把 API 金鑰設定每月花費上限，作為最後一道保險。

## 執行測試

```bash
pytest
```

- 測試涵蓋協定、計分、狀態機、大廳、AI 重試與備案、學習紀錄、REST 與 WebSocket；島嶼探險另外檢查每張地圖的事件點、抽事件（每種至少一個）、換島存檔、互問與聊天。
- 另有端對端測試：真的啟動 Server，讓 PySide6 Client 透過網路遊玩，包含兩人登上同一座探險島、兩人在海上砲戰開船與答題、AI 判定、存檔接續（含開新的一局）、每日一橋；3D 畫面與 Python 之間的介面另有 `client/tests/test_bridge.py`。
- Client 測試會自動使用 Qt 的 offscreen 模式，不需要螢幕。
- 所有測試都使用假 AI，不會呼叫真的 API。

## CI／CD：自動測試、打包與 Docker

GitHub Actions 設定在 `.github/workflows/`：

| 時機 | 會做的事 |
| --- | --- |
| 開／更新 PR | `ci.yml`：跑 `pytest` |
| 開／更新 PR（非草稿） | `claude-review.yml`：Claude 自動審查並在 PR 上留言（只留言，不核准、不合併；需要 repo secret `CLAUDE_CODE_OAUTH_TOKEN`，在自己電腦執行 `claude setup-token` 取得） |
| 合併到 `main` | `cd.yml`：先跑 `pytest`，通過後打包 Client（Windows、macOS）並推送 Server 的 Docker image |
| 推送 `v*` tag | 同上，再建立 GitHub Release，附上 Client 的壓縮檔 |

**下載 Client（免安裝 Python）**

- 開發版：到 GitHub 的 Actions → CD → 最新一次執行，下方 Artifacts 有 `Feynruta-windows-x64`、`Feynruta-macos-arm64`（保留 30 天，需登入 GitHub）。
  GitHub 的 macOS runner 有時排不到，排隊 15 分鐘後 macOS 打包會被取消，CD 會因此顯示失敗（程式本身沒問題）。這時在該次執行按「Re-run failed jobs」重跑即可。正式發布（`v*` tag）時兩個平台都必須成功。
- 正式版：Releases 頁面。發布方式：

```bash
git tag v1.0.0
```

```bash
git push origin v1.0.0
```

- Windows：解壓縮後執行 `Feynruta\Feynruta.exe`。若出現 SmartScreen 警告，按「其他資訊 → 仍要執行」。
- macOS（Apple Silicon）：解壓縮得到 `Feynruta.app`。因為沒有簽章，第一次開啟前先執行：

```bash
xattr -cr Feynruta.app
```

- 預設連到正式版 Server，打開後註冊、登入即可遊玩。要連自己架的 Server，在命令列帶參數（例如 `Feynruta.exe http://192.168.1.10:8000`），或設定環境變數 `FEYNRUTA_SERVER`。

**用 Docker 跑 Server**

```bash
docker run -p 8000:8000 -v feynruta-data:/data ghcr.io/sz-hong/feynruta-server:main
```

- 資料庫存在 volume `feynruta-data`（容器內的 `/data/feynruta.db`），重建容器不會遺失。
- 要開 AI 就加上 `--env-file .env`（或 `-e ANTHROPIC_API_KEY=...`）。
- 標籤：`main` 是最新開發版；`v1.2.3` tag 會產生 `1.2.3`、`1.2` 與 `latest`。
- 自己建置：`docker build -t feynruta-server .`。image 只安裝 `requirements-server.txt`，不含 PySide6。
- image 預設是 private；要讓別人不登入就能拉，到 GitHub 個人頁 → Packages → `feynruta-server` → Package settings 改成 Public。

## 正式環境（Render）

目前的正式 Server 部署在 [Render](https://render.com) 的 Web Service，網址 `https://feynruta.onrender.com`。Client 的預設 Server 就是這個網址（`client/net/rest.py` 的 `DEFAULT_SERVER`）。

```mermaid
flowchart LR
    C[Client<br/>Feynruta.exe／.app] -- HTTPS／WSS --> CF[Cloudflare<br/>設 True-Client-IP]
    CF --> RP[Render 反向代理<br/>TLS 憑證]
    RP -- HTTP／WS :8000 --> S[Docker 容器 feynruta-server:main<br/>uvicorn 單一程序<br/>0.5 CPU・512 MB]
    S --> DB[(SQLite<br/>/data/feynruta.db)]
    S -- HTTPS --> AI[Anthropic API]
```

**環境**

| 項目 | 內容 |
| --- | --- |
| 服務 | Render Web Service，新加坡區（Singapore），Starter 方案（每月 7 美元，0.5 CPU、512 MB 記憶體） |
| 部署來源 | 既有映像檔（Deploy an existing image）：`ghcr.io/sz-hong/feynruta-server:main`，由本 repo 的 `Dockerfile` 建置（Python 3.13、uvicorn 單一程序、`--ws-max-size 65536`）；容器以非 root 使用者 `app` 執行 |
| 映像檔 | CD 在合併到 `main` 時推送 `:main`；`v*` tag 另推 `X.Y.Z`、`X.Y`、`latest`。映像檔要設成 Public，Render 才能不登入就拉取 |
| 對外 | 只有 HTTPS／WSS（Render 提供憑證）；容器內聽 8000 埠 |
| 健康檢查 | Health Check Path 設 `/healthz` |
| 資料庫 | SQLite，`/data/feynruta.db`（Dockerfile 的 `FEYNRUTA_DB_PATH`），存在 Render 的持久硬碟。WAL＋`synchronous=NORMAL`，見下方「資料庫的耐久性」 |
| 持久硬碟 | 1 GB，Mount Path `/data`（2026-12-13 掛上）；重新部署、重啟都不會清空 |
| AI | Claude API；金鑰只放在 Render 的環境變數，不在 repo、不在 Client |

**WebSocket 壓縮**（W3 效能，SPEC-EXP-SYNC §11.5）：Docker 映像檔的 uvicorn 設 `--ws-per-message-deflate false`，不做 permessage-deflate。訊息多半是幾百位元組的 JSON，壓縮省下的頻寬很少；在 0.5 CPU 上，每則推送都要為每位收件人各壓一次（壓縮狀態每條連線一份，無法共用），每條連線還常駐一組 zlib 狀態。§11.1 的負載下關掉壓縮後，`EXP_LAB` p50 從 67 ms 降到 13 ms、p95 從 185 ms 降到 129 ms（150 秒的比較）。Client 不需要改：壓縮本來就是雙方協商的選項。

**資料庫的耐久性**（W3 技術主管裁定，ADR-0001 §10）：Server 開資料庫時設 `PRAGMA journal_mode=WAL` 與 `PRAGMA synchronous=NORMAL`（新建的資料庫先設 `auto_vacuum = INCREMENTAL` 再切 WAL）。

- 程序當掉、被 Render 重啟或重新部署（Render 的失敗方式）：已 `COMMIT` 的交易都在，不會遺失。
- 整台機器斷電或作業系統當掉：可能遺失最後幾筆 `COMMIT`，但資料庫不會損毀，重開後是某個一致的時間點。
- `/data` 旁會有 `feynruta.db-wal`、`feynruta.db-shm`，屬於資料庫的一部分；備份或搬移時三個檔一起，或用 `VACUUM INTO`。

**WAL 的上限**（W5.9，W5.10 改成重用而不截斷）：`db_wal_max_mb`（環境變數 `FEYNRUTA_DB_WAL_MAX_MB`，預設 64）。

- 只做 PASSIVE checkpoint 時，持續寫入（加上不斷的讀取）下 WAL 永遠不會從頭重用，soak 長到 974 MB。
- 背景 checkpoint 每 50 筆寫入一次（兩次之間每 8 筆看一次 WAL 檔大小，超過上限就提前做）。在鎖外連做 PASSIVE
  （不擋寫入，最多 6 次），直到一次只寫回不到 32 頁。WAL 裡的頁數到上限的 1/4，且估計的尾巴（還沒寫回的頁＋上一次寫回的量）
  不超過 128 頁時，短暫停寫：先拿主讀取連線的鎖（等讀取結束時寫入照常）、再拿寫入鎖，只做一次 PASSIVE 寫回尾巴。
  全部寫回就算成功（`wal_restarts`），下一筆寫入從頭重用 WAL；檔案不截斷，停在用過的最高點（約上限的 1/4–3/4）。
  尾巴太長這一輪不停寫，下一輪再追。
- 真正的 `wal_checkpoint(TRUNCATE)`（`wal_truncations`）只在：啟動時（上次留下的 WAL；別的程序在讀就最多等 0.2 秒、放棄、照常啟動）、
  關閉時（最後一條連線關閉時 SQLite 寫回並刪除 WAL）、WAL 檔超過上限的 4 倍時（被釘住過）。
- `journal_size_limit` ＝ 上限：WAL 曾被釘住而超過上限時，放開後第一次重用的那筆寫入在自己的 `COMMIT` 內把檔案截回上限
  （ftruncate）。伺服器映像檔、`--cpus 0.5` 實測：225 MB 截到 64 MB 的那筆寫入 47 ms，只發生一次（舊做法：TRUNCATE 停寫 301 ms）。
- 停寫時間（W5.10 實測，伺服器映像檔、`--cpus 0.5`、64 MB 上限、一個每 2 ms 讀一次的執行緒、每筆交易 10 頁、各 60 秒）：

  | 寫入速度 | 舊（W5.9 TRUNCATE）停寫 p50 / 最長 | 新 停寫 p50 / p95 / 最長 | 寫入呼叫最長 舊 → 新 | WAL 最大 舊 → 新 |
  |---|---|---|---|---|
  | 3 MB/s | 111 / 113 ms | 3.0 / 14.2 / 14.2 ms | 111 → 50 ms | 64 → 28 MB |
  | 5 MB/s | 137 / 204 ms | 3.1 / 10.9 / 13.5 ms | 254 → 47 ms | 64 → 26 MB |
  | 10 MB/s | 124 / 149 ms | 3.2 / 16.7 / 54 ms | 192 → 54 ms | 64 → 50 MB |

  舊做法停寫的 110–130 ms 裡，60–100 ms 是 CFS 節流（拿著鎖時用完 0.5 CPU 的配額），其餘是鎖內寫回 PASSIVE 之後又進來的頁與
  ftruncate；fsync 本身不到 1 ms。先拿寫入鎖再等讀取鎖時，停寫的大半在等讀取鎖（最長 70 ms），所以改成先拿讀取鎖。
  寫入呼叫的最長約 50 ms 是 CFS 節流（行程已用滿 0.5 CPU），不是停寫。checkpoint 的 CPU：每分鐘 0.25–0.8 秒（0.4–1.3% 的
  一顆 CPU），和每 200 筆一次時（0.2–0.7 秒）差不多——寫回的總頁數相同，多出來的只是次數（每分鐘 92–307 次，各兩次 fsync）。
- 停寫期間：寫入在事件迴圈上排隊（W5.16，見下方「寫入的排隊」），事件迴圈不卡；`_read` 改到執行緒等、`_read_sync` 改用臨時連線，讀取不等。停寫期間不開始 GC（`gc.disable()`，結束時照原狀恢復）：QA DG5 最慢的一筆寫入（678 ms）是停寫裡的一次全量回收。
- `GET /debug/stats` 的 `wal`（同 stats token 規則）：`bytes`（WAL 檔大小）、`log_bytes`（上次 checkpoint 看到 WAL 裡的頁數 × 4120）、
  `pause_ms` 與 `pause_ms_10s`（停寫的 p50/p95/max/count，後者只算最近 10 秒）、`truncations`、`restarts`、`skips`、
  `over_hard`、`write_waits`。
- 上限：checkpoint 跟得上時 WAL 檔約為上限的 1/4 加上一輪 checkpoint 期間的寫入。寫入快過 checkpoint 時，
  WAL 到上限的 4 倍、checkpoint 又還在跑，新的寫入先等它做完（非同步等，不卡事件迴圈），所以約 4 × `db_wal_max_mb`。
  **這不是無條件的硬上限**：別的連線的讀取交易一直開著（或別的程序在讀），寫回不完或 TRUNCATE 等 0.2 秒等不到就放棄，
  5 秒內不再試；這段期間寫入照常，WAL 可以超過 4 倍。此時記 WARNING「WAL is … could not be truncated」（每分鐘最多一則），
  並累計 `wal_over_hard`。同一程序內的讀取都很短，不會造成這種情況。
- 耐久性不變：checkpoint 只把已 `COMMIT` 的頁面搬回資料庫檔，仍是 WAL＋`synchronous=NORMAL`。
- 清除（啟動時與每小時）分批刪除，每批 2000 列一筆交易，批與批之間 WAL 檔超過上限就先等（或做）一次 checkpoint。一筆交易的 WAL 截不掉：
  伺服器映像檔的 SQLite（Debian 套件）編譯時開了 `SQLITE_SECURE_DELETE`，預設 `secure_delete=1`，刪除會把釋放的頁面
  補零寫一遍；soak 的種子資料庫在啟動清除時一次寫了 350 MB WAL（同一個清除在 `secure_delete=0` 時只寫 30 MB）。

**寫入的排隊**（W5.16）：寫入鎖空著就在事件迴圈上直接做（同 SYNC §11.5）。鎖被拿著（checkpoint 停寫、執行緒裡的清除），
或前面已有寫入在排隊時，寫入排進事件迴圈上的 FIFO：一個執行緒替整個佇列等鎖，拿到後在事件迴圈上依到達順序做完，
每段最多 20 ms，段與段之間讓出一次迴圈。以前每筆都改到執行緒等，之後的寫入看到鎖被執行緒裡的寫入拿著也跟著改走執行緒，
0.5 CPU 下每筆都付 GIL 交接、執行緒池等待與回到迴圈的代價，連成最長 235 筆、2.0 s 的車隊（QA DG5）。
提交在回覆之前、同一房的順序、取消（排進去的寫入照樣做完，呼叫端拿到 `CancelledError`，同以前 `to_thread` 的行為）、
關閉都不變；清除的大批寫入仍在執行緒。

**記憶體與 GC**（W5.16）：
- 動作帳本（`game.action_ledger`）每一筆存成原 `RESULT` payload 的 JSON 文字（一個字串，GC 不追蹤、不必 deepcopy）；
  第一次的 `RESULT` 與重送（加 `"duplicate": true`）都從這份文字組成，位元組與以前相同（只有 `req_id` 不同）。
  上限：本場次成功的 `EXP_LAB` 數 × 編碼後的大小，整個場次都留著（SYNC §4：記憶體快速路徑是本場次全部）。
- 啟動完成後（資料庫、主題包、第一次清除之後）`gc.collect()` 再 `gc.freeze()`：靜態內容移到永久代，之後的全量回收不再掃它們；
  關閉時 `gc.unfreeze()`。之後產生的循環垃圾照常回收（凍結的只有啟動時已存在的物件）。
- `GET /debug/stats` 的 `gc`（同 stats token 規則）：`collections`（各代次數）、`collected`、`uncollectable`、
  `gen2_pause_ms` 與 `gen2_pause_ms_10s`（p50/p95/max/count）、`frozen`、`thresholds`、`counts`。
- 實測（QA 的 loadtest，50 房、換房、W4 流量、`--cpus 0.5 --memory 512m`、各 300 秒；基準 53a4277 加上 GC 統計）：

  | | 基準 | ＋帳本存文字 | ＋凍結 | ＋寫入排隊 |
  |---|---|---|---|---|
  | gen-2 暫停最長 | 903 ms | 596 ms | 226 ms | 318 ms |
  | 交易 p95（每 10 秒取樣）最高 | 385 ms | 368 ms | 173 ms | 0.8 ms |
  | 房鎖等待 p95 最高 | 286 ms | 305 ms | 21 ms | 165 ms |
  | 交易或房鎖 p95 ≥ 50 ms 的取樣 | 15/44 | 7/44 | 3/44 | 1/43 |
  | 每個請求的 CPU | 4.66 ms | 4.25 ms | 4.21 ms | 4.13 ms |

  行程用滿 0.5 CPU，單次執行之間差異不小（gen-2 暫停落在哪一個取樣、暫停多長）。
- 30 分鐘（同上，全部改動）：交易 p95 每個取樣都 ≤ 1 ms；gen-2 共 7 次、每次回收約 7.5 萬個物件，`uncollectable` 0；記憶體（不含頁快取）前 20 分鐘長到約 385 MB 後持平在 345–376 MB（各快取到上限），沒有一直長的垃圾。gen-2 暫停跟著常駐的狀態變長（362 → 510 ms），房鎖等待 p95 的高點都在這些暫停與 CFS 節流上。
- 帳本大小（同一次的資料庫）：每筆 JSON p50 2.0 KB、最大 3.8 KB；loadtest 的場次最多 21 筆、約 45 KB。

**Render 上要設的環境變數**

| 變數 | 值 | 說明 |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | （金鑰） | 設了就自動使用 Claude；不設時 AI 關閉，改用規則判定 |
| `FEYNRUTA_CLIENT_IP_HEADER` | `True-Client-IP` | 限流用的來源 IP（見[資安與防濫用](#資安與防濫用)）；不設時所有玩家會被當成同一個 IP |

其他限流參數用正式預設即可（[資安與防濫用](#資安與防濫用)的表格）。做壓力測試時暫時把 `FEYNRUTA_LOGIN_PER_MIN`、`FEYNRUTA_REGISTER_PER_HOUR`、`FEYNRUTA_REGISTER_GLOBAL_HOUR` 設成 `0`，測完刪掉。

**限制**

- **資料保存**：Render 服務的檔案系統是暫時的，只有掛持久硬碟的路徑會保留。資料庫放在掛在 `/data` 的 1 GB 持久硬碟上，重新部署或重啟都不會清空。沒掛硬碟之前，每次重新部署都會清空所有帳號、探險存檔與學習紀錄（2026-12-13 實測確認）。掛硬碟的步驟：
  1. 服務頁面 → **Disks** → **Add Disk**，Mount Path 填 `/data`，大小 1 GB（另計費）。
  2. 儲存後 Render 會重新部署一次。
  3. 部署後確認寫得進去：註冊一個新帳號（回 201），再重新部署一次，確認那個帳號還能登入。
- **掛硬碟的代價**：
  - 部署時會先停舊的再啟動新的（不能零停機），部署期間約有幾十秒連不上，部署前要先通知玩家。
  - 只能有一個執行個體（本來就只能一個，見下面）。
  - Render 會定期為硬碟自動快照，資料出問題時可以在 **Disks** 頁面還原。
  - 硬碟只有這個服務能用，要把資料拿出來，得從服務的 **Shell** 複製 `/data/feynruta.db`。
- **不會休眠**：付費方案常駐執行，沒有免費方案「閒置 15 分鐘休眠」的問題。
- **資源**：0.5 CPU、512 MB 記憶體。密碼雜湊（PBKDF2 200,000 次）很吃 CPU，實測每秒約可處理 3 次登入，大量同時登入時會排隊（[壓力測試](#壓力測試)：200 人同時登入約 1 分鐘全部完成）。
- **只能單一程序、單一執行個體**：登入 token、大廳、場次狀態、港口的船、限流與 AI 額度都在記憶體。重啟後玩家要重新登入；也不能開多個執行個體分散負載（第二個執行個體看不到第一個的場次）。
- **容量**：見[壓力測試](#壓力測試)。港口合併廣播之後，瓶頸主要在探險島（同時在線約 200–250 人）。

**更新流程**

1. PR 合併到 `main`，CD 跑完測試、推送新的映像檔。
2. 在 Actions 確認這次 CD 的 `server-image` 成功後，到 Render 服務頁面按 **Manual Deploy → Deploy latest reference**，Render 會重新拉取 `:main` 映像檔（映像檔部署不會自動更新；要自動化可以在 Render 的 **Settings → Deploy Hook** 取得網址，讓 CD 推完映像檔後呼叫）。
3. 開 `https://feynruta.onrender.com/healthz`，看到 `{"ok":true}` 表示新版已上線。
4. 如果改了協定（例如新增訊息類型），舊版 Client 可能看不懂新訊息，要同時推 `v*` tag 發新版 Client，並請玩家下載新版。例如港口合併廣播（`BOAT_BATCH`）需要 v1.2.0 以後的 Client。
5. 部署期間約有幾十秒連不上（掛了持久硬碟，不能零停機），部署前先通知玩家。部署後用一個舊帳號登入，確認資料還在。

**未來：改用 Supabase（PostgreSQL）**（規劃中，尚未實作）

改成外部資料庫後，資料不再綁在 Render 的硬碟上：可以在 Supabase 的後台直接查詢、備份，也不會因為重新部署而受影響。要做的事：

1. **資料庫層**：`backend/store/db.py` 目前用 `sqlite3`（`asyncio.to_thread`）。要改成支援 PostgreSQL（例如 `asyncpg`），既有方法的簽名不變；擴充房實驗上線後另有 `Database.transaction()`（[ADR-0001](../docs/adr/0001-expedition-unit-of-work.md)），Hub 與學習紀錄經它寫入，換資料庫時只換它的實作（對應表見 ADR-0001 §7）。SQL 要改的地方：
   - 佔位符 `?` 改成 `$1`、`$2`……
   - 自動編號改成 `GENERATED ALWAYS AS IDENTITY`
   - 時間改用 `timestamptz`
   - 取回剛新增的編號改用 `RETURNING id`
   - 交易：`BEGIN IMMEDIATE … COMMIT` 改成 `async with conn.transaction()`；guard 的 `INSERT … ON CONFLICT DO NOTHING` 同語法，以 `RETURNING 1` 判斷是否命中
   - `PRAGMA user_version` 改成 `schema_migrations(version)` 表；`WITHOUT ROWID` 刪除；部分唯一索引（`session_results … WHERE visit_id <> ''`）原樣保留
2. **設定**：新增環境變數 `FEYNRUTA_DATABASE_URL`，例如 `postgresql://...supabase.co:5432/postgres`。有設就用 PostgreSQL，沒設就照舊用 `FEYNRUTA_DB_PATH` 的 SQLite，本機開發與測試仍用 SQLite。
3. **連線**：
   - 用 Supabase 的 Session pooler 或直接連線（不要用 Transaction pooler，它不支援 `asyncpg` 預設的 prepared statements）。
   - 連線字串含密碼，只放在 Render 的環境變數。
   - 連線數設小，例如 pool 上限 5；Server 只有一個程序。
4. **資安**：
   - Supabase 預設會對外開放 REST API（PostgREST）。這個專案只從 Server 直連資料庫，所以要對所有資料表開啟 Row Level Security 且不建任何 policy，讓 `anon` 和 `authenticated` 角色讀不到任何資料。
   - 不要把 Supabase 的 `service_role` 金鑰或連線字串放進 Client。
5. **搬資料**：寫一次性的腳本，從 `/data/feynruta.db` 讀出資料寫進 PostgreSQL（使用者、場次、事件、光點、探險存檔、學習紀錄）。搬完後確認筆數一致，再切換環境變數。擴充房實驗上線後另加：
   - `expedition_evidence`（全部搬；JSON 文字欄 `choice_ids`、`assistance`、`covers_item_ids`、`detail` 轉 `jsonb`）、`lesson_attempts`（全部搬，含 `UNIQUE (source, source_key)`）、`lesson_book.d1_end` 與 `session_results.visit_id`（含空字串的舊列）。
   - `exp_lab_actions` 不搬：搬遷要停服，進行中的場次本來就會結束，這張表只用於當場次的重送。
   - 探險存檔的 `eai_v1` 原樣搬（JSON 欄位，不解析）。
   - 搬完後比對每位玩家的 `expedition_evidence` 筆數，以及 `session_results` 中 `visit_id` 非空的列數。
6. **保留與清除**：`exp_lab_actions` 與 `expedition_evidence` 的定時清除（[SPEC-EXP-SYNC §2.5](expedition-sync.md)）照樣由 Server 每小時執行；RLS 規則同樣套用到這兩張新表。
7. **測試**：
   - 現有測試照常跑 SQLite。
   - 另外在 CI 用 PostgreSQL 服務容器跑一次資料庫測試（`backend/tests/test_db*.py`），確保兩種資料庫行為一致。
8. **切換後**：可以把 Render 的持久硬碟拿掉。拿掉後部署可以零停機，但記憶體中的狀態（token、場次、限流）仍然只能有一個執行個體，見上面的限制。

**部署後驗證**（2026-12-13 對正式環境實測，全部通過）

| 項目 | 預期結果 |
| --- | --- |
| `GET /healthz` | `{"ok":true}` |
| 註冊帳號 `<script>` | 422（帳號只能用字母、數字、`_`、`-`） |
| 密碼超過 128 字 | 422 |
| REST body 超過 16 KB | 413 |
| 登入帳號 `x' OR '1'='1` | 401 帳號或密碼錯誤（沒有 SQL 注入） |
| 港口兩人，一人開船 | 另一人收到 `BOAT_BATCH` |
| 一條連線一次送 80 則需要回覆的訊息 | 前 60 則正常，其餘回 `RATE_LIMITED`，連線不斷 |
| 送一則超過 64 KB 的訊息 | Server 以關閉碼 1009（message too big）斷線 |
| 同一帳號連續猜錯 8 次密碼 | 第 9 次起連正確密碼也回 429，訊息中有還要等幾秒 |
| 每次帶不同的偽造 `True-Client-IP` 連續登入 | 仍在同一組每 IP 限流內被擋（429），偽造標頭無法繞過 |
| 每日一橋送出一題 | `RECALL_RESULT` 的 `judge` 為 `ai`，約 5 秒內回來 |
