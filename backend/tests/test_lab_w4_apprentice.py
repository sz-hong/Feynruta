"""W4 步驟 4：學徒掛鉤（companion apprentice.py H-1、H-4）與 PM-8 的 predict_diagnosis 接線、ask_slot（X-1）。"""
from __future__ import annotations

from backend.game.expedition import apprentice
from backend.tests.test_lab_kit import EV_OK, Box


def _state(b, user):
    f = b.g._item_fields(b.item)
    return apprentice.state_of(apprentice.load(b.p(user).eai, b.g.pack), f["concept_id"], f["point_id"])


def _solo_done(b, user, choice="inside"):
    b.interact(user, "solo_lab")
    b.lab(user, "predict", choice_id=choice, level=2)
    b.noon(user)
    return b.lab(user, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)


def test_h1_independent_completion_teaches_the_apprentice_and_writes_taught():
    """H-1：本人預測 ok（→ practicing）、無協助完成（→ ready）；每次轉移一筆 taught（只本人、只前進）。"""
    b = Box(("amy",))
    _solo_done(b, "amy")
    assert _state(b, "amy") == apprentice.READY
    taught = [(e["state_from"], e["state_to"]) for e in b.events("taught")]
    assert taught == [("unlearned", "practicing"), ("practicing", "can_demo")]


def test_pm6_observer_does_not_advance_the_apprentice():
    """PM-6：觀摩揭曉不推進學徒（仍 new），沒有 taught。"""
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    lab = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab)
    b.lab("amy", "start")
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.lab("ben", "observe")
    b.noon("amy")
    assert _state(b, "ben") == apprentice.NEW
    assert not [e for e in b.events("taught") if e["username"] == "ben"]


def test_pm8_wrong_prediction_without_a_unique_diagnosis_gets_an_observe_followup():
    """PM-8、H-4、X-1：done 時沒有探針可給 → 學徒追問；首答錯而 predict_diagnosis 沒有唯一錯因 → 只描述觀察
    （observe），追問只在本人的 result；離開時寫 followup_offered（outcome left）。"""
    b = Box(("amy",))
    b.p("amy").eai["probes_seen"] = ["sa-p2-probe-mast"]             # 探針已用過：ask_slot 輪到學徒
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="outside", level=2)
    b.noon("amy")
    r = b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    vid = r["result"]["variant"]["item_id"]
    from backend.tests.flow_harness import VARIANT_OK
    r = b.lab("amy", "transfer", item_id=vid, choice_ids=VARIANT_OK[vid])
    assert b.g._model(b.item).predict_diagnosis("outside") is None
    fu = r["result"]["followup"]
    assert fu["intent"] == "observe" and "correction" not in fu
    assert not b.events("followup_offered")                         # 結果在關閉時才知道（H-6）
    b.leave("amy")
    assert [(e["followup_kind"], e["followup_outcome"]) for e in b.events("followup_offered")] == [
        (apprentice.EVENT_FOLLOWUP_KIND["observe"], "left")]


def test_x1_probe_takes_the_slot_before_the_apprentice():
    """X-1：done 時有探針 → 只給探針，沒有學徒追問。"""
    b = Box(("amy",))
    r = _solo_done(b, "amy")
    assert r["private"]["probe"] and "followup" not in r["result"]
    assert not b.events("followup_offered")
