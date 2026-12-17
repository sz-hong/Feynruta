"""跨包回憶的啟用表（specs/world-progression.md §2、AC-EXT-06b；docs/plans/w4-content.md §4.2；
docs/plans/w4-rulings.md §1.3 G-6、PM-1）。

純函式。旗標 `cross_pack_recall` 預設關（PM-1）。啟用條件（雙方都要成立，否則兩邊都不啟用、也不報錯）：
1. 雙方都宣告同一 `story_id`，且互指對方（partner_pack_id／partner_npc_id）；
2. 格式版本相容：雙方都是 format_version ≥ 2；
3. 彼此記得的對方成果 ID（`partner_achievement_ids`）仍是對方核可的成果（對方的 `achievement_ids`）。不比摘要（G-6）。
執行期的「本人來源存檔仍有效、來源重開新局後不可再讀」由 lab-engine／backend-core 判定；這裡只給靜態相容表。
"""
from __future__ import annotations

from typing import Any, Mapping

from .schema import Pack, StoryLink


def _match(a: Pack, la: StoryLink, b: Pack) -> bool:
    for lb in b.story_links:
        if (lb.story_id, lb.npc_id, lb.partner_pack_id, lb.partner_npc_id) == \
                (la.story_id, la.partner_npc_id, a.pack_id, la.npc_id):
            return (set(la.partner_outcome_ids) <= set(lb.approved_outcome_ids)
                    and set(lb.partner_outcome_ids) <= set(la.approved_outcome_ids))
    return False


def active_travels(packs: Mapping[str, Pack], settings: Any) -> dict[tuple[str, str], StoryLink]:
    """{(pack_id, npc_id): 本包的 StoryLink}；只含雙方相容者。旗標關閉時回空表。"""
    if getattr(settings, "cross_pack_recall", False) is not True:
        return {}
    out: dict[tuple[str, str], StoryLink] = {}
    for pid, a in packs.items():
        if a.format_version < 2:
            continue
        for la in a.story_links:
            b = packs.get(la.partner_pack_id)
            if b is None or b.format_version < 2:
                continue
            if _match(a, la, b):
                out[(pid, la.npc_id)] = la
    return out
