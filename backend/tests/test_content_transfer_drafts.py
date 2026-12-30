"""PM（PR #82）：遷移卡草稿 docs/content-review/transfer-drafts.md 與 transfer-contexts.md 的裁示紀錄。

- 依序：seasons-cause p4、day-length p2、solar-altitude p4；只用現有模型；現有模型無法承載者不硬寫。
- 草稿只在文件裡；放進季節包複本後通過全部驗證；正式包裡沒有（玩家看不到）。
- 每個數字有出處或算式，無法查證者標「待核對」；邀請句維持 pending。"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from backend.packs.loader import load_packs
from backend.packs.registry import default_registry
from backend.packs.schema import Pack

DRAFTS = Path("docs/content-review/transfer-drafts.md")
CONTEXTS = Path("docs/content-review/transfer-contexts.md")
SEASONS = "content/packs/jh-science-seasons.json"


def draft() -> dict:
    (block,) = re.findall(r"```json\n(.*?)```", DRAFTS.read_text(encoding="utf-8"), re.S)
    return json.loads(block)


def with_draft(status: str = "reviewed") -> Pack:
    d = json.loads(open(SEASONS, encoding="utf-8").read())
    dr = draft()
    d["status"] = status
    ci = next(i for i, c in enumerate(d["concepts"]) if c["concept_id"] == dr["variant"]["concept_id"])
    d["concepts"][ci].setdefault("activities", []).append(dr["activity"])
    d["rubrics"].append(dr["rubric"])
    d["variants"].append(dr["variant"])
    return Pack.model_validate(d, context={"registry": default_registry()})


def test_pm_draft_is_seasons_cause_p4_with_existing_model_and_validates():
    dr = draft()
    assert (dr["variant"]["concept_id"], dr["activity"]["point_id"]) == ("seasons-cause", "p4")
    assert dr["activity"]["model"] in default_registry().names()
    v = dr["variant"]
    assert "reverse" in v["variant_kind"] and not v.get("probe") and v.get("invite_status") == "pending"
    pack = with_draft()
    (t,) = pack.transfer_contexts("seasons-cause", "p4")
    assert t.variant_id == v["variant_id"] and t.invite == ""            # 邀請句 pending：玩家看不到
    assert t.context_key != dr["activity"]["context_id"]
    with_draft("pending")                                                  # 待審包裡也通過驗證


def test_pm_drafts_never_in_shipped_pack():
    dr = draft()
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack.activity_for("seasons-cause", "p4") is None
    assert dr["variant"]["variant_id"] not in {v.variant_id for v in pack.variants}
    assert dr["rubric"]["rubric_id"] not in {r.rubric_id for r in pack.rubrics}
    assert all(not c.activities for c in pack.concepts if c.concept_id != "solar-altitude")


def test_pm_numbers_have_sources_or_marked_unverified():
    doc = DRAFTS.read_text(encoding="utf-8")
    dr = draft()
    for c in dr["activity"]["parameters"]["cards"]:
        if c["date"] is not None:
            assert "待核對" in c["source"] and "待審查者填寫" in c["source"]
    assert "待核對" in dr["variant"]["source"] and "12,742 ÷ 147,000,000" in doc
    assert doc.count("待核對") >= 4


def test_pm_unfit_points_listed_without_filler():
    doc = DRAFTS.read_text(encoding="utf-8")
    order = [doc.index(f"`{c}` / `{p}`") for c, p in (("seasons-cause", "p4"), ("day-length", "p2"),
                                                         ("solar-altitude", "p4"))]
    assert order == sorted(order)
    for sec in ("## 2. `day-length` / `p2`", "## 3. `solar-altitude` / `p4`"):
        body = doc[doc.index(sec):].split("\n## ", 1)[0]
        assert "現有模型無法承載" in body and "未寫任何填充內容" in body
    assert "☐" in doc


def test_pm_contexts_doc_records_rulings_and_drops_settled_questions():
    doc = CONTEXTS.read_text(encoding="utf-8")
    assert "## 3. PM 裁示紀錄（PR #82）" in doc and "需要 PM 決定" not in doc
    for s in ("換個地方量影子，哪一次最接近正午？", "兩根桿子高度不同，能直接比較影長嗎？", "dev_only", "transfer-drafts.md"):
        assert s in doc
    assert "審完也不上線" in doc
    raw = json.loads(open(SEASONS, encoding="utf-8").read())
    assert copy.deepcopy(raw)["status"] == "reviewed"
