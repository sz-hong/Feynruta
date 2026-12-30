"""Whole-journey acceptance helpers for AC-FLOW-02..04 (SPEC-DELIVERY §3), on the real FlowServer.

Everything goes over the real Hub and WebSocket (flow_harness). The helpers only send frames. `Oracle` reads the
server's memory to pick answers and check invariants; nothing here changes product state, except the test-only
seams listed below. Each seam replaces an input, never a rule:

* `packs(...)`: a temporary packs directory. The seasons pack gets the G02 villager table and a travel link (the
  `with_mast` fixture without the second context, so the lab item stays `sa-p2-flagpole`). The harbor-history
  pack (dev_only, pending) gets the matching archivist and the reverse link. Every other rule comes from the
  shipped packs.
* `wall(srv)`: the Hub's date clock (`Hub.clock`, review due dates). Only time moves.
* `ai_mode(...)`: "normal" is FakeAI. "timeout" makes every call fail and retry (`fail_times`), the same path the
  runner takes when the call times out. "off" builds the Hub without an AI backend, as `ai = off` does.
"""
from __future__ import annotations

import copy
import json
import shutil
from datetime import datetime, timedelta, timezone
from typing import Optional

from backend.tests import flow_harness as fh
from backend.tests.flow_harness import FlowServer, FlowUser, Oracle, walk_to

SEASONS = "jh-science-seasons"
HARBOR = "harbor-history"
DAY = timedelta(days=1)
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------- packs

def _seasons_with_villager() -> dict:
    from backend.tests.test_content_pack_v2 import v2
    from backend.tests.test_content_villagers import with_mast
    d = with_mast(v2())
    d["concepts"][2]["activities"] = [a for a in d["concepts"][2]["activities"] if a["item_id"] != "sa-p2-mast"]
    d["rubrics"] = [r for r in d["rubrics"] if r["rubric_id"] != "shadow_mast_v1"]
    d["variants"] = [v for v in d["variants"] if v["variant_id"] != "sa-p2-mast-v"]
    d["villagers"][0]["context_ids"] = ["flagpole-box"]
    return d


def _harbor_with_archivist() -> dict:
    d = json.loads((fh.PACKS / "dev" / "harbor-history.json").read_text(encoding="utf-8"))
    d["villagers"] = [{"npc_id": "archivist", "name": "檔案員", "concept_id": "harbor-chronology", "point_id": "p1",
                       "context_ids": ["harbor-plaque-box"],
                       "memory_lines": [{"template_id": "recall_self", "requires": "self_done",
                                         "text": "上次你幫我排好了史料，這次也來看看？"}]}]
    d["travels"] = [{"story_id": "builder-journey", "npc_id": "archivist", "partner_pack_id": SEASONS,
                     "partner_npc_id": "builder", "achievement_ids": ["archivist-plaque"],
                     "partner_achievement_ids": ["builder-awning"],
                     "recall_line": {"template_id": "recall_travel", "text": "你在自然島量過影子吧？"}}]
    return d


def packs(tmp_path, monkeypatch, *, villagers: bool = True, harbor: bool = False):
    """Temporary packs directory for FlowServer. villagers=False copies the shipped seasons pack unchanged."""
    d = tmp_path / "packs"
    d.mkdir(exist_ok=True)
    if villagers:
        (d / f"{SEASONS}.json").write_text(json.dumps(_seasons_with_villager(), ensure_ascii=False), encoding="utf-8")
    else:
        shutil.copy(fh.PACKS / f"{SEASONS}.json", d)
    if harbor:
        body = _harbor_with_archivist() if villagers else json.loads(
            (fh.PACKS / "dev" / "harbor-history.json").read_text(encoding="utf-8"))
        (d / f"{HARBOR}.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(fh, "PACKS", d)
    return d


# ---------------------------------------------------------------------------------------------- server

class Wall:
    """The Hub's date clock (review due dates, lesson rounds). Starts at T0; only `advance` moves it."""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now = self.now + delta


def server(tmp_path, name: str, *, ai: str = "normal", wall: Optional[Wall] = None, **flags) -> FlowServer:
    """FlowServer with the requested AI mode and an injected date clock."""
    from backend import main
    real = main._make_ai
    if ai == "off":
        main._make_ai = lambda settings: None
    try:
        srv = FlowServer(tmp_path / f"{name}.db", **flags)
    finally:
        main._make_ai = real
    if ai == "timeout":
        srv.hub.ai.backend.fail_times = 10 ** 6
    srv.hub.clock = wall or Wall()
    srv.wall = srv.hub.clock
    return srv


def relogin(srv: FlowServer, u: FlowUser) -> None:
    """Close the socket, log in again over REST (new token) and reconnect."""
    u.disconnect()
    u.connect(srv.login(u.name))
    u.barrier()


def land_pack(srv: FlowServer, users: list[FlowUser], pack_id: str, *, exp_ai: bool = True,
              fresh: bool = True) -> str:
    host = users[0]
    body = {"mode": "expedition", "pack_id": pack_id, "team_size": 4, "fresh": fresh}
    if exp_ai:
        body["exp_ai_v1"] = True
    r = host.ok("CREATE_ROOM", body)
    assert r.get("exp_ai", 0) == (1 if exp_ai else 0), r
    host.wait(lambda f: f.get("type") == "EXP_WORLD" and _world_pack(f) in (None, pack_id))
    for u in users[1:]:
        j = {"code": r["code"], "team": "A", "fresh": fresh}
        if exp_ai:
            j["exp_ai_v1"] = True
        u.ok("JOIN_ROOM", j)
        u.wait(lambda f: f.get("type") == "EXP_WORLD")
    for u in users:
        u.barrier()
    return r["code"]


def _world_pack(f: dict) -> Optional[str]:
    p = f.get("payload") or {}
    return p.get("pack_id")


# ---------------------------------------------------------------------------------------------- invariants

def own_event_ids(srv: FlowServer, user: str) -> set[str]:
    return {r[0] for r in srv.rows("SELECT event_id FROM expedition_evidence WHERE username = ?", user)}


def all_event_ids(srv: FlowServer) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for user, eid in srv.rows("SELECT username, event_id FROM expedition_evidence"):
        out.setdefault(user, set()).add(eid)
    return out


def save_of(srv: FlowServer, user: str, pack_id: str = SEASONS) -> dict:
    return srv.call(srv.hub.db.get_expedition_save, user, pack_id) or {}


def dup_settlements(srv: FlowServer) -> list:
    """Any attempt settled twice (SYNC §2.3) or any lesson round written twice."""
    a = srv.rows("SELECT username, attempt_id, verb, COUNT(*) FROM expedition_evidence "
                 "WHERE verb IN ('predicted', 'answered') GROUP BY 1, 2, 3 HAVING COUNT(*) > 1")
    b = srv.rows("SELECT lesson_id, round_no, window, COUNT(*) FROM lesson_attempts GROUP BY 1, 2, 3 HAVING COUNT(*) > 1")
    c = srv.rows("SELECT username, visit_id, COUNT(*) FROM session_results WHERE visit_id != '' "
                 "GROUP BY 1, 2 HAVING COUNT(*) > 1")
    return a + b + c


def nobody_stuck(o: Oracle, users: list[FlowUser]) -> None:
    for u in users:
        p = o.player(u.name)
        assert p.current is None, (u.name, p.current and {k: p.current.get(k) for k in ("encounter_id", "kind")})
        assert p.talk is None, (u.name, p.talk)
        g = o.game(u.name)
        assert not g.in_peer(u.name), u.name
        assert u.name not in {m for j in g.jigsaws.values() for m in j["members"]}, u.name


# ---------------------------------------------------------------------------------------------- co-op modes

def encounters(u: FlowUser, zone: int, kind: str) -> list[dict]:
    return [e for e in u.world["encounters"] if e.get("zone") == zone and e["kind"] == kind]


def villager_talk(o: Oracle, u: FlowUser, enc: str, *, input_mode: str = "text") -> dict:
    """A plain villager by text (the follow-up, when one opens, is skipped: SPEC-EXP-AI §3.1). Returns EXP_RESULT."""
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    m = u.mark()
    r = u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": o.answer_for(u.name), "input_mode": input_mode})
    res = r if "result" in r else u.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)["payload"]
    u.barrier()
    t = o.player(u.name).talk
    if t is not None and t.get("stage") == "followup":
        u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    return res


def fog_monster(o: Oracle, u: FlowUser, enc: str, *, correct: bool = True, level: int = 3,
                input_mode: str = "text") -> dict:
    """A fog monster; any follow-up is answered once by text with input_mode (voice refused → text)."""
    walk_to(u, enc)
    u.ok("EXP_INTERACT", {"encounter_id": enc})
    r = u.ok("EXP_ANSWER", {"encounter_id": enc, "level": level, "answer": o.answer_for(u.name, correct)})
    res = r.get("result") or {}
    for _ in range(3):
        t = o.player(u.name).talk
        if t is None or t.get("encounter_id") != enc:
            break
        u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "text": "因為同一根竿子影子變短了",
                          "input_mode": input_mode})
    if o.current(u.name) is not None:
        u.ok("EXP_LEAVE_ENCOUNTER", {})
    return res


def relic(o: Oracle, members: list[FlowUser], enc: str, level: int = 2) -> dict:
    """Jigsaw ruin (expedition §4.1): rally 2+, start, each places own stones in the right order, all agree."""
    for u in members:
        walk_to(u, enc)
        u.ok("EXP_INTERACT", {"encounter_id": enc})
    g = o.game(members[0].name)
    if enc not in g.jigsaws:
        members[0].ok("EXP_RALLY_START", {"encounter_id": enc})
    j = g.jigsaws[enc]
    by = {u.name: u for u in members}
    for i, cid in enumerate(j["key"]["order"]):
        by[j["cards"][cid]["owner"]].ok("EXP_JIGSAW_PLACE", {"encounter_id": enc, "card_id": cid, "slot": i})
    results = {}
    for u in members:
        m = u.mark()
        r = u.ok("EXP_JIGSAW_AGREE", {"encounter_id": enc, "level": level})
        if (r.get("jigsaw") or {}).get("result") is not None:
            results[u.name] = r["jigsaw"]["result"]
    for u in members:
        u.drain()
        if u.name not in results:
            got = [f["payload"] for f in u.frames if f.get("type") == "EXP_JIGSAW" and "result" in f["payload"]
                   and f["payload"]["encounter_id"] == enc]
            results[u.name] = got[-1]["result"]
        if o.current(u.name) is not None:
            u.ok("EXP_LEAVE_ENCOUNTER", {})
    assert enc not in g.jigsaws
    return results


def peer(o: Oracle, a: FlowUser, b: FlowUser, verdict: str = "ok") -> str:
    """Peer questioning (expedition §7): invite → accept → each asks → each answers → each grades."""
    pb = o.player(b.name)
    a.move(pb.x + 0.5, pb.z)
    pid = a.ok("EXP_PEER_INVITE", {"user": b.name})["peer_id"]
    b.ok("EXP_PEER_REPLY", {"peer_id": pid, "accept": True})
    g = o.game(a.name)
    cid = g.peers[pid]["concept_id"]
    point = g.pack.concept(cid).points[0]
    for u in (a, b):
        u.ok("EXP_PEER_ASK", {"peer_id": pid, "point_id": point.point_id, "card": "why",
                              "text": f"為什麼「{point.name}」會這樣呢？"})
    for u in (a, b):
        u.ok("EXP_PEER_ANSWER", {"peer_id": pid, "level": 2, "text": point.content[:160]})
    for u in (a, b):
        u.ok("EXP_PEER_GRADE", {"peer_id": pid, "verdict": verdict})
    assert not g.in_peer(a.name) and not g.in_peer(b.name)
    return pid


def help_request(u: FlowUser) -> dict:
    """Stuck: H-7 help (EXP_GUIDE action help). RESULT {guide}."""
    return u.ok("EXP_GUIDE", {"action": "help"})


def leave_island(u: FlowUser, report: bool = True) -> dict:
    """LEAVE_ROOM; returns {port_card, update} from the frames it caused. report=False: the visit had nothing to
    record (no LEARNING_UPDATE is sent), so do not wait for one."""
    m = u.mark()
    u.ok("LEAVE_ROOM", {})
    if report:
        u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m)
    u.barrier()
    cards = [f["payload"] for f in u.frames[m:] if f.get("type") == "EXP_PORT_CARD"]
    ups = [f["payload"] for f in u.frames[m:] if f.get("type") == "LEARNING_UPDATE"]
    return {"port_card": cards[-1] if cards else None, "update": ups[-1] if ups else None}


def deep(x):
    return copy.deepcopy(x)
