<div align="center">

# 拱心群島 Feynruta

**用自己的話講清楚，才算真的懂。**<br>
一款多人連線的 3D 學習遊戲

[![CD](https://github.com/sz-hong/Feynruta/actions/workflows/cd.yml/badge.svg)](https://github.com/sz-hong/Feynruta/actions/workflows/cd.yml)
[![Release](https://img.shields.io/github/v/release/sz-hong/Feynruta?label=release)](https://github.com/sz-hong/Feynruta/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)

[下載](https://github.com/sz-hong/Feynruta/releases/latest) ·
[快速開始](#快速開始) ·
[期末報告](docs/期末報告.md) ·
[規格文件](specs/README.md)

![島嶼探險：在新月灣的海灣村和村民對話，用自己的話解釋「地軸傾斜」，下方選信心 1–3](docs/expedition.png)

</div>

登上一座知識之島，一區一區往山頂爬。每個事件都是一題：先押自己有多確定，再用自己的話講、找出錯句、排出因果；講錯的地方當場給更正卡，之後再回來重講修好。

名字來自兩種學習法：**費曼學習法（Feynman）**——用自己的話講給別人聽；**哈柏露塔（Havruta）**——兩人一組互相提問、互相挑錯。

## 遊戲模式

| 模式 | 人數 | 玩法 |
| --- | --- | --- |
| 🏝️ **島嶼探險**（主模式） | 1–4 人 | 在 3D 島嶼上探索，和村民對話、驅散迷霧怪、修復遺跡，打倒每一區的關主，最後點亮山頂燈塔 |
| ⚓ **海上砲戰** | 2–6 人，兩隊 | 船長開船、全員答題，答對才能開砲或修船，先打沉對方獲勝 |
| 🍺 **海盜酒館吹牛大會** | 1–6 人 | 每人編一段以假亂真的傳說，和真正的重點混在一起，大家押金幣找出真的 |
| 📅 **每日一橋** | 1 人 | 每天幾分鐘，複習到期的錯題與概念 |

課後可以到圖書塔查看自己的學習歷程與錯題本。

## 畫面

| 登入 | 港口大廳 |
| :---: | :---: |
| ![登入畫面](docs/report/01-login.jpg) | ![港口大廳](docs/report/02-harbor.jpg) |
| **海上砲戰** | **海盜酒館** |
| ![海上砲戰](docs/naval.png) | ![海盜酒館](docs/report/05-tavern.jpg) |
| **學習歷程** | **規則卡** |
| ![學習歷程](docs/learning-profile.png) | ![規則卡](docs/report/06-rules.jpg) |

## 怎麼玩

1. 到 [Releases](https://github.com/sz-hong/Feynruta/releases/latest) 下載 Windows 或 macOS 版，解壓縮。
2. 打開遊戲：
   - Windows：執行 `Feynruta\Feynruta.exe`（出現 SmartScreen 警告時，按「其他資訊 → 仍要執行」）。
   - macOS：第一次開啟前先在終端機執行 `xattr -cr Feynruta.app`，再打開 `Feynruta.app`。
3. 註冊帳號、登入，就能開始玩。

自己架 Server、從原始碼執行見 [specs/deployment.md](specs/deployment.md)。

## 文件

| 文件 | 內容 |
| --- | --- |
| [期末報告](docs/期末報告.md) | 專題書面報告：動機、文獻、系統設計、成果與結論 |
| [規格文件](specs/README.md) | 遊戲規則、系統架構、通訊協定、資料模型、部署（本專案採規格驅動開發） |
| [文獻整理](docs/literature-review.md) | 遊戲設計所依據的學習研究 |

## 開發團隊

網路程式設計期末專題 第 5 組

| 成員 | 學號 | 負責 |
| --- | --- | --- |
| 洪紹禎 | D1249373 | 後端（Server） |
| 林永富 | D1249179 | 前端（Client） |

## 授權

程式碼以 [MIT License](LICENSE) 釋出。隨附的第三方素材保留各自的授權：[Three.js](https://threejs.org/)（MIT）、[Kenney Nature Kit](https://kenney.nl/assets/nature-kit) 與 [Pirate Kit](https://kenney.nl/assets/pirate-kit)（CC0）、[Poly Haven](https://polyhaven.com/)（CC0），詳見 [`client/web/assets/CREDITS.md`](client/web/assets/CREDITS.md)。
