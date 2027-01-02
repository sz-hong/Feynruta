"""G08 §A、§G.1、§G.6：關主「講」回合的作答方式（旗標 `boss_explain_modes`；docs/plans/w5-g08-lab.md §3）。

組句判準用測試夾具（重點上的 `compose`，status approved）；content-model 的欄位落地前不改正式包。
"""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

import backend.game.expedition.coop as coop_mod
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import PACK, Box
from shared import protocol as P
from shared.protocol import ErrorCode, ExpAnswerPayload, ExpBossModePayload, ProtocolError

BOSS = "z2-boss"
CID = "solar-altitude"
CARDS = [("e-a", "正午太陽最高"), ("e-b", "影子最短"), ("e-c", "所以太陽高度角最大"), ("e-x", "月亮比較亮")]
ANSWERS = [["e-a", "e-b", "e-c"], ["e-b", "e-a", "e-c"]]
SECRET = "DISTRACTOR-REASON-CANARY"


def _compose(status="approved"):
    ev = [NS(evidence_id=i, text=t, source="課本 p.1", distractor_reason=SECRET if i == "e-x" else None)
          for i, t in CARDS]
    return NS(goal="用證據排出正午時太陽高度角最大的理由", evidence=ev, answers=[list(a) for a in ANSWERS],
              examples=NS(ok=[ANSWERS[0]], wrong=[["e-c", "e-a", "e-b"]]), status=status, reviewer="r1")


def _pack(status="approved"):
    pack = PACK.model_copy(deep=True)
    for pt in pack.concept(CID).points:
        object.__setattr__(pt, "compose", _compose(status))
    return pack


@pytest.fixture
def talk_rounds(monkeypatch):
    """每一回合都抽到 talk（測方式選擇本身；階段另測）。"""
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "talk"))


def _box(users=("amy", "ben"), flag=True, status="approved"):
    b = Box(users, seed=5, pack=_pack(status))
    b.g.flags.update(boss_explain_modes=flag, boss_phases=False)   # 方式選擇本身；階段另測（全開那一輪也固定）
    b.g.lab_cfg = {**getattr(b.g, "lab_cfg", {}), "boss_mode_timeout_s": 30, "boss_mode_ready_grace_s": 5}
    enc = b.g.world.encounters[BOSS]
    for u in users:
        b.p(u).current = None
    b.deliver(b.g._battle_start(enc, list(users), None))
    return b


def _call(b, user, mtype, pl):
    res = b.g.handle(user, mtype, pl)
    if isinstance(res, LabPlan):
        return b.run(res)
    reply, outs = res
    b.deliver(outs)
    return reply


def _mode(b, user, mode, rnd=None):
    bt = b.g.battles[BOSS]
    r = _call(b, user, "EXP_BOSS_MODE", ExpBossModePayload(encounter_id=BOSS, round=rnd or bt["round"] + 1, mode=mode))
    P.check_boss_mode_result(r)
    return r


def _answer(b, user, answer, level=2):
    return _call(b, user, "EXP_ANSWER", ExpAnswerPayload(encounter_id=BOSS, level=level, answer=answer))


def _code(fn, *a):
    with pytest.raises(ProtocolError) as ei:
        fn(*a)
    return ei.value.code


def _last_battle(b, user):
    return [m["payload"] for m in b.got(user, "EXP_BATTLE")][-1]


def _round(b):
    return b.g.battles[BOSS]["round"] + 1


# ---------------------------------------------------------------------------------------------- 流程


def test_a1_talk_round_sends_mode_offer_without_the_question_only_to_self(talk_rounds):
    b = _box()
    for u in ("amy", "ben"):
        m = _last_battle(b, u)
        assert m["mode_offer"] == {"round": 1, "options": ["free", "compose"], "can_skip": True, "left_s": None}
        assert "next_question" not in m and m["encounter"]["question"] is None
    owner = [(u, m) for u, m in b.sent if m["type"] == "EXP_BATTLE"]
    assert all(P.is_private_only(m) for _, m in owner)
    assert "mode_offer" not in json.dumps(b.g._battle_public(b.g.battles[BOSS]))


def test_a2_free_mode_returns_the_current_talk_question_and_grades_as_today(talk_rounds):
    b = _box(("amy",))
    r = _mode(b, "amy", "free")
    assert r["my_mode"] == "free" and r["next_question"]["point_id"] and "mode" not in r["next_question"]
    res = _answer(b, "amy", "正午時太陽高度角最大，影子最短")
    assert res["result"]["verdict"] in ("ok", "partial", "wrong")
    assert b.p("amy").log[-1]["qtype"] == "talk"


def test_a2_a3_compose_question_shape_hides_answers_and_any_equivalent_order_is_ok(talk_rounds):
    b = _box(("amy",))
    r = _mode(b, "amy", "compose")
    q = r["next_question"]
    P.ComposeQuestion.model_validate(q)
    assert q["slots"] == 3 and {e["evidence_id"] for e in q["evidence"]} == {i for i, _ in CARDS}
    dump = json.dumps(b.sent, ensure_ascii=False) + json.dumps(r, ensure_ascii=False)
    assert SECRET not in dump and "answers" not in json.dumps(q) and "課本 p.1" not in json.dumps(q, ensure_ascii=False)
    assert _code(_answer, b, "amy", ["e-a", "e-b"]) == ErrorCode.INVALID_MESSAGE        # 長度不對
    assert _code(_answer, b, "amy", ["e-a", "e-b", "zz"]) == ErrorCode.INVALID_MESSAGE  # 不在題面
    res = _answer(b, "amy", ANSWERS[1])                                                  # 第二種等價順序
    assert res["result"]["verdict"] == "ok"
    lg = b.p("amy").log[-1]
    assert lg["qtype"] == "talk" and lg["answer_kind"] == "compose" and lg["answer"].startswith("影子最短")


def test_a3_compose_same_cards_wrong_order_is_partial_and_distractor_is_wrong(talk_rounds):
    b = _box(("amy",))
    _mode(b, "amy", "compose")
    assert _answer(b, "amy", ["e-c", "e-a", "e-b"])["result"]["verdict"] == "partial"
    _mode(b, "amy", "compose")
    assert _answer(b, "amy", ["e-a", "e-b", "e-x"], level=1)["result"]["verdict"] == "wrong"


def test_a1_choice_locks_wrong_round_and_answer_before_choosing(talk_rounds):
    b = _box()
    assert _code(_answer, b, "amy", "文字") == ErrorCode.WRONG_STEP                    # 還沒選
    assert _code(_mode, b, "amy", "free", 2) == ErrorCode.WRONG_STEP                   # 不是目前回合
    _mode(b, "amy", "compose")
    assert _code(_mode, b, "amy", "free") == ErrorCode.ALREADY_SUBMITTED               # 選定後不可切換
    assert _code(_mode, b, "amy", "skip") == ErrorCode.ALREADY_SUBMITTED
    assert _mode(b, "amy", "ready")["my_mode"] == "compose"                            # 已選：ready 拿回題面


def test_g1_skip_is_unanswered_not_wrong_and_all_skipping_still_reaches_the_next_round(talk_rounds):
    b = _box()
    hp = {u: b.p(u).hp for u in ("amy", "ben")}
    lights = {u: b.p(u).lights for u in ("amy", "ben")}
    r = _mode(b, "amy", "skip")
    assert r == {"my_mode": "skip", "unanswered": {"round": 1, "reason": "skipped"}}
    assert _code(_answer, b, "amy", "文字") == ErrorCode.ALREADY_SUBMITTED
    assert _code(_mode, b, "amy", "free") == ErrorCode.ALREADY_SUBMITTED
    _mode(b, "ben", "skip")
    bt = b.g.battles[BOSS]
    assert bt["round"] == 1 and bt["hp"] == bt["hp_max"]                                # 下一回合、沒有傷害
    assert {u: b.p(u).hp for u in hp} == hp and {u: b.p(u).lights for u in hp} == lights
    assert all(not b.p(u).mistakes and not b.p(u).log for u in hp)                      # 不記錯、不進日誌
    assert _last_battle(b, "amy")["mode_offer"]["round"] == 2


def test_g1_timer_ready_starts_once_grace_starts_it_otherwise_and_timeout_settles(talk_rounds):
    b = _box()
    b.clock.advance(2)
    _mode(b, "amy", "ready")
    b.clock.advance(1)
    assert _mode(b, "amy", "ready")["mode_offer"]["left_s"] == 29                       # 重複 ready 不重計
    b2 = _box()
    assert b2.g.boss_next_deadline() == pytest.approx(b2.clock.t + 35)                       # 沒 ready：寬限後起算
    b2.clock.advance(6)
    assert _mode(b2, "amy", "ready")["mode_offer"]["left_s"] == 29                      # 寬限後的 ready 不重計
    _mode(b2, "ben", "free")
    b2.tick(29)                                          # t = 送出 + 5 寬限 + 30
    m = _last_battle(b2, "amy")
    assert m["unanswered"] == {"round": 1, "reason": "timeout"}
    assert _code(_mode, b2, "amy", "compose") == ErrorCode.ALREADY_SUBMITTED            # 截止後才到的一律拒絕
    assert _code(_answer, b2, "amy", "文字") == ErrorCode.ALREADY_SUBMITTED
    log = b2.g.battles[BOSS]["unanswered_log"]
    assert log[0]["reason"] == "timeout" and log[0]["mode_open_ms"] == 30000


def test_g1_deadline_and_choice_arriving_together_have_one_outcome(talk_rounds):
    b = _box()
    _mode(b, "ben", "free")
    b.clock.advance(35)                                  # 到期，計時器還沒跑
    assert _code(_mode, b, "amy", "free") == ErrorCode.ALREADY_SUBMITTED
    b.tick()
    assert _last_battle(b, "amy")["unanswered"]["reason"] == "timeout"
    assert [r["user"] for r in b.g.battles[BOSS]["unanswered_log"]] == ["amy"]


def test_g1_solo_has_no_limit(talk_rounds):
    b = _box(("amy",))
    assert b.g.boss_next_deadline() is None
    b.clock.advance(600)
    b.tick()
    assert _mode(b, "amy", "ready")["mode_offer"]["left_s"] is None
    assert _mode(b, "amy", "free")["my_mode"] == "free"


def test_a5_reconnect_before_choosing_gets_offer_with_remaining_time_and_after_choosing_gets_question(talk_rounds):
    b = _box()
    _mode(b, "amy", "ready")
    b.deliver(b.g.on_disconnect("amy"))
    assert b.p("amy").current is not None and "amy" in b.g.battles[BOSS]["alive"]
    b.clock.advance(10)
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    m = _last_battle(b, "amy")
    assert m["mode_offer"]["left_s"] == 20 and "next_question" not in m                 # 不重新計時
    r = _mode(b, "amy", "compose")
    b.deliver(b.g.on_disconnect("amy"))
    b.clear_sent()
    b.deliver(b.g.on_reconnect("amy"))
    m = _last_battle(b, "amy")
    assert m["my_mode"] == "compose" and m["next_question"] == r["next_question"] and "mode_offer" not in m


def test_g1_offline_at_the_deadline_is_disconnected_and_leaves_after_the_round(talk_rounds):
    b = _box()
    _mode(b, "ben", "free")
    b.deliver(b.g.on_disconnect("amy"))
    b.tick(40)
    assert b.g.battles[BOSS]["unanswered_log"][0]["reason"] == "disconnected"
    _answer(b, "ben", "正午太陽最高")
    bt = b.g.battles[BOSS]
    # W6-2（SPEC-EXP-SYNC §9.4.1）：離線者留到寬限期滿，下一回合不出題給他
    assert bt["round"] == 1 and bt["alive"] == ["amy", "ben"] and bt["out"] == ["amy"]


def test_a1_no_approved_compose_redraws_for_the_whole_team_and_never_offers(talk_rounds):
    """沒有核可組句（pending）：talk 被排除，全隊同一種非文字題型；不送 mode_offer。"""
    b = _box(status="pending")
    for _ in range(6):
        qt = {b.p(u).current["qtype"] for u in ("amy", "ben")}
        assert len(qt) == 1 and qt.pop() != "talk"
        assert all("mode_offer" not in m["payload"] for _, m in b.sent if m["type"] == "EXP_BATTLE")
        b.deliver(b.g._battle_resolve(b.g.battles[BOSS]))


def test_flag_off_talk_round_is_unchanged(talk_rounds):
    b = _box(flag=False)
    m = _last_battle(b, "amy")
    assert "mode_offer" not in m and m["encounter"]["question"]["point_id"] and b.p("amy").current["qtype"] == "talk"
    assert _code(_mode, b, "amy", "free") == ErrorCode.WRONG_STEP
    assert "modes" not in b.g.battles[BOSS] or not b.g.battles[BOSS]["modes"]


# ---------------------------------------------------------------------------------------------- G.6 四人


def test_g6_four_players_compose_free_reconnect_before_and_after_choosing(talk_rounds):
    users = ("amy", "ben", "cat", "dan")
    b = _box(users)
    _mode(b, "amy", "compose")
    _mode(b, "ben", "free")
    b.deliver(b.g.on_disconnect("cat"))                  # 選前斷線
    _mode(b, "dan", "free")
    b.deliver(b.g.on_disconnect("dan"))                  # 選後斷線
    b.clock.advance(3)
    b.deliver(b.g.on_reconnect("cat"))
    assert "mode_offer" in _last_battle(b, "cat")
    b.deliver(b.g.on_reconnect("dan"))
    assert _last_battle(b, "dan")["my_mode"] == "free"
    _mode(b, "cat", "compose")
    assert _answer(b, "amy", ANSWERS[0])["result"]["verdict"] == "ok"
    _answer(b, "ben", "正午太陽最高，影子最短")
    _answer(b, "cat", ["e-c", "e-b", "e-a"])
    last = _answer(b, "dan", "影子最短")["result"]          # 最後一位：下一回合的 mode_offer 在本人的 RESULT
    bt = b.g.battles.get(BOSS)
    assert bt is not None and bt["round"] == 1 and bt["hp"] < bt["hp_max"]
    for u in users:                                       # 下一回合可繼續；不洩別人的題面
        m = last if u == "dan" else _last_battle(b, u)
        assert m["mode_offer"]["round"] == 2 and "next_question" not in m
        others = [x for x in users if x != u]
        mine = json.dumps([mm for uu, mm in b.sent if uu == u], ensure_ascii=False)
        assert SECRET not in mine
        assert all(f'"user": "{o}", "verdict"' not in mine for o in others)
    for u, m in b.sent:
        if m["type"] == "EXP_BATTLE" and any(k in m["payload"] for k in P.BOSS_OWNER_KEYS):
            assert P.is_private_only(m)
