"""G08 §C、§G.4：精英迷霧怪的第二則追問與收尾句，用 companion 真正的 monster_followup／monster_closing。

一段迷霧恰有一句錯（規則不變），所以第二則只能來自同一迷思已核可診斷的反例句。測試包
content/packs/test/compose-test.json（虛構、預設不載入）有一個已核可活動，帶 m1 的核可診斷。"""
from __future__ import annotations

from backend.game.expedition.apprentice import MONSTER_CX_PROMPT, MONSTER_PROMPT, monster_closing, monster_followup
from backend.packs.loader import load_packs

CID = "lamp"


def pack():
    return load_packs("content/packs/test")["dev-compose-test"]


def test_c_test_pack_has_approved_diagnosis_for_elite_misconception():
    p = pack()
    elite = next(f for f in p.concept(CID).fog if f.elite)
    (wrong,) = [s for s in elite.sentences if s.is_error]            # 一句錯的規則不變
    a = p.activity("lamp-p1-log")
    (dg,) = [d for d in a.diagnoses if d.misconception_id == wrong.misconception]
    assert dg.approval == "approved" and dg.reviewer and dg.observation and dg.counterexamples
    m = next(x for x in p.concept(CID).misconceptions if x.id == wrong.misconception)
    assert dg.counterexamples[0] != MONSTER_PROMPT.format(wrong=m.wrong.rstrip("。！？"))


def test_c_elite_asks_twice_with_different_prompts_and_never_thrice():
    p = pack()
    first = monster_followup(p, concept_id=CID, fog_id="f1")
    second = monster_followup(p, concept_id=CID, fog_id="f1", asked=[first.key["monster_id"]])
    assert first is not None and second is not None
    assert first.prompt != second.prompt and first.key["monster_id"] != second.key["monster_id"]
    assert first.key["misconception_id"] == second.key["misconception_id"] == "m1"
    # G08 W5h：第 2 則是問句，引用核可反例句原文（去句尾標點），不是單純的陳述句
    cx = p.activity("lamp-p1-log").diagnoses[0].counterexamples[0]
    assert second.prompt == MONSTER_CX_PROMPT.format(counterexample=cx.rstrip("。！？"))
    assert second.prompt.endswith("？") and second.prompt != cx
    assert monster_followup(p, concept_id=CID, fog_id="f1",
                            asked=[first.key["monster_id"], second.key["monster_id"]]) is None


def test_c_normal_monster_stops_after_one():
    p = pack()
    first = monster_followup(p, concept_id=CID, fog_id="f2")
    assert first is not None
    assert monster_followup(p, concept_id=CID, fog_id="f2", asked=[first.key["monster_id"]]) is None


def test_g4_closing_names_the_observation():
    p = pack()
    dg = p.activity("lamp-p1-log").diagnoses[0]
    first = monster_followup(p, concept_id=CID, fog_id="f1")
    second = monster_followup(p, concept_id=CID, fog_id="f1", asked=[first.key["monster_id"]])
    for f in (first, second):
        c = monster_closing(p, f)
        assert c["evidence"] == dg.observation
        assert dg.observation.rstrip("。") in c["text"] and c["correct"] in c["text"] and c["source"] in c["text"]
