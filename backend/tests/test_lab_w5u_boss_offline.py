"""W5u: a boss participant who already settled the round and goes offline (SPEC-EXP-SYNC §9.4, specs/protocol.md
G08 「重連」「已作答者照現行等待結算」, specs/expedition.md §6.1).

With boss modes on, a participant who has settled this round (free/compose answer, skip, timeout, or a non-talk
answer) and goes offline stays in the battle until the round settles: back before settlement → still in, and gets
the battle copy; still offline at settlement → leaves then (boss_drop_disconnected). Never delays the others (they
are already in `answered`). Unchanged: undecided / chosen-but-unanswered talk rounds (kept), an unanswered
non-talk participant (leaves at once), an explicit leave, boss modes off (leaves at once).

W6-2 (SPEC-EXP-SYNC §9.4.1) supersedes the "leaves at settlement / at once" parts in every exp_ai room: the
participant stays until grace and sits out later rounds; those assertions are updated below.

Deterministic: FakeAI, the FlowServer FakeClock, fixed map seeds, round 1 pinned to a talk round.
"""
from __future__ import annotations

import json

import pytest

from backend.game.base import to_user
from backend.game.expedition.coop import BOSS_MAX_ROUNDS
from backend.tests import flow_g08 as g
from backend.tests import flow_w4 as w
from backend.tests.flow_harness import FlowUser

GRACE = 60.0                                           # Settings.grace_sec default


def _srv(tmp_path, monkeypatch, n: int = 3, g08: bool = True, sub: str = ""):
    if not (tmp_path / "packs").exists():
        g.compose_packs(tmp_path, monkeypatch)
        g.pin_talk_first(monkeypatch)
    base = tmp_path / sub if sub else tmp_path
    base.mkdir(exist_ok=True)
    srv = g.g08_server(base, n, g08=g08)
    o, users = g.users_at_boss(srv, n)
    g.start_battle(users)
    return srv, o, users


def _b(o, users):
    return g.battle(o, users[0].name)


def _answer(o, u, correct: bool = True, level: int = 1) -> dict:
    r = u.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": level, "answer": o.answer_for(u.name, correct)})
    assert r["type"] == "RESULT", (u.name, r)
    return r["payload"]


def _settle_talk(srv, o, u, how: str) -> None:
    """Settle round 1 (a talk round) for u: skip, or choose free/compose and answer it correctly."""
    if how == "skip":
        assert g.mode(u, "skip", 1)["type"] == "RESULT"
        return
    g.mode(u, "ready", 1)
    r = g.mode(u, how, 1)
    assert r["type"] == "RESULT", r
    nq = r["payload"]["next_question"]
    ans = g.compose_answer(nq["point_id"]) if how == "compose" else o.answer_for(u.name)
    r = u.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": ans})
    assert r["type"] == "RESULT", r
    srv.settle()                                       # free: FakeAI verdict
    for x in srv.users.values():
        x.drain()


def _to_round2(o, users) -> dict:
    """Everyone skips the talk round 1 → round 2 is not a talk round (no two same types in a row)."""
    for u in users:
        assert g.mode(u, "skip", 1)["type"] == "RESULT"
    b = _b(o, users)
    assert b["round"] == 1 and not b.get("modes"), b.get("modes")
    return b


def _copies(frames, since: int = 0) -> list[dict]:
    return [f["payload"] for f in frames[since:] if f.get("type") == "EXP_BATTLE" and f["payload"].get("encounter")]


# --------------------------------------------------------------------------- talk round, settled, offline

@pytest.mark.parametrize("how", ["skip", "compose", "free"])
def test_ac_w5u_1_settled_talk_player_offline_stays_until_settlement_and_counts(tmp_path, monkeypatch, how):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _b(o, [amy])
        hp0 = b["hp"]
        _settle_talk(srv, o, amy, how)
        dmg = b["answered"][amy.name]["damage"]
        amy.disconnect()
        assert amy.name in b["alive"] and amy.name in b["answered"] and amy.name not in b["left"]
        assert b["round"] == 0
        assert o.player(amy.name).current["battle"] is b
        assert g.mode(ben, "skip", 1)["type"] == "RESULT"
        assert g.mode(cal, "skip", 1)["type"] == "RESULT"
        assert b["round"] == 1                                         # settled; amy did not hold it up
        assert b["hp"] == hp0 - dmg                                    # her answer counted in the settlement
        # W6-2（SYNC §9.4.1）：still offline at settlement → stays until grace, sits out the next round
        assert amy.name in b["alive"] and amy.name in b["out"] and amy.name not in b["left"]
        assert o.player(amy.name).current["battle"] is b
    finally:
        srv.close()


def test_ac_w5u_2_settled_player_back_before_settlement_is_in_and_gets_the_copy(tmp_path, monkeypatch):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _b(o, [amy])
        assert g.mode(amy, "skip", 1)["type"] == "RESULT"
        snap = w.reconnect(srv, amy, gap=0.5)
        assert amy.name in b["alive"], "settled player left the battle on a 0.5 s disconnect"
        cps = _copies(snap)
        assert len(cps) == 1 and cps[0]["battle"]["round"] == 1 and cps[0]["unanswered"]["reason"] == "skipped"
        types = [f["type"] for f in snap]
        assert types.index("EXP_BATTLE") > types.index("EXP_WORLD")
        m = amy.mark()
        g.mode(ben, "skip", 1)
        g.mode(cal, "skip", 1)
        amy.drain()
        nxt = [f["payload"] for f in amy.frames[m:] if f["type"] == "EXP_BATTLE"]
        assert nxt and nxt[-1].get("next_question") is not None and amy.name in b["alive"]
    finally:
        srv.close()


def test_ac_w5u_3_settled_offline_player_never_delays_the_mode_timer(tmp_path, monkeypatch):
    """ben never chooses: the round ends on ben's own mode deadline, well inside amy's grace."""
    srv, o, (amy, ben) = _srv(tmp_path, monkeypatch, n=2)
    try:
        b = _b(o, [amy])
        game = o.game(amy.name)
        assert g.mode(amy, "skip", 1)["type"] == "RESULT"
        t0 = srv.clock()
        amy.disconnect()
        assert amy.name in b["alive"]
        ben_dl = game._boss_deadline(b, b["modes"][ben.name])
        assert game.boss_next_deadline() == ben_dl                     # amy adds no deadline
        srv.advance(g.TIMEOUT_S + g.READY_GRACE_S + 1)
        assert b["round"] == 1 and srv.clock() - t0 < GRACE
        assert amy.name in b["alive"] and b["out"] == [amy.name]      # W6-2：stays until grace, sits out
        assert amy.name in game.players                                # still on the island (grace running)
    finally:
        srv.close()


# --------------------------------------------------------------------------- non-talk round

def test_ac_w5u_4_non_talk_answered_offline_kept_unanswered_offline_leaves_at_once(tmp_path, monkeypatch):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _to_round2(o, [amy, ben, cal])
        hp0 = b["hp"]
        _answer(o, amy, correct=True, level=1)
        dmg = b["answered"][amy.name]["damage"]
        amy.disconnect()
        assert amy.name in b["alive"] and amy.name in b["answered"]   # settled: kept
        ben.disconnect()
        assert ben.name in b["alive"] and ben.name not in b["left"]   # W6-2：unanswered and offline: kept too
        _answer(o, cal, correct=False, level=1)
        assert b["round"] == 1                                         # the team waits for ben (≤ 10 s)
        srv.advance(10)
        assert b["round"] == 2 and b["hp"] == hp0 - dmg
        assert [r["reason"] for r in b["unanswered_log"] if r["user"] == ben.name and r["round"] == 2] == ["disconnected"]
        assert set(b["alive"]) == {amy.name, ben.name, cal.name} and set(b["out"]) == {amy.name, ben.name}
    finally:
        srv.close()


@pytest.mark.parametrize("last", ["leave", "disconnect"])
def test_ac_w5u_5_last_unanswered_goes_while_the_rest_are_answered_and_offline(tmp_path, monkeypatch, last):
    """Everyone else answered and is offline; the last one leaves → the round settles, nobody is left → retreat."""
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _to_round2(o, [amy, ben, cal])
        game = o.game(cal.name)
        _answer(o, amy, correct=False)
        _answer(o, ben, correct=False)
        amy.disconnect()
        ben.disconnect()
        assert {amy.name, ben.name} <= set(b["alive"])
        if last == "leave":
            cal.ok("EXP_LEAVE_ENCOUNTER", {})
        else:
            cal.disconnect()
        # W6-2：the round settles; nobody online → the next round is held until someone is back or grace ends
        # W6-2：leave → the round settles and the next one is held (nobody online); disconnect → the whole team is
        # offline, nothing advances. Either way grace ends the battle.
        assert not b["over"] and b["round"] == (2 if last == "leave" else 1)
        assert game.boss_offline_next_deadline() is None
        srv.advance(GRACE + 1)
        assert b["over"] and g.BOSS not in game.battles and g.BOSS not in game.busy
        assert all(not (p.current or {}).get("battle") for p in game.players.values())
        assert game.boss_next_deadline() is None
    finally:
        srv.close()


def _end_run(tmp_path, monkeypatch, sub: str, offline: bool, outcome: str = "won"):
    """Round 2: amy answers right, then (offline) drops; ben and cal answer wrong. won: the boss falls on amy's
    damage alone; retreat: it is the last round. Returns (amy's boss record, sorted evidence verbs for amy, boss in
    her DB save)."""
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch, sub=sub)
    try:
        b = _to_round2(o, [amy, ben, cal])
        game = o.game(amy.name)
        if outcome == "retreat":
            b["round"] = BOSS_MAX_ROUNDS - 1                           # this round is the last one
        _answer(o, amy, correct=True, level=1)
        if outcome == "won":
            b["hp"] = b["answered"][amy.name]["damage"]                # this round's settlement wins
        if offline:
            amy.disconnect()
        _answer(o, ben, correct=False)
        _answer(o, cal, correct=False)
        assert b["over"] and (g.BOSS in game.opened) == (outcome == "won")
        assert all(not (p.current or {}).get("battle") for p in game.players.values())
        rec = g.BOSS in game.players[amy.name].bosses
        if offline:
            srv.advance(GRACE + 1)
        else:
            amy.ok("LEAVE_ROOM", {})
        srv.settle()
        assert amy.name not in game.players
        rows = g.evidence_rows(srv, amy.name)
        kinds = sorted(r["verb"] for r in rows)
        saves = srv.rows("SELECT state FROM expedition_saves WHERE username=?", amy.name)
        assert len(saves) == 1
        return rec, kinds, g.BOSS in json.loads(saves[0][0]).get("bosses", [])
    finally:
        srv.close()


@pytest.mark.parametrize("outcome", ["won", "retreat"])
def test_ac_w5u_6_win_or_retreat_while_settled_player_offline_matches_online(tmp_path, monkeypatch, outcome):
    on = _end_run(tmp_path, monkeypatch, "online", offline=False, outcome=outcome)
    off = _end_run(tmp_path, monkeypatch, "offline", offline=True, outcome=outcome)
    won = outcome == "won"
    assert on[0] == off[0] == won, (on, off)                           # won: amy is a participant, boss recorded
    assert on[2] == off[2] == won, (on, off)                           # and saved
    assert off[1] == on[1], (on[1], off[1])                            # same learning events, each once
    assert len(off[1]) > 0


def test_ac_w5u_7_explicit_leave_after_answering_is_a_leave(tmp_path, monkeypatch):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _b(o, [amy])
        assert g.mode(amy, "skip", 1)["type"] == "RESULT"
        amy.ok("EXP_LEAVE_ENCOUNTER", {})
        assert amy.name not in b["alive"] and amy.name in b["left"] and amy.name not in b["answered"]
        assert o.player(amy.name).current is None
    finally:
        srv.close()


def test_ac_w5u_8_grace_expiry_before_settlement_leaves_then(tmp_path, monkeypatch):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _to_round2(o, [amy, ben, cal])
        game = o.game(ben.name)
        hp0 = b["hp"]
        _answer(o, amy, correct=True)
        amy.disconnect()
        srv.advance(GRACE / 2)
        assert amy.name in b["alive"] and amy.name in b["answered"]
        srv.advance(GRACE / 2 + 1)
        assert amy.name not in game.players                           # left the island → left the battle
        assert amy.name in b["left"] and amy.name not in b["alive"] and amy.name not in b["answered"]
        _answer(o, ben, correct=False)
        _answer(o, cal, correct=False)
        assert b["round"] == 2 and b["hp"] == hp0 and b["alive"] == [ben.name, cal.name]
    finally:
        srv.close()


@pytest.mark.parametrize("order", ["rest_login_then_auth", "new_auth_then_old_close"])
def test_ac_w5u_9_kick_by_relogin_keeps_a_settled_player(tmp_path, monkeypatch, order):
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _b(o, [amy])
        assert g.mode(amy, "skip", 1)["type"] == "RESULT"
        if order == "rest_login_then_auth":
            tok = srv.login(amy.name)                                  # REST relogin: Hub.kick → on_disconnect
            amy.drain()
            assert amy.of_type("KICKED")
            assert amy.name in b["alive"], "kicked settled player left the battle"
            amy._abandon()
            m = len(amy.frames)
            amy.connect(tok)
            amy.barrier()
            frames = amy.frames[m:]
        else:
            second = FlowUser(srv, amy.name, amy.token)               # new AUTH while the old socket is open
            srv.users[amy.name + "#2"] = second
            second.connect()
            second.barrier()
            amy.drain()                                                # Hub closed the old socket (kicked=True)
            amy._abandon()                                             # its close arrives after the new auth: ignored
            for _ in range(5):
                srv.tick()
            frames = second.frames
        assert amy.name in b["alive"] and amy.name not in o.game(amy.name).disconnected
        assert len(_copies(frames)) == 1
        g.mode(ben, "skip", 1)
        g.mode(cal, "skip", 1)
        assert b["round"] == 1 and amy.name in b["alive"]              # online at settlement: stays in
    finally:
        srv.close()


# --------------------------------------------------------------------------- reload_player (I-5)

@pytest.mark.parametrize("state", ["offered", "settled"])
def test_ac_w5u_10_reload_player_resends_the_battle_copy(tmp_path, monkeypatch, state):
    """I-5 rebuild keeps the battle; the client drops its battle card on EXP_WORLD, so the copy must follow."""
    srv, o, (amy, ben, cal) = _srv(tmp_path, monkeypatch)
    try:
        b = _b(o, [amy])
        if state == "settled":
            assert g.mode(amy, "skip", 1)["type"] == "RESULT"
        game = o.game(amy.name)
        out = srv.call(_reload, game, amy.name)
        mine = [x.message for x in out if x.audience == to_user(amy.name)]
        types = [m["type"] for m in mine]
        assert "EXP_WORLD" in types and types.count("EXP_BATTLE") == 1, types
        assert types.index("EXP_BATTLE") > types.index("EXP_STATE")
        cp = mine[types.index("EXP_BATTLE")]["payload"]
        assert cp["encounter_id"] == g.BOSS and cp["encounter"] and cp["battle"]["round"] == 1
        assert ("mode_offer" in cp) == (state == "offered")
        assert not any(x.message["type"] == "EXP_BATTLE" for x in out if x.audience != to_user(amy.name))
        assert game.players[amy.name].current["battle"] is b
    finally:
        srv.close()


async def _reload(game, user):
    return game.reload_player(user, game.players[user].save())


# --------------------------------------------------------------------------- boss modes off: unchanged

def test_ac_w5u_11_modes_off_answered_player_stays_until_grace_too(tmp_path, monkeypatch):
    srv, o, (amy, _ben, _cal) = _srv(tmp_path, monkeypatch, g08=False)
    try:
        b = _b(o, [amy])
        _answer(o, amy, correct=False)
        amy.disconnect()
        # W6-2：every exp_ai room, flags off too: an offline participant stays until grace, his answer kept
        assert amy.name in b["alive"] and amy.name not in b["left"] and amy.name in b["answered"]
    finally:
        srv.close()
