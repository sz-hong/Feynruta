"""G08 security probes for C→S EXP_BOSS_MODE (docs/plans/w5-g08-contract.md §A.1, §E, §G.1).

Probes that already hold, because the message is strict and today unknown, are plain tests. They guard that the
strict model keeps rejecting these payloads once the route exists. Probes that need G08 state are strict xfail
with an owner. The full probe list, including `input_mode` (ADR-0002 §4.5, §7), is in
docs/security/eai-p0-review.md §W5-G08.
"""
from __future__ import annotations

import pytest

from backend.tests import flow_g08 as g

OWNER = "backend-core (G01): EXP_BOSS_MODE route and strict model"


@pytest.fixture
def g08(tmp_path, monkeypatch):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    made = []

    def make(n: int, start: bool = True):
        srv = g.g08_server(tmp_path, n)
        made.append(srv)
        o, users = g.users_at_boss(srv, n)
        marks = g.start_battle(users) if start else [u.mark() for u in users]
        return srv, o, users, marks
    yield make
    for srv in made:
        srv.close()


@pytest.fixture
def plain(tmp_path, monkeypatch):
    """Today's server (no G08 settings): the strict-envelope probes need only a connected player."""
    g.copy_pack_file(tmp_path, monkeypatch)
    srv = g.g08_server(tmp_path, 1, g08=False)
    o, (u,) = g.users_at_boss(srv, 1)
    yield srv, u
    srv.close()


BAD_PAYLOADS = [
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": "free", "user": "ben02"}, id="extra-user"),
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": "free", "verdict": "ok"}, id="extra-verdict"),
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": "free", "answer": ["e1"]}, id="extra-answer"),
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": "explain"}, id="mode-not-in-enum"),
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": "FREE"}, id="mode-case"),
    pytest.param({"encounter_id": g.BOSS, "round": "1", "mode": "free"}, id="round-string"),
    pytest.param({"encounter_id": g.BOSS, "round": True, "mode": "free"}, id="round-bool"),
    pytest.param({"encounter_id": g.BOSS, "round": 1.5, "mode": "free"}, id="round-float"),
    pytest.param({"encounter_id": g.BOSS, "mode": "free"}, id="round-missing"),
    pytest.param({"encounter_id": "x" * 500, "round": 1, "mode": "free"}, id="encounter-too-long"),
    pytest.param({"encounter_id": g.BOSS, "round": 1, "mode": ["free"]}, id="mode-list"),
]


@pytest.mark.parametrize("payload", BAD_PAYLOADS)
def test_boss_mode_strict_payload_is_rejected(plain, payload):
    """§E strict model: no identity, verdict or answer rides on EXP_BOSS_MODE; mode is the §G.1 enum only."""
    srv, u = plain
    r = u.req("EXP_BOSS_MODE", payload)
    assert r["type"] == "ERROR" and r["payload"]["code"] == "INVALID_MESSAGE", r
    u.barrier()                                                           # connection still usable (AUTH round trip)


@pytest.mark.xfail(strict=True, reason=f"G08 not implemented yet (W5); owner {OWNER}")
def test_boss_mode_outside_a_battle_or_for_another_round_is_wrong_step(g08):
    """§A.1.2: round 不是目前回合 → WRONG_STEP; also not in a battle / another encounter (no state change)."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    # rounds are 1-based (protocol: round ge=1), so round 0 is out of the model's range → INVALID_MESSAGE (§E)
    for payload, codes in (({"encounter_id": g.BOSS, "round": rnd + 1, "mode": "free"}, ("WRONG_STEP",)),
                           ({"encounter_id": g.BOSS, "round": rnd - 1, "mode": "free"},
                            ("WRONG_STEP",) if rnd > 1 else ("INVALID_MESSAGE",)),
                           ({"encounter_id": "z1-boss", "round": rnd, "mode": "free"}, ("WRONG_STEP",))):
        r = amy.req("EXP_BOSS_MODE", payload)
        assert r["type"] == "ERROR" and r["payload"]["code"] in codes, (payload, r)
    assert g.mode(amy, "free", rnd)["type"] == "RESULT"                  # the real choice still works


@pytest.mark.xfail(strict=True, reason=f"G08 not implemented yet (W5); owner {OWNER}")
def test_compose_answer_shape_is_checked(g08):
    """§A.1.3: compose answer is list[str] of length slots over the offered evidence_id; anything else is refused
    without credit (unknown or duplicate ids, wrong length, free text for compose, other point's ids)."""
    srv, o, (amy,), marks = g08(1)
    rnd = g.last_offer(amy, marks[0])["round"]
    g.mode(amy, "ready", rnd)
    nq = g.mode(amy, "compose", rnd)["payload"]["next_question"]
    ids = [e["evidence_id"] for e in nq["evidence"]]
    for bad in (ids[:1], ids[:1] * nq["slots"], ["nope"] * nq["slots"], "因為太陽比較高", ids * 20,
                [{"evidence_id": ids[0]}] * nq["slots"], ["p9-e1", "p9-e2", "p9-e3"]):
        r = amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": bad})
        assert r["type"] == "ERROR" and r["payload"]["code"] == "INVALID_MESSAGE", (bad, r)
    assert o.player(amy.name).current is not None and amy.name not in g.battle(o, amy.name)["answered"]


@pytest.mark.xfail(strict=True, reason=f"G08 not implemented yet (W5); owner {OWNER}")
def test_ready_withheld_cannot_stall_the_team(g08):
    """§G.1: 送達後 5 秒仍沒收到就由 Server 起算 — a client that never sends ready still times out."""
    srv, o, (amy, ben), marks = g08(2)
    rnd = g.last_offer(amy, marks[0])["round"]
    g.mode(amy, "ready", rnd)
    g.mode(amy, "free", rnd)
    srv.advance(g.READY_GRACE_S + g.TIMEOUT_S + 0.5)                     # ben never sends ready
    late = g.mode(ben, "free", rnd)
    # §G.1 一律拒絕; coordinator ruling (a): a late choice after the round's choice is settled → ALREADY_SUBMITTED
    assert late["type"] == "ERROR" and late["payload"]["code"] == "ALREADY_SUBMITTED", late
