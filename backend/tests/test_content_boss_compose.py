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
    """逐字取自包內已審核文字；新寫或推算的句子（PM：day-length p1 改寫）出處要標明，並列在審核清單的新句表。"""
    doc = DOC.read_text(encoding="utf-8")
    for c, p, cp in candidates():
        texts = corpus(c)
        for e in cp["evidence"]:
            assert e["source"].startswith(p["source"]) or e["source"].startswith("推算"), e["source"]
            assert "待" in e["source"], e["source"]               # PM：書名、版次不明者標給審查者填
            for t in [e["text"]] + ([e["distractor_reason"]] if "distractor_reason" in e else []):
                if not any(t in x for x in texts):
                    assert f"| 新寫 | {t} |" in doc or f"| 推算 | {t} |" in doc, t


def test_pm_day_length_p1_rewritten_as_35n_comparison():
    cp = next(cp for c, p, cp in candidates() if (c["concept_id"], p["point_id"]) == ("day-length", "p1"))
    text = " ".join(e["text"] for e in cp["evidence"])
    assert "35" in text and "夏至" in text and "冬至" in text and "六成" in text and "四成" in text
    assert "晝夜分界線不通過地軸" not in text
    assert any("推算" in e["source"] for e in cp["evidence"])


def test_pm_solar_p4_goal_starts_from_altitude():
    cp = next(cp for c, p, cp in candidates() if (c["concept_id"], p["point_id"]) == ("solar-altitude", "p4"))
    first = {e["evidence_id"]: e["text"] for e in cp["evidence"]}[cp["answers"][0][0]]
    assert first == "太陽高度角變大" and "「太陽高度角變大」" in cp["goal"]


def test_pm_rulings_recorded_and_settled_questions_removed():
    doc = DOC.read_text(encoding="utf-8")
    assert "PM 裁示" in doc and "全世界" in doc and "試玩" in doc
    assert "## 5. 請審查者與 PM 決定" not in doc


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
