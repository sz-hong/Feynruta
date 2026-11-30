# Feynruta：拱心群島

網路程式設計期末專題。以費曼學習法與哈柏露塔學習法為基礎的多人連線學習遊戲：玩家閉卷把概念講成一座「橋」，由對手逐句提問、插旗找錯，系統逐句揭曉並給更正卡，稍後閉卷修復。

| 項目 | 內容 |
| --- | --- |
| Server | Python、FastAPI（REST + WebSocket） |
| Client | Python、PySide6 桌面程式（3D 揭曉以內嵌網頁元件繪製） |
| 開發方式 | 規格驅動開發：規格在 [`specs/`](specs/README.md)，先改規格再寫程式 |

## 文件

- [規格總覽](specs/README.md)：需求、遊戲規則、架構、協定、資料模型、介面、AI、任務、報告對照
- [課程規定](docs/期末專題.pdf)
- [文獻整理](docs/literature-review.md)
- [規則評估總結](docs/evaluation-final.md)

## 執行

```bash
pip install -r requirements.txt
```

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

```bash
python -m client.main http://127.0.0.1:8000
```

AI 功能（M2）：設定環境變數 `ANTHROPIC_API_KEY` 後啟動 Server 即採 AI 驗橋；沒有金鑰時自動使用對照模式（自評）。要在沒有金鑰時試玩 AI 流程，可用假 AI：

```bash
FEYNRUTA_AI=fake uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

課後功能（M3）：大廳的「速橋（單人）」可以一個人和 AI 學徒對練；「學習歷程」可看歷史與重播、校準曲線、獎章，以及錯題本與到期複習。

修改提示詞後，用真實 Claude 跑測試輸入（需金鑰）：

```bash
python -m backend.ai.eval_prompts
```

```bash
pytest
```

Linux 無圖形環境執行 Client 測試前，需要安裝 Qt 的系統函式庫（例如 `libegl1`、`libxkbcommon0`）；測試會自動使用 offscreen 模式。

## 目錄

```text
backend/   Server（FastAPI）
client/    Client（PySide6）
shared/    Server 與 Client 共用的協定模型
content/   主題包 JSON
specs/     規格
docs/      課程文件與研究資料
```
