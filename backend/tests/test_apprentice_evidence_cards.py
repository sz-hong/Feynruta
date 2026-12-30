"""W4-E2E-1：學徒追問與回港檢查在 `evidence_cards` 活動上不得假設 `evidence.cards`（SPEC-EXP-AI §3.1、W5-4）。

史料卡片活動的證據只有 `evidence.card_ids`，卡片本身在 `parameters.cards`；判準用 `order`，不是 `sequence`。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.game.expedition import apprentice as ap
from backend.packs.loader import load_packs

ROOT = Path(__file__).resolve().parents[2]
HH = "harbor-chronology"


@pytest.fixture(scope="module")
def harbor():
    return load_packs(str(ROOT / "content" / "packs" / "dev"))["harbor-history"]


def _ready(pack):
    eai: dict = {}
    ap.on_settled(eai, pack, ap.Fact(kind="talk_answered", concept_id=HH, point_id="p1", event_id="e1",
                                     verdict="ok"))
    return eai


def _titles(pack):
    act = pack.activity_for(HH, "p1")
    return {c.card_id: c.title for c in act.parameters.cards}


@pytest.mark.parametrize("ctx", [
    dict(verdict="ok", path="lab", lab_stage="done"),
    dict(verdict="partial", path="lab", lab_stage="done", sequence_partial=True),
    dict(verdict="wrong", path="lab", lab_stage="done", misconception_candidates=()),
    dict(verdict="ok", path="talk"),
])
def test_w4_e2e_1_followup_on_evidence_cards_activity(harbor, ctx):
    """W4-E2E-1：史料卡片活動的追問候選不丟 AttributeError。"""
    f = ap.followup_candidate({}, harbor, ap.FollowupCtx(concept_id=HH, point_id="p1", **ctx))
    assert f is not None


def test_w4_e2e_1_choice_followup_resolves_card_ids(harbor):
    """W4-E2E-1：點選式補因果的選項由 `evidence.card_ids` 對到 `parameters.cards`，正解為判準 `order` 第一張。"""
    f = ap.followup_candidate({}, harbor, ap.FollowupCtx(concept_id=HH, point_id="p1", verdict="partial",
                                                         path="lab", lab_stage="done", sequence_partial=True))
    titles = _titles(harbor)
    assert f.modality == "choice" and f.intent == "causal_link"
    assert [ch["choice_id"] for ch in f.choices] == ["log_a", "log_b", "drawing_c"]
    assert all(ch["text"] == titles[ch["choice_id"]] for ch in f.choices)
    assert f.answer_choice == "log_a" and ap.grade_choice(f, "log_a") == "ok"
    assert ap.grade_choice(f, "drawing_c") == "wrong"


def test_w4_e2e_1_teach_check_on_evidence_cards_activity(harbor):
    """W4-E2E-1／W5-4：回港檢查同樣用 card_ids 與 order；指出缺少的證據可完成。"""
    tc = ap.teach_check_start(_ready(harbor), harbor, concept_id=HH)
    assert tc is not None
    v = tc.public()
    titles = _titles(harbor)
    assert v["scene"]["variant_id"] == "hh-p1-other-port"
    assert v["shown"] == [{"card_id": "log_b", "text": titles["log_b"]}]
    assert [c["card_id"] for c in v["evidence_choices"]] == ["log_a", "log_b", "drawing_c"]
    r = ap.teach_check_act(harbor, tc.state, "missing_evidence", choice_id="log_a").public()["result"]
    assert r["verdict"] == "ok" and r["missing"] == {"card_id": "log_a", "text": titles["log_a"]}
    assert r["correction"] and r["source"]
