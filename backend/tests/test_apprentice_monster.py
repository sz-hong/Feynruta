"""G08 §C、§G.4：迷霧怪證據追問的內容（companion）；§G.8：通用觀察邀請句（SPEC-EXP-AI §3.1、§3.3）。

純規則：只用 origin pack、已審核、有出處的段落；一般 ≤ 1、精英 ≤ 2，第 2 則與第 1 則不同；
收尾一句話指出推翻錯句的證據（只來自已核可診斷），沒有證據時只說正解與出處。不給加成、不新增診斷。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from backend.game.expedition import apprentice as ap
from backend.packs.schema import Pack

ROOT = Path(__file__).resolve().parents[2]
RAW = json.loads((ROOT / "content" / "packs" / "jh-science-seasons.json").read_text(encoding="utf-8"))
SA = "solar-altitude"
OBS = "正午時同一根旗桿的影子尖端縮進晨線裡，比早晨短。"
CEX = "同一根旗桿早上和正午各量一次，正午那次的影子比較短。"
DIAG = {"choice_id": "outside", "observation": OBS, "misconception_id": "m2", "apprentice_lines": [],
        "counterexamples": [CEX], "source": "課本 第 2 章"}


def pack(elite=(), diag=None, fog_source=None, drop_mis_source=False):
    d = copy.deepcopy(RAW)
    for c in d["concepts"]:
        for f in c["fog"]:
            if (c["concept_id"], f["fog_id"]) in elite:
                f["elite"] = True
            if fog_source is not None:
                f["source"] = fog_source
        if drop_mis_source:
            for m in c["misconceptions"]:
                m["source"] = ""
    if diag is not None:
        d["concepts"][2]["activities"][0]["diagnoses"] = [diag]
    return Pack.model_validate(d)


APPROVED = {**DIAG, "approval": "approved", "reviewer": "PM"}


def mis(p, concept, mid):
    return next(m for m in p.concept(concept).misconceptions if m.id == mid)


# ---------------------------------------------------------------------- 追問

def test_g08_c_normal_monster_one_followup_shape():
    """一般怪 1 則：asker monster、counterexample、不給加成；可點選（正解＋同概念其他錯誤說法）或文字。"""
    p = pack()
    f = ap.monster_followup(p, concept_id=SA, fog_id="f1")
    m1, m2 = mis(p, SA, "m1"), mis(p, SA, "m2")
    assert f.asker == "monster" and f.intent == "counterexample" and f.bonus_eligible is False
    assert f.prompt == f"可是，{m1.wrong.rstrip('。！？')}……不是嗎？"
    assert f.modality == "choice" and f.allow_text is True
    texts = {ch["choice_id"]: ch["text"] for ch in f.choices}
    assert set(texts.values()) == {m1.correct, m2.wrong}
    assert texts[f.answer_choice] == m1.correct
    assert ap.grade_choice(f, f.answer_choice) == "ok"
    assert f.key["correction"] == m1.correct and f.key["source"] == m1.source
    pub = f.public()
    assert pub["allow_text"] is True and pub["asker"] == "monster"
    assert "answer" not in json.dumps(pub, ensure_ascii=False)                  # 公開部分不帶正解
    assert ap.monster_followup(p, concept_id=SA, fog_id="f1", asked=(f.key["monster_id"],)) is None


def test_g08_c_elite_second_differs_by_misconception():
    """精英 2 則：段落有兩個錯句 → 第 2 則換另一個迷思；第 3 則沒有。"""
    p = pack(elite={(SA, "e2")})
    f1 = ap.monster_followup(p, concept_id=SA, fog_id="e2")
    f2 = ap.monster_followup(p, concept_id=SA, fog_id="e2", asked=(f1.key["monster_id"],))
    assert f2 is not None and f2.key["misconception_id"] != f1.key["misconception_id"]
    assert f2.prompt != f1.prompt
    assert ap.monster_followup(p, concept_id=SA, fog_id="e2",
                               asked=(f1.key["monster_id"], f2.key["monster_id"])) is None


def test_g08_c_elite_single_error_uses_approved_counterexample_or_stops():
    """精英但只有一個錯句：有已核可反例句才出第 2 則（題幹為反例句套固定問句框，G08 W5h）；沒有或未核可就不出，不重複。"""
    for p in (pack(elite={(SA, "f2")}), pack(elite={(SA, "f2")}, diag={**DIAG, "approval": "pending"})):
        f1 = ap.monster_followup(p, concept_id=SA, fog_id="f2")
        assert ap.monster_followup(p, concept_id=SA, fog_id="f2", asked=(f1.key["monster_id"],)) is None
    p = pack(elite={(SA, "f2")}, diag=APPROVED)
    g1 = ap.monster_followup(p, concept_id=SA, fog_id="f2")
    g2 = ap.monster_followup(p, concept_id=SA, fog_id="f2", asked=(g1.key["monster_id"],))
    assert g2 is not None and g2.prompt == ap.MONSTER_CX_PROMPT.format(counterexample=CEX.rstrip("。"))
    assert g2.key["misconception_id"] == g1.key["misconception_id"] == "m2" and g2.prompt != g1.prompt


def test_g08_c_normal_monster_never_gets_a_second():
    p = pack(diag=APPROVED)
    f1 = ap.monster_followup(p, concept_id=SA, fog_id="e2")
    assert ap.monster_followup(p, concept_id=SA, fog_id="e2", asked=(f1.key["monster_id"],)) is None


def test_g08_c_only_reviewed_pack_passages_with_source():
    """origin ai、未審核、沒有出處、沒有錯句 → 不追問。出處先取段落、再取迷思。"""
    p = pack()
    next(f for f in p.concept(SA).fog if f.fog_id == "f1").origin = "ai"
    assert ap.monster_followup(p, concept_id=SA, fog_id="f1") is None
    p = pack()
    next(f for f in p.concept(SA).fog if f.fog_id == "f1").review = "pending"
    assert ap.monster_followup(p, concept_id=SA, fog_id="f1") is None
    assert ap.monster_followup(pack(drop_mis_source=True), concept_id=SA, fog_id="f1") is None
    f = ap.monster_followup(pack(drop_mis_source=True, fog_source="課本 第 2 章 p.30"), concept_id=SA, fog_id="f1")
    assert f is not None and f.key["source"] == "課本 第 2 章 p.30"
    assert ap.monster_followup(pack(), concept_id=SA, fog_id="e1") is None          # 沒有錯句
    assert ap.monster_followup(pack(), concept_id=SA, fog_id="nope") is None


# ---------------------------------------------------------------------- 收尾

def test_g08_g4_closing_names_evidence_only_from_approved_diagnosis():
    """有已核可診斷的觀察 → 一句話指出證據；沒有（含未核可）→ 只說正解與出處，不編造。"""
    p = pack(diag=APPROVED)
    f = ap.monster_followup(p, concept_id=SA, fog_id="f2")                       # m2
    m2 = mis(p, SA, "m2")
    c = ap.monster_closing(p, f)
    assert c["evidence"] == OBS and c["correct"] == m2.correct and c["source"] == m2.source
    assert c["wrong"] == m2.wrong
    assert c["text"] == ap.MONSTER_CLOSING_EVIDENCE.format(
        evidence=OBS.rstrip("。"), wrong=m2.wrong, correct=m2.correct, source=m2.source)
    for q in (pack(), pack(diag={**DIAG, "approval": "pending"})):
        g = ap.monster_followup(q, concept_id=SA, fog_id="f2")
        c = ap.monster_closing(q, g)
        assert c["evidence"] is None
        assert c["text"] == ap.MONSTER_CLOSING_PLAIN.format(correct=m2.correct, source=m2.source)
        assert m2.why not in c["text"]                                           # why 不當作證據


def test_g08_c_close_event_and_no_reward_no_save_change():
    """關閉照原追問規則：followup_offered asker monster；選擇題不動 text_skips；不給加成。"""
    p = pack()
    f = ap.monster_followup(p, concept_id=SA, fog_id="f1")
    eai: dict = {}
    for outcome in ("answered", "skipped", "left"):
        ev = ap.close_followup(eai, f, outcome)
        assert ev.verb == "followup_offered"
        assert ev.fields["asker"] == "monster" and ev.fields["followup_kind"] == "counterexample"
        assert ev.fields["followup_outcome"] == outcome
    assert eai == {}
    assert ap.bonus_for(f, "ok", "npc", set()) == 0


def test_g08_c_deterministic_and_no_ai():
    a = ap.monster_followup(pack(), concept_id=SA, fog_id="f1")
    b = ap.monster_followup(pack(), concept_id=SA, fog_id="f1")
    assert a == b


def test_g08_c_close_event_passes_validate_event():
    """G03 已支援（SPEC-EVENT followup_offered：asker monster、point_id 為空字串、concept_id 必填）。"""
    from backend.learning.events import make_event_id, validate_event
    f = ap.monster_followup(pack(), concept_id=SA, fog_id="f1")
    ev = ap.close_followup({}, f, "answered")
    visit = "v_" + "0" * 32
    validate_event({"schema_version": 1, "username": "amy", "session_id": 1, "visit_id": visit,
                    "event_id": make_event_id(ev.verb, visit_id=visit, seq=1), "occurred_at": "2026-12-23T00:00:00.000Z",
                    "t_ms": 1, "pack_id": "jh-science-seasons", "pack_revision": "r1", "encounter_id": "z1-monster-0",
                    "verb": ev.verb, **ev.fields})


# ---------------------------------------------------------------------- §G.8 觀察邀請

def test_g08_g8_generic_observation_invitation():
    """沒有教具：通用句；有教具：核可證據題幹；逐重點覆寫優先（保留接口）。"""
    assert ap.OBSERVE_TEMPLATE == "你想用哪一筆觀察來檢查剛才的想法？"
    p = pack()
    ctx = dict(verdict="wrong", misconception_candidates=())
    f = ap.followup_candidate({}, p, ap.FollowupCtx(concept_id=SA, point_id="p1", **ctx))
    assert f.intent == "observe" and f.prompt == ap.OBSERVE_TEMPLATE
    g = ap.followup_candidate({}, p, ap.FollowupCtx(concept_id=SA, point_id="p2", **ctx))
    assert g.prompt == p.activity_for(SA, "p2").evidence.prompt
    h = ap.followup_candidate({}, p, ap.FollowupCtx(concept_id=SA, point_id="p2", **ctx),
                              observe_override=lambda concept_id, point_id: "看看正午的影子。")
    assert h.prompt == "看看正午的影子。"
    k = ap.followup_candidate({}, p, ap.FollowupCtx(concept_id=SA, point_id="p1", **ctx),
                              observe_override=lambda concept_id, point_id: None)
    assert k.prompt == ap.OBSERVE_TEMPLATE


def test_g08_c_public_passes_followup_view():
    from shared.protocol import FollowupView
    FollowupView.model_validate(ap.monster_followup(pack(), concept_id=SA, fog_id="f1").public())


def test_g08_w5h_elite_second_prompt_is_a_question_that_quotes_the_counterexample():
    """G08 W5h：第 2 則題幹不能只是陳述句，要把反例句（原文、去句尾標點）放進固定問句框，請玩家解釋；
    monster_id 維持 `{fog}:{mis}:cx{i}.{j}`；80 字的最長反例套框後仍在追問題幹上限內。"""
    from shared.protocol import FollowupView
    limit = FollowupView.model_fields["prompt"].metadata
    max_len = next(m.max_length for m in limit if getattr(m, "max_length", None))
    assert ap.MONSTER_CX_PROMPT.endswith("？") and "{counterexample}" in ap.MONSTER_CX_PROMPT
    p = pack(elite={(SA, "f2")}, diag=APPROVED)
    g1 = ap.monster_followup(p, concept_id=SA, fog_id="f2")
    g2 = ap.monster_followup(p, concept_id=SA, fog_id="f2", asked=(g1.key["monster_id"],))
    assert g2.prompt.endswith("？") and CEX.rstrip("。") in g2.prompt and not g2.prompt.startswith(CEX)
    assert "。」" not in g2.prompt
    assert g2.key["monster_id"] == "f2:m2:cx0.0"
    long_cx = "影" * 79 + "。"
    q = ap.monster_followup(pack(elite={(SA, "f2")}, diag={**APPROVED, "counterexamples": [long_cx]}),
                            concept_id=SA, fog_id="f2", asked=(g1.key["monster_id"],))
    assert q.prompt == ap.MONSTER_CX_PROMPT.format(counterexample="影" * 79) and len(q.prompt) <= max_len
    assert ap.MONSTER_PROMPT == "可是，{wrong}……不是嗎？"          # 村民／第 1 則句框不變
