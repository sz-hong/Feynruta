"""W5-5：回港「已獨立成功」遷移卡要的未見第二情境（SPEC-JOURNEY §3；SPEC-PACK §1.12）。

`Pack.transfer_contexts(concept_id, point_id, seen=())` 回傳可用的遷移情境：
- 只取已審核（`status: reviewed`）包的實質變式（含 reverse 或 control），且由該重點的活動引用（有判準）；
- 永不回傳探針（`probe: true`，留給試玩比較）；
- 排除 `seen` 裡的 variant_id 或 context_id；
- 排序固定：含 reverse 者在前（遷移卡是「反推」），其餘依包內順序；
- 沒有就回空清單（不假裝有新內容），未知概念或重點也回空清單。"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from backend.packs.loader import load_packs
from backend.packs.schema import TransferContext

DOC = Path("docs/content-review/transfer-contexts.md")
HARBOR = "content/packs/dev/harbor-history.json"


def seasons():
    return load_packs("content/packs")["jh-science-seasons"]


def reviewed_harbor(tmp_path):
    d = json.loads(open(HARBOR, encoding="utf-8").read())
    d["status"] = "reviewed"
    d["review_record"] = {"reviewer": "測試", "reviewed_on": "2026-12-01", "scope": "測試用"}
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))["harbor-history"]


def test_w5_5_seasons_solar_p2_reverse_first_no_probe():
    out = seasons().transfer_contexts("solar-altitude", "p2")
    assert [t.variant_id for t in out] == ["sa-p2-bamboo", "sa-p2-two-poles"]
    assert all(isinstance(t, TransferContext) for t in out)
    t = out[0]
    assert (t.concept_id, t.point_id, t.item_id, t.rubric_id) == ("solar-altitude", "p2", "sa-p2-flagpole",
                                                                  seasons().activity("sa-p2-flagpole").rubric_id)
    assert "reverse" in t.variant_kind and t.context_key == "sa-p2-bamboo"   # 沒有 context_id 時以 variant_id 當鍵
    assert t.prompt == seasons().variant("sa-p2-bamboo").prompt
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.prompt = "x"


def test_w5_5_probe_never_returned():
    pack = seasons()
    probes = {v.variant_id for v in pack.variants if v.probe}
    assert "sa-p2-probe-mast" in probes
    for c in pack.concepts:
        for p in c.points:
            assert not probes & {t.variant_id for t in pack.transfer_contexts(c.concept_id, p.point_id)}


def test_w5_5_seen_excludes_by_variant_or_context():
    pack = seasons()
    assert [t.variant_id for t in pack.transfer_contexts("solar-altitude", "p2", seen={"sa-p2-bamboo"})] \
        == ["sa-p2-two-poles"]
    assert pack.transfer_contexts("solar-altitude", "p2", seen=["sa-p2-bamboo", "sa-p2-two-poles"]) == []


def test_w5_5_seen_by_context_id(tmp_path):
    pack = reviewed_harbor(tmp_path)
    (t,) = pack.transfer_contexts("harbor-chronology", "p1")
    assert (t.variant_id, t.context_key) == ("hh-p1-other-port", "south-port-box")
    assert pack.transfer_contexts("harbor-chronology", "p1", seen=("south-port-box",)) == []


def test_w5_5_points_without_content_are_empty():
    pack = seasons()
    for c in pack.concepts:
        for p in c.points:
            if (c.concept_id, p.point_id) != ("solar-altitude", "p2"):
                assert pack.transfer_contexts(c.concept_id, p.point_id) == []
    assert pack.transfer_contexts("no-such-concept", "p1") == []
    assert pack.transfer_contexts("solar-altitude", "p9") == []


def test_w5_5_pending_pack_has_none():
    """待審包的內容不算已核可，不提供遷移卡。"""
    pack = load_packs("content/packs/dev")["harbor-history"]
    assert pack.status == "pending"
    assert pack.transfer_contexts("harbor-chronology", "p1") == []


def test_w5_5_review_doc_lists_every_point():
    """PM 審核清單逐包逐重點列出有無遷移情境；缺的列在待補，不自行編寫。"""
    doc = DOC.read_text(encoding="utf-8")
    for root in ("content/packs", "content/packs/dev"):
        for pack in load_packs(root).values():
            for c in pack.concepts:
                for p in c.points:
                    row = f"| `{pack.pack_id}` | `{c.concept_id}` | `{p.point_id}` |"
                    assert row in doc, row
                    line = next(x for x in doc.splitlines() if x.startswith(row))
                    have = pack.transfer_contexts(c.concept_id, p.point_id)
                    if have:
                        assert all(f"`{t.variant_id}`" in line for t in have)
                        assert all(t.prompt in doc for t in have)
                    else:
                        assert "待補" in line or "待審" in line
    assert "sa-p2-probe-mast" in doc and "transfer_contexts" in doc
