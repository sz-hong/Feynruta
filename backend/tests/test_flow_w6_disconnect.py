"""W6-10 item 3 (qa-security): boss disconnect / reconnect timing, duplicate sends, two people leaving in turns,
and a failed or lost write on the final win when everyone leaves at once.

Real Server in process (flow_harness: create_app + Database + ExpeditionGame, FakeAI, fake clock, fixed map seeds);
question types pinned (flow_w6.pin_rounds). Rules: SPEC-EXP-SYNC §9.4 (ALREADY_SUBMITTED for a settled step),
§9.4.1 (keep until grace, shared per-round budget, pause on return, no reset, sitting out), §9.6 (write, STORAGE_RETRY,
commit marker, room end waits for the unwritten / unreconciled write).
"""
from __future__ import annotations

import json
import time

import pytest

from backend.tests import flow_g08 as g
from backend.tests.flow_w6 import pin_rounds

BOSS = g.BOSS
WAIT = 10.0


def _battle(o, u):
    return g.battle(o, u.name)


def _answer(u, o, correct=True):
    return u.req("EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(u.name, correct)})


def _setup(tmp_path, monkeypatch, n, first="quiz", g08=False):
    g.compose_packs(tmp_path, monkeypatch)
    pin_rounds(monkeypatch, first)
    srv = g.g08_server(tmp_path, n, g08=g08)
    o, users = g.users_at_boss(srv, n)
    g.start_battle(users)
    return srv, o, users


def _ev(srv, user, verb):
    return [json.loads(r[0] or "{}") for r in
            srv.rows("SELECT detail FROM expedition_evidence WHERE username=? AND verb=?", user, verb)]


@pytest.fixture
def three(tmp_path, monkeypatch):
    srv, o, users = _setup(tmp_path, monkeypatch, 3)
    yield srv, o, users
    srv.close()


# ------------------------------------------------------------------ grace boundary (§9.4.1 保留)

@pytest.mark.parametrize("gap,kept", [(59.9, True), (60.0, False)])
def test_back_just_inside_grace_is_kept_and_at_grace_end_is_out(three, gap, kept):
    """§9.4.1: kept (alive) until the island's grace `grace_sec` (60) ends; then `_battle_leave`, no loss. Back at
    59.9 s: still a participant (sitting out after the budget, a question next round); at 60.0 s: out."""
    srv, o, (amy, ben, cal) = three
    hp0 = o.player(ben.name).hp
    lights0 = o.player(ben.name).lights
    ben.disconnect()
    srv.advance(gap)
    b = _battle(o, amy)
    assert (ben.name in b["alive"]) is kept, (gap, b["alive"])
    m = ben.mark()
    ben.connect()
    ben.barrier()
    copies = [f["payload"] for f in ben.frames[m:] if f.get("type") == "EXP_BATTLE"]
    if kept:
        assert copies and copies[-1].get("encounter_id") == BOSS
    else:
        assert not [c for c in copies if c.get("battle") and not c["battle"].get("won")], copies
    if kept:
        assert (o.player(ben.name).hp, o.player(ben.name).lights) == (hp0, lights0)       # no loss (W6-R8)
    else:                                                              # left the island: his save, no loss
        st = json.loads(srv.rows("SELECT state FROM expedition_saves WHERE username=?", ben.name)[0][0])
        assert (st["hp"], st["lights"]) == (hp0, lights0)
    assert _ev(srv, ben.name, "answered") == []


# ------------------------------------------------------------------ back before the budget ends

def test_back_before_the_budget_ends_answers_normally_and_counts(three):
    """§9.4.1 本回合 + W6-2 "回來": back at 9.9 s of the 10 s budget → stop the clock, answer normally; the answer
    counts (damage, evidence) and no `unanswered` is written."""
    srv, o, (amy, ben, cal) = three
    hp0 = _battle(o, amy)["hp"]
    ben.disconnect()
    for u in (amy, cal):
        assert _answer(u, o)["type"] == "RESULT"
    srv.advance(WAIT - 0.1)
    ben.connect()
    ben.barrier()
    assert _answer(ben, o)["type"] == "RESULT"
    srv.settle()
    b = _battle(o, amy)
    assert b["round"] == 1 and b["hp"] == hp0 - 3, (b["round"], b["hp"])
    assert _ev(srv, ben.name, "unanswered") == []
    waited = _ev(srv, amy.name, "boss_waited")
    assert len(waited) == 1 and 9000 <= waited[0].get("offline_wait_ms", 0) <= WAIT * 1000, waited


# ------------------------------------------------------------------ duplicate sends

def test_duplicate_answer_back_to_back_counts_once(three):
    """§9.4 "截止之後才到的選擇回 ALREADY_SUBMITTED" / §9.6 (重送的答案得 ALREADY_SUBMITTED): the same answer sent twice
    without waiting → RESULT then ALREADY_SUBMITTED; the round's damage counts it once."""
    srv, o, (amy, ben, cal) = three
    hp0 = _battle(o, amy)["hp"]
    ans = {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(amy.name)}
    r1, r2 = 9001, 9002
    amy.send_raw({"type": "EXP_ANSWER", "req_id": r1, "payload": ans})
    amy.send_raw({"type": "EXP_ANSWER", "req_id": r2, "payload": ans})
    a, b = amy.reply(r1), amy.reply(r2)
    assert a["type"] == "RESULT" and b["type"] == "ERROR" and b["payload"]["code"] == "ALREADY_SUBMITTED", (a, b)
    for u in (ben, cal):
        assert _answer(u, o)["type"] == "RESULT"
    srv.settle()
    assert _battle(o, amy)["hp"] == hp0 - 3


def test_resend_after_reconnect_is_already_submitted(three):
    """Answer, drop, reconnect, send the same answer again (a Client resending an unacknowledged answer) →
    ALREADY_SUBMITTED; nothing counted twice; the reconnect copy says answered."""
    srv, o, (amy, ben, cal) = three
    hp0 = _battle(o, amy)["hp"]
    ans = {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(amy.name)}
    assert amy.req("EXP_ANSWER", ans)["type"] == "RESULT"
    amy.disconnect()
    srv.advance(1)
    m = amy.mark()
    amy.connect()
    amy.barrier()
    copy = [f["payload"] for f in amy.frames[m:] if f.get("type") == "EXP_BATTLE"][-1]
    me = [x for x in copy["battle"]["members"] if x["user"] == amy.name]
    assert me[0]["answered"] is True, copy
    r = amy.req("EXP_ANSWER", ans)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED", r
    for u in (ben, cal):
        assert _answer(u, o)["type"] == "RESULT"
    srv.settle()
    assert _battle(o, amy)["hp"] == hp0 - 3


def test_duplicate_mode_choice_is_already_submitted(tmp_path, monkeypatch):
    """G08 §G.1 / §9.4 table: a choice for a round already chosen → ALREADY_SUBMITTED, the first choice stays."""
    srv, o, (amy, ben) = _setup(tmp_path, monkeypatch, 2, first="talk", g08=True)
    try:
        assert g.mode(amy, "compose", 1)["type"] == "RESULT"
        r = g.mode(amy, "free", 1)
        assert r["type"] == "ERROR" and r["payload"]["code"] == "ALREADY_SUBMITTED", r
        assert _battle(o, amy)["modes"][amy.name]["state"] == "compose"
    finally:
        srv.close()


# ------------------------------------------------------------------ two people leaving in turns

def test_two_leave_in_turns_share_one_budget_without_reset(three):
    """§9.4.1: one budget per round for the team; it runs only when every online participant has settled; stops when
    someone comes back; resumes without reset. ben drops, amy answers, cal drops (both offline, budget runs 4 s), ben
    is back (stops), ben answers (only cal offline: resumes), 6 s later cal is unanswered/disconnected: 10 s in all.
    Next round cal sits out; back, the round after gives him a question."""
    srv, o, (amy, ben, cal) = three
    ben.disconnect()
    assert _answer(amy, o)["type"] == "RESULT"
    cal.disconnect()
    srv.advance(4)
    ben.connect()
    ben.barrier()
    srv.advance(3)                                         # paused: ben online and not settled
    assert _battle(o, amy)["round"] == 0
    assert _answer(ben, o)["type"] == "RESULT"
    srv.advance(WAIT - 4 - 0.1)
    assert _battle(o, amy)["round"] == 0                   # 9.9 s used: not yet
    srv.advance(0.2)
    b = _battle(o, amy)
    assert b["round"] == 1 and cal.name in (b.get("out") or ()), (b["round"], b.get("out"))
    un = _ev(srv, cal.name, "unanswered")
    assert len(un) == 1 and un[0].get("unanswered_reason") == "disconnected", un
    assert _ev(srv, ben.name, "unanswered") == []
    waited = _ev(srv, amy.name, "boss_waited")
    assert len(waited) == 1 and waited[0].get("offline_wait_ms") == int(WAIT * 1000), waited
    cal.connect()
    cal.barrier()
    for u in (amy, ben):
        assert _answer(u, o)["type"] == "RESULT"
    srv.settle()
    b = _battle(o, amy)
    if b is not None and not b["over"]:
        assert cal.name not in (b.get("out") or ()) and o.player(cal.name).current.get("question") is not None


def test_whole_team_offline_in_turns_nothing_advances_until_grace(tmp_path, monkeypatch):
    """§9.4.1 全員離線: with no online participant the budget does not run and the round does not advance; the last
    one back resumes. amy drops, then ben drops 5 s later; 30 s pass; amy back: the round is still round 1."""
    srv, o, (amy, ben) = _setup(tmp_path, monkeypatch, 2)
    try:
        amy.disconnect()
        srv.advance(5)
        ben.disconnect()
        srv.advance(30)
        b = _battle(o, amy)
        assert b["round"] == 0 and set(b["alive"]) == {amy.name, ben.name}
        amy.connect()
        amy.barrier()
        assert _answer(amy, o)["type"] == "RESULT"
        srv.advance(WAIT + 0.1)                            # ben still offline: budget runs now, then unanswered
        assert _battle(o, amy)["round"] == 1
        assert len(_ev(srv, ben.name, "unanswered")) == 1
    finally:
        srv.close()


# ------------------------------------------------------------------ final win: failed / lost write, everyone leaves

def _to_final_round(srv, o, users):
    """Both answer correctly until one more round wins (boss hp <= the team's damage per round)."""
    while _battle(o, users[0])["hp"] > len(users):
        for u in users:
            assert _answer(u, o)["type"] == "RESULT"
        srv.settle()


def _outcome(srv, names):
    out = {}
    for n in names:
        st = json.loads(srv.rows("SELECT state FROM expedition_saves WHERE username=?", n)[0][0])
        out[n] = {"lights": st.get("lights"), "hp": st.get("hp"),
                  "xp": sorted(srv.rows("SELECT reason_code, amount FROM xp_ledger WHERE username=?", n)),
                  "evidence": sorted(r[0] for r in srv.rows(
                      "SELECT verb FROM expedition_evidence WHERE username=? AND encounter_id=?", n, BOSS))}
    out["sessions"] = srv.rows("SELECT COUNT(*), SUM(ended_at IS NOT NULL) FROM sessions")
    out["boss_rows"] = srv.rows("SELECT COUNT(*) FROM boss_battles")
    return out


def _final_win(tmp_path, monkeypatch, fault: str, times: int):
    srv, o, (amy, ben) = _setup(tmp_path, monkeypatch, 2)
    names = [amy.name, ben.name]
    try:
        _to_final_round(srv, o, [amy, ben])
        assert _answer(amy, o)["type"] == "RESULT"
        if fault:
            setattr(srv.hub.db, fault, times)
        r = _answer(ben, o)                                  # the winning answer
        for u in (ben, amy):                                 # everyone leaves at once
            u.send_raw({"type": "LEAVE_ROOM", "req_id": 7777, "payload": {}})
        for u in (amy, ben):
            u.reply(7777)
        for _ in range(times + 3):
            srv.advance(srv.settings.storage_retry_s + 0.1)
        srv.settle()
        # Two writers finish on their own after the last one leaves: the close-out (end_session) in the retry task, and
        # the visit report (which carries the 'expedition' XP, SYNC §11.5) in the background. Read after both.
        give_up = time.monotonic() + 10
        while srv.rows("SELECT COUNT(*) FROM sessions WHERE ended_at IS NULL")[0][0] and time.monotonic() < give_up:
            srv.tick()
        srv.call(srv.hub.flush_reports)
        return r, _outcome(srv, names)
    finally:
        srv.close()


@pytest.mark.parametrize("fault,times", [("_fault", 1), ("_fault", 3), ("_lost", 1)],
                         ids=["failed-once", "failed-3x", "lost-notice"])
def test_failed_or_lost_write_on_the_final_win_when_everyone_leaves(tmp_path, monkeypatch, fault, times):
    """§9.6 收尾 ("房間收尾（XP、結束場次）等未核對與未寫入的那一筆處理完才做"; "over 那一筆也一樣"; _final_retry):
    the winning answer's write fails (or commits with the notice lost) and both players leave at once. After the
    retries: lanterns, HP, XP rows and boss evidence equal a run with no fault; the session ended once; the battle
    row is gone."""
    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    _r0, ref = _final_win(ref_dir, monkeypatch, "", 0)
    monkeypatch.undo()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    r, got = _final_win(run_dir, monkeypatch, fault, times)
    assert r["type"] == "RESULT" or r["payload"].get("code") == "STORAGE_RETRY", r
    assert got == ref, json.dumps({"got": got, "ref": ref}, ensure_ascii=False, default=str)
    assert ref["sessions"] == [(1, 1)] and ref["boss_rows"] == [(0,)]
