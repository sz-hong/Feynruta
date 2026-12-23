# W4 P1-A 設計備忘：learning（G03）

> 擁有者：learning（G03）· 基準 `d79719e` · 2026-12-16 · 狀態：待技術主管核准，未寫程式
>
> 範圍：G07 的規則部分，即 AC-EAI-08（導演）、AC-EAI-07 的個人化選題、AC-EXT-03a／03b 的規則與分母部分，以及 G05、G06 需要的事件欄位。策略登錄（`backend/packs/strategies.py`）屬 content-model；`coop.py`、`game.py` 接線屬 lab-engine；協定屬 backend-core；畫面屬 client。

## 1. 導演（`backend/learning/director.py`，純函式）

### 1.1 輸入與輸出

```python
@dataclass(frozen=True)
class Option:            # 由 lab-engine 從世界與 strategies 登錄組出，導演不讀世界
    option_id: str       # 穩定 ID（encounter_id 或 encounter_id:item_id）
    concept_id: str; point_ids: tuple[str, ...]
    strategy_ids: tuple[str, ...]   # 依教材 strategy_ids 順序，已過濾成此選項支援者
    intents: frozenset[str]          # 登錄宣告此選項能滿足的意圖
    typing: bool                     # 是否需要打字

def direct(view: DirectorView, *, trigger: str, concept_id: str, options: Sequence[Option],
           fallback: dict | None, seed: str) -> Suggestion | None
```

- `view`：本人、本主題包、本概念的 `DirectorView`（§1.4），由 `UserHistory.director_view(pack, visit_events)` 提供，必須等於用全部證據全量重算的結果。
- `fallback`：現有 `next_step(...)` 的輸出（`{template_id, point_id, basis}`），由呼叫端照舊算出後傳入。
- `seed`：`f"{visit_id}:{trigger_seq}"`。只用於等價選項的取捨（`sha256(seed + option_id)` 排序），**不碰遊戲 `rng`**。
- `Suggestion = {intent, template_id, reason_key, strategy_id, option_id | None, point_id, basis: [event_id ≤ 10]}`。
  - `reason_key` 給本人日誌，例如 `director.sure_wrong`；文字範本放 `director.py` 的 `REASON_TEMPLATES`，只描述行為，不得出現「不會」「太慢」（沿用 §3.5 規則）。
  - `strategy_id` 是策略標籤。

### 1.2 觸發點

只有下列四種 `trigger` 會更新。其他時刻 lab-engine 不呼叫，舊建議保留。

| `trigger` | 由誰在何處呼叫（lab-engine） | 概念取法 |
| --- | --- | --- |
| `zone_entered` | 玩家所在區改變時（`game.py` 移動處理） | 該區第一個未完成遭遇的概念 |
| `encounter_done` | 結算交易提交後（`_commit_plan` 之後，`committed(rec)` 已更新彙總） | 剛完成遭遇的概念 |
| `peer_ended` | 互問結束（`EXP_PEER` 結束或退出） | 互問的概念 |
| `free_explore` | `encounter_left {close}` 且沒有進入下一個遭遇 | 最近離開遭遇的概念 |

不改已抽出的島、已開始的題、全隊關卡或移動權。導演只回一個建議，由呼叫端私下送出。

### 1.3 命中順序（SPEC-EXP-AI §3.4 表，由上往下）

「正式首答」是同概念、`is_first` 的 `predicted`／`answered`，且 `origin ≠ ai`、`qtype ∉ {retell, followup}`。依 `order_key` 取最近者。

| 序 | 條件 | `intent` | `reason_key` | 建議的策略標籤 |
| --- | --- | --- | --- | --- |
| 1 | 有 `sure_wrong` 成員（獨立、信心 3）且 `verdict = wrong`，之後同重點沒有獨立 `ok`。與 `next.sure_wrong` 同一判定 | `counterexample` | `director.sure_wrong` | `probe` |
| 2 | 最近兩筆正式首答的 `verdict` 都 ∈ {`wrong`, `partial`} | `scaffold` | `director.two_not_ok` | `inquiry` |
| 3 | 同概念最近兩筆 `followup_offered` 的 `followup_outcome = skipped`（§3 新事件） | `no_typing` | `director.two_skips` | `inquiry`（選項須 `typing = False`） |
| 4 | 最近兩筆正式首答皆 `independent` 且 `ok` | `vary_context` | `director.two_indep_ok` | `retrieval` |
| 5 | 以上皆不成立 | — | `director.fallback` | 沿用 `fallback`；`lesson_due → spaced`，其他 `next.*` 的標籤見 §5 Q8 |

**選項解析**（SPEC-STRATEGY §2）：

1. 先收集所有成立的意圖，依序號排列。
2. 對每個意圖，篩出 `intents` 含此意圖、概念相同的選項。
3. 依 `strategy_ids` 的教材順序取第一個相容策略，同策略的等價選項依 seed 雜湊排序後取第一個。
4. 該意圖沒有相容選項時試下一個意圖。都沒有時回第 5 列；連 `fallback` 也是 `None` 時回 `None`，保留原遭遇。

AC-EAI-08 的「高信心錯題加兩次跳過」由第 1 列先命中。

### 1.4 `DirectorView`（新增到彙總，O(概念數)）

每個 `(pack_id, concept_id)` 只存：

- 最近兩筆正式首答的 `(event_id, verdict, independent, order_key)`；
- 最近兩筆 `followup_offered` 的 `(event_id, outcome, order_key)`；
- 第 1 列成立的重點與依據（重用 `next_step` 的 `sure_wrong` 狀態，已在 R-1 折疊範圍內）。

`aggregate.py` 的折疊、視窗重折與回資料庫重建一併涵蓋，常駐量仍符合 R-1 上限。另提供 `director_view_full(events, ...)` 作為全量參考實作，測試比對兩者相等。

### 1.5 閒置提醒（45 秒）不屬 learning

閒置提醒是遊戲與畫面計時，learning 不寫事件、不參與判定。需要：

- **client**：本機計時。作答、集合、聊天、選單、背景頁暫停計時，到 45 秒送請求，點掉後不再提醒。
- **lab-engine**：Server 端檢查「不在作答、集合、實驗、離線」，以 `(visit_id, zone)` 記一次，回最近地標。等待隊友時的教具預覽不得寫 `manipulated`／`observed`。
- AC-EAI-08 的「44 秒無、45 秒一次、閱讀或作答期間不提醒」由 lab-engine 與 client 的測試覆蓋。

## 2. 關主個人化選題（`director.pick_boss_items`，純函式）

```python
@dataclass(frozen=True)
class BossCandidate:
    slot: int                # 原本的 offset 順序
    point_id: str; item_id: str; context_id: str | None

def pick_boss_items(views: Mapping[str, DirectorView], *, players: Sequence[str], concept_id: str,
                    candidates: Sequence[BossCandidate]) -> dict[str, tuple[int, str | None]]
# 回傳 {user: (slot, reason_key | None)}
```

- **相容回合**：本回合的 `(concept_id, qtype)` 照舊由 `boss_round_type` 為全隊決定，選題函式不改題型、不改回合數。只有本回合概念等於本人第 1 列（未解決高信心錯誤）的概念，且有候選符合以下兩點時，才算相容：
  - 同一 `point_id`；
  - `context_id` 不在本人該重點已結算過的情境內（新情境）。若 `context_id` 為空，改用 `item_id` 未曾結算或曝光過。
- **依 `players`（`b["alive"]` 順序）逐人分配**，每人一題，彼此不重複。
  - 相容者取第一個符合的候選，`reason_key = "boss.sure_wrong_new_context"`。
  - 其餘人依原 `slot` 順序取未被佔用的題，`reason_key = None`。
  - 沒有任何相容者時，結果與原出題順序完全相同。
- **不消耗遊戲 `rng`**。lab-engine 應照舊呼叫 `boss_round_question` 產生全部候選（保持 `rng` 序列），再依回傳的 `slot` 指派，以免改變後續亂數（AC-EXT-03a「不改建島亂數」）。
- **隱私**：`reason_key` 與依據只可放在 `to_user(本人)` 的訊息與本人事件。
  - 不得出現在 `_battle_public`、`b["last"]`、集合或戰鬥快照、隊友重連或重播資料（SPEC-EXP-AI §3.4、§4 表、SPEC-EXP-LEARN §6 A7）。
  - 已確認：選題原因只有本人可讀；M4 教師授權前，教師也沒有讀取途徑。

## 3. SPEC-EVENT／SPEC-EXP-LEARN 需要的增補

| 增補 | 類別 | 欄位 | 用途 | 需求來源 |
| --- | --- | --- | --- | --- |
| 新動詞 `suggested` | 曝光（不評量） | `concept_id`、`point_id`、`encounter_id`（建議的目標，可空）、`strategy_id`；detail：`source ∈ {director, boss}`、`trigger`、`intent`、`template_id`、`reason_key`、`basis`（≤ 10） | 本人日誌可查理由；只有和本趟上一筆不同時才寫。`event_id = {visit_id}:suggested:{seq}` | AC-EAI-08、07 |
| 新動詞 `followup_offered` | 曝光 | `item_id`、`point_id`；detail：`asker ∈ {apprentice, villager}`、`followup_kind ∈ {original, counterexample, causal_link, new_condition, observe}`（以 SPEC-EVENT 為準；`causal` 已改名 `causal_link`，`observe` 見 W4 裁定 I-8）、`followup_outcome ∈ {answered, skipped, left}`（離開卡片時補寫，同 `probe_offered`） | 導演第 3 列；AC-EAI-02 的追問類別 | G05、G07 |
| `assistance` 啟用 `apprentice` | — | 預測前向學徒求內容提示：寫 `hint_used {detail.source: apprentice}`，首答 `assistance` 含 `apprentice`（見 Q10） | 受助來源分列 | G05 |
| `encounter_entered.detail.npc_id` | — | 穩定 `npc_id` | 村民私人記憶只引用本人事實；「排除上次使用的情境」 | G06 |
| `strategy_id` 開始填寫（P1） | 欄位 | 結算事件填該遭遇實際採用的策略；P0 仍為空 | 策略分列；**不進任何分母切分**（AC-EXT-03b） | G07 |
| `taught` 欄位 | P1 | `root_id`、`verdict`、`judge`、`modality`、`qtype = teach_back` | 「教回學徒」證據與首答分列，不進五項指標 | G05 |
| 讀取端 | — | `suggested`、`followup_offered` 加入 `VERBS`，不進任何分母；「是否採納」由讀取端衍生（下一筆 `encounter_entered.encounter_id` 是否等於建議目標），不另設 `director_skipped` | 不新增會被誤當略過的動詞 | — |

- **出貨順序**：learning 須先讓讀取端認得新動詞，否則報告會把它們列成「N 筆未納入」（SPEC-EVENT §1）。`schema_version` 維持 1，因為只是新增動詞與 detail。
- **保留與刪除**：沿用 SPEC-DATA §4，隨本人證據一起刪。

**EXT-04（P0）現況：計算端完成，整合端未完全關閉。**

- 已有測試：
  - 04a、04b、04d 在 `test_learning_metrics.py`、`test_learning_events.py`、`test_learning_stats.py`；
  - 04c 的 `assistance` 計算在 `test_learning_events.py`。
- 未關閉的部分：
  - 04c 的整合條件（乙收到 `peer_result_seen` 的時刻、丙在重連時才寫 `revealed`）沒有以 AC-EXT-04c 命名的遊戲層測試。
  - P0 揭曉畫面不顯示隊友落點，所以 `peer_result_seen` 目前從未產生。
- 建議：由 lab-engine 補一則整合測試後，再把 tasks.md 的 EXT-04 改為完成。

## 4. 跨擁有者接點

| 擁有者 | 檔案 | 需要的改動（learning 不直接修改） |
| --- | --- | --- |
| lab-engine | `game.py` | 四個觸發點呼叫 `direct(...)`；組 `Option` 清單（可用、已解鎖、未佔用的遭遇）；把 `Suggestion` 私下送出並寫 `suggested` 事件（走 `LabPlan.writes` 與同一筆交易）；`encounter_entered.detail.npc_id`；閒置提醒與教具預覽 |
| lab-engine | `coop.py` | `_battle_questions`：照舊產生候選以保持 `rng` 序列，呼叫 `pick_boss_items` 依 `slot` 指派；`reason_key` 只放本人的 `cur`；本人寫 `suggested {source: boss}`；關主回合的 `item_id`／`context_id` |
| content-model | `backend/packs/strategies.py`、`schema.py` | 登錄每個策略能滿足的 `intent` 與 `typing`；遭遇或題目的 `context_id`（關主題目目前沒有）；`intent → strategy_id` 對照 |
| companion | `apprentice.py` | 寫 `followup_offered`、`hint_used {source: apprentice}`、`taught` |
| backend-core | `shared/protocol.py`、`main.py` | 新訊息 `EXP_DIRECTOR`（只送本人）：`{suggestion_id, intent, reason_key, text, option_id, point_id}`；`EXP_BATTLE` 本人題目加 `reason`；閒置提醒的請求與回覆 |
| client | `client/**` | 建議卡（可忽略、可查理由）、日誌「選題原因」、閒置計時與暫停條件、關主個人化原因只在本人畫面 |

## 5. 規格缺口與待裁定（暫採最保守做法）

1. **表頭與第 3 列不一致**：表頭寫「同概念最近的正式首答」，但第 3 列講的是「略過文字反問」，略過不是首答。暫定第 3 列改看同概念最近兩筆 `followup_offered`。
2. **到期複習與導演表的先後**：表中沒有 `lesson_due`。暫照表面讀：先跑導演四列，第 5 列才落到 `next_step`（其中 `lesson_due` 排第一）。若到期複習應先於第 1 列，請技術主管裁定。
3. **「略過」的範圍**：只算明確按略過（`skipped`），還是離開（`left`）也算？暫只算 `skipped`。
4. **「未完全答對」與「無提示」**：第 2 列含受助首答；第 4 列的「無提示」暫採 `independent`（無協助且非 `seen_before`），而不是只看沒用提示卷。
5. **關主題型順序**：「基礎提取 → 找出矛盾 → 應用」沒有對應到 `BOSS_TYPES`（talk、fog、quiz、chain、scenario），現行程式是隨機輪替。屬 lab-engine 與 content-model。
6. **關主題目缺 `item_id`／`context_id`**：無法判定「新情境」。需 content-model 定義；定義前相容判定退為 `item_id` 未見過，`point_id` 只用 talk 題的 `ref.point_id`，不採 `_closest_point` 推估。
7. **「優先在相容回合」的讀法**：暫讀為只在本回合題型已相容時才個人化，不為了湊相容回合而改全隊題型或延長戰鬥。
8. **退回 `next_step` 時的策略標籤**：暫定 `lesson_due → spaced`、`sure_wrong → probe`、`supported`／`try_yourself → inquiry`、`transfer → retrieval`，請 content-model 確認。
9. **AC-EXT-03p 與 SPEC-EVENT 衝突**：AC-EXT-03p 要求「記錄的策略標籤相同」，但 SPEC-EVENT 規定 P0 的 `strategy_id` 一律為空。P0 兩次執行都是空值，該條件因此必然成立。
10. **學徒協助的 `assistance` 值**：SPEC-EXP-AI §3.1 說「套用原提示卷成本並記為有協助」，SPEC-EVENT 則保留了 `apprentice`。暫用 `apprentice`；指標上兩者都算受助，只差來源分列。
11. **`identified_error`、`assisted_peer` 欄位未定**：G05 與迷霧攻防啟用前須補，本批不寫。

## 6. 測試清單（全部注入時鐘，不用亂數，不呼叫 AI）

**`backend/tests/test_learning_director.py`**

AC-EAI-08，純函式部分：

1. 同時有信心 3 答錯與兩次 `followup_offered skipped`：得到 `counterexample`／`probe`（AC 原文）。
2. 第 1～4 列各自單獨成立時的命中；兩兩同時成立時取序號小者。
3. 之後同重點有獨立 `ok`：第 1 列不再成立。
4. `wrong, ok, wrong` 不算「連續兩次」。
5. 受助 `ok` 兩次不成立第 4 列；獨立 `ok` 兩次則成立。
6. `left` 不計入略過（依 Q3）。
7. 沒有足夠紀錄時回傳 `fallback`（含 `lesson_due`）；`fallback` 為 `None` 時不建議。
8. AI 段落（`origin = ai`）不計入任何一列。
9. 輸入物件深拷貝前後相同；同輸入同輸出；同島兩人因歷程不同得到不同建議。
10. `basis` 不超過 10 筆；`reason_key` 範本不含評語字詞。

AC-EXT-03a，規則部分：

11. 登錄只支援排序的新策略：有相容排序題時選中，沒有時依序回退到下一意圖，再到 `fallback`。
12. 重跑輸出相同，傳入的 `random.Random` 狀態不變。

**`backend/tests/test_learning_boss_pick.py`**（AC-EAI-07 個人化選題）

13. 四人中只有甲有高信心錯題：只有甲得到新情境題與 `reason_key`，乙、丙、丁照原 `slot` 順序且題目不重複。
14. 回合概念不相容，或只剩已見過的情境時，結果與原順序完全相同。
15. 兩人都相容但只有一個候選：依 `players` 順序給第一人，第二人照原順序。
16. 不消耗 `rng`；同輸入同輸出。
17. 回傳結構中，`reason_key` 只綁在本人鍵下（隊友隱私的整合斷言由 lab-engine 在 `test_expedition_coop.py` 負責）。

**彙總與事件**（擴充 `test_learning_aggregate.py`、`test_learning_events.py`、`test_learning_metrics.py`）

18. `director_view` 增量結果等於全量重算，涵蓋視窗內遲到、視窗外遲到與交錯的情況；常駐量仍符合 R-1 的上限。
19. `suggested`、`followup_offered` 可讀，不列入「未納入」；加入後五項指標、`stats`、錯題與 D1／D7 不變（AC-EXT-04b 回歸）。
20. AC-EXT-03b 分母部分：同一組事件換不同 `strategy_id` 或不同敘事後，`analysis` 完全相同。

## 7. 規模估計

| 項目 | learning（本人） | 他人（參考） |
| --- | --- | --- |
| `director.py`（導演、選項解析、關主選題、範本） | 約 250 行 | — |
| `aggregate.py` 折疊 `DirectorView`、`events.py` 新動詞、`metrics.py` 排除 | 約 120 行 | — |
| 測試（上列 20 項，約 35 個測試函式） | 約 550 行 | — |
| `game.py`／`coop.py` 接線、閒置提醒、整合測試 | — | lab-engine 約 250 行 |
| `strategies.py` 登錄、關主題目 ID | — | content-model 約 150 行 |
| 協定與畫面 | — | backend-core 約 40 行、client 另估 |

learning 部分約 1.5～2 個工作天。lab-engine 接線須等 §5 的 Q1～Q3、Q6 裁定，以及 content-model 的 `intent` 登錄。
