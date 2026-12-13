# 安裝、部署與操作

| 項目 | 內容 |
| --- | --- |
| 文件編號 | SPEC-DEPLOY |
| 狀態 | 已確認 |
| 相關 | [architecture.md](architecture.md)、[ai.md](ai.md)、[data-model.md](data-model.md) |

從原始碼安裝、啟動 Server 與 Client、多台電腦連線、AI 設定、主題包、測試，以及 CI／CD 打包與 Docker 部署。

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

本機與課堂使用 HTTP／WebSocket；若要在網際網路上正式使用，請放在 HTTPS／WSS 反向代理之後。

## AI 設定

AI 功能使用 Anthropic 的 Claude API，**金鑰只放在 Server**，Client 不需要也不會拿到。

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
| `FEYNRUTA_PACKS_DIR` | `content/packs` | 主題包目錄 |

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
- 迷霧講法（探險的迷霧怪、海上砲戰的迷霧題）：1 句錯的段落（0–2 句錯的段落保留在資料中）
- 交錯複習題

格式與驗證規則見 [specs/data-model.md](data-model.md) §3。新增主題包時，放一個 JSON 檔到 `content/packs/` 再重啟 Server 即可。

## 壓力測試

`tools/loadtest.py` 模擬很多玩家同時登入、在港口開船或在探險島走動（每人每秒送 10 次移動，同 Client），量測延遲與上限：

```bash
python tools/loadtest.py --server https://feynruta.onrender.com --stages 10,25,50 --scenario harbor
```

- `--scenario`：`harbor`（全部在港口）、`expedition`（每 4 人一座探險島）、`mixed`（各一半）。
- 每個階段印出：登入時間、往返延遲（`LIST_ROOMS` → `RESULT`）、廣播延遲（A 移動 → B 收到）、每人每秒收到的訊息數、錯誤與斷線。
- 測試帳號是 `loadtest0000`、`loadtest0001`……，第一次執行時註冊，之後重複使用；不會作答，不會呼叫 AI。

**Render 實測**（2026-12-13，新加坡區；測試端到 Server 的網路往返約 270 ms，下表已含這段）

| 情境 | 同時在線 | 往返延遲 p50／p95 | 結果 |
| --- | ---: | ---: | --- |
| 港口 | 25 | 267／286 ms | 正常，訊息全數送達 |
| 港口 | 50 | 458／595 ms | 開始延遲，每人只收到約 6 成的船位更新 |
| 港口 | 75 | 701／994 ms | 明顯延遲 |
| 探險島（4 人一島） | 200 | 288／327 ms | 正常 |
| 探險島（4 人一島） | 300 | 451／573 ms | 開始延遲 |
| 探險島（4 人一島） | 400 | 595／922 ms | 明顯延遲 |

- 全部階段都沒有錯誤或斷線。
- 港口會把每一次移動廣播給港口裡的所有人（N²），是最先到上限的地方：同時在港口開船約 25–40 人。探險島的移動只廣播給同一座島的人，約可撐 200–250 人。
- 登入要算密碼雜湊，200 人同時登入約 1 分鐘全部完成（每秒約 3 人）。
- 300 人以上時，測試端本身（一台 4 核心的機器）也接近上限，數字只能當參考。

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
