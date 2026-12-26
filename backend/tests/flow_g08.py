"""G08 boss "explain" round acceptance helpers (qa-security), written before the code lands.

Contract: docs/plans/w5-g08-contract.md (§G overrides §A–§F where they differ). Names used here are the
contract's: flags `boss_explain_modes`, `boss_phases`, `fog_followups`; setting `boss_mode_timeout_s` (§G.1,
trial value 30 s); C→S `EXP_BOSS_MODE {encounter_id, round, mode: ready|free|compose|skip}`; S→C `mode_offer`,
`my_mode`, compose `next_question` (§A.2); `unanswered_reason` (§G.1); `answer_kind: compose` (§A.3).

Determinism: FakeAI, the harness FakeClock and fixed map seeds. The talk round is pinned to round 1 by wrapping
`coop.boss_round_type` (the harness does not otherwise control the round-type draw). That wrapper is test-only and
is the one place that may need updating if lab-engine renames the call.
"""
from __future__ import annotations

import json
import shutil
from typing import Optional

from backend.tests import flow_harness as fh
from backend.tests.flow_harness import FlowServer, FlowUser, Oracle, land, prepare_zone, walk_to
from backend.tests.flow_w4 import NAMES, SIDES

G08_FLAGS = {"boss_explain_modes": True, "boss_phases": True, "fog_followups": True}   # §0
TIMEOUT_S = 30.0                                       # §G.1 boss_mode_timeout_s trial value
READY_GRACE_S = 5.0                                    # §G.1: server starts the clock 5 s after delivery without ready
BOSS = "z0-boss"

# Keys that are content-side only (§G.2) and must never reach a client frame (§A.2 "不得含正確順序、哪張是干擾、判準").
CONTENT_ONLY_KEYS = ("answers", "distractor_reason", "examples", "goal", "status", "reviewer")
COMPOSE_QUESTION_KEYS = {"qtype", "mode", "point_id", "point_name", "prompt", "evidence", "slots"}   # §A.2
OFFER_KEYS = {"round", "options", "can_skip", "left_s"}                                            # §G.1


def compose_block(point_id: str) -> dict:
    """§G.2 shape, status approved (test pack only: §G.2 forbids approved in the shipped pack before PM sign-off)."""
    ev = [{"evidence_id": f"{point_id}-e{i}", "text": f"證據 {i}（{point_id}）", "source": "test pack"} for i in (1, 2, 3)]
    ev.append({"evidence_id": f"{point_id}-x", "text": f"干擾（{point_id}）", "source": "test pack",
               "distractor_reason": "unrelated"})
    return {"goal": f"排出 {point_id} 的理由", "evidence": ev,
            "answers": [[f"{point_id}-e1", f"{point_id}-e2", f"{point_id}-e3"]],
            "examples": {"ok": [[f"{point_id}-e1", f"{point_id}-e2", f"{point_id}-e3"]],
                         "wrong": [[f"{point_id}-e3", f"{point_id}-e2", f"{point_id}-e1"]]},
            "status": "approved", "reviewer": "qa test pack"}


def compose_answer(point_id: str) -> list[str]:
    return list(compose_block(point_id)["answers"][0])


def compose_packs(tmp_path, monkeypatch, approved: bool = True):
    """Copy the seasons pack into tmp and give every point a compose block (§A.4, §G.2)."""
    d = tmp_path / "packs"
    d.mkdir()
    pack = json.loads((fh.PACKS / "jh-science-seasons.json").read_text(encoding="utf-8"))
    for c in pack["concepts"]:
        for p in c["points"]:
            blk = compose_block(p["point_id"])
            if not approved:
                blk["status"] = "pending"
            p["compose"] = blk
    (d / "jh-science-seasons.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(fh, "PACKS", d)
    return d


def pin_talk_first(monkeypatch) -> None:
    """Round 1 of every boss battle is a talk round; later rounds keep the real draw (no consecutive same type).
    Wraps every round-type picker coop uses: boss_round_type (flags off), boss_phase_round (boss_phases on) and
    boss_plain_round (talk dropped, §A.1). A round where talk is dropped (no approved compose) is not pinned."""
    from backend.game.expedition import coop
    real_type, real_phase, real_plain = coop.boss_round_type, coop.boss_phase_round, coop.boss_plain_round

    def pinned(pack, concept_ids, round_no, last_type, rng, exclude=None, *a, **k):
        cid, qtype = real_type(pack, concept_ids, round_no, last_type, rng, exclude, *a, **k)
        return (cid, "talk") if round_no == 0 else (cid, qtype)

    def pinned_phase(pack, concept_ids, round_no, last_type, last_phase, rng, exclude=None, drop=()):
        cid, qtype, ph = real_phase(pack, concept_ids, round_no, last_type, last_phase, rng, exclude=exclude, drop=drop)
        return (cid, "talk", ph) if round_no == 0 and qtype is not None and "talk" not in drop else (cid, qtype, ph)

    def pinned_plain(pack, concept_ids, round_no, last_type, rng, exclude=None, drop=()):
        cid, qtype = real_plain(pack, concept_ids, round_no, last_type, rng, exclude=exclude, drop=drop)
        return (cid, "talk") if round_no == 0 and qtype is not None and "talk" not in drop else (cid, qtype)
    monkeypatch.setattr(coop, "boss_round_type", pinned)
    monkeypatch.setattr(coop, "boss_phase_round", pinned_phase)
    monkeypatch.setattr(coop, "boss_plain_round", pinned_plain)


def g08_server(tmp_path, n: int, *, side: str = "on", g08: bool = True, **kw) -> FlowServer:
    flags = dict(SIDES[side])
    if g08:
        flags.update(G08_FLAGS)
        flags["boss_mode_timeout_s"] = TIMEOUT_S
    else:
        flags.update({k: False for k in G08_FLAGS})      # explicit, so the flags-on sweep keeps this side off
    return FlowServer(tmp_path / f"g08-{side}-{n}.db", **flags, **kw)


def users_at_boss(srv: FlowServer, n: int, general: bool = False) -> tuple[Oracle, list[FlowUser]]:
    o = Oracle(srv)
    users = [srv.user(name) for name in NAMES[:n]]
    if general:
        land_general(srv, users)
    else:
        land(srv, users)
    prepare_zone(srv, o, users[0], 0)
    for u in users:
        walk_to(u, BOSS, dz=1.0)
    return o, users


def land_general(srv: FlowServer, users: list[FlowUser]) -> str:
    """General (original) expedition room: no exp_ai_v1 (SPEC-EXP-SYNC §5; regression side of §0)."""
    host = users[0]
    r = host.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": fh.PACK, "team_size": 4, "fresh": True})
    assert r.get("exp_ai", 0) == 0, r
    host.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in users[1:]:
        u.ok("JOIN_ROOM", {"code": r["code"], "team": "A", "fresh": True})
        u.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in users:
        u.barrier()
    return r["code"]


def start_battle(users: list[FlowUser]) -> list[int]:
    """Everyone interacts with the boss (rally fills → battle starts). Returns each user's frame mark before it."""
    marks = [u.mark() for u in users]
    for u in users:
        r = u.req("EXP_INTERACT", {"encounter_id": BOSS})
        assert r["type"] == "RESULT", (u.name, r)
    for u in users:
        u.drain()
    return marks


def battle_payloads(u: FlowUser, since: int = 0) -> list[dict]:
    """Every payload this user got that is about the battle: EXP_BATTLE pushes and RESULTs carrying battle data."""
    u.drain()
    out = []
    for f in u.frames[since:]:
        p = f.get("payload") or {}
        if not isinstance(p, dict):
            continue
        if f.get("type") == "EXP_BATTLE" or (f.get("type") == "RESULT"
                                             and ({"battle", "mode_offer", "next_question", "my_mode"} & set(p))):
            out.append(p)
        enc = p.get("encounter")
        if f.get("type") in ("RESULT", "EXP_BATTLE") and isinstance(enc, dict) and enc.get("battle") is not None:
            out.append(enc)                            # the rally requester gets the battle inside RESULT.encounter
    return out


def last_offer(u: FlowUser, since: int = 0) -> Optional[dict]:
    offers = [p["mode_offer"] for p in battle_payloads(u, since) if p.get("mode_offer")]
    return offers[-1] if offers else None


def mode(u: FlowUser, m: str, round_no: int) -> dict:
    return u.req("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": round_no, "mode": m})


def battle(o: Oracle, user: str) -> Optional[dict]:
    return o.game(user).battles.get(BOSS)


def walk_keys(obj, path=""):
    """Yield (path, key) for every dict key in a JSON value."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", k
            yield from walk_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_keys(v, f"{path}[{i}]")


def evidence_rows(srv: FlowServer, user: str) -> list[dict]:
    """Decoded evidence rows of one user for the boss encounter (SPEC-EVENT; packed columns unpacked)."""
    return [r for r in evidence_rows_all(srv, user) if BOSS in r["_text"]]


def evidence_rows_all(srv: FlowServer, user: str) -> list[dict]:
    """Every decoded evidence row of one user (detail fields merged)."""
    rows = srv.rows("SELECT * FROM expedition_evidence WHERE username=?", user)
    cols = [r[1] for r in srv.rows("PRAGMA table_info(expedition_evidence)")]
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        try:                                           # SPEC-EVENT optional fields live in the JSON `detail` column
            extra = json.loads(d.get("detail") or "{}")
        except (TypeError, ValueError):
            extra = {}
        if isinstance(extra, dict):
            d = {**{k: v for k, v in extra.items() if k not in d}, **d}
        blob = json.dumps({k: (v.decode("utf-8", "replace") if isinstance(v, bytes) else v) for k, v in d.items()},
                          ensure_ascii=False, default=str)
        out.append({**d, "_text": blob})
    return out


def copy_pack_file(tmp_path, monkeypatch):
    """Unmodified pack copy (for regression runs that must not see the compose blocks)."""
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(fh.PACKS / "jh-science-seasons.json", d)
    monkeypatch.setattr(fh, "PACKS", d)
    return d
