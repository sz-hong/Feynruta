"""開局免打字路徑檢查（AC-JNY-04；w5-g08-contract §D、§G.5；SPEC-PACK §1.14）。

`typing_free(pack, world, features)` 是純函式：只讀實際種子建出的 world、實際主題包與實際開啟的功能，
回傳 `{ok, gaps: [{zone, reason, scope}]}`。不改 world、不耗亂數、不影響遊戲；結果只給開局紀錄、報告與教材頁。

- 每一區：排除洩答題後（world 已排除）的非文字遭遇——迷霧怪、遺跡、奇花、寶箱；擴充房（`exp_ai`）再加掛了
  活動的村民——至少要有開門門檻（BOSS_MIN_DONE）個。沒掛活動的村民要講解，不算。
- 關主（各區 zone = 區索引；守塔者 zone = -1）：
  - 講解（talk）回合：`boss_explain_modes` 開啟時一定有免打字作法（有核可組句就能組句，沒有就全隊改抽）；
    沒開時講解回合要打字或口述 → `boss_talk_needs_text`。
  - 可輪替的非文字題型（quiz、fog、chain、scenario，排除本島洩答後仍有題目者；組句開啟且該概念有核可組句時
    talk 也算）至少兩種，否則不能「不連續同型」地出完 → `boss_material_shortage`。
  - 改抽與核可組句就是「先試已審核的替代」；AI 迷霧段落、pending 的組句或段落、語音一律不算。
- scope：`seed` 表示同一包、同一組功能下換種子可能就夠；`pack` 表示怎樣都不夠（整包缺題或功能沒開）。
"""
from __future__ import annotations

from typing import Iterable

from .schema import Pack

FEATURE_EXP_AI = "exp_ai"                         # 擴充房：村民可掛活動
FEATURE_COMPOSE = "boss_explain_modes"            # SYNC §12：關主講解回合可選組句
SUMMIT = -1
NONTEXT_KINDS = ("monster", "cliff", "flower", "chest")
NONTEXT_BOSS_TYPES = ("quiz", "fog", "chain", "scenario")

REASONS = {
    "zone_nontext_short": "這一區免打字可完成的遭遇不夠開門",
    "boss_talk_needs_text": "關主的講解回合需要打字或口述（組句作答沒有開啟）",
    "boss_material_shortage": "關主可輪替的非文字題型不到兩種",
}


def _boss_types(pack: Pack, cid: str, exclude, compose_on: bool) -> list[str]:
    from ..game.expedition.questions import _excluded_ids, chain_steps, pack_fog_ids   # 避免循環匯入

    c = pack.concept(cid)
    have = {"quiz": True, "fog": bool(pack_fog_ids(c)), "chain": bool(chain_steps(c)), "scenario": bool(c.scenarios)}
    types = [t for t in NONTEXT_BOSS_TYPES if have[t] and _excluded_ids(pack, cid, t, exclude) != []]
    if compose_on and any(pack.compose_for(cid, p.point_id) is not None for p in c.points):
        types.append("talk")
    return types


def _boss_gaps(pack: Pack, cids: list[str], world, compose_on: bool) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not compose_on:
        out.append(("boss_talk_needs_text", "pack"))
    short = [cid for cid in cids if len(_boss_types(pack, cid, world.excluded, compose_on)) < 2]
    if short:
        pack_wide = any(len(_boss_types(pack, cid, None, compose_on)) < 2 for cid in short)
        out.append(("boss_material_shortage", "pack" if pack_wide else "seed"))
    return out


def _zone_bound(pack: Pack, cid: str, lab_on: bool) -> int:
    """這個概念在任何種子下，一區最多能有幾個非文字遭遇（不計洩答排除）。"""
    from ..game.expedition.questions import auto_quiz, pack_fog_ids
    from ..game.expedition.world import SLOTS_PER_ZONE, _caps

    c = pack.concept(cid)
    caps = _caps(c, pack_fog_ids(c), [q["quiz_id"] for q in auto_quiz(c)], [s.scenario_id for s in c.scenarios])
    n = sum(v for k, v in caps.items() if k in NONTEXT_KINDS)
    if lab_on:
        n += sum(1 for p in c.points[:caps.get("villager", 0)] if pack.activity_for(cid, p.point_id) is not None)
    return min(n, SLOTS_PER_ZONE)


def typing_free(pack: Pack, world, features: Iterable[str]) -> dict:
    """{ok: bool, gaps: [{zone: int, reason: str, scope: "seed" | "pack"}]}；zone -1 是守塔者。"""
    from ..game.expedition.game import BOSS_MIN_DONE

    features = set(features)
    lab_on, compose_on = FEATURE_EXP_AI in features, FEATURE_COMPOSE in features
    gaps: list[dict] = []
    for zone in world.zones:
        n = sum(1 for e in world.zone_encounters(zone.index)
                if e.kind in NONTEXT_KINDS or (lab_on and e.kind == "villager" and e.encounter_id in world.activities))
        if n < BOSS_MIN_DONE:
            scope = "seed" if _zone_bound(pack, zone.concept_id, lab_on) >= BOSS_MIN_DONE else "pack"
            gaps.append({"zone": zone.index, "reason": "zone_nontext_short", "scope": scope})
        for reason, scope in _boss_gaps(pack, [zone.concept_id], world, compose_on):
            gaps.append({"zone": zone.index, "reason": reason, "scope": scope})
    for reason, scope in _boss_gaps(pack, [z.concept_id for z in world.zones], world, compose_on):
        gaps.append({"zone": SUMMIT, "reason": reason, "scope": scope})
    return {"ok": not gaps, "gaps": gaps}


def teacher_notes(report: dict, world) -> list[str]:
    """教材頁與報告用的文字（§G.5）。通過時回空清單：要標「支援」須另有全程測試佐證，這裡不宣稱。"""
    if report.get("ok"):
        return []
    names = {z.index: f"第 {z.index + 1} 區「{z.name}」" for z in world.zones}
    names[SUMMIT] = "山頂守塔者"
    scope_text = {"seed": "這次的島不夠，換一座島可能就夠", "pack": "整個主題包在目前設定下都不夠"}
    out = ["本局不支援全程免打字"]
    for g in report["gaps"]:
        out.append(f"{names.get(g['zone'], g['zone'])}：{REASONS[g['reason']]}（{scope_text[g['scope']]}）")
    return out
