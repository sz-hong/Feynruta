"""W4 步驟 5：I-14（continue_solo 入口旗標）、I-16（LabView notice，view 不回 current）。

protocol「EAI P1-A（W4）」；docs/plans/w4-rulings.md I-14、I-16。G01 的嚴格模型尚未進 integration 時，
lab-engine 只在 protocol 模型已有該欄位時才帶（橋接，合併後自動生效）；這裡以規格形狀的模型驗證。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from pydantic import Field

import shared.protocol as protocol
from backend.packs.loader import load_packs
from backend.packs.registry import default_registry
from backend.tests.test_lab_kit import Box

ROOT = Path(__file__).resolve().parents[2]


def _harbor():
    return load_packs(str(ROOT / "content" / "packs" / "dev"))["harbor-history"]


class _Notice(protocol._Exact):
    label: str = Field(max_length=40)
    text: str = Field(max_length=200)


class _SpecLabView(protocol._Exact):                     # I-16 規格形狀：{model, cards?, seen?, notice?}
    model: str = Field(pattern=protocol._ID)
    cards: Optional[list[protocol.LabCard]] = Field(default=None, max_length=32)
    seen: Optional[list[str]] = Field(default=None, max_length=32)
    notice: Optional[_Notice] = None


@pytest.fixture
def spec_labview(monkeypatch):
    monkeypatch.setattr(protocol, "LabView", _SpecLabView)


# ---------------------------------------------------------------- I-16

def test_i16_evidence_cards_view_has_no_current():
    """I-16：史料卡 view() 不回 current（目前這張由 controls.page.value_id 表示）；翻過的照舊帶內容。"""
    pack = _harbor()
    item = pack.activities()[0][1].item_id
    lab = default_registry().build(pack, item)
    ids = [c.card_id for c in lab.params.cards]
    op = lab.view("operate", ids[1], frozenset({ids[0]}))
    assert "current" not in op
    assert [c["seen"] for c in op["cards"]] == [True, True, False]


def test_i16_pack_notice_goes_into_lab_view(spec_labview):
    """I-16／PM-3：包的虛構練習標示（practice_notice）進 EXP_LAB.lab.view.notice，並通過規格形狀的 LabView。"""
    pack = _harbor()
    b = Box(("amy",), pack=pack)
    pub = b.interact("amy", "solo_lab")["lab"]
    n = pack.practice_notice
    assert pub["view"]["notice"] == {"label": n.label, "text": n.text}
    assert "current" not in pub["view"]
    protocol.server_message("EXP_LAB", {"lab": pub})


def test_i16_notice_waits_for_the_protocol_model():
    """橋接：protocol 的 LabView 還沒有 notice 欄位時不帶（否則 EXP_LAB 送出驗證失敗）；日影不受影響。"""
    if "notice" in protocol.LabView.model_fields:
        pytest.skip("G01 的 LabView 已有 notice")
    b = Box(("amy",), pack=_harbor())
    pub = b.interact("amy", "solo_lab")["lab"]
    assert "notice" not in pub["view"]
    protocol.server_message("EXP_LAB", {"lab": pub})


# ---------------------------------------------------------------- I-14

def _group(solo=True):
    b = Box(("amy", "ben"))
    b.g.flags["lab_continue_solo"] = solo
    b.interact("amy", "group_lab")
    lab = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab)
    b.lab("amy", "start")
    return b, lab


def test_i14_can_continue_solo_true_only_when_locked_in_the_original_group():
    """I-14：旗標開、本人已 locked、仍在原組、尚未進私人副本 → private.can_continue_solo = true；
    未鎖定的人 false；進了私人副本後 false。只在本人的 private。"""
    b, lab = _group()
    assert b.private("amy")["can_continue_solo"] is False             # predicting
    r = b.lab("amy", "predict", choice_id="inside", level=1)
    assert r["private"]["can_continue_solo"] is True
    assert b.private("amy")["can_continue_solo"] is True
    assert b.private("ben")["can_continue_solo"] is False
    r = b.lab("amy", "continue_solo")
    assert r["private"]["can_continue_solo"] is False
    assert b.private("amy")["can_continue_solo"] is False


def test_i14_flag_off_keeps_the_p0_private_shape():
    """PM-2：lab_continue_solo 關閉時 private 不出現 can_continue_solo。"""
    b, lab = _group(solo=False)
    b.lab("amy", "predict", choice_id="inside", level=1)
    assert "can_continue_solo" not in b.private("amy")


def test_i14_solo_lab_is_never_offered():
    """個人實驗（不是原組）不提供 continue_solo。"""
    b = Box(("amy",))
    b.g.flags["lab_continue_solo"] = True
    b.interact("amy", "solo_lab")
    r = b.lab("amy", "predict", choice_id="inside", level=1)
    assert r["private"]["can_continue_solo"] is False


# ---------------------------------------------------------------- I-13

class _SpecGuideLine(protocol._Exact):                 # I-13 規格形狀：line 加 cite: str | null
    intent_id: str = Field(pattern=protocol._ID)
    template_id: str = Field(pattern=protocol._ID)
    text: str = Field(max_length=200)
    source: protocol.Literal["template", "ai"]
    cite: Optional[str] = Field(default=None, max_length=120)


class _SpecGuideMsg(protocol._Exact):
    turn_id: int = Field(ge=0)
    mode: protocol.Literal["follow", "hidden", "muted"]
    memory: list[protocol.GuideMemory] = Field(max_length=16)
    line: Optional[_SpecGuideLine]


@pytest.fixture
def spec_guide(monkeypatch):
    monkeypatch.setattr(protocol, "GuideLine", _SpecGuideLine)
    monkeypatch.setattr(protocol, "ExpGuideMsg", _SpecGuideMsg)


def _ready(b, user="amy"):
    """學徒在本題重點可示範（H-1：本人獨立完成過）。"""
    from backend.tests.test_lab_kit import EV_OK
    b.interact(user, "solo_lab")
    b.lab(user, "predict", choice_id="inside", level=2)
    b.noon(user)
    b.lab(user, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)


def test_i13_exploration_demo_goes_in_exp_guide_line_with_intent_demo_and_cite(spec_guide):
    """I-13／H-8：探索中同概念文字遭遇判定後，可示範的學徒主動示範：EXP_GUIDE.line（intent_id demo、cite＝出處），
    只送本人；寫 answer_seen {answer_kind apprentice_demo}，涵蓋該題 item_id。"""
    from backend.game.expedition.questions import make_question
    b = Box(("amy", "ben"))
    _ready(b)
    b.leave("amy")
    p = b.p("amy")
    concept = b.g.pack.concept(b.g._item_fields(b.item)["concept_id"])
    enc = next(e for e in sorted(b.g.world.encounters.values(), key=lambda e: e.encounter_id)
               if e.concept_id == concept.concept_id and e.kind == "monster")
    q, key = make_question(b.g.pack, "quiz", concept.concept_id, {}, 0, b.g.rng)
    cur = {"encounter_id": enc.encounter_id, "kind": enc.kind, "qtype": "quiz", "level": 1, "key": key,
           "question": q, "public": {"question": q}}
    p.current = cur
    b.clear_sent()
    res, outs = b.g._apply(p, cur, "ok", {})
    b.deliver(outs)
    g = b.got("amy", "EXP_GUIDE")
    assert len(g) == 1
    line = g[0]["payload"]["line"]
    assert line["intent_id"] == "demo" and line["template_id"] == "apprentice_demo" and line["text"]
    assert line["cite"] is not None and line["source"] == "template"
    assert not b.got("ben", "EXP_GUIDE")
    seen = [e for e in p.events_mem if e["verb"] == "answer_seen"]
    assert [(e["answer_kind"], e["covers_item_ids"]) for e in seen] == [("apprentice_demo", [key["item_id"]])]


def test_i13_no_demo_before_the_apprentice_can_demo(spec_guide):
    """學徒還沒學會（new）→ 不示範，不送 EXP_GUIDE、不寫 answer_seen。"""
    from backend.game.expedition.questions import make_question
    b = Box(("amy",))
    p = b.p("amy")
    concept = b.g.pack.concept(b.g._item_fields(b.item)["concept_id"])
    enc = next(e for e in sorted(b.g.world.encounters.values(), key=lambda e: e.encounter_id)
               if e.concept_id == concept.concept_id and e.kind == "monster")
    q, key = make_question(b.g.pack, "quiz", concept.concept_id, {}, 0, b.g.rng)
    cur = {"encounter_id": enc.encounter_id, "kind": enc.kind, "qtype": "quiz", "level": 1, "key": key,
           "question": q, "public": {"question": q}}
    p.current = cur
    b.clear_sent()
    res, outs = b.g._apply(p, cur, "ok", {})
    b.deliver(outs)
    assert not b.got("amy", "EXP_GUIDE")
    assert not [e for e in p.events_mem if e["verb"] == "answer_seen"]


def test_i13_help_demo_after_done_carries_cite(spec_guide):
    """H-7：已完成後求助的免費示範也走 line（intent demo），帶 cite；RESULT 通過規格形狀的 EXP_GUIDE。"""
    b = Box(("amy",))
    _ready(b)
    from shared.protocol import ExpGuidePayload
    reply, _ = b.g.handle("amy", "EXP_GUIDE", ExpGuidePayload(action="help"))
    line = reply["guide"]["line"]
    assert line["intent_id"] == "demo" and line["cite"] is not None
    protocol.server_message("EXP_GUIDE", reply["guide"])
