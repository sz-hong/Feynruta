"""--g08-traffic in tools/loadtest.py and its seams in tools/loadserver.py (coordinator, W5 G08).

Each room fights the zone-3 boss after its lab: per player and talk round a choice of compose, free, skip, letting
the clock run out (timeout), or reconnecting before choosing; resends must be refused with ALREADY_SUBMITTED
(docs/plans/w5-g08-contract.md §A.1.2, §G.1, coordinator ruling a). check_db counts duplicate and missing boss
outcomes: per player and talk round exactly one answered (free/compose) or unanswered row (§G.1, SYNC §2.3).
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.tests.test_flow_loadseam import TOKEN, _env
from backend.tests.test_flow_loadtest_cli import FakeLabClient, _args
from tools import loadserver, loadtest


def test_g08_traffic_flag_defaults_off():
    assert _args().g08_traffic is False
    assert _args("--g08-traffic").g08_traffic is True


def test_boss_seams_require_the_token_and_an_island(tmp_path):
    app = loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="1", FEYNRUTA_LOADTEST_TOKEN=TOKEN))
    h = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app) as tc:
        for path, body in (("/_loadtest/boss_ready", {"user": "nobody", "zone": 2}),
                           ("/_loadtest/boss_state", {"user": "nobody"})):
            assert tc.post(path, json=body).status_code == 401
            assert tc.post(path, json=body, headers=h).status_code == 409
        assert tc.post("/_loadtest/room_of", json={"user": "nobody"}).status_code == 401
        r = tc.post("/_loadtest/room_of", json={"user": "nobody"}, headers=h).json()
        assert r["room"] is None and r["connected"] is False and r["grace_room"] is None


# ------------------------------------------------------------------ the boss loop against a scripted server

class BossClient(FakeLabClient):
    """Answers EXP_BOSS_MODE / EXP_ANSWER like the G08 server: a second choice or answer → ALREADY_SUBMITTED."""
    alive = True

    def __init__(self, name, st, script):
        super().__init__(name, st)
        self.script = script

    async def req(self, t, payload, kind=None, timeout=30):
        self.sent.append((t, payload))
        return self.script.reply(self.name, t, payload)

    async def move_to(self, x, z):
        return None


class Script:
    """One talk round (round 1) then one plain round (round 2), then the boss is beaten."""

    def __init__(self, names):
        self.names = names
        self.round = 1
        self.mode = {n: "offered" for n in names}
        self.answered = set()
        self.over = False
        self.waited = set()

    def state(self, user):
        if self.over:
            return {"in_battle": False}
        m = self.mode.get(user) if self.round == 1 else None
        return {"in_battle": True, "round": self.round, "mode": m, "answered": user in self.answered, "alive": True,
                "waiting": len([n for n in self.names if n not in self.answered]),
                "answer": ["e1", "e2"] if m == "compose" else "text"}

    def settle(self):
        if all(n in self.answered for n in self.names):
            self.round += 1
            self.answered = set()
            if self.round > 2:
                self.over = True

    def expire(self):                                     # the server's clock: offered → timeout
        for n in self.names:
            if self.round == 1 and self.mode[n] == "offered" and n not in self.answered:
                self.mode[n] = "timeout"
                self.answered.add(n)
        self.settle()

    def reply(self, user, t, p):
        if t == "EXP_INTERACT":
            return {"type": "RESULT", "payload": {}}
        if t == "EXP_BOSS_MODE":
            if p["mode"] == "ready":
                return {"type": "RESULT", "payload": {"mode_offer": {"round": 1}}}
            if self.mode[user] != "offered" or user in self.answered:
                return {"type": "ERROR", "payload": {"code": "ALREADY_SUBMITTED"}}
            self.mode[user] = p["mode"]
            if p["mode"] == "skip":
                self.answered.add(user)
                self.settle()
            return {"type": "RESULT", "payload": {"my_mode": p["mode"]}}
        if t == "EXP_ANSWER":
            if user in self.answered:
                return {"type": "ERROR", "payload": {"code": "ALREADY_SUBMITTED"}}
            self.answered.add(user)
            self.settle()
            return {"type": "RESULT", "payload": {"result": {}}}
        raise AssertionError(t)


def _boss_room(monkeypatch, plans):
    st = loadtest.LabStats(g08=True)
    names = list(plans)
    script = Script(names)
    cs = [BossClient(n, st, script) for n in names]
    for c in cs:
        c.world = {"encounters": [{"encounter_id": loadtest.G08_BOSS, "x": 0.0, "z": 0.0}]}
    calls = []

    async def seam(method, path, body=None):
        calls.append(path)
        if path == "/_loadtest/boss_state":
            return script.state(body["user"])
        return {}
    args = loadtest.build_parser().parse_args(["--scenario", "lab", "--g08-traffic"])
    room = loadtest.Room(0, cs, st, args, seam)
    monkeypatch.setattr(loadtest, "pick_boss_mode", lambda name, rnd: plans[name])
    monkeypatch.setattr(loadtest.random, "random", lambda: 0.0)              # every optional resend happens

    async def sleep(*a, **k):                                                 # waiting = the server clock moves
        script.expire()
    monkeypatch.setattr(loadtest.asyncio, "sleep", sleep)

    async def reconnect(c):
        st.g08_count("reconnect before choosing")
    room._boss_reconnect = reconnect
    return st, room, cs, calls


def test_boss_loop_choices_resends_and_outcomes(monkeypatch):
    plans = {"a": "compose", "b": "free", "c": "skip", "d": "wait"}
    st, room, cs, calls = _boss_room(monkeypatch, plans)
    out = asyncio.run(room._boss())
    assert out == {("a", "answered"): 1, ("b", "answered"): 1, ("c", "unanswered"): 1, ("d", "unanswered"): 1}
    assert len(st.boss_s) == 1 and 0 <= st.boss_s[0] < loadtest.BOSS_MAX_S       # battle duration recorded
    assert "/_loadtest/boss_ready" in calls
    assert st.errors == {}, st.errors
    sent = {c.name: [p.get("mode") for t, p in c.sent if t == "EXP_BOSS_MODE"] for c in cs}
    assert sent["a"][:2] == ["ready", "compose"] and sent["c"][:2] == ["ready", "skip"]
    assert "free" not in sent["d"] and "compose" not in sent["d"]                 # d lets the clock run out
    assert st.g08_sent["EXP_BOSS_MODE resend:ALREADY_SUBMITTED (expected)"] >= 1  # ruling (a)
    assert st.g08_sent["mode compose"] == 1 and st.g08_sent["mode skip"] == 1 and st.g08_sent["timeout"] == 1
    a_answers = [p["answer"] for t, p in cs[0].sent if t == "EXP_ANSWER"]
    assert a_answers[0] == ["e1", "e2"]                                           # compose answer from the seam


def test_boss_loop_reconnect_before_choosing_then_free(monkeypatch):
    st, room, cs, _ = _boss_room(monkeypatch, {"a": "reconnect", "b": "free"})
    out = asyncio.run(room._boss())
    assert out[("a", "answered")] == 1 and st.g08_sent["reconnect before choosing"] == 1
    assert [p.get("mode") for t, p in cs[0].sent if t == "EXP_BOSS_MODE"][-2:] == ["free", "free"]   # + resend


def test_unexpected_refusal_is_an_error(monkeypatch):
    st, room, cs, _ = _boss_room(monkeypatch, {"a": "free", "b": "free"})

    def refuse(user, t, p):
        return {"type": "ERROR", "payload": {"code": "WRONG_STEP"}}
    cs[0].script.reply = refuse
    asyncio.run(room._boss())
    assert any(k.startswith("EXP_BOSS_MODE:WRONG_STEP") or k.startswith("EXP_INTERACT") for k in st.errors), st.errors
    if any(k.startswith("EXP_BOSS_MODE:WRONG_STEP") for k in st.errors):            # KX4 (W5.18): with a sample
        smp = [x for x in st.samples if x["where"] == "EXP_BOSS_MODE:WRONG_STEP"]
        assert smp and {"state", "reply", "now", "server", "frames", "events"} <= set(smp[0]), st.samples


# ------------------------------------------------------------------ check_db: duplicate and missing boss outcomes

def _db(tmp_path, rows):
    p = tmp_path / "e.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE expedition_evidence (username TEXT, event_id TEXT, session_id INTEGER, verb TEXT, "
                "path TEXT, encounter_id TEXT, attempt_id TEXT, detail TEXT, lab_id TEXT)")
    con.execute("CREATE TABLE exp_lab_actions (session_id INTEGER, username TEXT, lab_id TEXT, action TEXT)")
    con.execute("CREATE TABLE sessions (id INTEGER)")
    con.executemany("INSERT INTO expedition_evidence (username, event_id, session_id, verb, path, encounter_id, "
                    "attempt_id, detail) VALUES (?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(p)


def test_check_db_counts_boss_outcomes(tmp_path):
    rows = [("a", "e1", 1, "answered", "boss", "z2-boss", "t1", json.dumps({"answer_kind": "compose"})),
            ("a", "e2", 1, "answered", "boss", "z2-boss", "t1", json.dumps({"answer_kind": "compose"})),  # dup
            ("b", "e3", 1, "unanswered", None, "z2-boss", None, json.dumps({"round": 1})),
            ("b", "e4", 1, "unanswered", None, "z2-boss", None, json.dumps({"round": 1})),                # dup
            ("c", "e5", 1, "unanswered", None, "z2-boss", None, json.dumps({"round": 1}))]
    expect = {"a": {"answered": 2}, "b": {"unanswered": 1}, "c": {"unanswered": 2}, "d": {"answered": 1}}
    out = loadtest.check_db(_db(tmp_path, rows), [], g08_expect=expect)
    assert out["g08_duplicate_answered"] == 1 and out["g08_duplicate_unanswered"] == 1
    # distinct outcomes, so a duplicate never hides a missing one: a 1 of 2, c 1 of 2, d 0 of 1 → 3 missing
    assert out["g08_missing"] == 3
    assert out["g08_answered_rows"] == 2 and out["g08_unanswered_rows"] == 3


def test_kept_island_with_the_boss_beaten_is_skipped(monkeypatch):
    """--w4-traffic alternates fresh: false; a kept island may already have the zone-3 boss opened."""
    st, room, cs, calls = _boss_room(monkeypatch, {"a": "free", "b": "free"})

    async def seam(method, path, body=None):
        calls.append(path)
        return {"opened": True}
    room.seam = seam
    assert asyncio.run(room._boss()) == {}
    assert not any(t == "EXP_INTERACT" for c in cs for t, _ in c.sent) and st.errors == {}
    assert st.g08_sent == {"boss already beaten (kept island)": 1}


def test_no_resend_after_the_last_skip_settled_the_round(monkeypatch):
    """The last player's skip settles the round; a resend then names a past round (WRONG_STEP by ruling a), so the
    client does not send it (seen as EXP_BOSS_MODE resend:WRONG_STEP ×3 in the first 50-room run)."""
    st, room, cs, _ = _boss_room(monkeypatch, {"a": "free", "b": "skip"})
    asyncio.run(room._boss())
    assert [p.get("mode") for t, p in cs[1].sent if t == "EXP_BOSS_MODE"] == ["ready", "skip"]
    assert st.errors == {}


def test_choice_after_own_deadline_counts_the_servers_timeout(monkeypatch):
    """A slow reconnect can land after the player's own deadline: the server records the timeout and may settle the
    round, so the late choice is refused (ALREADY_SUBMITTED, or WRONG_STEP once the round moved on; ruling a).
    The client counts the server's unanswered row instead of an error (G3: 1 such race, DB had one row more)."""
    st, room, cs, _ = _boss_room(monkeypatch, {"a": "reconnect", "b": "free"})
    script = cs[0].script

    async def late(c):                                     # a's own deadline passes while it reconnects
        script.mode["a"] = "timeout"
        script.answered.add("a")
        script.settle()
    room._boss_reconnect = late
    out = asyncio.run(room._boss())
    assert out[("a", "unanswered")] == 1 and st.errors == {}, (out, st.errors)
    assert st.g08_sent["late choice after own deadline (expected)"] == 1



def test_choice_past_deadline_before_the_timer_counts_the_timeout(monkeypatch):
    """SOAK (stalled server): the choice lands after a's own deadline but before the server's timer ran. The server
    refuses it (ALREADY_SUBMITTED, deadline check) while a still reads `offered`; the timer then writes the timeout
    (test_flow_g08_late_choice.py pins the server side). The client waits for that and counts it as the late choice."""
    st, room, cs, _ = _boss_room(monkeypatch, {"a": "free", "b": "free"})
    script = cs[0].script
    plain = script.reply

    def reply(user, t, p):
        if t == "EXP_BOSS_MODE" and user == "a" and p["mode"] == "free" and script.mode["a"] == "offered":
            return {"type": "ERROR", "payload": {"code": "ALREADY_SUBMITTED"}}     # deadline passed, timer not yet
        return plain(user, t, p)
    script.reply = reply
    out = asyncio.run(room._boss())
    assert st.errors == {}, st.errors
    assert out[("a", "unanswered")] == 1                     # one outcome for a: the server's timeout
    assert st.g08_sent["late choice after own deadline (expected)"] >= 1   # (the fake clock also times out b)


# ------------------------------------------------------------------ --g08-blind: state from received frames only

def _feed(lc, u, since):
    """Same dispatch as LabClient._read for the frames the blind state uses."""
    u.drain()
    for f in u.frames[since:]:
        if f.get("type") == "EXP_WORLD" and hasattr(lc, "boss_world"):
            lc.boss_world()
        if f.get("type") in ("RESULT", "ERROR", "EXP_BATTLE") and isinstance(f.get("payload"), dict):
            lc.boss_seen(f["payload"])
    return len(u.frames)


def test_blind_state_matches_the_server_through_a_talk_round(tmp_path, monkeypatch):
    """The message-derived state equals the server's (seam) view at each step: offer, choice, answer, next round."""
    from backend.tests import flow_g08 as g
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2)
    try:
        o, (amy, ben) = g.users_at_boss(srv, 2)
        marks = g.start_battle([amy, ben])
        st = loadtest.LabStats(g08=True)
        la, lb = loadtest.LabClient(amy.name, st, None, "ws://x", "pw"), loadtest.LabClient(ben.name, st, None, "ws://x", "pw")
        ia, ib = _feed(la, amy, marks[0]), _feed(lb, ben, marks[1])

        def truth(user):
            b = o.current(user)["battle"]
            m = (b.get("modes") or {}).get(user)
            return b["round"] + 1, (m or {}).get("state"), user in b["answered"]
        for lc, u in ((la, amy), (lb, ben)):
            s = lc.boss_state()
            assert (s["round"], s["mode"], s["answered"]) == truth(u.name) == (1, "offered", False), s
            assert s["answer"] is None                                          # no item before choosing (§G.2)
        r = amy.ok("EXP_BOSS_MODE", {"encounter_id": g.BOSS, "round": 1, "mode": "compose"})
        ia = _feed(la, amy, ia)
        s = la.boss_state()
        assert s["mode"] == "compose" and len(s["answer"]) == r["next_question"]["slots"], s
        assert amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 2, "answer": s["answer"]})["type"] == "RESULT"
        la.bdone.add(1)
        assert la.boss_state()["answered"] is True
        ben.ok("EXP_BOSS_MODE", {"encounter_id": g.BOSS, "round": 1, "mode": "skip"})
        ia, ib = _feed(la, amy, ia), _feed(lb, ben, ib)
        assert lb.bmode[1] == "skip"                                          # ben's skip settled round 1
        for lc, u in ((la, amy), (lb, ben)):                                  # round 2 started for both
            cur = o.current(u.name)
            if cur is None or "battle" not in cur:
                assert not lc.boss_state()["in_battle"]
                continue
            s = lc.boss_state()
            assert (s["round"], s["answered"]) == truth(u.name)[::2], (s, truth(u.name))
            assert s["answer"] is not None or s["mode"] == "offered"           # the new round's item is known
    finally:
        srv.close()


@pytest.mark.parametrize("q,check", [
    ({"mode": "compose", "evidence": [{"evidence_id": f"e{i}"} for i in range(4)], "slots": 3},
     lambda a: isinstance(a, list) and len(a) == 3 and len(set(a)) == 3),
    ({"type": "fog", "sentences": [{"sentence_id": "s1"}], "reason_choices": ["x", "y"]},
     lambda a: a["sentence_id"] == "s1" and a["choice"] in (0, 1)),
    ({"type": "fog", "sentences": [{"sentence_id": "s1"}], "reason_choices": []}, lambda a: a["choice"] is None),
    ({"type": "chain", "cards": [{"card_id": "c1"}, {"card_id": "c0"}]}, lambda a: a == ["c1", "c0"]),
    ({"type": "quiz", "choices": ["對", "錯"]}, lambda a: a in (0, 1)),
    ({"type": "talk"}, lambda a: isinstance(a, str) and a),
    (None, lambda a: a is None),
])
def test_blind_answer_has_the_item_shape(q, check):
    assert check(loadtest.blind_answer(q))


def test_g08_blind_flag():
    assert _args().g08_blind is False and _args("--g08-traffic", "--g08-blind").g08_blind is True


def test_blind_state_reads_the_new_round_from_the_last_answerers_result():
    """The player whose answer settles the round gets the next round (battle, mode_offer) inside RESULT.result.
    B1 (50 rooms, --g08-blind) missed it and let 447 offers time out unseen before this fix."""
    st = loadtest.LabStats(g08=True)
    lc = loadtest.LabClient("amy01", st, None, "ws://x", "pw")
    lc.boss_seen({"battle": {"round": 1, "members": [{"user": "amy01", "alive": True, "answered": False}],
                             "waiting": ["amy01"]}, "mode_offer": {"round": 1}})
    lc.bdone.add(1)
    lc.boss_seen({"result": {"encounter_id": "z2-boss", "verdict": "ok",
                             "battle": {"round": 2, "members": [{"user": "amy01", "alive": True, "answered": False}],
                                        "waiting": ["amy01"]},
                             "mode_offer": {"round": 2, "options": ["free", "compose"]}}})
    s = lc.boss_state()
    assert (s["round"], s["mode"], s["answered"]) == (2, "offered", False), s


def test_unfinished_battle_records_a_sample_with_client_and_server_state(monkeypatch):
    """A battle that runs past BOSS_MAX_S is a non-injected error (§11.3 row 5); the sample must say who was still in
    the battle and what the server thought (seam boss_state, even in blind mode), so the error can be classified."""
    st, room, cs, calls = _boss_room(monkeypatch, {"a": "free", "b": "free"})
    monkeypatch.setattr(loadtest, "BOSS_MAX_S", 0)
    asyncio.run(room._boss())
    assert st.errors == {"g08: boss battle did not finish": 1}
    smp = [x for x in st.samples if x["where"] == "g08: boss battle did not finish"]
    assert len(smp) == 1
    assert [c["user"] for c in smp[0]["clients"]] == ["a", "b"]
    assert all("alive" in c and "server" in c and "client" in c and "frames" in c and "events" in c
               for c in smp[0]["clients"])
    assert "/_loadtest/boss_state" in calls and smp[0]["clients"][0]["server"] is not None


def test_blind_state_after_a_reconnect_follows_the_server(tmp_path, monkeypatch):
    """RP2 (W5.17): a player kicked after settling its round left the battle on the server, got no battle frame on
    reconnect, and the blind state stayed in the battle until BOSS_MAX_S. Since W5u the server keeps a settled player
    in the battle until the round settles (SPEC-EXP-SYNC §9.4), so both come back in, each from its copy. On reconnect the server sends EXP_WORLD and,
    only for a player it kept in the battle, the EXP_BATTLE copy after it (game.py on_reconnect, boss_on_reconnect;
    specs/protocol.md "重連"). The real client drops its battle on EXP_WORLD (client/app.py _track_battle); so must
    the blind state, and take the battle back from that copy."""
    from backend.tests import flow_g08 as g
    from backend.tests import flow_w4 as w
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 3)
    try:
        o, (amy, ben, cal) = g.users_at_boss(srv, 3)
        marks = g.start_battle([amy, ben, cal])
        st = loadtest.LabStats(g08=True)
        la, lb = (loadtest.LabClient(u.name, st, None, "ws://x", "pw") for u in (amy, ben))
        ia, ib = _feed(la, amy, marks[0]), _feed(lb, ben, marks[1])
        assert la.boss_state()["in_battle"] and lb.boss_state()["mode"] == "offered"
        amy.ok("EXP_BOSS_MODE", {"encounter_id": g.BOSS, "round": 1, "mode": "skip"})   # amy settled round 1
        la.bdone.add(1)
        ia = _feed(la, amy, ia)
        w.reconnect(srv, amy, gap=0.5)
        w.reconnect(srv, ben, gap=0.5)                                    # ben has not chosen: kept (G08 A.5)
        ia, ib = _feed(la, amy, ia), _feed(lb, ben, ib)
        in_srv = {u.name: bool((o.current(u.name) or {}).get("battle")) for u in (amy, ben)}
        assert in_srv == {amy.name: True, ben.name: True}, in_srv     # W5u: a settled player is kept too (§9.4)
        sa = la.boss_state()
        assert sa["in_battle"] and sa["round"] == 1 and sa["mode"] == "skip" and sa["answered"], sa   # from the copy
        s = lb.boss_state()
        assert s["in_battle"] and s["round"] == 1 and s["mode"] == "offered" and not s["answered"], s
    finally:
        srv.close()


def test_blind_state_leaves_the_battle_on_a_world_without_a_battle_copy(tmp_path, monkeypatch):
    """The drop half of RP2, kept after W5u: when the server did not keep the player in the battle, the reconnect
    brings EXP_WORLD and no EXP_BATTLE copy (game.py on_reconnect; specs/protocol.md "重連"), and the real client has
    dropped its battle (client/app.py _track_battle). The blind state must not stay in the battle."""
    from backend.tests import flow_g08 as g
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2)
    try:
        o, (amy, ben) = g.users_at_boss(srv, 2)
        marks = g.start_battle([amy, ben])
        la = loadtest.LabClient(amy.name, loadtest.LabStats(g08=True), None, "ws://x", "pw")
        _feed(la, amy, marks[0])
        assert la.boss_state()["in_battle"]
        la.boss_world()                                                   # a world snapshot with no copy after it
        assert la.boss_state() == {"in_battle": False}
    finally:
        srv.close()


class SoloScript(Script):
    """Solo battle (specs/protocol.md G08: one member → no mode timeout, left_s null): the clock never times out."""

    def state(self, user):
        out = super().state(user)
        if out.get("in_battle"):
            out["members"] = len(self.names)
        return out

    def expire(self):
        if len(self.names) >= 2:
            super().expire()
        else:
            self.settle()


def test_solo_battle_never_waits_for_a_timeout_that_does_not_exist(monkeypatch):
    """Lab-engine suspect 1: a one-member battle has no mode deadline, so a "wait" plan would never end the round.
    A real player acts; the tool must too (it chooses free instead and counts that)."""
    st, room, cs, calls = _boss_room(monkeypatch, {"a": "wait"})
    script = SoloScript(["a"])
    cs[0].script = script
    seam = room.seam

    async def solo_seam(method, path, body=None):
        if path == "/_loadtest/boss_state":
            return script.state(body["user"])
        return await seam(method, path, body)
    room.seam = solo_seam

    async def sleep(*a, **k):
        script.expire()
    monkeypatch.setattr(loadtest.asyncio, "sleep", sleep)
    monkeypatch.setattr(loadtest, "BOSS_MAX_S", 2)
    out = asyncio.run(room._boss())
    assert st.errors == {}, st.errors
    assert out[("a", "answered")] == 1
    assert st.g08_sent.get("wait -> free (solo battle has no mode timeout)") == 1


def test_blind_state_knows_a_solo_battle(tmp_path, monkeypatch):
    """The server side of suspect 1: a one-member battle offers the mode with left_s null and never times out."""
    from backend.tests import flow_g08 as g
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 1)
    try:
        o, (amy,) = g.users_at_boss(srv, 1)
        marks = g.start_battle([amy])
        la = loadtest.LabClient(amy.name, loadtest.LabStats(g08=True), None, "ws://x", "pw")
        _feed(la, amy, marks[0])
        s = la.boss_state()
        assert s["in_battle"] and s["mode"] == "offered" and s["members"] == 1, s
        srv.advance(60)
        _feed(la, amy, marks[0])
        assert la.boss_state()["mode"] == "offered"                        # no timeout in a solo battle
    finally:
        srv.close()


def test_state_read_before_a_reconnect_is_not_acted_on(monkeypatch):
    """KX4 (W5.18) candidate: the loop reads every member's state, then acts member by member. If a member is kicked
    and reconnects in between, the server may have released it (game.py on_disconnect) and the state is stale; acting
    on it is refused (WRONG_STEP). A real client has dropped its battle on EXP_WORLD by then. The tool re-reads."""
    st, room, cs, calls = _boss_room(monkeypatch, {"a": "free", "b": "free"})
    a, b = cs
    room.clients = [b, a]                                                    # b acts first
    script = a.script
    released = set()
    real_b_req, real_a_req = b.req, a.req

    async def b_req(t, payload, kind=None, timeout=30):
        if t == "EXP_ANSWER" and script.round == 2 and "a" not in released:  # a is kicked + back while b answers
            released.add("a")
            a.opens_n = getattr(a, "opens_n", 0) + 1
            script.names.remove("a")
        return await real_b_req(t, payload, kind, timeout)

    async def a_req(t, payload, kind=None, timeout=30):
        if "a" in released and t in ("EXP_BOSS_MODE", "EXP_ANSWER"):
            a.sent.append((t, payload))
            return {"type": "ERROR", "payload": {"code": "WRONG_STEP"}}
        return await real_a_req(t, payload, kind, timeout)
    b.req, a.req = b_req, a_req
    real_state = script.state
    script.state = lambda user: {"in_battle": False} if user in released else real_state(user)
    asyncio.run(room._boss())
    assert st.errors == {}, st.errors
    assert st.g08_sent.get("state stale after a reconnect (re-read)") == 1


def test_member_kicked_while_the_rally_filled_is_left_out_not_an_error(monkeypatch):
    """KY1 (W5.18): a member offline (kicked, in grace) when the others gathered is not needed (coop._rally_check:
    「所有在線的人都到了」), so the battle starts without it and its EXP_INTERACT gets BUSY. That follows from the
    injected kick: count it and fight without that member. Without an injected close it stays an error."""
    for injected in (True, False):
        st, room, cs, calls = _boss_room(monkeypatch, {"a": "free", "b": "free"})
        a, b = cs
        a.script.names.remove("b")                                        # the server's battle has a only
        real = b.req

        async def b_req(t, payload, kind=None, timeout=30):
            if t == "EXP_INTERACT":
                return {"type": "ERROR", "payload": {"code": "BUSY"}}
            return await real(t, payload, kind, timeout)
        b.req = b_req
        if injected:
            b.expect_injected_close(loadtest.KICK_CODE)                   # kicked just before the boss
        out = asyncio.run(room._boss())
        if injected:
            assert st.errors == {}, st.errors
            assert st.g08_sent.get("kicked while the rally filled: left out (expected)") == 1
            assert out[("a", "answered")] == 1 and ("b", "answered") not in out
        else:
            assert st.errors == {"EXP_INTERACT boss:BUSY": 1}, st.errors
