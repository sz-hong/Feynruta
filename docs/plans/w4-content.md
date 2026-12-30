# W4 設計備忘：content-model（G02 → G07 策略登錄、G09 教材與模型、G06 情境資料）

> content-model · 2026-12-16 · 依 [eai-delivery-plan §3.1](eai-delivery-plan.md)。**只是設計，尚未寫程式**；技術主管核准並補規格後才開工。
> 權威規格：[SPEC-ACT](../../specs/activity-system.md)（AC-EXT-01a/b、08a/b）、[SPEC-PACK](../../specs/content-pack.md)（AC-EXT-02a–d）、[SPEC-STRAT](../../specs/teaching-strategies.md)（AC-EXT-03a/b）、[SPEC-EXP-AI §3.2](../../specs/expedition-ai.md)、[SPEC-WORLD](../../specs/world-progression.md)（AC-EXT-06a/b）。

我擁有的檔案：`backend/packs/*`、`content/packs/*`、`backend/game/expedition/solar.py`、新增的模型模組、`world.py`（洩答排除）。其他檔案只列成接點（§5）。

## 1. G09：活動登錄表與第二種模型

### 1.1 模型登錄表（AC-EXT-01b）

新增 `backend/packs/registry.py`，只做純資料與純函式，沒有 I/O。

```python
@dataclass(frozen=True)
class ControlSpec:            # 一個可讓出的共用控制（P0 的 sun）
    control_id: str           # "sun"、"page"
    values: Callable[[params], tuple[str, ...]]   # 合法值（solar：path；cards：card_ids）
    initial: Callable[[params], str]              # operate 開始值（solar：morning）
    reveals: Callable[[params, value_id, seen: frozenset], bool]  # 這一步是否揭曉

@dataclass(frozen=True)
class ModelSpec:
    name: str; version: int
    params_schema: type[BaseModel]       # 活動的 parameters
    evidence_key_schema: type[BaseModel] # 判準的 evidence 區段
    line_events: tuple[str, ...]         # 這個模型允許的台詞事件（共用的加上專屬的）
    pre_reveal_events: tuple[str, ...]
    interactions: frozenset[str]         # 必要互動（核對活動的 interactions）
    control: ControlSpec
    renderer_id: str                     # Client 呈現器 ID，只是登錄字串
    validate: Callable[[pack, concept, activity, rubric], None]   # 判準一致性（solar：重算 predict.answer、3ε）
    build: Callable[[pack, item_id], "ActivityLab"]              # 執行期物件（§1.3）

class Registry:
    def register(self, spec) -> None   # (name, version) 重複 → RegistryError；freeze() 之後再登錄 → RegistryError
    def get(self, name, version) -> ModelSpec   # 未登錄 → KeyError（schema 轉成 PackError「unknown model」）
    def freeze(self) -> None
    def supports(self, pack) -> bool   # 取代 main.py 的 LAB_MODEL 比對

DEFAULT = Registry(); register solar_shadow v1、evidence_cards v1; DEFAULT.freeze()
```

- **schema 改法**：`Activity.model` 改為 `str`，`model_version` 改為 `int`，`parameters` 改為 `dict`。驗證時從登錄表取 `params_schema` 解析，錯誤路徑照舊（例如 `...activities[0].parameters.poles`）。`Rubric.evidence` 同理。`load_packs(directory, registry=DEFAULT)` 可注入測試登錄表。
- **雙端回歸**：`solar_shadow` 的 schema 與 `pack_revision` 不得變動，季節包摘要以固定值測試守住。若存檔鍵的摘要改變，未完成的 `pending` 會失效，見 SPEC-EXP-SYNC §3。新增的 P1 包層欄位（§4）空值時不序列化（以 `model_serializer` 略去空的 P1 鍵）。
- **測試替身**：AC-EXT-01b 用 `Registry()` 新實例登錄假模型 `toy_counter`，不污染 `DEFAULT`。

### 1.2 第二種模型：`evidence_cards` v1（港史史料，AC-EXT-08a）

新增 `backend/game/expedition/evidence_cards.py`，純模組，**不 import solar**。

| 欄位 | 內容與檢查 |
| --- | --- |
| `parameters.cards` | 2–6 張 `{card_id, title, text, date: "YYYY-MM-DD" \| null, source}`。`source` 必填（出處）；`date` 可為 null（例如無日期插畫丙）；`card_id` 唯一 |
| `parameters.reveal` | `"all_seen"`：所有卡片都被翻過才揭曉（見 §5 待決 G-1） |
| `predict_choices` | 2–4 個，ID 自訂（例：`a_first`、`b_first`、`cannot_tell`）。不套用 solar 的 inside／on／outside 限制，此限制改由各模型的 `validate` 負責 |
| `evidence` | `{item_id, prompt, card_ids}`：玩家依序選卡 |
| 判準 `predict.answer` | 模型重算：依日期排序 `rubric.evidence.order` 的頭尾後，與答案一致才可載入（對應 solar 的「Server 重算」） |
| 判準 `evidence` | `{item_id, order: [card_id…], exclude: [card_id…], partial_rule: "set_only" \| null}`：`order` 的卡片都要有日期且日期遞增；`exclude` 必須是無日期或不相干的卡 |
| 判定 | 選取集合等於 `order` 且順序相同 → `ok`；集合對、順序錯 → `partial`（台詞 `ev_sequence`）；含 `exclude` 的卡 → `wrong`（台詞 `ev_undated`，「這張有日期嗎？」）；其他 → `wrong`（`ev_ok` 之外的提示比較方法台詞） |
| 控制 | `page`：值為 `card_id`，每次 `move` 翻一張；揭曉條件為全部翻過。沒有公式、沒有 `tan` |
| 公開投影 `view` | `predict` 只有卡片標題與「未翻開」；`operate` 只有已翻過的卡片（含 `text`、`date`、`source`）；`revealed` 全部卡片 |
| 免打字與鍵盤 | 預測、翻卡、選卡、變式都是點選；Client 以 Tab／方向鍵／Enter 操作卡片（client 接點） |
| 台詞事件 | 共用事件，加上 `ev_undated`（不含 `ev_confounded`、`ev_same_angle`） |

`ActivityLab` 介面與 `solar.Lab` 相同（§1.3）。若 `solar.Lab` 的方法名與介面一致，就不更名，只加轉接。

### 1.3 lab-engine 跑非日影模型需要的通用介面（lab.py 不得以模型名稱分支）

```python
class ActivityLab(Protocol):
    item_id: str; activity: Activity; rubric: Rubric
    control: ControlSpec                                   # 取代字面值 "sun"
    def initial_value(self) -> str                         # 取代 model.morning
    def reveal_value(self) -> Optional[str]                # 取代 model.noon；all_seen 型為 None
    def can_move_to(self, value_id) -> bool
    def reveals(self, value_id, seen: frozenset) -> bool   # 取代 model.is_noon
    def view(self, phase, value_id, seen) -> dict          # 取代 shadows／observations
    def public_item(self, revealed) -> dict
    def grade_predict(self, choice_id) -> str; def predict_correction(self) -> dict
    def grade_evidence(self, choice_ids) -> EvidenceResult; def demo(self, kept=None) -> dict
    def matches_demo(self, demo, choice_ids) -> bool
    def next_variant(self, seen) -> Optional[str]; def public_variant(self, vid) -> dict
    def grade_variant(self, vid, choice_ids) -> Verdict
    def line(self, event, revealed) -> Optional[dict]; def hint(self, stage) -> str
```

lab-engine 要改的地方：

- `_solar()` 改為 `registry.build(pack, item_id)`。
- `"sun"`、`model.morning`、`model.noon`、`is_noon` 改走上述介面（`lab.py:315、323、642、704、728、907、948、955、966、1077、1170`）。
- 新增 `seen: set[value_id]`，存在 `Lab` 記憶體，重連快照帶回，以支援 `all_seen`。
- `EXP_LAB.lab` 新增 `view`（模型專屬）。`shadows`／`observations` 保留給 solar 的 P0 Client。
- `manipulated` 事件的 `control_id` 取自 `control.control_id`。

### 1.4 港史主題包內容（EXT-08）

新增 `content/packs/harbor-history.json`（v2，`pack_id: "harbor-history"`），一個概念 `harbor-chronology`（「從日期判定先後」）。依 SPEC-ACT §3 首輪只測這一題。

- **重點**：p1「有日期的紀錄可以排出先後」、p2「沒有日期的資料不能用來定先後」、p3「先後不等於因果」。
- **迷思**：「插畫畫在後面，所以事情發生在後面」、「先發生的就是原因」。
- **其他既有必填**：`fog` 2 段 novice、`interleave` ≥ 2、`quiz`、`scenarios`。一般房也能走。
- **活動 `hh-p1-harbor`**：
  - 預測：「港口建成和首班船入港，哪件先發生？」
  - 卡片：工程簿甲（5 月 3 日完工）、船誌乙（同年 5 月 8 日入港）、無日期插畫丙。
  - 證據：`order: [log_a, log_b]`，`exclude: [drawing_c]`。
- **變式 `hh-p1-other-port`**：`variant_kind: [reverse, numeric]`。另一港口、不同日期、相反的事件順序（SPEC-ACT §3「遷移」）。
- **出處**：每張卡、判準與更正都寫 `source`。包首與 `source` 註明「虛構港史練習資料，不作史實引用」（SPEC-ACT §3）。
- **審核狀態**：`status` 需由 PM 定為 `reviewed` 才能上正式島（§5 待決 G-2）。

### 1.5 AC-EXT-08b：分析分開，同名重點不併入

- **資料面**：港史包的 `concept_id` 刻意不與季節包相同，但重點仍叫 `p1`／`p2`。AC 要測的是「同名重點」。
- **鍵值**：學習事件與報告的鍵本來就是 `(pack_id, concept_id, point_id)`，AC-EXT-04a「另一主題包不併入」在 P0 已驗。content-model 的責任只到此：每筆活動、變式、事件都帶 `pack_id`。
- **測試**：同時載入兩包，跑 08b 劇本。斷言季節包 `solar-altitude/p2` 的報告逐欄不變，港史的分數為甲 1/1、乙 0/1、修正 1/1、遷移 1/1（G03 接點）。
- **一次場景成果**：`effect_id` 以 `(session_id, effect_id)` 去重，沿用 P0。

## 2. 分檔與驗證（AC-EXT-02a–d）剩餘項目

W1 已完成單檔、分檔、摘要與洩答排除；W2 已補 pending 段落過濾與迷霧題 `origin`。剩下：

1. **模型泛化後的回歸**：季節包 `pack_revision` 與島、關主題指紋不得改變（§1.1）。
2. **分檔新增 `characters.json`**：放 G06 的 `villagers`／`travels`（§4），依 §2 的「選填 NPC 表」，同欄位不得兩處宣告。`quests.json`、`environments.json`、`assets/` 仍 PackError，直到有規格。
3. **外部 URL 素材**：等第二種呈現器需要素材 ID 時，加 `asset_ids` 白名單（只收包內經審核的 ID），URL 與路徑一律拒絕。P1 若沒有素材需求就不做。
4. **跨包驗證**：`load_packs` 新增後處理。`travels` 的對偶檢查不讓載入失敗，只決定是否啟用（§4.2）。
5. AC-EXT-02a–d 本身沒有缺項。

## 3. G07：教學策略登錄表（AC-EXT-03a、03b）

新增 `backend/packs/strategies.py`，純函式。依 SPEC-STRAT §3，**前置條件未全部達成前不啟用**，以設定旗標 `strategy_registry_enabled` 控制，預設關閉。AC-EXT-03p 的「沒有讀取任何策略登錄」須持續成立。

```python
@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str                    # 只能是 SPEC-STRAT §2 的 ID
    intents: tuple[str, ...]            # 適用的導演意圖
    requires: frozenset[str]            # 需要的互動（例如 {"sequence"}）
    offline: bool                       # 關閉 AI 可完成
    followup_cap: int                   # 與答後反問上限的關係（不得超過 SPEC-EXP-AI §3.1）

class StrategyRegistry: register()（重複拒絕）、get()、freeze()

def select(intents: Sequence[str], item_strategy_ids: Sequence[str], candidates: Sequence[Candidate],
           ctx: SelectCtx) -> Optional[Selection]
```

- **選擇與回退**：依導演給的 `intents` 順序（G03 的 `director.py` 提供）逐一嘗試。每個意圖內，依教材 `strategy_ids` 順序找第一個相容策略。
  - 相容的定義：`intent ∈ spec.intents`、`spec.requires ⊆ candidate.interactions`、全員 Client 支援 `renderer_id`、AI 關閉時 `spec.offline`。
  - 候選依 `item_id` 穩定排序；有其他候選時排除上一次用過的。
  - 一個意圖內沒有相容候選，就試下一個意圖；都沒有則回傳 `None`（保留原遭遇）。
- **決定性**：以獨立亂數 `random.Random(sha256(f"{seed}:{session}:{user}:{intent}"))` 選取，**不碰建島亂數**（`World` 的 `rng`）。輸入相同，輸出相同。選中後凍結在實例上，不重選。
- **敘事模型可替換（AC-EXT-03b）**：
  - 台詞來源抽成 `LineSource`：`template`（預設）或 `narrative(model)`。
  - 判定、題目、正解、獎勵、分母只來自 `ActivityLab`，與 `LineSource` 無關。
  - 逾時、關閉或遲到回覆一律用範本台詞，`template_id` 不變，只換 `text`。操作不等待生成：先送範本，生成結果只在同一事件尚未送出時替換。
  - `LineSource` 的生成端屬 G05／G07，我提供範本端與介面。
- **AC-EXT-03a 替身**：登錄只要求 `{"sequence"}` 的新策略 `order_only`。分別給含與不含 `sequence` 互動的候選，驗證選中與回退，以及重跑一致。

## 4. G06：村民情境資料與跨包映射（AC-EXT-06a、06b）

### 4.1 村民 → 情境候選（SPEC-EXP-AI §3.2）

包層新增 `villagers`（分檔放 `characters.json`）：

```json
{"npc_id": "farmer", "name": "農夫", "concept_id": "seasons-cause", "point_id": "p2",
 "context_ids": ["farmer-greenhouse", "farmer-australia"],
 "memory_lines": [
   {"template_id": "recall_self", "requires": "self_done", "text": "上次你幫我調好採光，澳洲的農時也想請教你。"},
   {"template_id": "recall_village", "requires": "village_demo", "text": "村子已經有示範了，你也來試試？"}]}
```

- **候選**：`context_ids` 依序列出同一知識的不同情境，每個指向一筆活動的 `context_id`。執行期篩選（概念、重點、模型相容、區域已解鎖）、排除上次、穩定排序與獨立種子屬 G06（lab-engine）。我提供純函式 `context_candidates(pack, npc_id) -> list[Activity]`，回傳已驗證、依序排列的候選。
- **載入檢查**：
  - `npc_id` 包內唯一，`concept_id`／`point_id` 存在。
  - `context_ids` 非空、不重複，每個都對應一筆同概念、同重點的活動。
  - 同一村民的候選必須同模型、同 `rubric` 結構，換皮不增加分母，見 SPEC-EXP-AI §3.2。
  - `memory_lines` 與活動台詞同規則（1–40 字、純文字、不寫正解）。`requires ∈ {self_done, village_demo}`，對應 §3.2「玩家未完成時只能說村子已經有示範」。
- **與 P0 衝突**：SPEC-PACK §1.3 要求活動的 `npc_id` 包內唯一，但一位村民有多個情境，就會有多筆活動共用 `npc_id`（§5 待決 G-3）。提案：活動的 `npc_id` 唯一性改為「沒有 `villagers` 表時唯一；有表時必須屬於該村民的 `context_ids`」。

### 4.2 跨包映射（EXT-06b）

包層新增 `travels`：

```json
{"story_id": "shipwright-journey", "npc_id": "shipwright", "partner_pack_id": "harbor-history",
 "partner_npc_id": "shipwright", "achievement_ids": ["builder-awning"], "min_partner_revision": null,
 "recall_line": {"template_id": "recall_travel", "text": "你在自然島幫我量過影子吧？"}}
```

- **單包檢查**（載入失敗即 PackError）：
  - `npc_id` 屬本包 `villagers`。
  - `achievement_ids` 是本包活動的 `effect_id`，即核可成果 ID。
  - `recall_line` 同台詞規則，不寫正解、錯題或對錯。
- **跨包啟用**：純函式 `active_travels(packs) -> dict[(pack_id, npc_id), TravelLink]`。條件是雙方都宣告同一 `story_id`、互指對方，且版本相容；其餘情況（無映射、單方映射）都不啟用，也不報錯。這對應 AC-EXT-06b 的「無映射、單方映射、雙方相容」。
- **執行期**：
  - 「來源仍有效」須查本人來源存檔，「來源重開新局後不可再讀」由 G06 與 backend-core 實作。我只提供上述靜態相容表。
  - 目的包只能用一句 `recall_line`，不複製來源資料，不改目的包的獎勵、分母或隊友狀態。

## 5. 接點與待決問題

| 對象 | 需要的東西 |
| --- | --- |
| lab-engine | §1.3 介面替換（去掉 `"sun"`、`morning`、`noon` 字面依賴）、`seen` 狀態與重連快照、`view` 欄位；G06 的情境選擇、回憶判定與 `context_candidates` 接線；策略選擇接到關主與委託（`coop.py`） |
| backend-core | `shared/protocol.py` 的 `control_id` 由 `Literal["sun"]` 改為登錄表的控制 ID 集合，`EXP_LAB.lab.view` 白名單（不得含判準）；`main.py` 的 `pack_supports_lab` 改用 `registry.supports(pack)`；跨包回憶查本人來源存檔的 store API；`strategy_registry_enabled` 設定鍵 |
| client | `evidence_cards` 呈現器（翻卡、選卡排序、鍵盤操作與播報）、登錄的 `renderer_id` 對應、未知 `renderer_id` 時退回文字入口 |
| learning（G03） | 08b 報告以 `(pack_id, concept_id, point_id)` 分列（P0 已有，加港史整合測試）；`director.py` 輸出意圖順序給 `select()` |
| PM／技術主管 | 下列待決事項 |

**待決（規格不清或矛盾，未自行決定）**

- **G-1** 港史的揭曉條件：SPEC-PACK §1.1 寫卡片「揭曉後才可翻閱」，SPEC-ACT §3 卻把「翻閱」列為共用操作。我提案 `operate` 階段翻卡、全部翻過才揭曉（`all_seen`），請確認。
- **G-2** 港史包是虛構練習資料，`status: reviewed` 由誰審核？未審核就只能用 `pending`，不上正式島。
- **G-3** 活動的 `npc_id` 唯一性（SPEC-PACK §1.3）與「一位村民多個情境」（SPEC-EXP-AI §3.2）衝突，提案見 §4.1。
- **G-4** SPEC-STRAT §3 的前置條件 2「P0 試玩結果已審查」需要真人資料，程式無法達成。我先交付登錄表，預設關閉，請技術主管決定啟用時點。
- **G-5** `evidence_cards` 的部分正確規則（集合對、順序錯 → `partial`）沿用 solar 的 `fair_pair_only` 精神，SPEC-ACT 只寫「排序必須逐項相符」，請確認 `partial` 是否成立。
- **G-6** 跨包 `min_partner_revision`：SPEC-WORLD §2 只寫「相容版本」，未定義比較方式。提案以 `format_version` 加上對方 `achievement_ids` 仍存在作為相容條件，不鎖摘要。

## 6. 測試清單與工作量

| AC | 測試（檔名前綴 `test_content_`） |
| --- | --- |
| AC-EXT-01a | `test_content_registry.py::test_ext_01a_flag_reskin_same_formula`：碼頭旗幟活動只換 `context_id`、文字與核可參數，`ActivityLab` 判定與旗桿相同；`variant_kind` 只換外觀時載入被拒（沿用 W1 檢查）；兩個活動的協定輸出鍵集合相同 |
| AC-EXT-01b | `test_ext_01b_toy_model_registers_and_runs`（新 `Registry()`）、`test_ext_01b_duplicate_registration_rejected`、`test_ext_01b_register_after_freeze_rejected`、`test_ext_01b_unknown_model_packerror_path`、`test_ext_01b_seasons_revision_and_fingerprints_unchanged` |
| AC-EXT-08a | `test_content_evidence_cards.py`：純模組判定（ok／partial／wrong、`ev_undated`）、`view` 各階段不洩漏、`all_seen` 揭曉、`predict.answer` 重算、無 `solar` 匯入（以 `sys.modules` 斷言）；`test_content_harbor_pack.py`：港史包載入、出處齊全、免打字（所有作答都是選項 ID）；整合劇本由 lab-engine／qa 跑（單人走完、AI 關閉） |
| AC-EXT-08b | `test_content_harbor_pack.py::test_08b_same_named_points_separate`（資料面：兩包同時載入、ID 不衝突、`pack_id` 帶入每個活動與變式）；分數斷言在 G03 整合測試 |
| AC-EXT-02 剩餘 | `characters.json` 分檔等價、雙處宣告拒絕；P1 鍵空值時摘要不變 |
| AC-EXT-03a | `test_content_strategies.py`：`order_only` 有、無相容題的選擇與回退順序；重跑相同；不改 `World` 亂數（建島指紋不變）；重複登錄被拒；旗標關閉時登錄表不被讀取（03p 不退化） |
| AC-EXT-03b | `LineSource` 範本與假敘事兩種輸出：`template_id`、判定、獎勵、分母逐欄相同；逾時、關閉、遲到回覆都退回範本；生成不阻塞（以假時鐘斷言） |
| AC-EXT-06a/b（資料面） | `test_content_villagers.py`：`villagers` 載入檢查（各錯誤路徑）、`context_candidates` 排序；`active_travels` 四案例（無映射、單方映射、雙方相容、`achievement_ids` 失效）。換島與來源清除的執行期案例由 G06 測 |

**工作量估計（含 TDD 與回歸）**

| 項目 | 估計 |
| --- | --- |
| 登錄表與 schema 泛化（含摘要守門） | 1.5 天 |
| `evidence_cards` 模組與測試 | 1.5 天 |
| 港史包內容與驗證 | 1 天（不含 PM 審核） |
| 策略登錄與 `select()`、`LineSource` 範本端 | 1.5 天 |
| 村民情境與跨包映射 schema 與純函式 | 1 天 |
| 合計 | **約 6.5 天**（content-model 一人），另加 lab-engine §1.3 替換約 2 天、client 呈現器約 2–3 天、backend-core 協定約 0.5 天 |

建議順序：登錄表 → `evidence_cards` → 港史包（解鎖 SPEC-STRAT 前置條件 1）→ 策略登錄 → 村民資料。G-1、G-3 確認前不動對應 schema。
