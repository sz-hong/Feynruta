"""W4 第一批：既有缺陷修正（w4-rulings X-2、X-3、X-4）。

- X-2（SPEC-JOURNEY §1「探針優先於可選追問，提供探針時該次不再插入學徒反問或揭答提示」）：
  文字入口答對且提供探針時，不再同時開村民反問。
- X-3：非實驗遭遇用提示卷、題目沒有 `hint` 時，回固定的通用提示句，不截取正解（`correction`）。
- X-4 見 test_lab_ext04c.py。"""
from __future__ import annotations

from backend.game.expedition.game import HINT_FALLBACK
from backend.tests.test_lab_kit import Box
from shared.protocol import ExpAnswerPayload, ExpInteractPayload, ExpUseItemPayload


def _text(b, user, ok: bool, level=2):
    b.near(user)
    b.interact(user, None)
    cur = b.p(user).current
    text = cur["key"]["answer_card"]["content"] if ok else "我不知道"
    reply, outs = b.g.handle(user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=b.enc_id, answer=text, level=level))
    b.deliver(outs)
    return reply["result"]


# ---------------------------------------------------------------- X-2


def test_x2_journey_1_text_route_probe_takes_priority_over_villager_followup():
    """X-2、SPEC-JOURNEY §1：文字入口答對 → 提供探針；同一次結果不帶村民反問（talk），本人也沒有進行中的反問。"""
    b = Box(("amy",))
    r = _text(b, "amy", ok=True)
    assert r["probe_available"] is True
    assert r.get("talk") is None
    assert b.p("amy").talk is None


def test_x2_regression_text_route_without_probe_keeps_the_villager_followup():
    """回歸：探針已提供過（不再提供）時，答對照舊接村民反問。"""
    b = Box(("amy",))
    b.p("amy").eai["probes_seen"] = ["sa-p2-probe-mast"]                    # 探針終身一次：已提供過
    r = _text(b, "amy", ok=True)
    assert r["probe_available"] is False
    assert r["talk"]["stage"] == "followup" and b.p("amy").talk is not None


# ---------------------------------------------------------------- X-3


def _plain_encounter(b, kind="flower"):
    enc = next(e for e in b.g.world.encounters.values() if e.kind == kind and e.encounter_id not in b.g.world.activities
               and e.zone == 0)
    p = b.p("amy")
    p.x, p.z = enc.x, enc.z + 1
    reply, outs = b.g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=enc.encounter_id))
    b.deliver(outs)
    return enc


def test_x3_hint_scroll_without_hint_returns_the_generic_line_not_the_correction():
    """X-3：題目沒有 hint 時，提示卷回固定通用句，不含正解的任何前綴。"""
    b = Box(("amy",))
    _plain_encounter(b)
    cur = b.p("amy").current
    cur["key"].pop("hint", None)
    corr = cur["key"].get("correction") or ""
    assert corr
    b.p("amy").items["hint"] = 1
    data, _ = b.g.handle("amy", "EXP_USE_ITEM", ExpUseItemPayload(item="hint"))
    assert data["hint"] == HINT_FALLBACK
    assert corr[:4] not in data["hint"]


def test_x3_regression_hint_scroll_with_hint_is_unchanged():
    """回歸：題目有 hint 時照舊回 hint。"""
    b = Box(("amy",))
    _plain_encounter(b)
    cur = b.p("amy").current
    cur["key"]["hint"] = "先看條件"
    b.p("amy").items["hint"] = 1
    data, _ = b.g.handle("amy", "EXP_USE_ITEM", ExpUseItemPayload(item="hint"))
    assert data["hint"] == "先看條件"


def test_pm6_observer_exposure_is_recorded_and_redo_is_not_an_unseen_first_answer():
    """PM-6（SPEC-EXP-AI §3.1）：觀摩者不推進、不結算，但記錄已看過的揭曉（revealed_as observing、seen_solution）；
    之後重做同題，首答帶 reveal 協助，不算未見首答。"""
    from backend.tests.test_lab_kit import Box
    b = Box(("amy", "ben"))
    b.interact("amy", "group_lab")
    lab = b.lab_id("amy")
    b.lab("ben", "join", lab_id=lab)
    b.lab("amy", "start")
    b.lab("amy", "predict", choice_id="inside", level=1)
    b.lab("ben", "observe")
    b.noon("amy")
    assert [e["revealed_as"] for e in b.events("revealed") if e["username"] == "ben"] == ["observing"]
    assert "seen_solution" in b.rec("ben")["assist"] and not [e for e in b.events("predicted") if e["username"] == "ben"]
    b.leave("ben")
    b.interact("ben", "solo_lab")
    b.lab("ben", "predict", choice_id="inside", level=1)
    b.noon("ben")
    (pred,) = [e for e in b.events("predicted") if e["username"] == "ben"]
    assert "reveal" in pred["assistance"]
