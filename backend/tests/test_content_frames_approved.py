"""W6-9：PM 核可 seasons-misconceptions.md §2.6 的三個句框（留言 8097935350）。

PM 留言把每個句框整句放在「」裡，所以句框內的引號依中文巢狀慣例寫成『』；§2.6 與程式寫的是
句框本身（單獨顯示時內層用「」）。這裡把 PM 原文去掉外層「」、內層『』還原成「」後逐字比對。

核可只及於句框：證據與反例必須是已核可、且對應同一迷思的診斷原文，否則用「無證據」句框。
自然科組句、遷移草稿、兩句邀請與港史的狀態不在核可範圍，這裡也確認沒有被改成核可。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.game.expedition.apprentice import (MONSTER_CLOSING_EVIDENCE, MONSTER_CLOSING_PLAIN, MONSTER_CX_PROMPT,
                                                monster_closing, monster_followup)
from backend.packs.loader import load_packs

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/content-review/seasons-misconceptions.md"
TEST_PACK = ROOT / "content/packs/test/compose-test.json"
CID = "lamp"

# PM 留言原文（逐字，含外層「」）
PM_EVIDENCE = "「{evidence}，所以『{wrong}』不成立。正確說法：{correct}（{source}）」"
PM_PLAIN = "「正確說法：{correct}（{source}）」"
PM_CX = "「『{counterexample}』這件事，你要怎麼解釋？」"


def _unnest(pm: str) -> str:
    assert pm.startswith("「") and pm.endswith("」")
    return pm[1:-1].replace("『", "「").replace("』", "」")


def _doc_frames() -> dict[str, str]:
    text = DOC.read_text(encoding="utf-8")
    sec = text.split("## 2.6 ", 1)[1].split("### 2.6.1", 1)[0]
    return dict(re.findall(r"^- (有證據|沒有證據|反例問句)：`([^`]+)`", sec, flags=re.M))


def test_w6_9_code_frames_match_pm_wording_exactly():
    assert MONSTER_CLOSING_EVIDENCE == _unnest(PM_EVIDENCE)
    assert MONSTER_CLOSING_PLAIN == _unnest(PM_PLAIN)
    assert MONSTER_CX_PROMPT == _unnest(PM_CX)


def test_w6_9_spec_frames_match_pm_wording_exactly():
    frames = _doc_frames()
    assert frames == {"有證據": _unnest(PM_EVIDENCE), "沒有證據": _unnest(PM_PLAIN), "反例問句": _unnest(PM_CX)}


def test_w6_9_spec_records_pm_approval_frames_only():
    sec = DOC.read_text(encoding="utf-8").split("## 2.6 ", 1)[1].split("### 2.6.1", 1)[0]
    assert "☐" not in sec                                         # 三個句框都已記錄 PM 核可
    assert "8097935350" in sec and "只及於句框" in sec


def _pack_with(tmp_path, mutate):
    d = json.loads(TEST_PACK.read_text(encoding="utf-8"))
    mutate(d)
    (tmp_path / "p.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))["dev-compose-test"]


def _diag(d):
    c = d["concepts"][0]
    return next(dg for a in c["activities"] for dg in a.get("diagnoses", []))


def test_w6_9_evidence_frame_uses_approved_same_misconception_text_verbatim():
    p = load_packs(str(TEST_PACK.parent))["dev-compose-test"]
    first = monster_followup(p, concept_id=CID, fog_id="f1")
    c = monster_closing(p, first)
    assert c["text"] == ("日誌甲的日期比日誌乙早一天，所以「先打開遮板再加油也一樣」不成立。"
                         "正確說法：要先加油、點火，再打開遮板（虛構測試資料，僅供程式與端對端測試）")
    second = monster_followup(p, concept_id=CID, fog_id="f1", asked=[first.key["monster_id"]])
    assert second.prompt == "「有一晚遮板開了卻還沒加油，船整晚看不到燈」這件事，你要怎麼解釋？"


def test_w6_9_pending_diagnosis_falls_back_to_plain_frame(tmp_path):
    def mutate(d):
        _diag(d)["approval"] = "pending"
    p = _pack_with(tmp_path, mutate)
    first = monster_followup(p, concept_id=CID, fog_id="f1")
    c = monster_closing(p, first)
    assert c["evidence"] is None
    assert c["text"] == "正確說法：要先加油、點火，再打開遮板（虛構測試資料，僅供程式與端對端測試）"
    assert monster_followup(p, concept_id=CID, fog_id="f1", asked=[first.key["monster_id"]]) is None


def test_w6_9_other_misconception_evidence_is_not_used(tmp_path):
    def mutate(d):
        c = d["concepts"][0]
        m2 = dict(c["misconceptions"][0], id="m2", wrong="遮板開著燈就會自己亮", correct="燈要點火才會亮")
        c["misconceptions"].append(m2)
        _diag(d)["misconception_id"] = "m2"                       # 已核可，但不是段落錯句的迷思 m1
    p = _pack_with(tmp_path, mutate)
    first = monster_followup(p, concept_id=CID, fog_id="f1")
    assert first.key["misconception_id"] == "m1"
    c = monster_closing(p, first)
    assert c["evidence"] is None and c["text"].startswith("正確說法：")
    assert monster_followup(p, concept_id=CID, fog_id="f1", asked=[first.key["monster_id"]]) is None


def test_w6_9_seasons_closings_all_use_plain_frame():
    p = load_packs("content/packs")["jh-science-seasons"]
    for concept in p.concepts:
        for seg in concept.fog:
            f = monster_followup(p, concept_id=concept.concept_id, fog_id=seg.fog_id)
            if f is None:
                continue
            c = monster_closing(p, f)
            assert c["evidence"] is None and c["text"].startswith("正確說法：")


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_w6_9_approval_does_not_extend_to_compose_drafts_invites_or_harbor():
    seasons = json.loads((ROOT / "content/packs/jh-science-seasons.json").read_text(encoding="utf-8"))
    composes = [n["compose"] for n in _walk(seasons) if isinstance(n.get("compose"), dict)]
    invites = [n for n in _walk(seasons) if n.get("invite")]
    assert len(composes) == 3 and all(c["status"] == "pending" for c in composes)
    assert len(invites) == 2 and all(v.get("invite_status", "pending") == "pending" for v in invites)
    harbor = json.loads((ROOT / "content/packs/dev/harbor-history.json").read_text(encoding="utf-8"))
    assert harbor.get("dev_only") is True and harbor["status"] == "pending"
