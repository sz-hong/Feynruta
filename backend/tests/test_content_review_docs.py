"""審稿文件與資料一致（PM-3、PM-8）：docs/content-review/*.md 列出包內每張卡、每個選項與答案；
季節包審核清單裡的 JSON 草稿符合 diagnoses 驗證規則（以 pending 載入）。"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from backend.packs.loader import load_packs
from backend.packs.schema import Pack

HARBOR_DOC = Path("docs/content-review/harbor-history.md")
SEASONS_DOC = Path("docs/content-review/seasons-misconceptions.md")


def test_pm3_harbor_doc_covers_every_card_choice_and_answer():
    doc = HARBOR_DOC.read_text(encoding="utf-8")
    pack = load_packs("content/packs/dev")["harbor-history"]
    (c, a), = pack.activities()
    r = pack.rubric(a.rubric_id)
    for card in a.parameters.cards:
        assert f"`{card.card_id}`" in doc and card.title in doc and card.text in doc
        assert (card.date or "無") in doc
    for ch in a.predict_choices:
        assert f"`{ch.choice_id}`" in doc and ch.text in doc
    assert r.predict.correction in doc
    for v in pack.variants:
        assert v.prompt in doc
        for ch in v.choices:
            assert f"`{ch.choice_id}`" in doc
        assert r.variants[v.variant_id].correction in doc
    for ln in a.lines:
        assert ln.text in doc
    for q in c.quiz:
        assert q.prompt in doc
    assert "不作史實引用" in doc and "虛構練習" in doc and "review_record" in doc


def test_pm8_seasons_doc_lists_every_choice_and_draft_validates():
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    raw = json.loads(Path("content/packs/jh-science-seasons.json").read_text(encoding="utf-8"))
    pack = Pack.model_validate(raw)
    a = pack.activity("sa-p2-flagpole")
    for ch in a.predict_choices:
        assert f"`{ch.choice_id}`" in doc
    for v in pack.variants:
        for ch in v.choices:
            assert f"`{ch.choice_id}`" in doc, ch.choice_id
    blocks = re.findall(r"```json\n(.*?)```", doc, re.S)
    assert len(blocks) == 1
    draft = json.loads(blocks[0])
    assert draft and all(d["approval"] == "pending" for d in draft)
    d = copy.deepcopy(raw)
    d["concepts"][2]["activities"][0]["diagnoses"] = draft
    loaded = Pack.model_validate(d)                       # 草稿通過全部驗證
    assert loaded.activity("sa-p2-flagpole").diagnoses == []          # pending 視為不存在
    approved = copy.deepcopy(raw)
    approved["concepts"][2]["activities"][0]["diagnoses"] = [{**x, "approval": "approved", "reviewer": "PM"} for x in draft]
    assert Pack.model_validate(approved).activity("sa-p2-flagpole").diagnosis_for("outside").misconception_id == "m2"


def test_i10_seasons_doc_lists_observe_template_lines():
    """I-10、G08 §G.8：審核清單列出 companion 的通用觀察邀請句（不代入重點名稱），以及每個教具活動的核可題幹；
    舊範本「換個條件再觀察…」不再出現。"""
    from backend.game.expedition.apprentice import OBSERVE_TEMPLATE
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    assert OBSERVE_TEMPLATE in doc and "{" not in OBSERVE_TEMPLATE
    assert "換個條件再觀察" not in doc
    pack = load_packs("content/packs")["jh-science-seasons"]
    for c in pack.concepts:
        for a in c.activities:
            assert a.evidence.prompt in doc


def test_g8_seasons_doc_records_pm_decision():
    """G.8：outside 兩個候選都留著、不核可單一診斷；on 不建檔；季節包沒有任何核可對應。"""
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    assert doc.count("PM（G.8）：留作候選，不核可單一診斷") == 2 and "PM（G.8）：不建檔" in doc
    assert "☐ 核可" not in doc and "☐ 同意不建檔" not in doc
    pack = load_packs("content/packs")["jh-science-seasons"]
    a = pack.activity("sa-p2-flagpole")
    assert a.diagnoses == [] and a.diagnosis_for("outside") is None and a.diagnosis_for("on") is None


def test_g08_g4_seasons_doc_lists_monster_closing_templates():
    """G08 §G.4：迷霧追問收尾的兩個句框列入審核清單。"""
    from backend.game.expedition.apprentice import MONSTER_CLOSING_EVIDENCE, MONSTER_CLOSING_PLAIN
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    assert MONSTER_CLOSING_EVIDENCE in doc and MONSTER_CLOSING_PLAIN in doc


def test_g08_w5h_seasons_doc_lists_monster_counterexample_question_frame():
    """G08 W5h：精英怪第 2 則的反例問句框列入 §2.6 核可清單（W6-9：PM 已核可）；§2.6.1 不再說反例句本身就是題幹。"""
    from backend.game.expedition.apprentice import MONSTER_CX_PROMPT
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    s26 = doc[doc.index("## 2.6 "):doc.index("### 2.6.1")]
    assert MONSTER_CX_PROMPT in s26
    row = next(x for x in s26.splitlines() if x.startswith("| 反例問句 |"))
    assert "☑" in row and "8097935350" in row
    s261 = doc[doc.index("### 2.6.1"):doc.index("## 3. 需要 PM 決定")]
    assert "這句就是第 2 則追問的題幹" not in s261 and MONSTER_CX_PROMPT in s261


def test_c_seasons_doc_lists_elite_requirements_per_concept():
    """G08 §C：§2.6.1 說明作者要為真正的精英怪提供什麼，並逐概念列出現況（季節包目前沒有精英怪）。"""
    doc = SEASONS_DOC.read_text(encoding="utf-8")
    sec = doc[doc.index("### 2.6.1"):doc.index("## 3. 需要 PM 決定")]
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert not any(f.elite for c in pack.concepts for f in c.fog)
    for c in pack.concepts:
        row = next(x for x in sec.splitlines() if x.startswith(f"| `{c.concept_id}` |"))
        assert ("是" in row.split("|")[3]) == bool(c.activities)
        assert "否" in row.split("|")[5]
    for word in ("elite: true", "counterexamples", "observation", "approval: approved", "reviewer"):
        assert word in sec
