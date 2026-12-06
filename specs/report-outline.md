# 規格：書面報告對照

> 規格編號：SPEC-REPORT · 版本：1.0（2026-11-30）
> 依課程 `docs/期末專題.pdf`「書面報告需包含以下的內容」逐章對照資料來源。
> 完成的書面報告：[`docs/期末報告.md`](../docs/期末報告.md)。

| 章 | 課程要求 | 內容來源 |
| --- | --- | --- |
| 1. 簡介 | 主要目標與功能、研究動機、**人力分配與工作時程** | requirements §1、§3、§4；人力分配見下方；時程依 [tasks.md](tasks.md) 的里程碑填入日期 |
| 2. 文獻 | 介紹相關作品、這些作品的功能、與本專題的差異 | 下方「相關作品比較」；學習研究依據見 `docs/literature-review.md`（APA 格式） |
| 3. 方法 | 3-1 子模組、功能、關係與介面 | [architecture.md](architecture.md) §3、§4、§5 |
| | 3-2 Client 與 Server 運作流程 | [architecture.md](architecture.md) §6、§7 |
| | **3-3 以循序圖說明 Client 與 Server 之間訊息傳遞的流程** | [protocol.md](protocol.md) §8（7 張循序圖） |
| 4. 成果 | 專題成果 | 完成後填寫：畫面截圖、課程規定對照表（requirements §2）逐項展示 |
| 5. 結論 | — | 完成後填寫；可引用 `docs/evaluation-final.md` 的設計評估與限制 |
| 6. 參考文獻 | — | `docs/literature-review.md` 的 APA 條目 |

## 人力分配

| 成員 | 負責 |
| --- | --- |
| 後端（@Hong） | Server 全部子模組、`shared/protocol.py`、主題包、AI 模組與提示詞 |
| 前端 | Client（PySide6）全部子模組、3D 揭曉頁面、整合測試 |

## 相關作品比較（文獻章草稿）

| 作品 | 功能 | 與本專題的差異 |
| --- | --- | --- |
| Kahoot!、Quizizz | 教師出題、學生搶答、排行榜 | 選擇題與搶快；本專題要求閉卷講解、逐句被提問，不計時、不排名 |
| Quizlet、Anki | 字卡與間隔複習 | 個人記憶練習；本專題是多人講解與互相檢驗，並包含間隔複習 |
| ChatGPT 等 AI 家教 | 與 AI 對話問答 | 單一對話對象、AI 隨時給答案；本專題由同儕提問，AI 只在揭曉與提示時出場 |
| PeerWise | 學生互相出題、答題、評論 | 以出選擇題為主；本專題以講解與找錯為核心 |
| 同儕教學法（Peer Instruction）課堂工具 | 個別作答 → 討論 → 再作答 | 本專題的插旗流程採用同樣的「暗插 → 討論 → 移動一次」結構 |
