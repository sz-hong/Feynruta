"""文字入口（P25、P26；AC-LAB-04）與探針（§2.4、SPEC-PACK §1.10；AC-LAB-31 操作版）。"""
from __future__ import annotations

from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ErrorCode, ExpAnswerPayload


def _text_answer(b, user, text):
    b.interact(user, None)
    cur = b.p(user).current
    assert cur and cur.get("lab_text") and b.enc_id not in b.g.busy        # P25：文字入口不寫 busy
    reply, outs = b.g.handle(user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=b.enc_id, answer=text, level=2))
    b.deliver(outs)
    return reply


def test_ac_lab_04_text_first_answer_blocks_predict_and_predict_blocks_text():
    """AC-LAB-04、P25、P26：甲文字入口判 wrong → stage variant；之後 EXP_LAB predict → ALREADY_SUBMITTED。
    乙先 predict，再送文字 EXP_ANSWER → ALREADY_SUBMITTED。兩人 attempts 都是 1，日誌各一筆首答。"""
    b = Box(("amy", "ben"))
    reply = _text_answer(b, "amy", "我不知道")
    assert reply["result"]["verdict"] in ("wrong", "partial")
    assert b.rec("amy")["stage"] == "variant"
    b.leave("amy")
    r = b.interact("amy", "solo_lab")
    assert r["private"]["stage"] == "variant"
    e = b.err(b.lab, "amy", "predict", choice_id="inside", level=2)
    assert e.code == ErrorCode.ALREADY_SUBMITTED
    b.interact("ben", "solo_lab")
    b.lab("ben", "predict", choice_id="inside", level=2)
    e = b.err(lambda: b.g.handle("ben", "EXP_ANSWER", ExpAnswerPayload(encounter_id=b.enc_id, answer="影子變短", level=2)))
    assert e.code == ErrorCode.ALREADY_SUBMITTED
    b.noon("ben")
    for u in ("amy", "ben"):
        assert b.p(u).attempts[b.enc_id] == 1
        assert len([x for x in b.p(u).log if x["encounter_id"] == b.enc_id]) == 1
    b.tick()
    ans = b.events("answered")
    assert len(ans) == 1 and ans[0]["path"] == "talk" and ans[0]["modality"] == "text" and ans[0]["repair_offered"]


def test_ac_lab_31_probe_offered_once_skipped_on_leave_answered_without_score():
    """AC-LAB-31（操作版）：done 後提供一次探針；作答 → probe_offered{answered} 與 predicted、不改燈火體力、
    不占 variant_left；另一人略過（離開）→ probe_offered{skipped}、不記錯。每人每探針一次。"""
    b = Box(("amy", "ben"))
    for u in ("amy", "ben"):
        b.interact(u, "solo_lab")
        b.lab(u, "predict", choice_id="inside", level=1)
        b.noon(u)
        r = b.lab(u, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
        assert r["private"]["probe"]["item_id"] == "sa-p2-probe-mast"
    amy = b.p("amy")
    snap = (amy.lights, amy.hp, len(amy.mistakes), b.rec("amy")["variant_left"])
    r = b.lab("amy", "predict", choice_id="m_b", level=2)
    assert r["result"]["probe"]["verdict"] == "wrong"
    assert (amy.lights, amy.hp, len(amy.mistakes), b.rec("amy")["variant_left"]) == snap
    b.leave("ben")
    po = {e["username"]: e["probe_outcome"] for e in b.events("probe_offered")}
    assert po == {"amy": "answered", "ben": "skipped"}
    probe_pred = [e for e in b.events("predicted") if e["item_id"] == "sa-p2-probe-mast"]
    assert len(probe_pred) == 1 and probe_pred[0]["username"] == "amy" and probe_pred[0]["assistance"] == []
    e = b.err(b.lab, "amy", "predict", choice_id="m_a", level=2)
    assert e.code == ErrorCode.ALREADY_SUBMITTED
