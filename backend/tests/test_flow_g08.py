"""G08 boss "explain" round: answer-mode choice — acceptance (docs/plans/w5-g08-contract.md §G.6), end to end.

Written before the code lands (coordinator, W5). Every case that needs G08 is a strict xfail naming the owner from
§G.7; remove the marker when the piece lands. The regression cases at the bottom (flags off, general room) pass
today and must keep passing.

Each assertion cites its clause: §A.1–§A.5 flow, §A.2 compose shape, §A.3 events, §G.1 timing / skip / reasons /
reconnect / deadline, §G.2 compose content, §G.6 acceptance list. FakeAI, FakeClock, fixed map seeds.
"""
from __future__ import annotations

import pytest

from backend.tests import flow_g08 as g
from backend.tests.flow_harness import fight_boss
from backend.tests.flow_w4 import reconnect

OWNER_ROUTE = "backend-core (G01): EXP_BOSS_MODE route, boss_mode_timeout_s timer, mode_offer/my_mode models"
OWNER_ROUND = "lab-engine (G04): boss talk-round state machine, compose question, reconnect restore"
OWNER_EVENTS = "learning (G03): answer_kind compose, unanswered_reason"


def g08_xfail(owner: str):
    return pytest.mark.xfail(strict=True, reason=f"G08 not implemented yet (W5); owner {owner}")


@pytest.fixture
def g08(tmp_path, monkeypatch):
    """Test pack with approved compose criteria (§G.2: only the test pack may be approved) and round 1 = talk."""
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)

    made = []

    def make(n: int, **kw):
        srv = g.g08_server(tmp_path, n, **kw)
        made.append(srv)
        o, users = g.users_at_boss(srv, n)
        marks = g.start_battle(users)
        return srv, o, users, marks
    yield make
    for srv in made:
        srv.close()


def _offer_ok(offer: dict, solo: bool) -> None:
    assert offer is not None, "talk round must open with mode_offer (§A.1.1)"
    assert set(offer) <= g.OFFER_KEYS, offer                               # §G.1 shape; nothing about the item
    assert offer["options"] == ["free", "compose"] and offer["can_skip"] is True
    if solo:
        assert offer["left_s"] is None                                     # §G.1 solo: no limit


def _choose(u, m: str, round_no: int) -> dict:
    g.mode(u, "ready", round_no)                                           # §G.1 client sends ready when operable
    r = g.mode(u, m, round_no)
    assert r["type"] == "RESULT", (u.name, m, r)
    return r["payload"]


def _answer(o, u, chosen: str, nq: dict, correct: bool = True) -> dict:
    if chosen == "compose":
        ans = g.compose_answer(nq["point_id"]) if correct else list(reversed(g.compose_answer(nq["point_id"])))
    else:
        ans = o.answer_for(u.name, correct)
    return u.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": ans})


# --------------------------------------------------------------------------- 1–4 players, same round

@g08_xfail(OWNER_ROUND)
@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_each_player_chooses_own_mode_and_round_resolves(g08, n):
    """§G.6 "1–4 人同島同輪"; §A.1.4 each may choose differently; next round starts (§G.6 下一回合可繼續)."""
    srv, o, users, marks = g08(n)
    offers = [g.last_offer(u, m) for u, m in zip(users, marks)]
    for off in offers:
        _offer_ok(off, solo=(n == 1))
    rnd = offers[0]["round"]
    for i, u in enumerate(users):
        chosen = "compose" if i % 2 == 0 else "free"
        nq = _choose(u, chosen, rnd)["next_question"]
        if chosen == "compose":
            assert nq["mode"] == "compose" and set(nq) <= g.COMPOSE_QUESTION_KEYS, nq      # §A.2
            assert nq["slots"] == 3 and len(nq["evidence"]) == 4
            assert all(set(e) <= {"evidence_id", "text"} for e in nq["evidence"]), nq   # §A.2 no source/distractor
        r = _answer(o, u, chosen, nq)
        assert r["type"] == "RESULT", r
    b = g.battle(o, users[0].name)
    assert b is None or b["round"] == 1, "round 1 resolved once everyone answered (coop §6.1)"
    if b is not None:                                                      # round 2 began for everyone
        for u in users:
            assert o.current(u.name)["qtype"] != "talk", "no consecutive same type (§G.3)"


# --------------------------------------------------------------------------- the four-player case (§G.6)

@g08_xfail(OWNER_ROUND)
def test_four_players_compose_free_disconnect_before_reconnect_after(g08):
    """§G.6: amy compose, ben free, cal drops before choosing and comes back, dee chooses then reconnects.
    §G.1: reconnect does not restart the clock; §A.5: chosen → my_mode + question, not chosen → mode_offer."""
    srv, o, (amy, ben, cal, dee), marks = g08(4)
    rnd = g.last_offer(amy, marks[0])["round"]
    for u in (amy, ben, cal, dee):
        g.mode(u, "ready", rnd)

    nq_dee = _choose(dee, "free", rnd)["next_question"]
    cal.disconnect()
    srv.advance(10.0)                                                      # clock keeps running offline (§G.1)
    frames = reconnect(srv, cal, gap=0.5)
    offer = g.last_offer(cal, len(cal.frames) - len(frames))
    _offer_ok(offer, solo=False)
    assert offer["left_s"] is not None and offer["left_s"] <= g.TIMEOUT_S - 10, offer   # not reset
    since = len(dee.frames)
    reconnect(srv, dee, gap=0.5)
    mine = g.battle_payloads(dee, since)
    assert any(p.get("my_mode") == "free" for p in mine), mine             # §A.5 chosen → my_mode
    assert not any(p.get("mode_offer") for p in mine), mine                # no new offer
    assert any(p.get("next_question") == nq_dee or p.get("question") == nq_dee for p in mine)

    nq_amy = _choose(amy, "compose", rnd)["next_question"]
    nq_ben = _choose(ben, "free", rnd)["next_question"]
    nq_cal = _choose(cal, "free", rnd)["next_question"]
    for u, m, nq in ((amy, "compose", nq_amy), (ben, "free", nq_ben), (cal, "free", nq_cal), (dee, "free", nq_dee)):
        assert _answer(o, u, m, nq)["type"] == "RESULT"
    b = g.battle(o, amy.name)
    assert b is None or b["round"] == 1                                    # resolved once, next round started


@g08_xfail(OWNER_ROUTE)
def test_offline_at_expiry_is_disconnected_not_timeout(g08):
    """§G.1: 到期時本人離線記 disconnected; never a wrong answer, never a concept error."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    g.mode(amy, "ready", rnd)
    ben.disconnect()
    srv.advance(g.TIMEOUT_S + g.READY_GRACE_S + 1)
    rows = g.evidence_rows(srv, ben.name)
    assert any('"disconnected"' in r["_text"] and "unanswered_reason" in r["_text"] for r in rows), rows
    assert not srv.rows("SELECT * FROM lesson_book WHERE username=?", ben.name)   # no concept error (§G.1)


# --------------------------------------------------------------------------- deadline, nobody, resend

@g08_xfail(OWNER_ROUTE)
def test_choice_just_before_deadline_wins_and_just_after_is_refused(g08):
    """§G.1: 截止同時送達時以房鎖內先處理者為準，只有一個結果; after skip/timeout, free/compose/EXP_ANSWER refused."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    g.mode(amy, "ready", rnd)
    g.mode(ben, "ready", rnd)
    srv.advance(g.TIMEOUT_S - 0.01)
    ok = g.mode(amy, "free", rnd)
    assert ok["type"] == "RESULT" and "next_question" in ok["payload"]
    srv.advance(0.02)
    late = g.mode(ben, "free", rnd)
    # §G.1 一律拒絕; coordinator ruling (a): a late choice after the round's choice is settled → ALREADY_SUBMITTED
    assert late["type"] == "ERROR" and late["payload"]["code"] == "ALREADY_SUBMITTED", late
    ans = ben.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": "anything"})
    assert ans["type"] == "ERROR" and ans["payload"]["code"] == "ALREADY_SUBMITTED", ans          # ruling (a)
    rows = g.evidence_rows(srv, ben.name)
    reasons = [r for r in rows if "unanswered_reason" in r["_text"]]
    assert len(reasons) == 1 and '"timeout"' in reasons[0]["_text"], rows   # one outcome only


@g08_xfail(OWNER_ROUTE)
def test_skip_then_answer_is_refused(g08):
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    assert g.mode(amy, "skip", rnd)["type"] == "RESULT"
    for m in ("free", "compose", "skip"):
        r = g.mode(amy, m, rnd)
        assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED", (m, r)
    r = amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": "x"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED", r                # ruling (a)
    rows = g.evidence_rows(srv, amy.name)
    assert any('"skipped"' in r["_text"] for r in rows), rows              # §G.1 unanswered_reason skipped


@g08_xfail(OWNER_ROUTE)
def test_nobody_chooses_round_still_resolves_and_next_starts(g08):
    """§G.1 全員未選或都跳過：回合照常結算並進入下一回合，不得卡住、不得無限重抽."""
    srv, o, users, marks = g08(3)
    start_round = g.battle(o, users[0].name)["round"]
    srv.advance(g.TIMEOUT_S + g.READY_GRACE_S + 1)                         # nobody sent ready either
    b = g.battle(o, users[0].name)
    assert b is None or b["round"] == start_round + 1, b
    for u in users:
        rows = g.evidence_rows(srv, u.name)
        assert any('"timeout"' in r["_text"] for r in rows), (u.name, rows)
        assert not any('"verdict": "wrong"' in r["_text"] for r in rows)   # never counted as wrong (§G.1)


@g08_xfail(OWNER_ROUTE)
def test_resends_do_not_restart_clock_or_pay_twice(g08):
    """§G.1 重複的 ready 不重計; §A.1.2 second mode → ALREADY_SUBMITTED; §G.6 不重領 (lights, evidence)."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    g.mode(amy, "ready", rnd)
    srv.advance(12.0)
    g.mode(amy, "ready", rnd)                                              # duplicate ready
    left = g.last_offer(amy, marks[0])
    assert left is None or left.get("left_s") is None or left["left_s"] <= g.TIMEOUT_S - 12
    nq = _choose(amy, "compose", rnd)["next_question"]
    again = g.mode(amy, "free", rnd)
    assert again["type"] == "ERROR" and again["payload"]["code"] == "ALREADY_SUBMITTED"
    before = o.player(amy.name).lights
    first = _answer(o, amy, "compose", nq)
    assert first["type"] == "RESULT"
    dup = amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": g.compose_answer(nq["point_id"])})
    assert dup["type"] == "ERROR" and dup["payload"]["code"] == "ALREADY_SUBMITTED", dup
    answered = [r for r in g.evidence_rows(srv, amy.name) if r.get("verb") == "answered"]
    assert len(answered) == 1, answered
    paid = o.player(amy.name).lights - before
    dup2 = amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": g.compose_answer(nq["point_id"])})
    assert dup2["type"] == "ERROR" and o.player(amy.name).lights - before == paid      # no second payout


# --------------------------------------------------------------------------- leaks

@g08_xfail(OWNER_ROUND)
def test_offer_and_compose_leak_nothing_and_modes_stay_private(g08):
    """§G.2 mode_offer 不得透露題目、重點或證據; §A.2 no order/distractor/criteria; my_mode only in one's own copy."""
    srv, o, (amy, ben, cal), marks = g08(3)
    for u, m in zip((amy, ben, cal), marks):
        for p in g.battle_payloads(u, m):                                  # before choosing: no item content
            assert p.get("next_question") is None and p.get("question") is None, p      # null placeholder is no leak
            assert "point_id" not in str(p.get("mode_offer")), p
    rnd = g.last_offer(amy, marks[0])["round"]
    nq = _choose(amy, "compose", rnd)["next_question"]
    _choose(ben, "free", rnd)
    for u in (amy, ben, cal):
        for path, k in g.walk_keys([f.get("payload") for f in u.frames]):
            assert k not in g.CONTENT_ONLY_KEYS, (u.name, path)            # content-only fields never sent
    assert {e["evidence_id"] for e in nq["evidence"]} >= set(g.compose_answer(nq["point_id"]))
    for u in (ben, cal):                                                   # amy's mode is amy's (§G.1 本人)
        for p in g.battle_payloads(u, 0):
            assert p.get("my_mode") != "compose", (u.name, p)
            assert not [k for _, k in g.walk_keys(p.get("battle")) if k in ("mode", "my_mode")], (u.name, p)


# --------------------------------------------------------------------------- events

@g08_xfail(OWNER_EVENTS)
def test_compose_answer_is_operate_reasoning_not_explain(g08):
    """§A.3: answered.answer_kind = compose, modality = operate; free stays explain."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    nq_a = _choose(amy, "compose", rnd)["next_question"]
    nq_b = _choose(ben, "free", rnd)["next_question"]
    _answer(o, amy, "compose", nq_a)
    _answer(o, ben, "free", nq_b)
    a = [r["_text"] for r in g.evidence_rows(srv, amy.name) if r.get("verb") == "answered"]
    b = [r["_text"] for r in g.evidence_rows(srv, ben.name) if r.get("verb") == "answered"]
    assert a and all('"answer_kind": "compose"' in t and '"modality": "operate"' in t for t in a), a
    assert b and not any('"answer_kind": "compose"' in t for t in b), b


@g08_xfail(OWNER_ROUND)
def test_unapproved_compose_means_no_offer_and_a_non_text_round(tmp_path, monkeypatch):
    """§A.1.1 + §G.2: without approved criteria the whole team gets a non-text type at draw time; no mode_offer."""
    g.compose_packs(tmp_path, monkeypatch, approved=False)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2)
    o, users = g.users_at_boss(srv, 2)
    marks = g.start_battle(users)
    for u, m in zip(users, marks):
        assert g.last_offer(u, m) is None
        assert o.current(u.name)["qtype"] in ("quiz", "scenario", "chain", "fog")
    srv.close()


# --------------------------------------------------------------------------- regression: flags off, general room

@pytest.mark.parametrize("general", [False, True], ids=["ext-flags-off", "general-room"])
def test_flags_off_and_general_room_unchanged(tmp_path, monkeypatch, general):
    """§0: 一般房、舊 Client 與旗標關閉時行為不變. No mode_offer/my_mode ever; EXP_BOSS_MODE is not accepted;
    the boss is beaten exactly as before (fight_boss)."""
    g.copy_pack_file(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)                                          # even with a talk round 1
    srv = g.g08_server(tmp_path, 2, side="off", g08=False)
    try:
        o, users = g.users_at_boss(srv, 2, general=general)
        r = g.mode(users[0], "free", 1)
        assert r["type"] == "ERROR", r
        fight_boss(srv, o, users, g.BOSS)
        for u in users:
            for path, k in g.walk_keys([f.get("payload") for f in u.frames]):
                assert k not in ("mode_offer", "my_mode", "unanswered_reason"), (u.name, path)
    finally:
        srv.close()
