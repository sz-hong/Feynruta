"""G08 §G.2：季節包的組句候選（status: pending）與審核清單 docs/content-review/boss-compose.md。

- 3–5 個重點，涵蓋季節成因、晝夜長短、太陽高度角；全部 pending，正式包不得有 approved。
- 每句證據與干擾理由都能在季節包本身已審核的文字裡逐字找到（重點、導言、因果步驟、迷思、寶箱解說），
  出處與該重點相同。
- 審核清單逐行列出目標、每張卡、干擾理由、每個等價順序與範例，供自然科教材審查者逐條核對。"""
from __future__ import annotations

import json
from pathlib import Path

from backend.packs.loader import load_packs
from backend.packs.schema import Compose

SEASONS = "content/packs/jh-science-seasons.json"
DOC = Path("docs/content-review/boss-compose.md")


def raw() -> dict:
    return json.loads(open(SEASONS, encoding="utf-8").read())


def candidates():
    for c in raw()["concepts"]:
        for p in c["points"]:
            if "compose" in p:
                yield c, p, p["compose"]


def corpus(c: dict) -> list[str]:
    """該概念已審核的文字（不含 compose 本身）。"""
    out = [c.get("primer", "")]
    for p in c["points"]:
        out += [p["content"], p.get("hint", "")]
    for steps in c.get("causal_steps", []):
        out += steps
    for m in c.get("misconceptions", []):
        out += [m["wrong"], m["correct"], m["why"]]
    for s in c.get("scenarios", []) + c.get("quiz", []):
        out += [s["prompt"], s.get("explain", "")]
    return out


def test_g2_seasons_candidates_cover_three_topics_and_stay_pending():
    cands = list(candidates())
    assert 3 <= len(cands) <= 5
    assert {c["concept_id"] for c, _, _ in cands} == {"seasons-cause", "day-length", "solar-altitude"}
    assert all(cp["status"] == "pending" and "reviewer" not in cp for _, _, cp in cands)
    assert raw()["status"] == "reviewed"


def test_g2_seasons_candidates_validate():
    for c, p, cp in candidates():
        m = Compose.model_validate(cp)
        assert m.grade(m.answers[0]) == "ok", (c["concept_id"], p["point_id"])


def test_g2_every_statement_traceable_to_pack_text():
    for c, p, cp in candidates():
        texts = corpus(c)
        for e in cp["evidence"]:
            assert any(e["text"] in t for t in texts), (c["concept_id"], e["text"])
            assert e["source"] == p["source"] and e["source"]
            if "distractor_reason" in e:
                assert any(e["distractor_reason"] in t for t in texts), e["distractor_reason"]


def test_g2_pending_candidates_not_live():
    pack = load_packs("content/packs")["jh-science-seasons"]
    for c, p, _ in candidates():
        assert pack.compose_for(c["concept_id"], p["point_id"]) is None


def test_g2_review_doc_lists_every_line():
    doc = DOC.read_text(encoding="utf-8")
    for c, p, cp in candidates():
        assert f"`{c['concept_id']}` / `{p['point_id']}`" in doc
        assert cp["goal"] in doc
        text = {e["evidence_id"]: e["text"] for e in cp["evidence"]}
        for e in cp["evidence"]:
            assert f"`{e['evidence_id']}`" in doc and e["text"] in doc
            if "distractor_reason" in e:
                assert e["distractor_reason"] in doc
        for ans in cp["answers"] + cp["examples"]["wrong"]:
            assert " → ".join(text[x] for x in ans) in doc, ans
    assert "status: pending" in doc and "approved" in doc and "☐" in doc
