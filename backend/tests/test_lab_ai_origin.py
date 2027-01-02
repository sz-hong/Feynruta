"""SPEC-AI §1.1 的 P0 規則（AC-AI-01、02、03、06）：AI 迷霧段落的來源標記、不作評量依據、不進關主戰、
擴充房答錯不扣燈火體力；日影委託全程不呼叫 AI。第 2、3 條一般房也適用。"""
from __future__ import annotations

import random

import pytest

from backend.ai.fake import FakeAI
from backend.game.expedition import coop as coop_mod
from backend.game.expedition.game import ExpeditionGame
from backend.tests.test_lab_kit import EV_OK, PACK, Box, Clock
from shared.protocol import ExpAnswerPayload, ExpInteractPayload, ExpMovePayload

MONSTER = "z0-monster-0"


def _feed_fogs(g) -> FakeAI:
    """開島的 generate_fog 請求交給 FakeAI（預設輸出），結果餵回遊戲。"""
    ai = FakeAI()
    _drain(g, ai)
    assert all(g.ai_fogs.get(z.concept_id) for z in g.world.zones[:2])
    return ai


def _drain(g, ai: FakeAI) -> None:
    import asyncio
    for req in g.take_ai_requests():
        g.on_ai_result(req.request_id, asyncio.run(ai.call(req.kind, req.data)))


def _ai_texts(g, cid) -> set:
    return {s.text for seg in g.ai_fogs.get(cid, ()) for s in seg.sentences}


def _general(users=("amy",)):
    g = ExpeditionGame(PACK, users[0], judge="ai", rng=random.Random(3), clock=Clock())
    for u in users:
        g.add_player(u)
    return g


def _goto(g, user, eid):
    e = g.world.encounters[eid]
    g.handle(user, "EXP_MOVE", ExpMovePayload(x=e.x, z=e.z + 1, heading=0))


def _fog_until_ai(g, user, eid, level=3):
    """同一隻迷霧怪：答錯直到抽到 AI 段落（AC-AI-01：第 1 次一定是主題包）。回傳 [(origin_of_key, result)]。"""
    p = g.players[user]
    out = []
    cid = g.world.encounters[eid].concept_id
    for _ in range(12):
        p.hp = 99
        _goto(g, user, eid)
        g.handle(user, "EXP_INTERACT", ExpInteractPayload(encounter_id=eid))
        cur = p.current
        is_ai = cur["key"].get("wrong_text") in _ai_texts(g, cid)
        reply, _ = g.handle(user, "EXP_ANSWER", ExpAnswerPayload(
            encounter_id=eid, level=level, answer={"sentence_id": "nope", "choice": None}))
        out.append((is_ai, cur["key"].get("origin"), reply["result"]))
        if is_ai:
            return out
    raise AssertionError("never drew the AI segment")


def test_ac_ai_01_origin_travels_into_result_log_and_report_points_in_general_rooms():
    """AC-AI-01、SPEC-AI §1.1 第 1 條：第 1 次 origin pack；重試抽到 AI 段落時 key、EXP_RESULT、航海日誌、
    本趟報告的重點都帶 "ai"（一般房也一樣）。"""
    g = _general()
    _feed_fogs(g)
    runs = _fog_until_ai(g, "amy", MONSTER)
    assert runs[0][0] is False and runs[0][1] == "pack" and runs[0][2]["origin"] == "pack"
    is_ai, key_origin, result = runs[-1]
    assert key_origin == "ai" and result["origin"] == "ai"
    p = g.players["amy"]
    assert p.log[-1]["origin"] == "ai" and p.log[0].get("origin") == "pack"
    rep = g._visit_report(p)
    pts = [pt for c in rep["concepts"] for pt in c["points"]]
    assert [pt.get("origin", "pack") for pt in pts].count("ai") == 1
    assert rep["log"][-1]["origin"] == "ai"


@pytest.mark.parametrize("exp_ai", [0, 1])
def test_ac_ai_02_ai_answers_never_create_lessons_or_calibration_in_any_room(exp_ai):
    """AC-AI-02、SPEC-AI §1.1 第 2 條（一般房也適用）：押信心 3 答錯 AI 段落 → 錯題本不變、不排 D1／D7；
    報告的 calibration 不含這一筆；stats 只算 ai_practice。"""
    if exp_ai:
        b = Box(("amy",), judge="ai")
        g = b.g
    else:
        g = _general()
    _feed_fogs(g)
    runs = _fog_until_ai(g, "amy", MONSTER)
    p = g.players["amy"]
    pack_wrongs = sum(1 for is_ai, _, _ in runs if not is_ai)
    ai_mistakes = [m for m in p.mistakes if m.get("prompt") and any(t in m["prompt"] for t in _ai_texts(g, "seasons-cause"))]
    assert ai_mistakes == []
    assert len(p.mistakes) == min(pack_wrongs, len(p.mistakes))           # 只有主題包段落的錯答可能進錯題本
    rep = g._visit_report(p)
    assert len(rep["calibration"]) == len(runs) - 1                        # AI 那一筆不進校準
    assert rep["stats"]["ai_practice"] == 1


def test_ac_ai_03_boss_rounds_never_use_ai_segments_in_general_rooms(monkeypatch):
    """AC-AI-03、SPEC-AI §1.1 第 3 條（一般房也適用）：每個概念都有 AI 段落，固定種子跑區域關主與最終關主，
    每回合都出迷霧題 → 所有回合題目都不是 AI 段落，key 的 origin（有帶時）都是 pack。"""
    real = coop_mod.boss_round_type

    def fog_only(pack, concept_ids, round_no, last_type, rng, exclude=None):
        cid, _ = real(pack, concept_ids, round_no, last_type, rng, exclude=exclude)
        return cid, "fog"
    monkeypatch.setattr(coop_mod, "boss_round_type", fog_only)
    g = _general()
    _feed_fogs(g)
    all_ai = set().union(*(_ai_texts(g, z.concept_id) for z in g.world.zones))
    assert all_ai
    seen = 0
    for eid in [f"z{z.index}-boss" for z in g.world.zones] + ["summit-boss"]:
        enc = g.world.encounters[eid]
        g.players["amy"].current = None
        g._battle_start(enc, ["amy"], None)
        b = g.battles[eid]
        for n in range(40):
            b["round"] = n
            g._battle_questions(b)
            cur = g.players["amy"].current
            assert cur["qtype"] == "fog"
            texts = {s["text"] for s in cur["question"]["sentences"]}
            assert not (texts & all_ai), (eid, n)
            assert cur["key"].get("origin", "pack") == "pack"
            seen += 1
        g.battles.pop(eid)
        g.busy.pop(eid, None)
    assert seen == 40 * (len(g.world.zones) + 1)


def test_ai_rule_6_extension_room_ai_fog_wrong_costs_nothing_right_rewards_once():
    """SPEC-AI §1.1 第 6 條（PM Q6，只限擴充房）：AI 段落答錯不扣燈火、不扣體力；答對照原規則驅散並給獎勵一次。"""
    b = Box(("amy",), judge="ai")
    g = b.g
    _feed_fogs(g)
    p = g.players["amy"]
    p.lights = p.peak = 5
    cid = g.world.encounters[MONSTER].concept_id
    for _ in range(12):
        p.hp = 10
        _goto(g, "amy", MONSTER)
        g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=MONSTER))
        if p.current["key"].get("wrong_text") in _ai_texts(g, cid):
            break
        g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(encounter_id=MONSTER, level=1,
                                                       answer={"sentence_id": "nope", "choice": None}))
    else:
        raise AssertionError("never drew the AI segment")
    before = (p.lights, p.hp)
    reply, _ = g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(encounter_id=MONSTER, level=3,
                                                              answer={"sentence_id": "nope", "choice": None}))
    assert reply["result"]["verdict"] == "wrong" and reply["result"]["origin"] == "ai"
    assert (p.lights, p.hp) == before and reply["result"]["lights"] == 0 and reply["result"]["hp_loss"] == 0
    _goto(g, "amy", MONSTER)
    g.handle("amy", "EXP_INTERACT", ExpInteractPayload(encounter_id=MONSTER))
    key = p.current["key"]
    lights = p.lights
    reply, _ = g.handle("amy", "EXP_ANSWER", ExpAnswerPayload(
        encounter_id=MONSTER, level=2, answer={"sentence_id": key["error_id"], "choice": key["correct_choice"]}))
    assert reply["result"]["verdict"] == "ok" and reply["result"]["completed"] and p.lights > lights
    assert MONSTER in p.done


def test_ai_rule_6_general_room_keeps_issue_71_scoring_for_ai_wrong_answers():
    """SPEC-AI §1.1 第 6 條：一般房維持 #71 現行計分——AI 段落答錯照常扣體力（第 2、3 條另外適用）。"""
    g = _general()
    _feed_fogs(g)
    p = g.players["amy"]
    runs = _fog_until_ai(g, "amy", MONSTER, level=2)
    assert runs[-1][2]["hp_loss"] > 0
    assert p.hp == 99 - runs[-1][2]["hp_loss"]


def _lab_flow(n: int, judge: str):
    """日影委託全程（預測、鎖定、操作、揭曉、證據、變式、完成），不走文字入口。回傳 (box, ai, ids)。"""
    users = ("amy", "ben", "cal", "dee")[:n]
    b = Box(users, judge=judge)
    ai = FakeAI()
    _drain(b.g, ai)
    calls0 = len(ai.calls)
    replies = []
    if n == 1:
        replies.append(b.interact("amy", "solo_lab"))
    else:
        replies.append(b.interact("amy", "group_lab"))
        for u in users[1:]:
            replies.append(b.lab(u, "join", lab_id=b.lab_id("amy")))
        replies.append(b.lab("amy", "start"))
    for u in users:
        replies.append(b.lab(u, "predict", choice_id="outside", level=2))
    if n > 1:
        b.lab("amy", "take", control_id="sun", rev=b.rev("amy")) if b.g.labs[b.lab_id("amy")].holder != "amy" else None
    replies.append(b.noon("amy"))
    for u in users:
        replies.append(b.lab(u, "evidence", item_id="sa-p2-ev", choice_ids=EV_OK))
        vid = b.private(u)["variant"]["item_id"]
        replies.append(b.lab(u, "transfer", item_id=vid, choice_ids=["b_09"]))
        assert b.rec(u)["stage"] == "done"
    _drain(b.g, ai)
    lines = sorted(str(x) for r in replies for x in _template_ids(r))
    ctx = sorted((e["verb"], e.get("context_id")) for e in b.events() if e.get("context_id"))
    summary = [b.g.analysis_for(b.p(u)) for u in users]
    for s in summary:
        s.pop("visit_id", None)
    return len(ai.calls) - calls0, lines, ctx, summary


def _template_ids(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "template_id":
                yield v
            else:
                yield from _template_ids(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _template_ids(v)


@pytest.mark.parametrize("n", [1, 2, 4])
def test_ac_ai_06_lab_flow_makes_no_ai_calls_and_same_ids_with_ai_off_and_on(n):
    """AC-AI-06：AI 關閉與 FakeAI 開啟兩組設定，單人與 2、4 人組走完日影委託（不用文字入口）→
    FakeAI.calls 沒有新增；台詞 template_id、情境 ID、摘要完全相同。"""
    off = _lab_flow(n, "manual")
    on = _lab_flow(n, "ai")
    assert off[0] == 0 and on[0] == 0
    assert off[1] and off[1] == on[1]
    assert off[2] and off[2] == on[2]
    assert off[3] == on[3]


@pytest.mark.parametrize("exp_ai", [0, 1])
def test_ac_ai_02_report_calibration_list_excludes_ai_answers_in_all_rooms(exp_ai):
    """AC-AI-02、SPEC-AI §1.1 第 2 條：報告層的 calibration（徽章用）不含 origin = ai 的作答；主題包段落照列。"""
    g = Box(("amy",), judge="ai").g if exp_ai else _general()
    _feed_fogs(g)
    runs = _fog_until_ai(g, "amy", MONSTER, level=1)
    p = g.players["amy"]
    rep = g._visit_report(p)
    pack_cal = [v["calibration"] for v in p.visit if v.get("origin") != "ai"]
    assert len(pack_cal) == len(runs) - 1 and len(p.visit) == len(runs)
    assert rep["calibration"] == pack_cal
