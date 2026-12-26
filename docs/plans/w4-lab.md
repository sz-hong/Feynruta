# W4 P1-A 設計備忘：lab-engine（G04）

> 依據：[交付計畫 §3.1](eai-delivery-plan.md)（d79719e）· SPEC-EXP-AI §3.1、§3.2、§3.4、§4、§4.1 · [SPEC-WORLD](../../specs/world-progression.md) · [SPEC-COOP §3](../../specs/cooperation-modes.md) · SPEC-EXP-LAB · SPEC-EXP-SYNC
> 狀態：**設計，未寫程式**。核准並補規格（§5.3 的缺口）後才開工；每個 AC 先紅燈後綠燈。

範圍：G06 村民與世界（本組主責）、G09 的動態四角色與私人副本、G07 在 `coop.py` 的關主選題接線、給 G05 學徒的掛鉤。以下「本組檔案」指 `backend/game/expedition/game.py`、`coop.py`、`lab.py`、新增的 `villagers.py`、`roles.py`，以及 `backend/tests/test_lab_*.py`、`test_expedition_*.py`（新）。

---

## 1. G06 村民與世界（AC-EAI-04、AC-EAI-05、AC-EXT-06a、06b）

### 1.1 新模組 `villagers.py`（純邏輯，不碰 I/O）

| 函式／型別 | 責任 | 規格 |
| --- | --- | --- |
| `NpcBinding(npc_id, encounter_ids, look)` | 島上的村民身分由主題包的穩定 `npc_id` 綁定（一個 `npc_id` 可對到多個遭遇）；顯示名稱只是外觀 | EAI §3.2 第 1 段、WORLD §1「本人同包」 |
| `bind_npcs(world, pack) -> dict[npc_id, NpcBinding]` | 建島時由 `world.activities` 與 G02 提供的 `npc_id` 建立；同名不同 ID 不合併 | AC-EXT-06a「同名角色不繼承」 |
| `memory_view(save_mem, npc_id, facts) -> list[fact_id]` | 私人記憶**只引用本人已完成的事件事實**：`facts` 取自本人 `eai_v1` 已結算紀錄（`settled`／`done`、`first_verdict`）與證據列 id；沒有本人事實時只能回「村子已經有示範」 | EAI §3.2 第 1 段 |
| `pick_line(npc, view, lines) -> line_id` | 只從 G02 核可的台詞模板挑；AI 越界輸出（引用不在 `view` 的事實）改用備案台詞 | AC-EAI-05「AI 越界輸出改用備案」 |
| `side_quests(npc, view, pack)` | 支線＝同一重點的第二情境（§1.2）；不新增分母、不重置獎勵 | EAI §3.2 末句 |
| `scene_effect(effect_id)` | 沿用現有 `game.effects`（P0 已做：同島 `effect_id` 只套用一次，晚到快照可見）；P1 只新增「支線完成也可觸發 effect」的來源 | AC-EAI-04、AC-EXT-06a、EAI §4.2 |

`game.py` 的改動：`EXP_INTERACT` 打到有 `npc_id` 的村民時，回覆多一個本人私有的 `npc` 區塊（`{npc_id, line_id, text, cites: [fact_id]}`，**只送本人**）；`talk_bonus` 的鍵由 `encounter_id` 改為 `npc_id`（EAI §3.1「同一座島同一人同一村民最多 +1」；見 §5.3 G-6）。

### 1.2 第二情境的選擇 `choose_context(...)`（`villagers.py`，純函式、可重現）

輸入：`point`（concept_id, point_id）、`model`、`candidates`（G02 提供，已依主題包順序固定）、`unlocked_zones`、`history`（本人該點最近使用的 `context_id` 序列）、`seed`（島種子）、`frozen`（已開始的題）。

1. **篩選**（依序）：概念 → 重點 → 教具／模型（`model` 與 `model_version` 相容）→ 已解鎖區域。
2. **已開始就凍結**：本人 `pending` 已有該 `item_id`（`locked` 以後）或已展示題目時，回傳原 `context_id`，連同題目、提示、正解、出處一起凍結（`pending` 存 `context_id`，見 §1.4）。
3. **排除上次**：篩完有 ≥ 2 個候選時，排除 `history[-1]`。
4. **決定**：剩下的候選依固定順序，以 `Random(f"{seed}:{user}:{point}:{len(history)}")` 抽一個（種子 + 歷程 → 可重現；不得用全域 rng）。
5. **只有一個**：可重用（即使與上次相同）。**零個**：回原題（主題包的原 `item_id`）。
6. **多人**：同一個公共情境（村民的題目）由**開組者**的選擇決定並寫進 `LabGroup`，組員私下的追問可不同；選擇不增加事件分母、不重置獎勵（以 `item_id` 計分，`context_id` 只是外觀與參數）。

載入時驗證（G02 的 loader 拒絕無效引用；本組在 `choose_context` 再擋一次 `KeyError` → 回原題並記錄）。

### 1.3 跨趟與跨包

| 情境 | 行為 | 規格 |
| --- | --- | --- |
| 同包再登島（新島） | 新島**不預建**效果（公共場景由當場推進）；本人私人回憶可提到上一座島的成果；未完成的 `pending` 依 SYNC §3.2 處理（結算列帶 `locked_visit`） | WORLD §1、AC-EXT-06a |
| 同包同島重連 | 沿用現有 P0 路徑 | SYNC §6 |
| 跨包回憶 | **只有**來源與目的包都宣告同一 `story_id`、角色、核可成果 ID 與相容版本，且本人來源記憶仍有效時，目的包選**一句**核可回憶；不複製來源資料；查不到或來源已清除用初見台詞。獎勵、學習分母、隊友狀態不變 | WORLD §2、AC-EXT-06b（**首版無跨包讀取**，見 §5.3 G-3） |
| `fresh: true` | `main.py` 已清本人該包存檔（含 `eai_v1` 記憶）；學習歷程、錯題、其他包不動；跨包回憶的「來源已清除」由 Hub 讀取時判定 | EAI §4.2、WORLD §1 |

### 1.4 存檔格式（`eai_v1`，向後相容）

新增子鍵（全部選填，舊檔缺鍵 = 空記憶）：

```json
"eai_v1": {
  "v": 1,
  "pending": {"<key>": {"<item_id>": {"…": "…", "context_id": "flagpole-box", "locked_visit": "v_…"}}},
  "npc": {"<pack_id>": {"<npc_id>": {"facts": ["<attempt_id>:done"], "seen_lines": ["line_id"], "last_context": {"<point_key>": ["ctx", "…"]}}}}
}
```

- `npc` 以 `pack_id` 分區，避免換包同名 `npc_id` 互相繼承（AC-EXT-06a）。
- 只存 ID 與事實鍵，不存原始答案或 AI 輸出。上限：每包每村民 `facts` ≤ 32、`seen_lines` ≤ 16。
- 教材修訂：載入時以目前主題包重驗 `npc_id`、`context_id`；不在包內的條目丟棄（不還原未完成實例），已結算首答與獎勵保留（WORLD §1 第 2 段）。
- 不需要資料庫遷移（仍在 `expedition_saves` 的 JSON 內）。`v` 不升版；新增鍵由現有「未知子鍵照抄」規則保護（SYNC §3.2）。

### 1.5 需要 G02（content-model）提供的介面

```python
pack.npcs: dict[npc_id, Npc]                      # Npc(npc_id, names, look, line_templates, recall: [RecallLine])
pack.contexts(concept_id, point_id) -> list[ContextSpec]   # 固定順序；ContextSpec(context_id, item_id, model, model_version,
                                                           #   zone_min, npc_id, parameters, prompt, effect_id)
pack.story_links -> list[StoryLink]               # 跨包：story_id, npc_id, approved_outcome_ids, compatible_revisions
validate_pack(...)                                # 載入時拒絕無效 npc_id／context_id／story 引用（AC-EAI-05）
```

---

## 2. G09 動態四角色與私人副本（AC-EXT-05a、05b）

### 2.1 角色（新模組 `roles.py`，`lab.py` 呼叫）

- 模式 `roles`（SPEC-COOP §3）。角色組合由 G02 的登錄表給出：日影盤 `operator / observer / verifier / explainer`；史料卡 `reader / organizer`（第三、四人共同查證）。
- **分派**：`assign_roles(join_order, mode, rotate)`：依加入順序輪派；下一次同組輪換首位（`rotate += 1`）。人數不足時用登錄的合併組合 ID：2 人各兼兩職（`op+obs`、`ver+exp`），3 人由第三人兼講解，1 人全部。
- **控制項**：每個角色擁有一組 `control_id`（`sun`→operator、`mark`→observer、`compare`→verifier、`reason_draft`→explainer）。一次只有當值角色可改；每個控制項各自有單調 `rev`。
- **讓出與接手**：沿用 P0 的 L11／L13：讓出立即生效；同一角色 15 秒（`lab_idle_take_s`）無動作，其他成員可 `take`；第一個合法動作贏，其他人 `STALE_REVISION`。離組／離線立即依名單遞補。**無自動送卷、無判錯、無倒數扣分**。
- 個人證據與變式仍各自私下提交；角色只分配公用操作（SPEC-COOP §3 第 1 點）。

### 2.2 「自己繼續」與私人副本

- 已 `locked` 的人可選 `continue_solo`：轉入**同一題**的私人副本。實作上沿用 P0 的 P24／P30（個人續做實例 + 個人提前揭曉 + 發布閘門 §2.5），只是不必先離組：新轉移 `locked × continue_solo → locked（departed）+ 個人續做實例`。首答仍是原鎖定那一筆，結算一次（以 `attempt_id` 跳過，結算列帶 `locked_visit`）。誰先收尾誰結算（W5i）：原組先關閉或揭曉（離組、寬限期滿、全員離開）→ 副本到正午時照樣揭曉、送本人原本的判定與更正，但不再發燈火、體力、證據或全島貢獻；副本先揭曉 → 原組收尾時跳過這一筆。人在副本時原組結算到體力歸零 → 等副本收尾再回入口（`knock_pending`）。記憶體落後、DB 已有那筆結算 → Hub 標記後重新規劃（SPEC-EXP-SYNC §4.2）。
- 其餘成員照常作答；揭曉前**不能**從副本推回結果（發布閘門沿用，副本的燈火與位置凍結對原組）。
- 重連：先世界快照，再本人已提交階段；已開始的組不插隊，從私人副本續做已鎖定的題（EAI §4.1 第 6 點）。未提交且未看答案者可重開。

### 2.3 非日影模型的通用執行（史料閱讀）

`lab.py` 目前把日影盤寫死（`SolarLab`）。抽出最小模型介面，日影盤成為第一個實作：

```python
class LabModel(Protocol):
    model_id: str; version: int
    def controls(self) -> list[ControlSpec]          # control_id、值域、預設、擁有角色
    def apply(self, state, control_id, value_id) -> state   # 純函式；非法值 → ProtocolError(INVALID_MESSAGE)
    def reveal_ready(self, state) -> bool             # 日影：到正午；史料：翻到指定頁 + 標記出處
    def observations(self, state) -> list[str]        # 證據可引用的觀察 ID
    def judge(self, phase, payload) -> verdict        # 預測、證據、變式（由 G02 提供判準）
```

史料（港史）模型由 G02 實作並登錄；`lab.py` 只透過介面呼叫。`solar.py` 不改（G02 擁有）：用一個薄的轉接器包住。

### 2.4 不可退化的 P0 不變式（每次提交全跑）

AC-LAB-01–37、AC-SYNC-25–34a、31c、40–43；特別是：`single_control` 預設不變（`cooperation` 缺省 = P0）、揭曉前隔離（AC-LAB-13 金絲雀）、延後結算只一次（AC-SYNC-27/28）、發布閘門（AC-SYNC-43）、計時器（DEFECT-3/4 回歸）。`roles` 只在主題包活動標 `cooperation: roles` 時啟用。

---

## 3. G07 在 `coop.py` 的接線（AC-EAI-07 個人化選題、AC-EAI-08、AC-EXT-03a／03b 的伺服器部分）

- **題型循環**：`boss_round_type` 的選擇改為「基礎提取 → 找出矛盾 → 應用」三類循環，輪完再循環；每類對應的既有題型由 G02 的策略登錄表給（暫定：提取 = `quiz`／`talk`，矛盾 = `fog`，應用 = `scenario`／`chain`）。保留：同回合概念與題型全隊一致、守塔者跨概念輪替、不可連續同型、血量、傷害、最多 8 回合、提前勝利、不為演出延長戰鬥。只在 `exp_ai` 房啟用；一般房與舊題序不變。`questions.py` 不是本組檔案：需要的話新增本組的 `boss_cycle.py`，或請擁有者開參數。
- **個人化選題**：每位在場者呼叫 G03 的選題器（暫定 `learning.director.pick_boss_item(learner_ctx, concept_id, qtype, candidates, seed) -> (item_ref, reason_id | None)`）；命中過去高信心錯誤時優先給本人新情境；選不到用原出題順序。
- **隱私**：`reason_id` 只放本人的 `EXP_STATE.private`／本人日誌；`battle` 公開快照與其他人的訊息不帶誰被個人化、誰答錯（金絲雀測試逐一收件人）。
- **導演觸發點**（伺服器端呼叫 G03 `director.suggest(...)`）：進區、完成遭遇、結束互問、回到自由探索。結果只送本人（新訊息 `EXP_SUGGEST`），不改已抽的島、已開始的題、全隊關卡或移動權。
- **45 秒閒置指路**：伺服器只看得到移動與互動；「選單、背景頁、閱讀」只有 Client 知道（見 §5.3 G-8）。提案：伺服器以注入時鐘計 45 秒、同區同趟一次；Client 以 `EXP_PRESENCE {state}` 暫停計時；送 `EXP_NUDGE {landmark_id}` 只給本人，點掉後不再催。

---

## 4. 給 G05 學徒（`apprentice.py`）的掛鉤

`game.py`／`lab.py` 在 apply 之後呼叫 `self.apprentice.on_event(user, kind, ctx)`，回傳本人的 Outbound（沒有學徒時為空）。學徒不占隊伍、集合、拼圖或關主名額，不幫人交卷。

| 事件 `kind` | 觸發點 | 給學徒的內容 |
| --- | --- | --- |
| `predicted` | 本人 `predict` 鎖定（P03）之後；同概念遭遇「預測後才示範」 | item_id、point_id、本人是否已結算（不含選項給他人） |
| `help_requested` | 本人主動求助（新動作 `EXP_HELP`），或預測前使用提示（P27，記為有協助） | 當下 stage；預測前求助走提示卷成本與上限 |
| `followup_result` | 原 `followup` 判定後（`game.py` 的 `_on_exp_answer` talk 路徑） | verdict；**加成只有原 followup 成功時 +1**，同島同人同村民（`npc_id`）上限 1，不計區域燈火 |
| `revealed`／`settled` | 揭曉或結算後 | 公開結果、本人 verdict（只本人） |
| `encounter_left`／`skip` | 離開或略過 | 呈現對應更正 |

**共用一次可略過的反問**：`game.py` 為每位玩家、每個遭遇保留一個 `ask_slot`（`None | "apprentice" | "villager"`）；先取得者發問，另一方在同一事件不再追問；略過即釋放並立即回探索，不扣分。

---

## 5. 接點、協定、規格缺口

### 5.1 與其他擁有者的接點

| 對象 | 需要的東西 | 方向 |
| --- | --- | --- |
| G02 content-model | §1.5 的 `npcs`、`contexts`、`story_links`、載入驗證；角色組合登錄表；`LabModel` 介面的史料模型；題型類別對照 | 我方使用 |
| G03 learning | `pick_boss_item`、`director.suggest`、導演理由的 `reason_id` 與本人日誌欄位；第二情境不增加分母的確認 | 我方使用 |
| G05 companion | `apprentice.on_event` 介面（§4）；`ask_slot` 規則；學徒不影響 `rallies`／`labs` 名單 | 雙向 |
| G01 backend-core | `shared/protocol.py` 新訊息（§5.2）；`main.py` 登島時為跨包回憶讀來源存檔（`learning_ctx[user]["recall"]`）；`EXP_PRESENCE` 的轉送 | 我方提出 |
| client | 村民私人台詞、支線、角色列與控制項、`continue_solo`、指路與建議卡 | 我方提出 |
| qa-security | 金絲雀：`npc.cites`、`reason_id`、角色私人提示只到本人 | 驗收 |

### 5.2 新增協定（由 backend-core 定義於 `shared/protocol.py`，皆 `extra="forbid"`）

| 方向 | 訊息／欄位 | 內容 | 收件人 |
| --- | --- | --- | --- |
| S→C | `EXP_INTERACT` 回覆 `npc` | `{npc_id, line_id, text, cites[]}` | 本人 |
| C→S | `EXP_LAB.action` 新值 | `continue_solo`、`role_yield`、`take {control_id}`（沿用）、`set {control_id, value_id, rev}` | — |
| S→C | `EXP_LAB.lab` 新欄位 | `members[].role`、`controls: {control_id: {holder_role, value_id, rev}}`、`role_set_id` | 組員 |
| C→S | `EXP_HELP {encounter_id}` | 主動求助 | — |
| C→S | `EXP_PRESENCE {state: free|reading|menu|background}` | 暫停閒置計時 | — |
| S→C | `EXP_SUGGEST {suggestion_id, reason_id, encounter_id?}` | 導演建議 | 本人 |
| S→C | `EXP_NUDGE {landmark_id}` | 45 秒指路 | 本人 |
| S→C | `battle` 本人私有 `pick_reason` | 個人化原因 | 本人（`EXP_STATE.private`） |

### 5.3 規格缺口與矛盾（需技術主管裁定）

- **G-1** 第二情境的「上次使用者」：公共情境多人共用時，排除的是**開組者**的上次，還是任一組員的上次？（提案：開組者。）
- **G-2** 選擇時機：建島時（種子）還是第一次互動時？「已解鎖區域」只在互動時才有意義。（提案：互動時；種子 = 島種子 + 本人 + 重點 + 歷程長度。）
- **G-3** 跨包回憶：WORLD §2 寫「首版無跨包讀取、後續才開放」，tasks.md EXT-06 寫「P1 才啟用雙向映射」，W4 範圍又列 AC-EXT-06b。要在 W4 開啟，還是只做「無映射 → 初見台詞」？
- **G-4** 私人副本與 P0「揭曉前不能分流」：P1 的 `continue_solo` 直接改 P0 狀態機（P09／P24／P30）。需確認發布閘門、`departed` 與結算列沿用 P0 語意。
- **G-5** 查證者、講解者的公用操作：SPEC 說「其他人挑選比較依據、組成理由」，又說「每個人的最終證據私下提交」。公用草稿是否揭曉後才可見？草稿算不算協助（`assist`）？
- **G-6** `talk_bonus` 的鍵：P0 以 `encounter_id` 計；EAI §3.1 說「同一村民」。一位 `npc_id` 對多個遭遇時要改鍵（會改變現有存檔語意，需相容規則）。
- **G-7** 題型類別對照（提取／矛盾／應用 ↔ `quiz/talk/fog/scenario/chain`）未定義；與「不可連續同型」在只剩一類可用時的優先序未定。
- **G-8** 45 秒閒置：「選單、背景頁、閱讀」只有 Client 知道；需要新的 C→S 訊息（`EXP_PRESENCE`），或改由 Client 計時、Server 只做「同區同趟一次」。
- **G-9** 學徒與村民共用反問的仲裁者（`ask_slot`）放在 `game.py` 還是 `apprentice.py`？（提案：`game.py`，因為村民也在這裡。）
- **G-10** 支線完成觸發的 `effect_id`：是否與主活動的 `effect_id` 共用「同島一次」的集合？

---

## 6. 測試清單（每個 AC 先紅燈）

| AC | 測試檔 | 案例 |
| --- | --- | --- |
| AC-EAI-04 | `test_expedition_memory.py` | 甲乙同時完成 → 一份 `effect_id`；丙晚到見場景、無個人完成；甲再登同島回憶；換島回憶不預建效果；`fresh` 清本人記憶、學習紀錄保留；重啟不帶回失效鎖 |
| AC-EAI-05 | `test_expedition_quests.py` | 兩候選連玩兩趟不連用；單一可重用；零個回原題；種子重現（同輸入同結果）；已開始題目凍結；錯誤 `npc_id`／`context_id` 載入拒絕；AI 越界台詞 → 備案 |
| AC-EXT-06a | `test_expedition_memory.py` | 同島兩人先後完成 → 一份效果、個人完成各一；換包同名 NPC 不繼承；舊存檔開新版教材：過期暫存不重播、舊報告可讀 |
| AC-EXT-06b | `test_expedition_memory.py` | 無映射、單方映射 → 初見；雙方相容且來源有效 → 一句回憶；來源 `fresh` 後 → 初見；全程目的包獎勵、分母、隊友狀態不變（快照比對） |
| AC-EXT-05a | `test_lab_roles.py` | 1–4 人 × 日影／史料：必要步驟可達；四人局翻閱者離線 → 遞補；遞補者讓出後兩人同時接手只一人成功、舊 rev `STALE_REVISION`；最後一人可完成 |
| AC-EXT-05b | `test_lab_roles.py` | 甲 `continue_solo`、乙未表態並重連、丙在別組：乙看不到甲結果與可推回的本輪變化（金絲雀）；丙資料不變；甲重送只一筆首答一次獎勵 |
| AC-EAI-07（P1 部分） | `test_lab_boss_cycle.py` | 四人只有甲有高信心迷思：同回合題型一致；只有甲的 `private` 有 `pick_reason`；循環提取→矛盾→應用；8 回合或勝利終止；一般房題序不變 |
| AC-EAI-08（伺服器部分） | `test_lab_director_wiring.py` | 觸發點只在四個時機呼叫；閒置 44 秒無、45 秒一次；`EXP_PRESENCE reading` 期間不計；點掉後不再催；忽略不改世界 |
| G05 掛鉤 | `test_lab_apprentice_hooks.py` | 事件順序與內容；`ask_slot` 同事件只一次；followup +1 上限（同島同人同 `npc_id`）不計區域燈火 |
| 回歸 | 既有全部 | P0 AC-LAB／AC-SYNC 不動；舊存檔（無 `npc`、無 `context_id`、無 `locked_visit`）載入 |

## 7. 規模估計

| 工作 | 估計 |
| --- | --- |
| `villagers.py` + 第二情境 + 存檔 + `game.py` 接線 | 約 450 行程式、350 行測試 |
| `roles.py` + `LabModel` 抽出 + `continue_solo` | 約 600 行程式、500 行測試（`lab.py` 重構風險最高） |
| `coop.py` 題型循環與個人化接線、導演觸發、閒置指路 | 約 200 行程式、250 行測試 |
| 學徒掛鉤與 `ask_slot` | 約 80 行程式、120 行測試 |
| 合計 | 約 1,330 行程式、1,220 行測試；依賴：G02 介面（§1.5、§2.3）先到，G-1～G-10 裁定後開工 |
