# 寶藏競速島（race）

> 競爭模式，獨立於島嶼探險的合作玩法：探險裡大家一起打關主、一起拼遺跡；寶藏競速島則是各自為戰、比誰搶到的寶箱多。
> 實作：`backend/game/race.py`（狀態機）、`backend/main.py`（時鐘）、`client/web/js/screens/race.js`（3D 畫面）。

## 目錄

1. [一句話與學習原理](#1-一句話與學習原理)
2. [建立與加入](#2-建立與加入)
3. [島與寶箱](#3-島與寶箱)
4. [時間與時鐘](#4-時間與時鐘)
5. [開箱、作答與計分](#5-開箱作答與計分)
6. [結算、經驗值與學習紀錄](#6-結算經驗值與學習紀錄)
7. [協定](#7-協定)
8. [Client 畫面與預覽](#8-client-畫面與預覽)
9. [斷線與離開](#9-斷線與離開)
10. [測試](#10-測試)

## 1. 一句話與學習原理

一座圓形的小島，每隔幾秒在隨機的地方冒出寶箱。2–6 人同時在島上跑，走到寶箱旁按 Enter 打開、回答箱子上的題目並選信心 1–3；**第一個答對的人拿走寶箱**。答錯依信心扣分。10 分鐘後依分數排名。

| 設計 | 依據 |
| --- | --- |
| 每題先選信心，答錯也照信心扣分 | 與探險的燈火相同（[expedition.md §5](expedition.md#5-信心燈火體力與道具)）：這是**適當評分規則**，只有照實選信心，期望得分才最高 |
| 題目全部是封閉題型，由 Server 判定 | 比賽要即時、公平，不能等 AI；也不讓答案在 Client 端可見 |
| 答錯的寶箱不能再開 | 避免亂猜：每個寶箱只有一次機會，猜錯還要扣分 |
| 結算只列分數與自己的錯題 | 錯題與更正只有本人看得到（心理安全）；排行榜只有分數與寶箱數 |

## 2. 建立與加入

- 在群島港口開船到 **🏆 寶藏島**，按 Enter（或從航海日誌）建立場次：選主題包，可選 0–3 個概念（不選＝主題包的全部概念）。
- 建立後進入等候室（同真假大考驗）。其他人開船到外圍的寶藏競速島場次，或輸入代號加入；**不分隊**，所有人都在 A 隊名單。
- 2–6 人；滿 6 人時再加入回傳 `TEAM_FULL`。只能在等候中加入（`LOBBY`），開始後不能中途加入。
- 建立者按「開始」：人數不足 2 人時不能開始。

## 3. 島與寶箱

| 參數 | 值 | 說明 |
| --- | --- | --- |
| 島的半徑 `RADIUS` | 26 | 玩家位置會被限制在圓內 |
| 寶箱冒出範圍 `CHEST_RADIUS` | 22 | 寶箱之間至少相距 `MIN_GAP` = 6 |
| 開場寶箱 `FIRST_CHESTS` | 3 | 包含在 `RACE_START` 裡 |
| 冒出間隔 `SPAWN_EVERY` | 6 秒 | 場上寶箱少於上限時才冒 |
| 場上上限 | min(6, 2 + 在線人數) | |
| 寶箱壽命 `CHEST_LIFE` | 60 秒 | 沒人打開的寶箱沉回地底（`RACE_CHEST_GONE`，`by: null`） |
| 開箱距離 `REACH` | 3 | Server 另給 0.5 的寬限 |
| 移動速度上限 `SPEED_MAX` | 10／秒 | 太快時只往那個方向走允許的距離；移動訊息間隔至少 0.05 秒 |

玩家開場站在半徑 4 的圓上，平均分開。

寶箱有三種等級：

| 等級 | 寶箱分數 | 機率 | 題型（依序找主題包有的） |
| --- | --- | --- | --- |
| 🪵 木箱 `wood` | 1 | 60% | 快問快答（是非） |
| 🥈 銀箱 `silver` | 2 | 30% | 應用情境、快問快答 |
| 🥇 金箱 `gold` | 3 | 10% | 迷霧（找錯句）、因果鏈、應用情境 |

題目沿用探險的出題（`expedition/questions.make_question`），只用 Server 能自動判定的題型；同一概念的同一題型依序換題。主題包沒有合適題型時退回快問快答。

## 4. 時間與時鐘

- 一場 `DURATION` = 600 秒（10 分鐘）。比賽時間**不會因為斷線而暫停**。
- 狀態機本身不碰時間：時間來自注入的 `clock()`（秒）。Hub 在開始後每 `race_tick`（1 秒）呼叫一次 `tick()`：
  1. 打開超過 `ANSWER_SEC` + 1 秒（30 + 1）沒有作答：視為逾時（`RACE_RESULT`，`verdict: "timeout"`，不加不扣，之後不能再開這個寶箱）。
  2. 時間到：結算（§6）。
  3. 沒人打開且超過壽命的寶箱消失。
  4. 場上未滿且距離上一次冒出 ≥ 6 秒：冒出一個新寶箱（`RACE_CHEST`）。
- 有人打開中的寶箱不會過期。
- 場次結束（或沒有人）時，Hub 停止這個場次的時鐘。

## 5. 開箱、作答與計分

1. 走到寶箱 3 格內，送 `RACE_OPEN`。Server 檢查：寶箱還在（否則 `WRONG_STEP`）、你沒有正在答別的寶箱（`BUSY`）、你沒答過這個寶箱（`LOCKED`）、距離夠近（`TOO_FAR`）。成功時回傳題目，並廣播這個寶箱「有人在開」。
2. 同一個寶箱可以有多人同時打開，誰先答對誰拿走。
3. 作答時角色不能移動（Server 忽略移動）。可以按「放棄」（`RACE_CLOSE`）：不加不扣，但之後不能再開這個寶箱。
4. 送出 `RACE_ANSWER`（答案＋信心 1–3）：

| 結果 | 得分 | 寶箱 |
| --- | --- | --- |
| 答對 `ok` | 寶箱分數 ＋ 信心分數（1／2／3） | 你拿走；其他正在答的人收到 `taken`（不加不扣，之後還能開別的寶箱） |
| 部分正確 `partial`（因果鏈部分對） | 0／+1／+1 | 留在原地，你不能再開 |
| 答錯 `wrong` | 0／−1／−3 | 留在原地，你不能再開 |

分數可以是負的。信心分數與探險的燈火相同：在答對機率 p 下，信心 1、2、3 的期望得分分別是 p、3p − 1、6p − 3，門檻是 p = 1/2 與 p = 2/3，所以照實選信心最划算。

## 6. 結算、經驗值與學習紀錄

- **排行榜**：依分數、寶箱數、答對題數排序，三者都相同時名次相同；中途離開的人仍列在榜上（標示「離開」）。另外列出作答數與信心校準平均。
- **經驗值**：`race` = max(0, 分數)；第一名（唯一、分數 > 0、至少 2 人）另得 `race_win` +3。
- **結算畫面**（`RACE_END`）：排行榜、本人的經驗值、本人答錯或部分正確的題目（最多 20 題，含更正與出處）、說明性回饋句（信心和結果是否對得上，同 [expedition.md §9.1](expedition.md#91-回饋句解釋性回饋)）。
- **學習紀錄**（`learning_report`）：
  - 信心 2–3 卻沒答對的題目進錯題本（對應到最接近的重點），第 1、7 天出現在每日一橋。
  - 每一題的信心校準分數進入校準曲線。
  - 計數：`race_chests`（拿到的寶箱）、`race_answers`（作答數）、`race_wins`（第一名）。
  - 歷史紀錄：名次、人數、分數、寶箱數、回饋句；重播資料是排行榜與每個寶箱的去向（誰拿走、題目、更正）。
- 所有人都離開（沒有人到結束）時不計分、不寫紀錄。

## 7. 協定

模式 `"race"`，步驟 `RACE`（開始後）→ `SUMMARY`（結束）。不送 `STEP` 訊息：Client 收到 `RACE_START` 就切換到競速畫面。

### Client → Server

| type | payload | 回覆 | 說明 |
| --- | --- | --- | --- |
| `CREATE_ROOM` | `{mode: "race", pack_id, concept_ids?}`（0–3 個） | `RESULT` | 進等候室 |
| `JOIN_ROOM` | `{code, team: "A"}` | `RESULT` | |
| `START_GAME` | `{}` | `RESULT` | 建立者，至少 2 人 |
| `RACE_MOVE` | `{x, z, heading}` | **不回覆**，也不回傳給送出的人 | 同 `EXP_MOVE` |
| `RACE_OPEN` | `{chest_id}` | `RESULT {chest_id, tier, value, question, seconds}` | 錯誤：`WRONG_STEP`、`BUSY`、`LOCKED`、`TOO_FAR` |
| `RACE_ANSWER` | `{chest_id, level: 1–3, answer}` | `RESULT {}` | `answer`：快問／應用是選項編號（int）；迷霧是 `{sentence_id, choice}`；因果鏈是卡片 id 的順序（最多 8 張）。不接受文字 |
| `RACE_CLOSE` | `{chest_id}` | `RESULT {}` | 放棄 |

### Server → Client

| type | 對象 | payload |
| --- | --- | --- |
| `RACE_START` | 每個人（開始、重新連線） | `me, seed, radius, duration, remaining, reach, answer_sec, pack_title, concepts, players[{user, x, z, heading, score, chests, online}], chests[], current`（重新連線時若正在答題，`current` 是 `RACE_OPEN` 的回覆內容） |
| `RACE_POS` | 其他人 | `{user, x, z, heading}` |
| `RACE_CHEST` | 所有人 | `{chest: {chest_id, x, z, tier, value, opened_by[]}}`（冒出或有人開／放棄） |
| `RACE_CHEST_GONE` | 所有人 | `{chest_id, by, tier?, points?}`（`by: null` 是過期） |
| `RACE_RESULT` | 本人 | `{chest_id, verdict: ok／partial／wrong／taken／closed／timeout, points, score, detail, correction, source}` |
| `RACE_SCORES` | 所有人 | `{players[...]}` |
| `RACE_END` | 每個人 | `{leaderboard[{rank, user, score, chests, answers, correct, calibration, left}], me, xp, mistakes[], feedback[]}` |

### Client 端的合法性檢查（`client/rules/validate.validate_race`）

- 還沒收到 `RACE_START` 或已經收到 `RACE_END`：不送出任何 `RACE_*`。
- `chest_id` 必填；`level` 必須是 1–3；`answer` 不能是文字、布林、空清單或含非字串的清單；迷霧答案要有 `sentence_id`。
- 位置只在比賽進行中送出（`raceMove`）。

## 8. Client 畫面與預覽

- **大廳**：群島西北方的 🏆 寶藏島（木箱與光柱）；等候中的競速場次出現在外圍的小島。建立對話框選主題包與 0–3 個概念。
- **等候室**：單一名單（不分隊），建立者看到「開始」。
- **競速畫面**（`screens/race.js`）：
  - 圓形小島、各等級顏色的寶箱與光柱（木／銀／金）、其他玩家的角色與名牌；寶箱名牌標示誰正在答、自己答過的寶箱標 🔒。
  - `W` `A` `S` `D`／方向鍵移動，靠近寶箱出現「Enter 打開」。
  - 上方正中央：剩餘時間；左上：自己的分數與即時排行榜。
  - 答題面板：題目（快問／應用是選項；迷霧是點錯句再選原因；因果鏈是點石塊依序排）、信心 1–3、倒數秒數、「放棄」與「開箱 ▸」。
  - 結果卡：得分、更正與出處，按「繼續尋寶 ▸」回到島上。
  - 結算：排行榜（自己那一行標示）、經驗值、回饋句、錯題；「回到港口 ▸」。
- **瀏覽器預覽**（沒有 Server）：`index.html?mock&mode=race`；`&duration=60` 縮短比賽。假玩家「小華」「阿明」會追寶箱，七成答對；開場旁邊的木箱與金箱留給你。

## 9. 斷線與離開

- 斷線不暫停比賽。正在答的寶箱視為放棄（不加不扣）。在寬限時間內重新連上：重送 `RACE_START`（含目前寶箱與分數）；比賽已結束則重送 `RACE_END`。
- 超過寬限時間或主動離開：從比賽移除（仍列在排行榜，標示離開）。所有人都離開時場次結束且不計分。

## 10. 測試

| 測試 | 內容 |
| --- | --- |
| `backend/tests/test_race.py` | 開場、時鐘（冒出、過期、逾時、時間到）、移動限速與範圍、開箱錯誤、搶寶箱、答錯鎖定、計分表與適當評分規則、放棄、排行榜與經驗值、學習紀錄、斷線、大廳 |
| `backend/tests/test_race_api.py` | 經 WebSocket 建立、加入、開始、搶寶箱，時間到結束並寫入學習紀錄 |
| `client/tests/test_race_client.py` | 合法性檢查、建立場次、轉送 `RACE_*`、只在比賽中送位置、錯誤提示、離開、網頁載入 |
| `client/tests/test_e2e.py::test_two_players_treasure_race` | 真的啟動 Server，兩個 Client 建立、加入、開始，走到寶箱旁打開作答 |
