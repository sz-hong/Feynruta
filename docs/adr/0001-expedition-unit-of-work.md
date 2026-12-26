# ADR-0001：探險實驗動作的工作單元（plan → commit → apply）

> ADR-0001 · 0.1 草案 · 2026-12-14 · 狀態：**提議**（待技術主管複審）· 對應 PR 72 審查 B1
>
> 相關：[SPEC-EXP-SYNC](../../specs/expedition-sync.md)（鍵、DDL、重送、延後結算）· [SPEC-EXP-LAB](../../specs/expedition-lab.md)（狀態機）· [架構 §6](../../specs/architecture.md#6-server-運作流程) · [需求 NFR-4](../../specs/requirements.md) · [部署：Supabase](../../specs/deployment.md#正式環境render)

## 1. 背景：現行程式怎麼寫入

| 環節 | 現況 | 位置 |
| --- | --- | --- |
| 狀態機 | `BaseGame.handle` 直接呼叫 `_on_*`，處理函式當場改記憶體 | `backend/game/base.py:113-132` |
| 探險作答 | `_apply` 一次改燈火、體力、區域燈火、日誌、錯題，並把存檔排進 `_saves` | `backend/game/expedition/game.py:778-824` |
| 全島燈火 | `_award` 一有正燈火就呼叫 `_shared_add`，立刻產生 `EXP_SHARED`（ALL） | `game.py:826-840`、`game.py:848-865` |
| Hub 收訊 | 取房鎖 → `handle` → **先送 `RESULT`** → `log_event` → `dispatch` | `backend/main.py:372-385` |
| 送出之後 | `dispatch` 尾端呼叫 `_after_dispatch`：探險存檔、XP、學習紀錄、建立 AI task | `main.py:147-188`、`main.py:190-200` |
| 學習紀錄 | `record_report` 依序寫 `session_results`、`concept_results`、`concept_mastery`、`lesson_book`、XP，每次各自 commit | `backend/learning/service.py:66-111` |
| 資料庫 | `_run` 每次呼叫自己 `commit()`；`save_expedition`、`delete_expedition_save` 內部又各 `commit()` 一次。沒有交易 API，也沒有遷移機制 | `backend/store/db.py:157-165`、`:399-420` |

現況的後果：

1. **存檔失敗時玩家已看到結果。** 記憶體已改、`RESULT` 與廣播已送出，重啟後回到舊存檔。延後結算後，首答鎖若沒寫進存檔，玩家重啟後可重答刷分。
2. **學習紀錄可能半套。** `record_report` 中途失敗會留下 `session_results` 有、XP 沒有的狀態；重試又會重記一份（`session_results` 沒有唯一鍵，`db.py:51-59`）。
3. **事件紀錄晚於結果。** `log_event` 在 `RESULT` 之後才寫，失敗時事件缺漏，與 FR-STATE-2「可重建整場流程」不符。
4. **規格互相衝突。** architecture §6 第 4–5 步寫「先回 RESULT 再寫紀錄」；architecture:314、:335、data-model:119、interfaces:931 卻要求「交易成功才提交」。deployment:388 寫「換 Supabase 時對外方法簽名不變」，沒有交易的位置。

## 2. 決策驅動因素

- **延後結算（PM A2）**：揭曉時要一次改多人的燈火、體力、全島燈火、`done` 與開門門檻。不能只成功一半。
- **首答鎖必須持久**：鎖定只記錄、不結算，所以「已鎖」本身就是要保存的事實。
- **部署限制**：單一程序、單一執行個體、SQLite、0.5 CPU、512 MB、1 GB 硬碟（deployment「正式環境」）。
- **已有序列化點**：同房動作已由 `Hub._room_lock` 序列化（`main.py:138-145`），不需要資料庫層的並行控制。
- **不能拖慢一般訊息**：移動（`EXP_MOVE`）不碰資料庫，維持現狀。

## 3. 選項

| 面向 | (a) plan → commit → apply | (b) 快照 → 執行 → 失敗還原 |
| --- | --- | --- |
| 作法 | 在受影響物件的**工作副本**上算出新狀態與寫入清單；交易成功後以指派換入 | 先 `deepcopy` 整個狀態機，照舊直接改；交易失敗時還原 |
| 失敗時 | 工作副本丟掉即可，正式狀態從未被改 | 必須完整還原，漏還原一個欄位就是半套狀態 |
| 物件身分 | 只換入 `Player`、`Lab` 與島上計數，`room.game` 不變 | 若以新物件取代 `room.game`，`_run_ai` 的 `room.game is game`（`main.py:229`）與 `_ticker` 會把進行中的 AI 結果丟掉；只能就地 `__dict__` 覆寫，容易出錯 |
| 副作用佇列 | plan 不碰 `_saves`、`_reports`、`_ai_queue` | 這三個佇列與 `_deferred` 也要一起還原 |
| 亂數 | plan 用 `(island_seed, attempt_id)` 衍生的獨立亂數，不消耗 `self.rng` | `self.rng` 狀態也要還原，否則重送結果不同 |
| 成本 | 只複製 1–2 位玩家與一組實驗（數 KB） | 每個動作複製整座島（4 人日誌各 ≤ 200 筆、世界、聊天、合作狀態），0.5 CPU 上每秒數十次不划算；`pack` 需排除在複製之外 |
| 對現有程式 | 新寫的實驗程式可直接採用；舊的 `_apply` 要改寫才能套用 | 不改舊程式就能包起來 |
| 測試 | 「plan 不改正式狀態」可用斷言檢查；apply 只有指派 | 要逐欄比對還原前後 |
| Supabase | 寫入清單可原樣送進 PostgreSQL 交易 | 同左，但還原邏輯與資料庫無關、仍須自備 |

(c)「維持現況，事後補償」直接排除：無法滿足延後結算的一次性，也無法阻止重啟後重答。

## 4. 決定

**採 (a)。** plan 在受影響物件的工作副本上計算；commit 以單一資料庫交易寫入；apply 只做指派，不得拋例外；通知在 apply 之後才組裝與送出。

（W5m 補）玩家的工作副本採寫入時複製（`lab.py` `_clone_player`）：可變欄位第一次被 plan 讀或寫時才從即時物件複製，從沒碰過的欄位不複製，plan 也拿不到它們的參照；`save()` 只讀即時值。只 append 的 `events_mem` 只複製清單本身，元素是建立後不再修改的事件紀錄。`current`、`talk` 照舊只換參照。這是效能改動，失敗時丟掉副本、正式狀態從未被改的規則不變（`backend/tests/test_lab_w5m_cow.py` 逐 plan 驗證）。

理由：

1. 失敗路徑最簡單：丟掉副本即可，不存在「還原漏一欄」。
2. 不更換 `room.game`，背景 AI、計時器與寬限 task 的身分檢查照常有效。
3. 新的實驗程式本來就要重寫，順勢採用成本最低。
4. 交易內容是資料（寫入清單），換資料庫時可以照搬。

取捨：

- 舊的作答路徑（`EXP_ANSWER`、`EXP_TALK`、互問、拼圖、關主戰）在階段 1 **不改寫**，仍是「先回 RESULT 再寫紀錄」。風險見 §8。
- 持有房鎖期間多一次資料庫交易的等待（預估 p95 < 50 ms，由 SPEC-EXP-SYNC §11 壓測確認）。

### 4.1 影響範圍與分期（建議）

| 階段 | 範圍 | 啟用條件 |
| --- | --- | --- |
| **1（P0，隨 SPEC-EXP-LAB）** | ① 擴充房（`exp_ai = 1`）的 `EXP_LAB` 全部動作、以 `EXP_INTERACT path` 建立實驗。② 實驗的伺服器端轉移：預測窗口到期、全組關閉、揭曉結算、重新登島時清理舊 `pending`。③ **所有模式**的學習報告：`record_report` 的全部寫入（探險另含 `_expedition_persist` 的存檔與 XP）合成一筆交易，並以 `visit_id` 去重；探險每趟一個 `visit_id`，其他模式用 `s{session_id}`（不改通知順序，只消除半套與重記）。 | 本 ADR 與 SPEC-EXP-SYNC 核可 |
| 2（P1） | 舊作答路徑改寫成 plan：`_apply`、`_award`、`_shared_add` 拆成純函式加換入；關主戰、拼圖結算進交易 | 第二個活動模型（EXT-08）開工，或 `EXP_ANSWER` 也要延後結算；且階段 1 上線後連續 2 週 `STORAGE_RETRY` 誤觸 = 0、壓測交易 p95 < 50 ms |
| 3（不排程） | `fib`、`naval`、`daily` | 只在換 Supabase 或多實例前重新評估。這些模式結束時才寫一次，現況風險低 |

**不建議第一版就全面套用**：舊路徑牽涉合作戰、拼圖、互問與 AI 回呼，改寫範圍大，且沒有延後結算的需求。階段 1 已涵蓋所有「結算延後」與「首答鎖」的寫入。

## 5. 介面

### 5.1 `Database.transaction()`

```python
class StorageError(Exception): ...   # 交易沒有寫入（含磁碟滿、I/O 錯誤）
class Duplicate(Exception): ...      # guard 命中：這筆工作已經寫過
class Conflict(Exception): ...       # require 命中：別的交易先寫了同一列（例如 lesson_attempts 主鍵）

async with db.transaction() as tx:   # tx: UnitOfWork
    tx.guard(sql, params)            # 影響 0 列 → 整筆放棄並拋 Duplicate
    tx.require(sql, params)          # 影響 0 列 → 整筆放棄並拋 Conflict；呼叫端重讀後重做一次
    tx.execute(sql, params)
    tx.save_expedition(user, pack_id, state)   # 與公開方法同名的語句建構器
    tx.add_xp(user, session_id, amount, reason)
```

| 規則 | 說明 |
| --- | --- |
| 緩衝 | `tx.*` 只把語句記在清單，不碰資料庫。區塊內**不能讀**；需要的資料在 plan 之前讀好 |
| 提交 | 正常離開區塊時，一次 `asyncio.to_thread`：取 `_lock` → `BEGIN IMMEDIATE` → 依序執行 → `COMMIT` |
| 失敗 | 任何 `sqlite3.Error` → `ROLLBACK` → 拋 `StorageError`；guard 命中 → `ROLLBACK` → 拋 `Duplicate`；require 命中 → `ROLLBACK` → 拋 `Conflict`（SPEC-EXP-SYNC §2.6） |
| 區塊內例外 | 一條語句都不執行，原例外照拋 |
| 巢狀 | 不允許，拋 `RuntimeError` |
| 連線模式 | 連線改用 `isolation_level=None`，由 UoW 明確下 `BEGIN`／`COMMIT`。`save_expedition`、`delete_expedition_save` 內部的 `c.commit()`（`db.py:407`、`:419`）移除 |
| 既有公開方法 | 簽名不變，改為「只含一條語句的交易」，呼叫端不用改 |
| 測試注入 | `Database(fault=...)` 可指定「下一筆交易在 COMMIT 前失敗」，供 AC-SYNC-16、AC-SYNC-30、AC-SYNC-31 使用 |

### 5.2 `LabPlan`

```python
@dataclass(frozen=True)
class LabPlan:
    reply: dict                              # 給請求者的 RESULT payload（伺服器轉移為 {}）
    writes: Callable[[UnitOfWork], None]     # 把事件、已處理動作、存檔、證據寫進 tx
    apply: Callable[[], None]                # 只做指派：換入工作副本、設定計數；不得拋例外
    outbound: Callable[[], list[Outbound]]   # apply 之後才呼叫，依新狀態組裝通知
```

- `ExpeditionGame._on_exp_lab(user, pl)` 回傳 `LabPlan`（不是舊的 `(dict, list)`）。驗證失敗照舊拋 `ProtocolError`，此時沒有任何改變。
- 伺服器端轉移（計時器、全組關閉、登島清理）也回傳 `LabPlan`，見 SPEC-EXP-SYNC §7–§8。
- plan 不得 append `_saves`、`_reports`、`_ai_queue`；需要的存檔直接寫進 `writes`。
- 「`_saves` 在同一次房鎖內排入並清空」維持不變：舊路徑排入的存檔一律在同一次 `_after_dispatch` 寫完，所以不會有舊存檔晚於實驗交易寫入、蓋掉 `eai_v1` 的情況。

### 5.3 Hub 流程：新舊對照

| 步驟 | 舊路徑（不變） | 新路徑（擴充房的 `EXP_LAB`） |
| --- | --- | --- |
| 1 | 大小、限流、pydantic 驗證 | 同左 |
| 2 | 取房鎖 | 同左 |
| 3 | `handle`：驗證並**直接改記憶體** | 去重查詢（SPEC-EXP-SYNC §4）；`handle` 驗證後回 `LabPlan`，記憶體未改 |
| 4 | 送 `RESULT` | `async with db.transaction()`：`EXP_LAB` 事件、已處理動作、存檔、證據 |
| 5 | `log_event` | 交易失敗 → 送 `ERROR STORAGE_RETRY`，結束（不廣播、不改狀態） |
| 6 | `dispatch` 送出通知 | `plan.apply()` |
| 7 | `_after_dispatch`：存檔、報告、AI | 送 `RESULT` → 依 `plan.outbound()` 送通知 → `_after_dispatch`（只剩 AI 與舊佇列） |

差異重點：

- **事件紀錄**從「RESULT 之後」移到「交易之內」。`EXP_LAB` 不再另外呼叫 `log_event`。
- **通知時機**：任何組員、全島或本人的通知都在 commit 與 apply 之後才組裝。交易失敗時其他人完全不知道這次嘗試。
- **RESULT 時機**：從「改完記憶體立刻送」變成「commit 之後送」。
- 持有房鎖期間，新路徑唯一新增的 `await` 是這一筆交易。

### 5.4 `STORAGE_RETRY`

- 玩家動作的交易失敗：回 `ERROR {code: "STORAGE_RETRY", message, action_id}`。記憶體、已處理動作表都沒有這筆，Client 以**同一個 `action_id`、同內容**重送，Server 視為新動作重新處理。
- 交易已成功、通知遺失（例如連線剛好斷掉）：重送命中已處理動作，回原 `RESULT` 加 `duplicate: true`（SPEC-EXP-SYNC §4）。
- 伺服器端轉移的交易失敗：記憶體不變，`storage_retry_s`（1 秒）後重試，最多 `storage_retry_max`（30）次；這段期間同一組的玩家動作回 `STORAGE_RETRY`。超過上限記 CRITICAL，該組凍結，其餘房間不受影響。
- 驗證錯誤（`STALE_REVISION`、`NOT_YOUR_TURN` 等）不寫交易，也不記入已處理動作。

## 6. 要同步改寫的規格

| 位置 | 改成 | 負責 |
| --- | --- | --- |
| architecture §6 流程圖與第 3–5 步 | 分「舊路徑」與「工作單元路徑」；重連改寫為探險的 `EXP_WORLD` 起頭 | 後端架構（本輪已改） |
| architecture §11 第 2 點、§12 | 指向本 ADR；P0 只做具體實作，可替換儲存列 P1 | 後端架構（本輪已改） |
| interfaces §15 `_on_exp_lab`、§16 `commit_action` | `_on_exp_lab` 回 `LabPlan`；`commit_action` 由 `Database.transaction()` 取代，泛用版列 P1 | 後端架構（本輪已改） |
| data-model §4「一致性」 | 指向本 ADR 與 SPEC-EXP-SYNC §2 | 後端架構（本輪已改） |
| deployment「改用 Supabase」第 1 點 | 「簽名不變」改為「簽名不變，另加 `transaction()`」 | 後端架構（本輪已改） |
| **requirements NFR-4** | 見下 | **技術主管** |

NFR-4 建議全文：

> **NFR-4 狀態保護**　每個場次一把 `asyncio.Lock`（`Hub._room_lock`），同一場次的「驗證 → 規劃 → 交易 → 套用 → 送出」一次只做一件。擴充房的實驗動作在資料庫交易成功後才改記憶體並送出通知；失敗回 `STORAGE_RETRY`，狀態不變（ADR-0001）。持有 lock 時唯一允許等待的是該動作的單一資料庫交易；等待 AI 時不持有 lock。

## 7. Supabase 遷移時的對應

| SQLite（本 ADR） | PostgreSQL（asyncpg） |
| --- | --- |
| `BEGIN IMMEDIATE … COMMIT`（單一連線、`_lock`） | 從 pool 取一條連線，`async with conn.transaction():`；預設 READ COMMITTED 即可（單一寫入者） |
| 緩衝語句一次送出 | 同樣在一個交易內依序 `execute`；同型語句可用 `executemany` |
| guard：`INSERT … ON CONFLICT DO NOTHING`，看 `rowcount` | 同語法；用 `RETURNING 1` 或狀態字串 `INSERT 0 0` 判斷是否命中 |
| 部分唯一索引 `WHERE visit_id <> ''` | 原樣支援 |
| `PRAGMA user_version` | 改用 `schema_migrations(version int primary key)` 表 |
| `WITHOUT ROWID` | 刪除（PostgreSQL 沒有 rowid） |
| `StorageError` 來源：`sqlite3.Error` | `asyncpg.PostgresError`、連線中斷、pool 逾時；一律對應到 `STORAGE_RETRY` |
| 磁碟滿是主要失敗來源 | 網路與連線池耗盡是主要來源；`storage_retry_*` 參數沿用 |

公開方法簽名維持不變；新增的只有 `transaction()`。只換資料庫仍不能多實例：房鎖、已處理動作的記憶體快取、計時器都在單一程序內（architecture §12）。

## 8. 後果

**正面**：延後結算、首答鎖與每趟報告都是原子的；重送不會重記 XP、事件或燈火；事件紀錄不再晚於結果；換資料庫時交易邊界已明確。

**負面與已知風險**：

| 風險 | 處理 |
| --- | --- |
| 階段 1 舊路徑仍是先回結果再寫 | 列入已知限制；磁碟剩餘 < `storage_min_free_mb` 時記警告（SPEC-EXP-SYNC §2.5）。階段 2 再改 |
| apply 若拋例外，記憶體與資料庫不一致 | apply 只做指派；以「plan 前後正式狀態相同」與「apply 不拋例外」的測試把關；萬一發生記 CRITICAL 並讓該玩家離島重載存檔 |
| 房鎖內多一次 I/O | 壓測門檻：交易 p95 < 50 ms、房鎖等待 p95 < 100 ms（SPEC-EXP-SYNC §11） |
| 舊版 Server 不認得 `eai_v1` | 退版等於關閉功能：舊版 `Player.save` 會丟掉 `eai_v1`；新增的資料表與欄位舊版不讀不寫（SPEC-EXP-SYNC §2.4、§5） |

## 9. 驗收

本 ADR 的行為由 SPEC-EXP-SYNC 的 AC-SYNC-04、AC-SYNC-10、AC-SYNC-16、AC-SYNC-17、AC-SYNC-26、AC-SYNC-30、AC-SYNC-31 驗證，另加下列兩條介面測試：

| 案例 | 給定 | 操作 | 必須觀察到 |
| --- | --- | --- | --- |
| AC-SYNC-00a | 擴充房一組實驗，甲、乙在 `predict` | 對每種 `EXP_LAB` 動作呼叫 `_on_exp_lab`，但不呼叫 `apply` | 呼叫前後 `game.players`、`game.labs`、`shared_total`、`_saves`、`_ai_queue`、`rng.getstate()` 完全相同 |
| AC-SYNC-00b | `Database` 開一筆交易，寫兩條語句，第二條違反主鍵 | 離開區塊 | 拋 `StorageError`；第一條也沒有寫入；之後的一般方法照常可用 |

## 10. 實作備註（G01 W1，backend-core）

本節只記錄實作時確定的細節，不改變上面的決定。

| 項目 | 位置 | 說明 |
| --- | --- | --- |
| `StorageError`、`Duplicate`、`Conflict`、`UnitOfWork`、`Database.transaction()` | `backend/store/db.py` | 同 §5.1。巢狀以 contextvar 判定（同一個 task 內才算巢狀，兩個房間的交易可以並行排隊）。guard／require 也接受 `SELECT`：有一列結果才算成立。測試注入：`Database(fault=n)` 或 `db.inject_fault(n)` |
| 語句建構器 | `UnitOfWork` | `save_expedition`、`delete_expedition_save`、`add_xp`、`log_event`、`save_session_result(..., visit_id)`（非空時為 guard）、`record_lab_action`（guard，`result` ≤ 8 KB）、`add_evidence`（guard，欄位白名單、`group_size` 1–4、列數超限時略過參與類動詞）、`add_lesson_attempt`（`(source, source_key)` 重複 → `Duplicate`；`(lesson_id, round_no, window)` 重複 → `Conflict`） |
| `LabPlan`、`LabPlan.noop()`、`ActionLedger`、`payload_hash`、`jcs` | `backend/game/plan.py` | 同 §5.2、SPEC-EXP-SYNC §4。`noop()` 不開交易、不送訊息 |
| 交易內由誰寫什麼 | `Hub._run_action_plan` | **Hub** 寫 `exp_lab_actions`（`EXP_LAB` 才寫）與這則訊息的 `events` 紀錄；**`plan.writes`** 只寫存檔、證據、XP、錯題等。所以 lab-engine 的 `writes` 不要再寫這兩項 |
| 玩家動作 | `Hub._handle_lab`、`_run_action_plan` | `game.handle(...)` 回 `LabPlan` 就走新路徑（`EXP_LAB` 與帶 `path` 的 `EXP_INTERACT` 都適用）；回 tuple 走舊路徑。`STALE_REVISION` 之後推 `game.lab_resync(user)`；重送命中回原結果加 `duplicate: true` 再推 `lab_resync`。`Conflict` 時重新呼叫 `handle` 一次，仍衝突回 `STORAGE_RETRY` |
| 伺服器端轉移 | `Hub._fire_room`、`_run_timer_items` | `on_timer(now)` 回 `list[LabPlan | Outbound]`。交易失敗：記憶體不變，`storage_retry_s` 後重試；連續失敗超過 `storage_retry_max` 記 CRITICAL 並呼叫 `game.on_timer_giveup(now)`（狀態機據此凍結該組） |
| 時鐘 | `Hub(..., mono_clock, sleep_until)` | 既有的 `clock` 參數是日期時鐘（學習紀錄用），為了不破壞既有呼叫端，計時用的單調時鐘取名 `mono_clock`；`ExpeditionGame.clock` 由 Hub 設成同一個 |
| `record_report` 與 `Conflict`（技術主管裁定） | learning、`Hub.user_lock` | `record_report` 不是 `LabPlan` 路徑，不需要預讀 hook。作法：在 `async with hub.user_lock(user)` 內先讀好既有的 `lesson_attempts`、mastery、錯題、獎章 → 開 `db.transaction()` 寫入（第一條是 `save_session_result(..., visit_id)` guard）→ 命中 `Conflict`（`add_lesson_attempt` 的 `(lesson_id, round_no, window)` 已被別的來源寫入）時，仍在同一把 user lock 內重讀一次再重做；第二次仍 `Conflict` 就記錯誤並當作 `STORAGE_RETRY`。`Duplicate` 表示這趟已寫過：整筆不寫、不送第二則 `LEARNING_UPDATE` |
| 學習報告的寫入佇列（G01 W2） | `Hub._expedition_persist`、`_record_learning`、`_drain_reports` | 每份報告（探險每一趟、其他模式結束時每人一份）先進 `Hub._reports` 佇列，再依序呼叫 `learning.record_report(..., visit_id=report.get("visit_id"), lock=hub.user_lock(user), extra=…, expansion=<房間 exp_ai=1>, evidence=…)`。探險 XP 由 `extra(tx)` 的 `tx.add_xp(..., "expedition")` 寫，和學習紀錄同一筆交易（不再另外 `db.add_xp`），重送不會重複加。回 `None`（同一趟已寫過）→ 不送 `LEARNING_UPDATE`。`StorageError` 或二次 `Conflict` → 報告留在佇列、`HubStats.storage_retry` 加一，`storage_retry_s` 後重試（下一次任何報告寫入時也會順便重試）；同一人之後的報告等前一份寫完才寫（間隔複習看先後）。超過 `storage_retry_max` 次只改記 CRITICAL，仍繼續重試，不丟棄。玩家已離島、沒有對應的請求，所以不送 `STORAGE_RETRY`；寫入成功時才收到 `LEARNING_UPDATE`。關閉 Server 時最後再試一次，仍失敗的記 CRITICAL |
| 探險一趟的事件（`evidence`） | lab-engine `ExpeditionGame.take_reports()` | 由 `take_reports()` 交出的報告帶選填欄位 **`report["events"]`**：這一趟本人的事件 dict 清單（SPEC-EVENT 格式，含 `event_id`、`verb`、`occurred_at`…，已去重）。Hub 把它從報告中取出（不寫進 `report_json`）交給 `record_report(evidence=...)`；沒有這個欄位時 `evidence=None`（舊版報告）。報告另帶 **`report["visit_id"]`**（`Player.visit_id`）作為 `session_results` 的 guard；沒有時同一趟重送無法去重 |
| learning 的具名語句建構器（G01 W2） | `UnitOfWork` | `add_concept_result(username, session_id, pack_id, chapter_id, concept_id, assigned, first_ok, played_at)`、`set_mastery(username, pack_id, concept_id, level, next_due)`、`set_stage(username, pack_id, chapter_id, stage, probe_passed)`、`set_badge(username, code, tier, earned_at)`、`add_lesson(username, pack_id, concept_id, point_id, quote, correction, bet_level, created_at, due_d1, due_d7)`（交易內拿不到新列 id，回 None）、`update_lesson(lesson_id, fields)`（只接受 `d1_done`、`due_d7`、`resolved_at`、`due_d1`；沒有可寫欄位就不加語句）。與 `Database` 同名公開方法同簽名、寫出同樣的列 |
| 探險狀態機的 Hub 接線（G01 W2b） | `Hub._make_machine`、`_set_session`、`_expedition_join` | 建立狀態機時設 `game.clock = mono_clock`、`game.wall_clock = Hub.clock`（事件的 `occurred_at`）、`game.lab_cfg = {k: settings.k for k in LAB_DEFAULTS}`、`game.learning_loader(user)`（async，回傳下一格的 `learning_ctx`，給 `reload_learning` 用）。`db.create_session` 之後 `_set_session` 同時設 `room.session_id` 與 `game.session_id`。擴充房登島前（房鎖外、`add_player` 之前）設 `game.learning_ctx[user] = {"history": learning.analysis.load_history(db, user), "due_points": {(concept_id, point_id)}（這個主題包、已到期未結案，review.lesson_due）, "lessons": 這個主題包未結案的 lesson_book 列, "attempts_by_lesson": {lesson_id: db.lesson_attempts(id)}}`；一般房不讀 |
| 最後一人離開（G01 W2b） | `Hub._final_timer` | 擴充房 `game.finished` 時（每場一次）在拆房前呼叫 `game.on_timer(now)`，交出的 `LabPlan` 照 §5.3 提交、Outbound 照送；交易失敗每 `storage_retry_s` 重試，最多 `storage_retry_max` 次後記 CRITICAL；guard／require 命中記 ERROR、不重試 |
| `Conflict` 後重讀（G01 W2b，SYNC §2.6） | `Hub._run_action_plan`、`_reload_learning` | 玩家動作的 `LabPlan.writes` 撞 `Conflict`：先 `await game.reload_learning(user)`（遊戲沒有這個方法時 Hub 直接重讀 `learning_ctx[user]`），再重新規劃一次；仍 `Conflict` → `STORAGE_RETRY {action_id}`。伺服器端轉移（`on_timer`）撞 `Conflict` 仍照 §5.4 當交易失敗、`storage_retry_s` 後重試 |
| AI 結果的日誌（G01 W2b，SPEC-AI §1.1、AC-AI-05） | `BaseGame.take_ai_log()`、`Hub._log_ai_outcomes` | `on_ai_result` 每處理一個仍開著的請求就記一筆 `AILogEntry(request_id, kind, outcome, result)`：`accepted`（收下，帶原始結果）或 `rejected`（驗證不過、走備案，result 為 None）。Hub 在每次 dispatch 後取出：`accepted` → `AI_RESULT`；`rejected` → 一筆 `AI_FALLBACK {reject_reason: "validation", result: null}`，`HubStats.reject_reason["validation"]` 加一。AI 沒有回覆仍在呼叫端記 `AI_FALLBACK`。子類別只要照舊在 `_apply_ai` 回 None 表示不合格，不需要改 |
| 伺服器端轉移撞 `Conflict`（G01 W2c，技術主管裁定） | `Hub._run_timer_items`、`LabPlan.users` | `on_timer` 交出的 `LabPlan` 撞 `Conflict`（例如預測窗口到期結算首答、寫 `lesson_attempts`，快取已過期）：先為 `plan.users`（選填；空的就是房內所有玩家）呼叫 `_reload_learning`（遊戲的 `reload_learning`，沒有就由 Hub 重讀 `learning_ctx`），再呼叫一次 `on_timer(now)` 重新規劃、照常提交；這一批裡排在撞到的 plan 之後、尚未提交的項目由重新規劃重新產生。重新規劃仍撞 `Conflict` → 照 §5.4 的 `storage_retry_s` 重試（下次重試又會先重讀）。上一列「仍照 §5.4 當交易失敗」的說法由本列取代 |
| 截止時間觸發只讀一次時鐘（G01 W3，SYNC §8，DEFECT-3） | `Hub._fire_room`、`_frozen_clock`、`RoomTimer.idle_at` | 每次觸發先讀一次 `mono_clock()`，`game.clock` 在這次 `on_timer`／`flush_due` 期間固定為這個值，結束後還原；`deadline <= now` 就觸發。某次觸發什麼都沒做（`idle_at` 記下時間）而遊戲回報的下個截止時間仍 `<= max(idle_at, 現在)`：記 ERROR，改排在 `idle_at + storage_retry_s`，不會空轉 |
| REST 本文上限（G01 W3，DEFECT-1） | `BodyLimit`（ASGI middleware） | 數實際收到的位元組（含 chunked）；`Content-Length` 超過直接 413 不讀；讀到超過就回 413 `INVALID_MESSAGE` 並停止讀取 |
| `/debug/stats`（G01 W3，SYNC §11.4，DEFECT-2） | `Hub.lock_wait_ms`、`Database.tx_ms`、`HubStats` | 需 `FEYNRUTA_STATS_TOKEN`（未設 404、Bearer 不符 401）；回房鎖等待與交易時間 p50/p95、AI 佇列、`reject_reason`、`storage_retry`、報告佇列（`queued`、`dropped`） |
| 報告佇列上限（G01 W3，SYNC §2.3） | `Hub._enqueue_report` | 最多 `report_queue_max` 份，滿了丟最舊的，記 ERROR（只有 `visit_id`、場次、使用者），`reports_dropped` 加一；關閉時最後一次寫入最多等 5 秒。本列取代上方「不丟棄」的說法 |
| 每場次動作上限與轉動合併（G01 W3，SYNC §4.3） | `Hub._check_session_cap`、`_hold_move`、`_release_move`、`_flush_moves` | 房鎖之前、連線上限之後檢查；超過回 `RATE_LIMITED`，不呼叫 `handle`、不開交易。`move` 的推送只含 `EXP_LAB` 時才合併；`dispatch` 有任何推送先送暫存的轉動 |
| 增量學習彙總（G03 W3，SPEC-EXP-LEARN §6「增量彙總」，DEFECT-6） | `backend/learning/aggregate.py` `LearningHistory`、`UserHistory`、`EvidenceRecorder`；`analysis.fold_lesson_ops` | 選項 (b)：每個 Hub 一份記憶體快取，不新增資料表、不需要遷移（原始列仍是唯一事實，重新啟動 = 重新載入）。`LearningHistory(packs)`；`await h = hist.handle(db, user)` 第一次讀 `db.evidence(user)`，之後不讀（同一位玩家同時載入只讀一次；載入期間提交的列先暫存再併入）。交易內以 `rec = hist.recorder(tx)` 代替 `tx` 交給 `extra`／`plan.writes`（`add_evidence` 照常進交易，另記下真正加入的語句），**commit 成功後**呼叫 `hist.committed(rec)`；失敗、回滾不呼叫。`h.analysis(pack, visit_events, visit_id=, due_points=, max_bytes=)` 等於 `build_analysis(load_history(db, user) + visit_events, items=pack_items(pack), point_order=point_order(pack), due_points=, pack_id=pack.pack_id, visit_id=)`，成本 O(本趟 + 上一趟 + 觸及的概念)。各趟事件時間交錯、遲到的舊趟結算、`(attempt_id, verb)` 重複時先從快取內的原始列重建；原始資料本身交錯時改走全量 `build_analysis`（一樣精確）。清理（`db.purge`）刪了證據 → `hist.invalidate()`，下次 `handle()` 就地重新載入（遊戲手上同一個物件跟著更新）。`record_report(..., history=hist)` 用同一份快取。錯題快取：結算交易成功後 `fold_lesson_ops(ctx["lessons"], ctx["attempts_by_lesson"], ops)` 併回，等於重讀；`Conflict` 後只需重讀錯題（`lessons`、`attempts_by_lesson`），不用重讀證據。驗收：`backend/tests/test_learning_aggregate.py`（隨機序列每一步等於全量重算，含 Conflict 回滾與重新啟動；熱快取登島 0 次 `db.evidence`、處理筆數不隨歷史成長） **R-1（常駐量上限，G03）**：`UserHistory` 只保留最近 `resident_visits`（預設 3）趟的原始列（`h.rows`，/debug/stats 的 `rows` 即常駐列數）；更早的趟在新的一趟出現時折進 `_base` 彙總並丟掉原始列（趟次識別存成 4 KB 的 Bloom 摘要，誤判只會多一次重建）。視窗內舊趟的遲到結算只重摺視窗（`rebuilds` 加一、不讀資料庫）；視窗外的遲到列、時間交錯、重複鍵 → 標記需要重建：下次 `handle()` 以 `db.evidence` 重建，或 `analysis()` 先以同一查詢的唯讀連線（`file:…?mode=ro`）同步重建（stats 另有 `db_reads`）。下一步的 `basis` 只列最近 10 筆（SPEC-EXP-LEARN §3.5），逐重點狀態因此有上限。事件全序改為 occurred_at → settled_at → t_ms → 動詞 → event_id（SPEC-EVENT §4），「first」不再依隨機 uuid。公開 API 不變（`handle`、`recorder`、`committed`、`invalidate`、`analysis`、stats 的 `folded`／`rebuilds`／`full_recomputes`）；`LearningHistory(..., resident_visits=3)` 為新增的選填參數。**W5r（記憶體）**：每筆常駐事件只有一個 dict，本趟的摺疊前綴只存參照與共用旗標；前綴可重建，Hub 在離開房間與本趟報告寫完時呼叫 `release(user)` 放掉，閒置 `prefix_idle_s`（預設 120 秒）也會放掉。合成 30 趟 × 19 列（每人 570 列）：常駐 570 列／約 1.9 MB → 57 列／約 0.22 MB，60、120 趟時不再成長 |
| 資料庫的耐久性（G01 W3perf，技術主管裁定，deployment.md「資料庫的耐久性」） | `Database._connect` | `journal_mode=WAL`、`synchronous=NORMAL`（新檔先設 `auto_vacuum=INCREMENTAL`）。程序當掉、重啟、重新部署（Render 的失敗方式）不丟已 COMMIT 的交易；斷電可能丟最後幾筆 COMMIT，但不損毀。`wal_autocheckpoint=0`，每 200 筆寫入在背景執行緒做 PASSIVE checkpoint；`journal_size_limit` 64 MB |
| 寫入在事件迴圈上、讀取在另一條連線（G01 W3perf，SYNC §11.5） | `Database._write`、`_read`、`_commit_async` | §5.1 的交易語意不變（一筆 `BEGIN IMMEDIATE … COMMIT`、guard／require、`StorageError`），只改在哪個執行緒做：寫入鎖空著就直接在事件迴圈的執行緒提交（不和事件迴圈搶 GIL），鎖被執行緒拿著（清除）才到執行緒等。21 個只讀方法用 `query_only` 的第二條連線，不排在寫入後面。`tx_ms` 仍含等寫入鎖的時間 |
| 非權威紀錄與報告不在房鎖內等資料庫（G01 W3perf，SYNC §11.5） | `Database.submit_event`、`_event_writer`；`Hub._kick_reports` | 聊天、一般房訊息、`AI_RESULT`／`AI_FALLBACK` 的 `events` 列排進批次佇列（10 000 筆，滿了丟新的、計數、記 ERROR），一個背景 task 一次寫成一筆交易。§5.3 的 `extra(tx)`（`EXP_LAB` 的 `exp_lab_actions` 與 `events`）仍在動作的交易內。學習報告改由背景 task 寫（§2.3 的佇列不變）；上方「學習報告的寫入佇列」列的「依序呼叫」改在房鎖外 |
| 增量學習彙總的接線（G01 W3perf，DEFECT-6） | `Hub._commit_plan`、`_load_learning_ctx`、`_write_report`、`maintenance_once` | `_commit_plan` 是 Hub 唯一會寫 `add_evidence` 的交易：`rec = learning_history.recorder(tx)` 交給 `extra`、`plan.writes`；commit 成功後、`plan.apply()` 之前呼叫 `committed(rec)`；`StorageError`／`Duplicate`／`Conflict` 不呼叫。`learning_ctx[user]["history_view"]` 取代 `"history"`。`record_report(..., history=learning_history)`。清除成功後 `invalidate()` |
| 收件佇列（G01 W3perf，protocol §3） | `Inbox`、`pump` | 每條連線一個讀取迴圈、一個處理 task；連續的 `EXP_MOVE` 只留最新一則；其他訊息照順序；最多 512 則；斷線前收到的照樣處理完 |
