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
