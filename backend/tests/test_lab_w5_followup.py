"""W4 步驟 5：I-12 追問作答（學徒與村民共用 EXP_TALK stage=followup；protocol「EAI P1-A」追問段）。

- EXP_STATE.talk.followup = Followup.public()（不含答案卡、正解、更正、迷思 ID）。
- C→S EXP_TALK：modality choice 用 choice_id（與 text 擇一；都缺／都給／不在選項 → INVALID_MESSAGE），
  apprentice.grade_choice 判定；skip 照舊。
- talk_result 在略過、離開或答錯時帶 correction: {correction, source}；只送本人。
- 操作路徑（實驗 done 後的學徒追問卡）走同一個 talk.followup；關閉時寫一筆 followup_offered。
G01 的 ExpTalkPayload.choice_id 尚未進 integration：這裡以同欄位名的輕量 payload 呼叫 handle。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from backend.game.expedition import apprentice
from backend.game.plan import LabPlan
from backend.tests.flow_harness import VARIANT_OK
from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode

SECRET_KEYS = ("answer_card", "answer_choice", "correction", "misconception", "wrongs")


def _talk(b, user, enc_id, stage="followup", text=None, skip=False, choice_id=None):
    pl = SimpleNamespace(encounter_id=enc_id, stage=stage, text=text, skip=skip, choice_id=choice_id)
    res = b.g.handle(user, "EXP_TALK", pl)
    if isinstance(res, LabPlan):
        return b.run(res)
    reply, outs = res
    b.deliver(outs)
    return reply


def _last_state_talk(b, user):
    return b.got(user, "EXP_STATE")[-1]["payload"]["talk"]


# ---------------------------------------------------------------- 村民（文字）

def _villager(b):
    enc = next(e for e in sorted(b.g.world.encounters.values(), key=lambda e: e.encounter_id)
               if e.kind == "villager" and e.encounter_id not in b.g.world.activities)
    return enc


def _villager_followup(b, user="amy"):
    enc = _villager(b)
    c = b.g.pack.concept(enc.concept_id)
    from backend.game.expedition.questions import make_question
    _, key = make_question(b.g.pack, "talk", c.concept_id, {"point_id": c.points[0].point_id}, 0, b.g.rng)
    b.g._talk_start(b.p(user), enc, key, "我的說法", retell=False)
    b.deliver([b.g._state_msg(b.p(user))])
    return enc


def test_i12_villager_followup_public_goes_in_exp_state_talk_followup():
    """I-12：村民反問也是 Followup：EXP_STATE.talk.followup = public（asker villager、modality text、原題可領加成），
    不含答案卡、更正、錯誤說法。"""
    b = Box(("amy",))
    enc = _villager_followup(b)
    talk = _last_state_talk(b, "amy")
    fu = talk["followup"]
    assert (fu["asker"], fu["modality"], fu["intent"], fu["bonus_eligible"]) == ("villager", "text", "original", True)
    assert fu["prompt"] == talk["question"] and fu["point_name"]
    blob = json.dumps(talk, ensure_ascii=False)
    for k in SECRET_KEYS:
        assert f'"{k}"' not in blob, k


def test_i12_villager_followup_skip_carries_the_correction_and_writes_skipped():
    """SPEC-EXP-AI §3.1：略過也呈現更正與出處：talk_result.correction = {correction, source}；
    寫 followup_offered（asker villager、outcome skipped），學徒的文字略過計數 +1（H-6）。"""
    b = Box(("amy",))
    enc = _villager_followup(b)
    r = _talk(b, "amy", enc.encounter_id, skip=True)
    tr = r["talk_result"]
    assert tr["stage"] == "followup" and tr["skipped"] is True
    assert set(tr["correction"]) == {"correction", "source"} and tr["correction"]["correction"]
    assert b.p("amy").talk is None
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "followup_offered"]
    assert [(e["asker"], e["followup_outcome"]) for e in ev] == [("villager", "skipped")]
    assert apprentice.load(b.p("amy").eai, b.g.pack).text_skips == 1


def test_i12_villager_followup_wrong_answer_carries_the_correction_object():
    """答錯：talk_result.correction = {correction, source}；答對：不帶更正物件。outcome answered。"""
    b = Box(("amy",))
    enc = _villager_followup(b)
    r = _talk(b, "amy", enc.encounter_id, text="完全無關的句子")
    tr = r["talk_result"]
    assert tr["verdict"] == "wrong" and set(tr["correction"]) == {"correction", "source"}
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "followup_offered"]
    assert [e["followup_outcome"] for e in ev] == ["answered"]


def test_i12_text_followup_rejects_choice_id():
    """文字追問帶 choice_id → INVALID_MESSAGE（兩者擇一）。"""
    b = Box(("amy",))
    enc = _villager_followup(b)
    e = b.err(_talk, b, "amy", enc.encounter_id, choice_id="x")
    assert e.code == ErrorCode.INVALID_MESSAGE


def test_i12_leaving_with_an_open_villager_followup_returns_the_correction():
    """離開：RESULT 帶 talk_result（outcome left、correction）；寫 followup_offered left（不算略過）。"""
    b = Box(("amy",))
    enc = _villager_followup(b)
    r = b.leave("amy")
    assert r["talk_result"]["left"] is True and set(r["talk_result"]["correction"]) == {"correction", "source"}
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "followup_offered"]
    assert [e["followup_outcome"] for e in ev] == ["left"]
    assert apprentice.load(b.p("amy").eai, b.g.pack).text_skips == 0


# ---------------------------------------------------------------- 操作路徑（學徒追問卡）

def _lab_choice_followup(b, user="amy"):
    eai = b.p(user).eai
    c = apprentice.load(eai, b.g.pack)
    c.text_skips = 2                                       # 連續兩次略過文字追問 → 改點選式（H-6）
    apprentice.store(eai, c)
    eai["probes_seen"] = ["sa-p2-probe-mast"]
    b.interact(user, "solo_lab")
    b.lab(user, "predict", choice_id="outside", level=2)
    b.noon(user)
    r = b.lab(user, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    vid = r["result"]["variant"]["item_id"]
    return b.lab(user, "transfer", item_id=vid, choice_ids=VARIANT_OK[vid])


def test_i12_lab_followup_card_goes_through_talk_followup_and_choice_id_is_graded():
    """I-12：實驗 done 後的學徒追問卡進 EXP_STATE.talk.followup（modality choice、choices）；EXP_TALK choice_id
    以 grade_choice 判定；答對 → outcome answered，之後離開不再寫第二筆。"""
    b = Box(("amy",))
    r = _lab_choice_followup(b)
    assert r["result"]["followup"]["modality"] == "choice"
    talk = _last_state_talk(b, "amy")
    fu = talk["followup"]
    assert fu["asker"] == "apprentice" and fu["modality"] == "choice" and fu["choices"]
    assert talk["encounter_id"] == b.enc_id and talk["stage"] == "followup"
    blob = json.dumps(talk, ensure_ascii=False)
    for k in SECRET_KEYS:
        assert f'"{k}"' not in blob, k
    d = b.rec("amy")["followup"]
    ok = d["answer_choice"]
    for bad in (dict(choice_id=None, text=None), dict(choice_id=ok, text="x"), dict(choice_id="nope")):
        assert b.err(_talk, b, "amy", b.enc_id, **bad).code == ErrorCode.INVALID_MESSAGE, bad
    res = _talk(b, "amy", b.enc_id, choice_id=ok)
    tr = res["talk_result"]
    assert tr["verdict"] == "ok" and tr.get("correction") is None
    assert b.p("amy").talk is None and "followup" not in b.rec("amy")
    b.leave("amy")
    ev = b.events("followup_offered")
    assert [(e["asker"], e["followup_outcome"]) for e in ev] == [("apprentice", "answered")]


def test_i12_lab_followup_wrong_choice_and_leave_carry_corrections():
    """點錯：talk_result.correction 物件、outcome answered。另一局不答直接離開：leave RESULT 帶 correction、outcome left。"""
    b = Box(("amy",))
    _lab_choice_followup(b)
    d = b.rec("amy")["followup"]
    wrong = next(ch["choice_id"] for ch in d["choices"] if ch["choice_id"] != d["answer_choice"])
    tr = _talk(b, "amy", b.enc_id, choice_id=wrong)["talk_result"]
    assert tr["verdict"] == "wrong" and set(tr["correction"]) == {"correction", "source"}

    b2 = Box(("amy",))
    _lab_choice_followup(b2)
    r = b2.leave("amy")
    assert r["talk_result"]["left"] is True and set(r["talk_result"]["correction"]) == {"correction", "source"}
    assert [e["followup_outcome"] for e in b2.events("followup_offered")] == ["left"]
    assert b2.p("amy").talk is None


def test_i12_general_room_talk_has_no_followup_object():
    """回歸：一般房（exp_ai 0）的 EXP_STATE.talk 不帶 followup，talk_result.correction 仍是字串。"""
    b = Box(("amy",))
    b.g.exp_ai = 0
    enc = _villager_followup(b)
    assert "followup" not in _last_state_talk(b, "amy")
    tr = _talk(b, "amy", enc.encounter_id, text="完全無關的句子")["talk_result"]
    assert isinstance(tr["correction"], str)
