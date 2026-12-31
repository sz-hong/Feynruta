"""W6-10 item 1 (qa-security): real Server messages through the real Client transport layer.

The W6-8 Client was tested against agreed field names only (client/tests/test_w6_boss_display.py). Here every
boss payload comes from a real Server (create_app + Database + ExpeditionGame, FakeAI, fake clock) and goes through
a real `client.app.MainWindow` (flow_w6_bridge.Bridge): the window's own send path, its reply callbacks, and
`_on_message` for pushes. Checked:

- nothing the Server sends in these states is dropped by client.rules.boss (`dropped` = []), except the documented
  removals listed in ALLOWED_DROPS;
- the page receives the W6 fields: offline wait running / paused (SPEC-EXP-SYNC §9.4.1 "畫面"),
  `members[].offline`, `unanswered {reason: disconnected}`, `sitting_out` (§9.4.1 "後續回合"), `restored`
  (§9.5 boss_restore), `talk_result.followed_explanation` (SPEC-EXP-AI W6-3, client-ui §7.3), and
  STORAGE_RETRY → resend → ALREADY_SUBMITTED taken as accepted (§9.6 寫入, client-ui §7.3 "交答沒寫入").

Deterministic: fake clock, fixed map seeds, FakeAI, round 1 pinned to a talk round (flow_g08.pin_talk_first).
"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from backend.tests import flow_g08 as g  # noqa: E402
from backend.tests.flow_harness import Oracle, prepare_zone, walk_to  # noqa: E402
from backend.tests.flow_w6_bridge import Bridge, dropped, record_sanitizer  # noqa: E402

BOSS = g.BOSS
# client/rules/boss.py docstring: the mode-choice screen carries no question, point or pick reason
ALLOWED_DROPS = {".pick_reason", ".encounter.question", ".battle.modes"}


def pin_rounds(monkeypatch, first: str = "talk") -> None:
    """Round 1 is `first`, every later round a quiz (deterministic: the battle's round draw uses the room rng)."""
    from backend.game.expedition import coop
    real_type = coop.boss_round_type

    def pinned(pack, concept_ids, round_no, last_type, rng, exclude=None, *a, **k):
        cid, _q = real_type(pack, concept_ids, round_no, last_type, rng, exclude, *a, **k)
        return cid, (first if round_no == 0 else "quiz")
    monkeypatch.setattr(coop, "boss_round_type", pinned)
    monkeypatch.setattr(coop, "boss_phase_round", lambda pack, cids, r, lt, lp, rng, exclude=None, drop=():
                        (*pinned(pack, cids, r, lt, rng, exclude), None))
    monkeypatch.setattr(coop, "boss_plain_round", lambda pack, cids, r, lt, rng, exclude=None, drop=():
                        pinned(pack, cids, r, lt, rng, exclude))


def _land(srv, bridges):
    host = bridges[0]
    host.send("CREATE_ROOM", host.win._declare({"mode": "expedition", "pack_id": g.fh.PACK, "team_size": 4,
                                                 "fresh": True}), host.win._exp_reply)
    code = host.win._exp_code
    assert code, host.replies("CREATE_ROOM")
    for b in bridges[1:]:
        b.send("JOIN_ROOM", b.win._declare({"code": code, "team": "A"}), b.win._exp_reply)
    for b in bridges:
        b.fu.barrier()
        b.pump()
        assert b.win.screen == "explore" and "exp_ai_v1" in b.win.features
    return code


def _pump(bridges):
    for b in bridges:
        b.fu.drain()
    for b in bridges:
        b.pump()


def _at_boss(srv, bridges):
    o = Oracle(srv)
    prepare_zone(srv, o, bridges[0].fu, 0)
    for b in bridges:
        walk_to(b.fu, BOSS, dz=1.0)
    _pump(bridges)
    for b in bridges:
        assert b.win.send("EXP_INTERACT", {"encounter_id": BOSS}) is None
    _pump(bridges)
    return o


def _send(b, action, payload, bridges):
    problem = b.win.send(action, payload)
    assert problem is None, (b.fu.name, action, problem)
    _pump(bridges)


def _mode(b, m, rnd, bridges):
    _send(b, "EXP_BOSS_MODE", {"encounter_id": BOSS, "round": rnd, "mode": m}, bridges)


def _answer(b, o, bridges, correct=True):
    _send(b, "EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(b.fu.name, correct)}, bridges)


def _waits(b):
    return [p["battle"].get("offline_wait") for p in b.page_battles() if isinstance(p.get("battle"), dict)]


def _empty_wait(raw) -> bool:
    w = (raw.get("battle") or {}).get("offline_wait") if isinstance(raw, dict) else None
    return isinstance(w, dict) and w.get("users") == []


def _dropped_fields(seen):
    """(paths, raw) for every real payload the Client changed beyond ALLOWED_DROPS. AMBIGUITY W6-Q1 (reported, not
    decided here): after the budget ran out the Server keeps sending `offline_wait {users: [], running: false}` while
    a participant sits out (§9.4.1 "有離線的參戰者時" + "users：本回合有題、還沒定的離線者" allows []), and the Client
    whitelist requires a non-empty list (client-ui §7.3 "users 只留名單裡的成員") and drops it. Nothing would be
    shown for an empty list either way, so the drop is counted separately in `empty_waits`."""
    bad, empty_waits = [], 0
    for raw, kept in seen:
        extra = [d for d in dropped(raw, kept) if d not in ALLOWED_DROPS]
        if extra == [".battle.offline_wait"] and _empty_wait(raw):
            empty_waits += 1
            continue
        if extra:
            bad.append((extra, raw))
    return bad, empty_waits


@pytest.fixture
def three(tmp_path, monkeypatch, qtbot):
    g.compose_packs(tmp_path, monkeypatch)
    pin_rounds(monkeypatch, "talk")
    seen = record_sanitizer(monkeypatch)
    srv = g.g08_server(tmp_path, 3)
    try:
        bridges = [Bridge(qtbot, srv.user(n)) for n in g.NAMES[:3]]
        _land(srv, bridges)
        o = _at_boss(srv, bridges)
        yield srv, o, bridges, seen
    finally:
        srv.close()


def test_offline_wait_paused_running_unanswered_and_sitting_out_reach_the_page(three):
    """§9.4.1 through the real Client: paused (an online member still answering) → running (only the offline one
    left) → stopped on return; mode countdown while offline → unanswered {disconnected}; offline at round start →
    sitting_out; later round → a question again. No payload field is dropped by the Client."""
    srv, o, (amy, ben, cal), seen = three
    names = [b.fu.name for b in (amy, ben, cal)]
    bridges = [amy, ben, cal]
    assert g.battle(o, names[0])["round"] == 0
    ben.drop()
    _pump(bridges)
    _mode(amy, "free", 1, bridges)
    _answer(amy, o, bridges)
    srv.settle()
    _pump(bridges)
    _mode(cal, "free", 1, bridges)
    # cal (online) still has to answer: the budget does not run (paused), ben is shown offline
    w = [x for x in _waits(amy) if x]
    assert w and w[-1] == {"users": [names[1]], "left_s": 10, "running": False}, _waits(amy)
    last = amy.page_battles()[-1]["battle"]
    assert {"user": names[1], "alive": True, "answered": False, "offline": True} in last["members"]
    # ben's mode countdown (ready grace + timeout) runs out while he is offline → disconnected
    srv.advance(g.READY_GRACE_S + g.TIMEOUT_S + 1)
    _pump(bridges)
    ben.reconnect()
    _pump(bridges)
    mine = [p for p in ben.page_battles() if p.get("unanswered")]
    assert mine and mine[-1]["unanswered"] == {"round": 1, "reason": "disconnected"}, ben.page_battles()[-3:]
    assert ben.win.boss and ben.win.boss["owner"]["unanswered"]["reason"] == "disconnected"
    # cal answers: round 1 settles; round 2 (not a talk round) gives everyone a question
    _answer(cal, o, bridges)
    srv.settle()
    _pump(bridges)
    b = g.battle(o, names[0])
    assert b["round"] == 1, b["round"]
    ben.drop()
    _answer(amy, o, bridges)
    _answer(cal, o, bridges)
    srv.settle()
    _pump(bridges)
    w = [x for x in _waits(amy) if x]
    assert w[-1] == {"users": [names[1]], "left_s": 10, "running": True}, w[-3:]
    srv.advance(3)
    ben.reconnect()                                    # back: the budget stops (no offline participant → no field)
    _pump(bridges)
    assert _waits(amy)[-1] is None
    ben.drop()
    _pump(bridges)
    w = [x for x in _waits(amy) if x]
    assert w[-1] == {"users": [names[1]], "left_s": 7, "running": True}, w[-3:]   # not reset
    srv.advance(8)
    _pump(bridges)
    b = g.battle(o, names[0])
    assert b["round"] == 2 and names[1] in (b.get("out") or ()), (b["round"], b.get("out"))
    ben.reconnect()
    _pump(bridges)
    p = ben.page_battles()[-1]
    assert p.get("sitting_out") is True and "next_question" not in p, p
    _answer(amy, o, bridges)
    _answer(cal, o, bridges)
    srv.settle()
    _pump(bridges)
    b = g.battle(o, names[0])
    if not b or b.get("over"):
        pytest.fail("battle ended before ben got a question again")
    assert names[1] not in (b.get("out") or ())
    assert any("next_question" in p or "mode_offer" in p for p in ben.page_battles()[-2:]), ben.page_battles()[-2:]
    bad, empty_waits = _dropped_fields(seen)
    assert bad == [], bad
    assert empty_waits >= 1                            # W6-Q1 still happens (see _dropped_fields)


@pytest.fixture
def two(tmp_path, monkeypatch, qtbot):
    """2 players, G08 talk modes off (direct answers), W6 rules on (exp_ai room)."""
    g.compose_packs(tmp_path, monkeypatch)
    pin_rounds(monkeypatch, "quiz")
    seen = record_sanitizer(monkeypatch)
    srv = g.g08_server(tmp_path, 2, g08=False)
    try:
        bridges = [Bridge(qtbot, srv.user(n)) for n in g.NAMES[:2]]
        _land(srv, bridges)
        o = _at_boss(srv, bridges)
        yield srv, o, bridges, seen
    finally:
        srv.close()


def _toasts(b):
    return [e["text"] for e in b.win.bridge.sent if e["kind"] == "toast"]


def test_storage_retry_then_already_submitted_is_taken_as_accepted(two):
    """§9.6 寫入 + client-ui §7.3「交答沒寫入」: the boss answer's transaction fails once → STORAGE_RETRY; the Client
    resends the same answer by itself; the Server commits the held transition, sends amy's own battle copy (answered)
    and then ALREADY_SUBMITTED, which the Client reports as accepted, without a toast. ben's push comes only after
    the commit. The round settles once."""
    srv, o, (amy, ben), seen = two
    names = [amy.fu.name, ben.fu.name]
    b0 = g.battle(o, names[0])
    hp0, rnd0 = b0["hp"], b0["round"]
    ben_before = len(ben.page_battles())
    toasts0 = len(_toasts(amy))
    srv.hub.db._fault = 1
    _answer(amy, o, [amy, ben])
    codes = [f["payload"].get("code") for f in amy.fu.frames if f.get("type") == "ERROR"]
    assert codes[-2:] == ["STORAGE_RETRY", "ALREADY_SUBMITTED"], codes
    rep = amy.replies("EXP_ANSWER")
    assert rep[-1]["ok"] is False and rep[-1]["payload"] == {"code": "ALREADY_SUBMITTED", "accepted": True}, rep
    assert len(rep) == 1                                # one reply event to the page for the whole retry chain
    assert _toasts(amy)[toasts0:] == []
    own = [p for p in amy.page_battles()]
    me = [m for m in own[-1]["battle"]["members"] if m["user"] == names[0]]
    assert me and me[0]["answered"] is True, own[-1]
    assert len(ben.page_battles()) > ben_before        # ben's push after the commit
    ben.fu.drain()
    _answer(ben, o, [amy, ben])
    srv.settle()
    _pump([amy, ben])
    pub = [e["payload"]["battle"] for b in (amy, ben) for e in b.page("exp")
           if e.get("type") in ("EXP_BATTLE", "EXP_RESULT") and isinstance(e["payload"].get("battle"), dict)]
    settled = [b for b in pub if b["round"] == rnd0 + 2 or b.get("won") or b.get("retreat")]
    assert settled, pub[-2:]                            # the round settled (public round is 1-based)
    assert settled[0]["hp"] == hp0 - settled[0]["last_damage"], settled[0]   # amy's damage counted once
    assert len({(b["round"], b["hp"]) for b in pub if b["round"] == rnd0 + 2}) == 1
    bad, _ = _dropped_fields(seen)
    assert bad == [], bad


def test_storage_retry_three_times_shows_the_message_and_keeps_the_question(two):
    """client-ui §7.3: up to 3 sends in all; 3 failures → toast「存檔忙碌，請再試一次」. The Server changed nothing:
    the answer is not locked (§9.6 "Server 什麼都沒改" from the player's view: no RESULT), and the same answer
    sent again later is accepted."""
    srv, o, (amy, ben), seen = two
    srv.hub.db._fault = 3
    _answer(amy, o, [amy, ben])
    codes = [f["payload"].get("code") for f in amy.fu.frames if f.get("type") == "ERROR"]
    assert codes[-3:] == ["STORAGE_RETRY"] * 3, codes
    assert "存檔忙碌，請再試一次" in _toasts(amy)
    # the fourth try by the player: the held transition is committed first → already submitted (accepted)
    _answer(amy, o, [amy, ben])
    rep = amy.replies("EXP_ANSWER")[-1]
    assert rep["payload"].get("accepted") is True or rep["ok"] is True, rep
