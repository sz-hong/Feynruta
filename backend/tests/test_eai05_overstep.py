"""AC-EAI-05 last clause: "AI 越界輸出改用備案" — on the villager whose question was swapped to the second context
(sa-p2-mast), an AI verdict that oversteps its bounds (an item for another key, a verdict outside ok / partial /
wrong / irrelevant, malformed items) is rejected and the server's auto match decides instead, exactly as when the AI
is unreachable. The frozen context, its correction and its source are kept; nothing the model wrote reaches the
player. Real generation still needs an AI key (matrix)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.tests.test_lab_kit import Box
from backend.tests.test_lab_villagers import ALT, _alt_seed, _pack
from shared.protocol import ExpAnswerPayload

CANARY = "CANARY-越界-7f3a"


def _ctx_box():
    pack = _pack()
    b = Box(("amy",), seed=_alt_seed(pack), pack=pack, judge="ai")
    b.near("amy")
    b.interact("amy", None)
    cur = b.p("amy").current
    assert cur is not None and cur["qtype"] == "talk", cur
    assert cur.get("lab_text") == ALT, cur                                   # the second context was chosen
    return b, cur


def _sent_text(b) -> str:
    return repr([m for _, m in b.sent])


OVERSTEP = {
    "other_key": lambda key: {"items": [{"key": "z9-somewhere", "verdict": "ok", "feedback": CANARY}]},
    "bad_verdict": lambda key: {"items": [{"key": key, "verdict": "excellent", "feedback": CANARY}]},
    "items_not_a_list": lambda key: {"items": CANARY},
    "no_items": lambda key: {"verdict": "ok", "feedback": CANARY},
}


@pytest.mark.parametrize("case", list(OVERSTEP))
def test_ac_eai_05_overstepping_verdict_on_the_context_villager_falls_back_to_auto_match(case):
    b, cur = _ctx_box()
    frozen = (dict(cur["key"]["answer_card"]), cur["key"].get("correction"), cur["key"].get("source"))
    reply, outs = b.g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(
        encounter_id=b.enc_id, answer=cur["key"]["answer_card"]["content"], level=2))
    b.deliver(outs)
    assert reply.get("pending"), reply
    (req,) = b.g._ai_queue[-1:]
    b.g.take_ai_log()
    b.deliver(b.g.on_ai_result(req.request_id, OVERSTEP[case](b.enc_id)))
    assert [e.outcome for e in b.g.take_ai_log()] == ["rejected"]
    status = [m["payload"]["state"] for u, m in b.sent if m["type"] == "AI_STATUS"]
    assert status[-1:] == ["fallback"], status
    res = [m["payload"] for u, m in b.sent if m["type"] == "EXP_RESULT"]
    assert len(res) == 1 and res[0]["verdict"] == "ok", res                  # the auto match: the card's own words
    assert res[0]["detail"].get("judge") != "ai", res[0]
    assert CANARY not in _sent_text(b)
    p = b.p("amy")
    assert (cur["key"]["answer_card"], cur["key"].get("correction"), cur["key"].get("source")) == frozen
    assert b.g._rec_ro(p, b.g._pkey(), ALT)["stage"] == "done"               # the context stays frozen, settled
    assert p.save()["eai_v1"]["ctx"][b.g._pkey()][b.enc_id] == ALT
    assert not any(CANARY in repr(e) for e in p.events_mem)


@pytest.mark.parametrize("case", list(OVERSTEP))
def test_ac_eai_05_overstepping_verdict_on_a_villager_followup_falls_back_to_auto_match(case):
    """The villager's follow-up (EXP_TALK, judged by verify_repair under key talk:<encounter>) on the same island."""
    from backend.tests.test_lab_w5_followup import _villager_followup
    b, _ = _ctx_box()
    if b.p("amy").current:
        b.leave("amy")
    enc = _villager_followup(b)
    t = b.p("amy").talk
    assert t is not None and t["stage"] == "followup", t
    pl = SimpleNamespace(encounter_id=enc.encounter_id, stage="followup", text=t["key"]["answer_card"]["content"],
                         skip=False, choice_id=None)
    res = b.g.handle("amy", "EXP_TALK", pl)
    b.run(res) if not isinstance(res, tuple) else b.deliver(res[1])
    rid = b.p("amy").talk.get("rid")
    assert rid is not None, b.p("amy").talk                                # judged by the AI (judge="ai")
    b.clear_sent()
    b.g.take_ai_log()
    b.deliver(b.g.on_ai_result(rid, OVERSTEP[case](f"talk:{enc.encounter_id}")))
    assert [e.outcome for e in b.g.take_ai_log()] == ["rejected"]
    talk = [m["payload"] for u, m in b.sent if m["type"] == "EXP_TALK"]
    assert len(talk) == 1 and talk[0]["verdict"] == "ok" and talk[0]["detail"].get("judge") != "ai", talk
    assert CANARY not in _sent_text(b)
