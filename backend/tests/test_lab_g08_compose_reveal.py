"""W5h G08 關主組句（PM PR #82 補充：關主組句 §5.1、§5.3、§5.4；docs/plans/w5-g08-lab.md §6）。

- 揭曉（RESULT.result.compose_reveal，只送本人、作答後才有）：先一個規則式的關鍵差異（第一個不同的位置：干擾卡或放錯），
  顯示玩家排對的那一種合法順序（否則最接近的一種），多種合法排法標 one_of_several；出處可展開。
- 看過遺跡（因果鏈）完整解法：同組句子的組句不算未見的正式證據（assistance answer），打亂卡片不算新題；
  同趟有等值的新組句就優先換。兩種合法排法都對。
- 事件：answered 的 choice_ids 記排出的證據 ID；learning 支援時另記 compose_excluded_distractors／compose_order_ok。
"""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from backend.game.expedition import boss_modes as bm
from backend.tests.test_lab_g08_modes import (ANSWERS, BOSS, SECRET, _answer, _box, _call, _mode,
                                              talk_rounds)  # noqa: F401
from backend.tests.test_lab_kit import PACK, Box
from shared import protocol as P
from shared.protocol import ExpAnswerPayload, ExpInteractPayload

META = {"e-a": {"text": "A", "source": "課本 p.1", "reason": None}, "e-b": {"text": "B", "source": "課本 p.1", "reason": None},
        "e-c": {"text": "C", "source": "課本 p.2", "reason": None},
        "e-x": {"text": "X", "source": "課本 p.3", "reason": "全世界都一樣，不是原因"}}


# ---------------------------------------------------------------------------------------------- 規則（純函式）


def test_w5h_b2_matched_second_valid_order_is_the_one_shown():
    r, f = bm.compose_reveal(ANSWERS, ["e-b", "e-a", "e-c"], META)
    P.check_compose_reveal(r)
    assert [c["evidence_id"] for c in r["order"]] == ["e-b", "e-a", "e-c"]
    assert r["matched"] and r["one_of_several"] and r["difference"] is None
    assert f == {"excluded_distractors": True, "order_ok": True}


def test_w5h_b2_first_difference_is_a_chosen_distractor_with_its_reviewed_reason():
    r, f = bm.compose_reveal(ANSWERS, ["e-a", "e-x", "e-c"], META)
    P.check_compose_reveal(r)
    assert r["difference"] == {"kind": "distractor", "slot": 1, "evidence_id": "e-x", "expected_id": "e-b",
                               "reason": "全世界都一樣，不是原因"}
    assert [c["evidence_id"] for c in r["order"]] == ["e-a", "e-b", "e-c"] and not r["matched"]
    assert f == {"excluded_distractors": False, "order_ok": True}     # 真因果卡的先後仍對


def test_w5h_b2_misplaced_card_against_the_closest_valid_order():
    r, f = bm.compose_reveal(ANSWERS, ["e-c", "e-a", "e-b"], META)
    P.check_compose_reveal(r)
    assert r["difference"]["kind"] == "misplaced" and r["difference"]["slot"] == 0
    assert r["difference"]["reason"] is None
    assert f == {"excluded_distractors": True, "order_ok": False}


def test_w5h_b2_reveal_model_rejects_inconsistent_payloads():
    r, _ = bm.compose_reveal(ANSWERS, ["e-c", "e-a", "e-b"], META)
    with pytest.raises(ValueError):
        P.check_compose_reveal({**r, "difference": None})
    with pytest.raises(ValueError):
        P.check_compose_reveal({**r, "difference": {**r["difference"], "expected_id": "e-x"}})
    with pytest.raises(ValueError):
        P.check_compose_reveal({**r, "extra": 1})
    with pytest.raises(ValueError):                              # 放錯的卡一定在顯示順序裡
        P.check_compose_reveal({**r, "difference": {**r["difference"], "evidence_id": "e-x"}})


def test_w5h_b2_card_valid_only_in_another_order_is_outside_the_shown_one_without_a_reason():
    answers = [["e-a", "e-b", "e-c"], ["e-a", "e-x", "e-c"]]
    meta = {**META, "e-x": {**META["e-x"], "reason": None}}
    r, f = bm.compose_reveal(answers, ["e-b", "e-x", "e-c"], meta)
    P.check_compose_reveal(r)
    assert [c["evidence_id"] for c in r["order"]] == ["e-a", "e-x", "e-c"]
    assert r["difference"] == {"kind": "distractor", "slot": 0, "evidence_id": "e-b", "expected_id": "e-a",
                               "reason": None}
    assert f["excluded_distractors"] is True


# ---------------------------------------------------------------------------------------------- 經遊戲


def test_w5h_b2_reveal_only_after_the_answer_and_only_to_self(talk_rounds):
    b = _box()
    before = json.dumps([m for _, m in b.sent], ensure_ascii=False)
    r = _mode(b, "amy", "compose")
    assert "compose_reveal" not in before and "compose_reveal" not in json.dumps(r)
    assert "compose_reveal" not in json.dumps(b.g._coop_reply("amy"))
    b.clear_sent()
    res = _answer(b, "amy", ["e-a", "e-x", "e-c"])["result"]
    P.check_compose_reveal(res["compose_reveal"])
    assert res["compose_reveal"]["difference"]["kind"] == "distractor"
    assert not [m for u, m in b.sent if u != "amy" and "compose_reveal" in json.dumps(m)]
    assert SECRET not in json.dumps([m for u, m in b.sent if u != "amy"], ensure_ascii=False)


def test_w5h_b1_both_valid_orders_are_ok(talk_rounds):
    for order in ANSWERS:
        b = _box(("amy",))
        _mode(b, "amy", "compose")
        res = _answer(b, "amy", list(order))["result"]
        assert res["verdict"] == "ok" and res["compose_reveal"]["matched"]


def test_w5h_b3_event_records_the_ids_and_no_free_text(talk_rounds):
    b = _box(("amy",))
    _mode(b, "amy", "compose")
    _answer(b, "amy", ["e-a", "e-x", "e-c"])
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "answered" and e.get("path") == "boss"][-1]
    assert ev["choice_ids"] == ["e-a", "e-x", "e-c"] and ev["answer_kind"] == "compose"
    from backend.learning import events as E
    if "compose_order_ok" in E.VERB_FIELDS["answered"]:
        assert ev["compose_excluded_distractors"] is False and ev["compose_order_ok"] is True
    assert "全世界" not in json.dumps(ev, ensure_ascii=False)


# ---------------------------------------------------------------------------------------------- 洩答與換題


CHAIN_BOSS = "z0-boss"
CHAIN_CID = "seasons-cause"


def _chain_texts(b, user="amy"):
    """真的走一次 z0 的懸崖因果鏈（看到完整順序），回傳那組句子。"""
    enc = b.g.world.encounters["z0-cliff-0"]
    p = b.p(user)
    p.x, p.z = enc.x, enc.z + 1
    _call(b, user, "EXP_INTERACT", ExpInteractPayload(encounter_id=enc.encounter_id))
    cur = p.current
    q = cur.get("question") or cur["public"]["question"]
    texts = [c["text"] for c in q["cards"]]
    _call(b, user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=enc.encounter_id, level=1, answer=cur["key"]["order"]))
    if p.current is not None:
        from shared.protocol import EmptyPayload
        _call(b, user, "EXP_LEAVE_ENCOUNTER", EmptyPayload())
    return texts


def _compose_for(texts, distractor="月亮比較亮"):
    ids = [f"c{i}" for i in range(len(texts))]
    ev = [NS(evidence_id=i, text=t, source="課本 第 1 章", distractor_reason=None) for i, t in zip(ids, texts)]
    ev.append(NS(evidence_id="cx", text=distractor, source="課本 第 1 章", distractor_reason="不是原因"))
    return NS(goal="排出季節的成因", evidence=ev, answers=[ids], examples=NS(ok=[ids], wrong=[]), status="approved",
              reviewer="r1"), ids


def _boss_box(alt=False):
    pack = PACK.model_copy(deep=True)
    b = Box(("amy",), seed=5, pack=pack)
    b.g.flags["boss_explain_modes"] = True
    texts = _chain_texts(b)
    comp, ids = _compose_for(texts)
    pts = pack.concept(CHAIN_CID).points
    for pt in pts:
        object.__setattr__(pt, "compose", None)
    object.__setattr__(pts[2], "compose", comp)                  # 像 seasons-cause p3：句子與遺跡題相同
    if alt:
        other, oids = _compose_for(["地軸傾斜", "陽光斜射", "單位面積能量少"], distractor="離太陽比較遠")
        object.__setattr__(pts[0], "compose", other)
    b.p("amy").current = None
    return b, ids, pts


def _fight(b, monkeypatch):
    import backend.game.expedition.coop as coop_mod
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "talk"))
    b.deliver(b.g._battle_start(b.g.world.encounters[CHAIN_BOSS], ["amy"], None))


def test_w5h_b1_seen_ruin_solution_makes_the_same_compose_not_unseen_evidence(monkeypatch):
    b, ids, pts = _boss_box()
    assert b.p("amy").eai.get(bm.SOLUTIONS_KEY)
    _fight(b, monkeypatch)
    cur = b.p("amy").current
    assert cur["compose_exposed"] is True
    _call(b, "amy", "EXP_BOSS_MODE", P.ExpBossModePayload(encounter_id=CHAIN_BOSS, round=1, mode="compose"))
    res = _call(b, "amy", "EXP_ANSWER", ExpAnswerPayload(encounter_id=CHAIN_BOSS, level=2, answer=ids))
    assert res["result"]["verdict"] == "ok"                     # 卡片打亂過也還是同一題：照樣判，但不是未見證據
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "answered" and e.get("path") == "boss"][-1]
    assert "answer" in ev["assistance"]


def test_w5h_b1_equivalent_new_compose_on_the_same_visit_is_preferred(monkeypatch):
    b, ids, pts = _boss_box(alt=True)
    _fight(b, monkeypatch)
    cur = b.p("amy").current
    assert cur["compose_exposed"] is False and cur["key"]["point_id"] == pts[0].point_id
    assert cur["compose_question"]["point_id"] == pts[0].point_id


def test_w5h_b1_shuffled_cards_give_the_same_digest():
    texts = ["甲", "乙", "丙"]
    assert bm.solution_digest(texts) == bm.solution_digest(list(reversed(texts)))
