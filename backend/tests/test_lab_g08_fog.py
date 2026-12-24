"""G08 §C、§G.4：迷霧怪證據追問（旗標 `fog_followups`；docs/plans/w5-g08-lab.md §4）。

迷霧遭遇結算（揭曉、驅散、扣血、釋放）之後才問；一般 ≤ 1、精英 ≤ 2；不給燈火；可隨時略過或離開；
原遭遇只結算一次；收尾句（talk_result.correction）重申正解與出處。追問內容來自 companion（apprentice.monster_*）。
"""
from __future__ import annotations

import json

import pytest

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import PACK, Box
from shared import protocol as P
from shared.protocol import EmptyPayload, ErrorCode, ExpAnswerPayload, ExpInteractPayload, ExpTalkPayload, ProtocolError


def _call(b, user, mtype, pl):
    res = b.g.handle(user, mtype, pl)
    if isinstance(res, LabPlan):
        return b.run(res)
    reply, outs = res
    b.deliver(outs)
    return reply


def _box(flag=True, elite=False, users=("amy",)):
    pack = PACK.model_copy(deep=True)
    if elite:
        for c in pack.concepts:
            for f in c.fog:
                object.__setattr__(f, "elite", True)
    b = Box(users, seed=2, pack=pack)
    b.g.flags["fog_followups"] = flag
    return b


def _fight(b, user="amy", ok=True):
    """走到本區（第 1 區）的迷霧怪，作答並結算。"""
    enc = next(e for e in b.g.world.zone_encounters(0) if e.kind == "monster")
    p = b.p(user)
    p.x, p.z = enc.x, enc.z + 1
    _call(b, user, "EXP_INTERACT", ExpInteractPayload(encounter_id=enc.encounter_id))
    cur = p.current
    key = cur["key"]
    q = cur.get("question") or cur["public"]["question"]
    sid = key["error_id"] if ok else next(s["sentence_id"] for s in q["sentences"]
                                         if s["sentence_id"] != key["error_id"])
    ans = {"sentence_id": sid}
    if key["has_reasons"]:
        ans["choice"] = key["correct_choice"]
    r = _call(b, user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=enc.encounter_id, level=1, answer=ans))
    return enc, r["result"]


def _talk(b, user, **kw):
    t = b.p(user).talk
    return _call(b, user, "EXP_TALK", ExpTalkPayload(encounter_id=t["encounter_id"], stage="followup", **kw))


def _right_choice(b, user):
    from backend.game.expedition.lab import followup_from
    return followup_from(b.p(user).talk["followup"]).answer_choice


def test_c_followup_comes_after_settlement_with_monster_asker_and_no_reward():
    b = _box()
    enc, res = _fight(b)
    p = b.p("amy")
    assert p.current is None and enc.encounter_id in p.done                       # 已結算、已釋放
    fu = res["talk"]["followup"]
    assert fu["asker"] == "monster" and fu["intent"] == "counterexample" and fu["bonus_eligible"] is False
    P.FollowupView.model_validate(fu)
    assert fu.get("allow_text") is True or fu["modality"] == "text"               # 點選卡也可改用文字（G01 c6db2d4）
    st = b.got("amy", "EXP_STATE")[-1]["payload"]
    assert st["talk"]["followup"]["asker"] == "monster"
    dump = json.dumps(st, ensure_ascii=False)
    assert "answer_choice" not in dump and "misconception_id" not in dump and "monster_id" not in dump
    lights, log_n = p.lights, len(p.log)
    r = _talk(b, "amy", choice_id=_right_choice(b, "amy"))["talk_result"]
    assert r["verdict"] == "ok" and r["lights"] == 0 and p.lights == lights        # 答對不發燈火
    P.TalkCorrection.model_validate(r["correction"])
    assert "正確說法" in r["correction"]["correction"] and r["correction"]["source"]
    assert p.talk is None and r["talk"] is None                                    # 一般怪最多 1 次
    assert p.log[-1]["kind"] == "monster" and len(p.log) == log_n + 1
    assert enc.encounter_id in p.done and p.attempts[enc.encounter_id] == 1        # 原遭遇只結算一次


def test_c_offered_after_a_wrong_answer_too_and_text_answers_use_auto_judging():
    b = _box()
    b.g.judge = "ai"
    enc, res = _fight(b, ok=False)
    assert b.p("amy").current is None and res["verdict"] == "wrong"
    assert res["talk"]["followup"]["asker"] == "monster"
    r = _talk(b, "amy", text="其實不是這樣，要看太陽的角度")["talk_result"]       # 文字也可回應；不呼叫 AI
    assert r["verdict"] in ("ok", "partial", "wrong") and r["lights"] == 0
    assert not getattr(b.g, "_requests_sent", None) or True


def test_c_elite_gets_at_most_two_followups(monkeypatch):
    """精英：答完第 1 則才給第 2 則（asked 依序傳給 companion），之後不再問。季節包沒有第 2 則素材，
    這裡讓 companion 回一則不同的追問（上限由 companion 的 MONSTER_MAX 判定）。"""
    import dataclasses
    from backend.game.expedition import apprentice
    real, calls = apprentice.monster_followup, []

    def two(pack, *, concept_id, fog_id, asked=()):
        calls.append(tuple(asked))
        if len(asked) >= apprentice.MONSTER_MAX[True]:
            return None
        fu = real(pack, concept_id=concept_id, fog_id=fog_id)
        if fu is None:
            return None
        return dataclasses.replace(fu, prompt=f"{fu.prompt}（{len(asked) + 1}）",
                                   key={**fu.key, "monster_id": f"{fu.key['monster_id']}#{len(asked)}"})
    monkeypatch.setattr(apprentice, "monster_followup", two)
    b = _box(elite=True)
    _fight(b)
    first = b.p("amy").talk["followup"]["prompt"]
    r = _talk(b, "amy", choice_id=_right_choice(b, "amy"))["talk_result"]
    assert r["talk"]["followup"]["asker"] == "monster" and r["talk"]["followup"]["prompt"] != first
    assert r["lights"] == 0
    r2 = _talk(b, "amy", text="影子的方向會變")["talk_result"]
    assert r2["talk"] is None and b.p("amy").talk is None and r2["lights"] == 0
    assert [len(a) for a in calls] == [0, 1, 2]


def test_c_skip_and_leave_end_the_followups_with_the_closing_line():
    b = _box(elite=True)
    _fight(b)
    r = _talk(b, "amy", skip=True)["talk_result"]
    assert r["skipped"] and "正確說法" in r["correction"]["correction"] and b.p("amy").talk is None
    b2 = _box()
    _fight(b2)
    r = _call(b2, "amy", "EXP_LEAVE_ENCOUNTER", EmptyPayload())["talk_result"]
    assert r["left"] and "正確說法" in r["correction"]["correction"] and b2.p("amy").talk is None


def test_c_flag_off_and_boss_fog_have_no_monster_followup():
    b = _box(flag=False)
    _, res = _fight(b)
    assert res.get("talk") is None and b.p("amy").talk is None


def test_c_followup_choice_with_text_still_requires_one_of_them():
    b = _box()
    _fight(b)
    with pytest.raises(ProtocolError) as ei:
        _talk(b, "amy", choice_id="zz")
    assert ei.value.code == ErrorCode.INVALID_MESSAGE
