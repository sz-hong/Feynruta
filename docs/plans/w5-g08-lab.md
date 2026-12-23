# W5 G08 lab-engine 設計與裁讀（G04 列）

> lab-engine · 2026-12-23 · 依 [w5-g08-contract.md](w5-g08-contract.md)（§G 優先）。這裡只記 lab-engine 的狀態機與
> 保守裁讀；訊息形狀以契約與 `shared/protocol.py`（G01）為準。標〔裁讀〕者是可回退的最保守讀法，待技術主管確認。

## 1. 閒置指路順序（§G.8，永遠生效於擴充房）

`EXP_IDLE` 的 `landmark` 依序找：

1. **可續做**：本島已有首答、尚未完成的活動（`locked`／`evidence`／`variant`／`retry_later`），需已解鎖；可在別區。
2. **本區可達、已解鎖、免打字、未完成**：先奇花與可操作教具（有活動的村民），再遺跡、寶箱、教材迷霧。
   正在被他人佔用（`busy`）的不指。
3. 沒有候選 → `null`（SPEC-JOURNEY §1 回退：不推、不催）。

不指要打字的村民、學者、關主；回覆只帶 `EXP_WORLD` 已公開的遭遇 ID 與區號，不帶座標、不揭露未探索區。
作答／集合／實驗中照舊 `WRONG_STEP`；同一趟同一區只回一次。

〔裁讀〕契約「本區可達」讀為「玩家所在區、且該區已解鎖」；可續做的活動不限本區（「先找可續做的」）。

## 2. 關主階段（§B、§G.3，旗標 `boss_phases`）

- 階段：`quiz/talk → fog → scenario/chain`，循環。每回合從上一回合的下一階段起找；該階段沒有可用題型
  （同 `boss_round_type` 的可用性與洩答排除）或只剩上一回合的題型，就跳下一階段。
- 同一回合全隊同階段、同題型；概念仍依 `concept_ids[round % n]` 輪替；最多 8 回合、提前勝利不變。
- 階段內有兩種可用題型時用房間亂數挑一種；只有一種就不耗亂數。
- 三個階段都沒有合法題型（例如只剩上一回合的題型）→ **停止抽題**：回合狀態記 `shortage`，房間的
  `material_shortages` 記 `{encounter_id, round, concept_id, last_type}`（教材報告來源），走現行結束規則：
  以撤退（`retreat`）結束，和打滿回合相同。不重抽、不換概念。
- 與 `pick_boss_items` 共存：先定 (概念, 題型)，再照舊產生候選並按人挑。
- 旗標關或一般房：完全走原 `boss_round_type`，亂數用量不變。

〔裁讀〕「走現行的結束規則」讀為撤退（不判勝、不扣血）。開戰第一回合就沒有題型時，同樣立刻撤退。
〔待辦〕`boss_material_shortage` 要進教材報告／事件：事件動詞屬 learning（G03），報告欄位屬 content-model（G02）；
lab-engine 先保留房間層紀錄供取用。

## 3. 關主「講」回合作答方式（§A、§G.1，旗標 `boss_explain_modes`）— 待 G01 模型

## 4. 迷霧追問（§C、§G.4，旗標 `fog_followups`）— 待 companion API
