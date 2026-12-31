"""W6-10 item 2 (qa-security): the boss battle across a real Server process restart (SIGTERM, SIGKILL).

Rulings W6-R1..R5, SPEC-EXP-SYNC §9.5 (snapshot / restore: "結算只生效一次"; the restored copy only to its owner)
and §9.6 (write in the same transaction; on start every row is claimable; the first member to land claims; the
others join that island). The real engine (ExpeditionGame boss, G08 talk modes on, FakeAI "fast") in a child
process (flow_w6_proc.Proc); map seeds fixed in the launcher, so a run with a restart is compared field by field with
a reference run of the same script without a restart: lanterns, HP, zone lanterns, XP by reason and the boss
evidence rows must be exactly equal (each counted once).

Restart points: the first mode choice (nobody chose yet), after the first answer of round 1, after round 1 settled,
and in the final round just before the winning answer. 1–4 players. amy answers "free" (AI judged), the others
"compose".
"""
from __future__ import annotations

import json
import signal

import pytest

pytest.importorskip("websockets.sync.client")

from backend.tests import flow_g08 as g  # noqa: E402
from backend.tests import flow_w6_proc as w  # noqa: E402

NAMES = ("amy01", "ben02", "cal03", "dee04")
SECRET_KEYS = ('"compose_answers"', '"answer_card"', '"key"', '"snapshot"', '"pick_reason_internal"')
SIGS = {"sigterm": signal.SIGTERM, "sigkill": signal.SIGKILL}


def _mode_of(p: w.Player) -> str:
    return "free" if p.name == NAMES[0] else "compose"


def play(srv: w.Proc, ps: list[w.Player], stop=None, log=None) -> bool:
    """Everyone answers correctly until the battle ends. `stop(rnd, i, st)` → True stops before player i acts in
    (1-based) round rnd (st = his boss_state). Returns True if stopped, False if the battle ended."""
    for _ in range(12):
        b = w.peek(srv, ps[0]).get("battle")
        if not b or b["over"]:
            return False
        rnd = b["round"] + 1
        for i, p in enumerate(ps):
            st = w.state(srv, p)
            if stop is not None and stop(rnd, i, st):
                return True
            if log is not None:
                log.append((rnd, p.name, st.get("mode")))
            code = w.act(srv, p, _mode_of(p))
            assert code in (None, "NOTHING"), (p.name, rnd, code)
    raise AssertionError("battle did not end")


def summary(srv, names):
    return w.boss_summary(srv, list(names))


@pytest.fixture(scope="module")
def packs(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    d = g.compose_packs(tmp_path_factory.mktemp("w6packs"), mp)
    mp.undo()
    return d


_REF: dict = {}


def reference(tmp_path_factory, packs, n):
    """The same script without a restart (module cache per team size)."""
    if n not in _REF:
        tmp = tmp_path_factory.mktemp(f"ref{n}")
        srv = w.Proc(tmp, packs)
        srv.start()
        log: list = []
        try:
            ps = [w.Player(srv, x) for x in NAMES[:n]]
            w.land(srv, ps, fresh=True)
            w.to_boss(srv, ps)
            assert play(srv, ps, log=log) is False
            for p in ps:
                p.ok("LEAVE_ROOM", {})
                p.close()
        finally:
            srv.stop()
        _REF[n] = (summary(srv, NAMES[:n]), log)
    return _REF[n]


def stopper(point, n, log):
    rounds = max(r for r, _u, _m in log)
    talk = min((r for r, _u, m in log if m == "offered"), default=None)
    if point == "mode":
        if talk is None:
            pytest.skip(f"no mode-choice round before the win for {n} players with this seed")
        return lambda rnd, i, st: rnd == talk and i == 0
    if point == "answered":
        if n == 1:
            pytest.skip("1 player: the first answer settles the round (same as 'settled')")
        return lambda rnd, i, st: rnd == 1 and i == 1
    if point == "settled":
        return lambda rnd, i, st: rnd == 2 and i == 0
    if point == "prewin":
        return lambda rnd, i, st: rnd == rounds and i == n - 1
    raise ValueError(point)


def come_back(srv, names):
    """After the restart: everyone logs in again; the first lands on a new island (not "start over") and claims;
    the others join that island."""
    ps = [w.Player(srv, x) for x in names]
    code = w.land(srv, ps[:1], fresh=False)
    if len(ps) > 1:
        w.land(srv, ps[1:], fresh=False, code=code)
    for p in ps:
        w.wait_for(lambda: restored_copies(p) or p.drain(0.1), f"{p.name}: restored copy")
    return ps


def restored_copies(p: w.Player) -> list[dict]:
    return [f["payload"] for f in p.frames if f.get("type") == "EXP_BATTLE" and (f.get("payload") or {}).get("restored")]


@pytest.mark.parametrize("sig", list(SIGS), ids=list(SIGS))
@pytest.mark.parametrize("point", ["mode", "answered", "settled", "prewin"])
@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_restart_restores_and_counts_everything_once(tmp_path, tmp_path_factory, packs, n, point, sig):
    ref, log = reference(tmp_path_factory, packs, n)
    stop = stopper(point, n, log)
    srv = w.Proc(tmp_path, packs)
    srv.start()
    names = NAMES[:n]
    try:
        ps = [w.Player(srv, x) for x in names]
        w.land(srv, ps, fresh=True)
        w.to_boss(srv, ps)
        assert play(srv, ps, stop=stop) is True
        before = {p.name: w.peek(srv, p) for p in ps}
        bid = before[names[0]]["battle"]["battle_id"]
        mine_before = {p.name: w.state(srv, p) for p in ps}
    finally:
        srv.stop(SIGS[sig])
        for p in locals().get("ps", []):
            p.close()
    rows = srv.rows("SELECT battle_id, owner_session FROM boss_battles")
    assert [r[0] for r in rows] == [bid]                         # §9.6: the last committed snapshot is kept
    srv.start()
    try:
        assert srv.rows("SELECT owner_session FROM boss_battles") == [(None,)]   # §9.6 啟動: claimable
        ps = come_back(srv, names)
        for p in ps:
            pk = w.peek(srv, p)
            assert pk["battle"]["battle_id"] == bid, pk              # W6-R3: the same battle on the claiming island
            assert pk["battle"]["round"] == before[p.name]["battle"]["round"]
            assert pk["battle"]["hp"] == before[p.name]["battle"]["hp"]
            assert pk["battle"]["answered"] == before[p.name]["battle"]["answered"]
            assert pk["hp"] == before[p.name]["hp"] and pk["lights"] == before[p.name]["lights"]
            st = w.state(srv, p)
            assert (st["mode"], st["answered"], st["round"]) == \
                (mine_before[p.name]["mode"], mine_before[p.name]["answered"], mine_before[p.name]["round"])
            cp = restored_copies(p)
            assert cp, (p.name, [f.get("type") for f in p.frames])
            if mine_before[p.name]["mode"] in ("free", "compose"):
                assert cp[-1].get("my_mode") == mine_before[p.name]["mode"], cp[-1]     # his own copy, not another's
            for k in SECRET_KEYS:
                assert k not in p.text(), (p.name, k)
        owners = srv.rows("SELECT owner_session FROM boss_battles")
        assert len(owners) == 1 and owners[0][0] is not None
        assert play(srv, ps) is False
        assert srv.rows("SELECT COUNT(*) FROM boss_battles") == [(0,)]   # ended → row deleted
        for p in ps:
            p.ok("LEAVE_ROOM", {})
            p.close()
    finally:
        srv.stop()
    got = summary(srv, names)
    assert _no_xp(got) == _no_xp(ref), json.dumps({"got": got, "ref": ref}, ensure_ascii=False)
    for u, d in got.items():                             # at most one waited row per round the first lander waited
        assert sum(1 for e in d["evidence"] if e[0] == "boss_waited") <= 1, d["evidence"]
    if point == "mode":                                  # nothing earned before the stop: XP must match as well
        assert {u: d["xp"] for u, d in got.items()} == {u: d["xp"] for u, d in ref.items()}


def _no_xp(s):
    """XP is checked by the W6-D2 test. `boss_waited` rows are not scoring (SPEC-EVENT, W6-5 p90) and legitimately
    appear only with a restart: whoever lands first waits for the members not back yet (W6-R4, §9.4.1)."""
    return {u: {**{k: v for k, v in d.items() if k != "xp"},
                "evidence": [e for e in d["evidence"] if e[0] != "boss_waited"]} for u, d in s.items()}


@pytest.mark.xfail(strict=True, reason="W6-D2 (backend-core): XP of boss answers settled before a restart is never "
                   "written (the visit's XP is written by the visit report at room end; the old session never ends)")
@pytest.mark.parametrize("sig", list(SIGS), ids=list(SIGS))
def test_restart_keeps_the_xp_of_rounds_settled_before_it(tmp_path, tmp_path_factory, packs, sig):
    """W6-R1 ("結算只生效一次") and §9.6 寫入 step 3 (the session's unwritten xp_items go into the boss transaction):
    XP by reason over all sessions equals the run without a restart. Today the lanterns of round 1 are in the save
    (equal), but their XP is missing: reference 6 per player, after a restart at 'settled' 4."""
    ref, log = reference(tmp_path_factory, packs, 2)
    srv = w.Proc(tmp_path, packs)
    srv.start()
    try:
        ps = [w.Player(srv, x) for x in NAMES[:2]]
        w.land(srv, ps, fresh=True)
        w.to_boss(srv, ps)
        assert play(srv, ps, stop=stopper("settled", 2, log)) is True
    finally:
        srv.stop(SIGS[sig])
    srv.start()
    try:
        ps = come_back(srv, NAMES[:2])
        assert play(srv, ps) is False
        for p in ps:
            p.ok("LEAVE_ROOM", {})
            p.close()
    finally:
        srv.stop()
    got = summary(srv, NAMES[:2])
    assert {u: d["xp"] for u, d in got.items()} == {u: d["xp"] for u, d in ref.items()}
