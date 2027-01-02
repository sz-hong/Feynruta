"""AC-JNY-04 (SPEC-JOURNEY §2, §5): no AI and no microphone, solo and four players, a fixed map seed, from zone 1 to
the tower keeper with a boss explanation ("talk") round forced at every boss — and nothing typed anywhere.

Real FlowServer with the model off (main._make_ai returns None), both W4 flag sides plus the G08 flags
(boss_explain_modes, boss_phases, fog_followups). The pack is a test copy of the seasons pack whose points carry
approved compose blocks (flow_g08.compose_packs: the shipped pack's compose blocks are still pending review, so it
cannot offer compose yet); round 1 of every boss is pinned to talk (flow_g08.pin_talk_first).

Every message a player sends is recorded. Typed characters = free text the player had to write: any `text` field,
and any string answer to a talk question that is not compose. Required text must be 0.

Asserted (AC-JNY-04 clauses):
* 0 typed characters for every player, solo and four;
* every zone's gate opens, the tower keeper falls, EXP_CLEAR arrives;
* compose and oral answers are attributed apart: compose rows are answer_kind compose, modality operate, never
  "explained"; no voice row exists (no mic);
* switching or resending does not pay twice: a resent mode choice changes nothing, a second answer in the same
  round is ALREADY_SUBMITTED, a changed mode after choosing is refused, reconnecting restores the choice;
  XP once per player, one settlement per attempt;
* the old room is unchanged: a general room on the same seed offers no answer modes.
"""
from __future__ import annotations

import collections

import pytest

from backend.tests import flow_acceptance as fa
from backend.tests import flow_g08 as g
from backend.tests import flow_harness as fh
from backend.tests.flow_05c import lab_snapshot
from backend.tests.flow_harness import EV_OK, LAB_ENC, PATH, PREDICT_OK, Oracle, land, prepare_zone, walk_to
from backend.tests.flow_w4 import NAMES, SIDES, holder_of, reconnect

SIDE_IDS = [pytest.param("off", id="flags-off"), pytest.param("on", id="flags-on")]
BOSSES = ("z0-boss", "z1-boss", "z2-boss", "summit-boss")
SEED = 7
TEXT_KEYS = ("text", "draft")


def _record(monkeypatch) -> dict:
    """Record (user, type, payload) of every request a FlowUser sends."""
    sent = collections.defaultdict(list)
    real = fh.FlowUser.req

    def req(self, msg_type, payload=None, barrier=True):
        sent[self.name].append((msg_type, dict(payload or {})))
        return real(self, msg_type, payload, barrier)
    monkeypatch.setattr(fh.FlowUser, "req", req)
    return sent


def _typed(sent: list[tuple[str, dict]], talk_answers: list) -> int:
    n = sum(len(p[k]) for _, p in sent for k in TEXT_KEYS if isinstance(p.get(k), str))
    return n + sum(len(a) for a in talk_answers if isinstance(a, str))


def _monsters(o, users, zone, typed) -> None:
    """Fog monsters by choice; every follow-up the monster asks is skipped (allowed, nothing typed)."""
    mons = [e for e in users[0].world["encounters"] if e.get("zone") == zone and e["kind"] == "monster"]
    for k, e in enumerate(mons):
        u = users[k % len(users)]
        enc = e["encounter_id"]
        if enc in o.player(u.name).done:
            continue
        walk_to(u, enc)
        u.ok("EXP_INTERACT", {"encounter_id": enc})
        ans = o.answer_for(u.name)
        assert not isinstance(ans, str), ans                                    # a fog monster is a choice
        u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": ans})
        for _ in range(3):
            t = o.player(u.name).talk
            if t is None or t.get("encounter_id") != enc:
                break
            u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})
        if o.current(u.name) is not None:
            u.ok("EXP_LEAVE_ENCOUNTER", {})
        assert o.current(u.name) is None and o.player(u.name).talk is None


def _lab(o, users) -> None:
    """The shadow lab by operating only (solo or the whole group)."""
    for u in users:
        walk_to(u, LAB_ENC)
    if len(users) == 1:
        lab_id = users[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]["lab_id"]
    else:
        lab_id = users[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
        for u in users[1:]:
            u.lab_ok("join", lab_id)
        users[0].lab_ok("start", lab_id)
    for u in users:
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    hu = holder_of(o, lab_id, users) if len(users) > 1 else users[0]
    rev = lab_snapshot(hu, lab_id)["controls"]["sun"]["rev"]
    for v in PATH[1:]:
        r = hu.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
        rev = r["lab"]["controls"]["sun"]["rev"]
    for u in users:
        u.lab_ok("evidence", lab_id, item_id=fh.EV_ITEM, choice_ids=EV_OK)
        if o.player(u.name).talk is not None:                                   # a follow-up after the lab: skip
            u.ok("EXP_TALK", {"encounter_id": LAB_ENC, "stage": "followup", "skip": True})
        u.lab_ok("leave", lab_id)


PLAN = {0: "compose", 1: "compose", 2: "skip", 3: "wait"}     # §2: the team need not answer the same way


def _fight(srv, o, users, boss, stats, talk_answers) -> None:
    gm = o.game(users[0].name)
    for u in users:
        walk_to(u, boss, dz=1.0)
    for u in users:
        r = u.req("EXP_INTERACT", {"encounter_id": boss})
        assert r["type"] == "RESULT", (u.name, r)
    for _ in range(80):
        if boss in gm.opened:
            break
        moved = False
        for i, u in enumerate(users):
            cur = o.current(u.name)
            if cur is None or "battle" not in cur:
                continue
            b = cur["battle"]
            if u.name in b["answered"] or u.name not in b["alive"]:
                continue
            rnd = b["round"] + 1
            m = (b.get("modes") or {}).get(u.name)
            if m is not None and m["state"] == "offered":
                act = PLAN[i] if len(users) > 1 else "compose"
                if act == "wait":
                    continue
                u.ok("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": "ready"})
                r = u.req("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": act})
                assert r["type"] == "RESULT" and r["payload"].get("my_mode") == act, r
                stats[act] += 1
                if act == "skip":
                    moved = True
                    continue
                if not stats["resent"]:                                         # switching / resending (§2)
                    again = u.req("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": act})
                    other = u.req("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": "free"})
                    assert again["type"] == "ERROR" or again["payload"].get("my_mode") == act, again
                    assert other["type"] == "ERROR", other                     # no switching after choosing
                    if len(users) > 1:
                        snap = reconnect(srv, u)
                        mine = [f["payload"] for f in snap if f["type"] == "EXP_BATTLE"]
                        assert mine and mine[-1].get("my_mode") == act, mine   # the choice is restored
                    stats["resent"] += 1
                cur = o.current(u.name)
            if cur.get("boss_mode") == "compose":
                ans = list(cur["compose_answers"][0])
                stats["compose_answers"] += 1
            else:
                ans = o.answer_for(u.name)
                if (cur.get("qtype") or "") == "talk":
                    talk_answers.append(ans)                                    # would be typing
            r = u.req("EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": ans})
            assert r["type"] == "RESULT", (u.name, boss, r)
            now = o.current(u.name)
            if now is not None and "battle" in now and now["battle"]["round"] + 1 == rnd \
                    and u.name in now["battle"]["answered"]:
                dup = u.req("EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": ans})
                assert dup["type"] == "ERROR" and dup["payload"]["code"] == "ALREADY_SUBMITTED", dup
                stats["dups"] += 1
            moved = True
        if not moved:
            srv.advance(g.READY_GRACE_S + g.TIMEOUT_S + 1)
            stats["timeouts"] += 1
    assert boss in gm.opened, f"{boss} not defeated"


@pytest.mark.parametrize("n", [1, 4])
@pytest.mark.parametrize("side", SIDE_IDS)
def test_ac_jny_04_no_ai_no_mic_whole_island_to_the_tower_keeper_without_typing(tmp_path, monkeypatch, side, n):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    sent = _record(monkeypatch)
    flags = {**SIDES[side], **g.G08_FLAGS, "boss_mode_timeout_s": g.TIMEOUT_S}
    srv = fa.server(tmp_path, f"jny04-{side}-{n}", ai="off", map_seed=SEED, **flags)
    try:
        assert srv.hub.ai is None                                                       # the model is off
        o = Oracle(srv)
        users = [srv.user(x) for x in NAMES[:n]]
        land(srv, users)
        stats, talk_answers = collections.Counter(), []
        clear_mark = {}
        for z, boss in enumerate(BOSSES):
            if z <= 2:
                _monsters(o, users, z, stats)
                prepare_zone(srv, o, users[0], z)
            if z == 2:
                _lab(o, users)
            clear_mark = {u.name: u.mark() for u in users}
            _fight(srv, o, users, boss, stats, talk_answers)
            for u in users:
                u.barrier()
        gm = o.game(users[0].name)
        assert set(BOSSES) <= set(gm.opened), gm.opened                                 # every gate opens
        for u in users:
            u.wait(lambda f: f.get("type") == "EXP_CLEAR", since=clear_mark[u.name])

        # ---- 0 typed characters, for everyone
        for u in users:
            assert _typed(sent[u.name], []) == 0, [x for x in sent[u.name] if any(k in x[1] for k in TEXT_KEYS)]
        assert talk_answers == [], talk_answers
        assert stats["compose"] >= len(BOSSES) and stats["compose_answers"] >= len(BOSSES), stats  # forced talk
        assert stats["resent"] == 1, stats

        # ---- attribution, one settlement each, XP once
        for u in users:
            rows = g.evidence_rows_all(srv, u.name)
            assert not [r for r in rows if r.get("modality") in ("text", "voice")], u.name   # nothing typed or said
            compose = [r for r in rows if r.get("verb") == "answered" and r.get("answer_kind") == "compose"]
            for r in compose:
                assert r.get("modality") == "operate" and r.get("qtype") == "talk", r
            att = collections.Counter(r.get("attempt_id") for r in rows if r.get("verb") in ("answered", "predicted"))
            assert all(c == 1 for c in att.values()), att
        assert g.evidence_rows_all(srv, users[0].name) and [
            r for r in g.evidence_rows_all(srv, users[0].name) if r.get("answer_kind") == "compose"]
        for u in users:
            m = u.mark()
            u.ok("LEAVE_ROOM")
            u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m)
        for u in users:
            xp = srv.rows("SELECT COUNT(*) FROM xp_ledger WHERE username = ? AND reason_code = 'expedition'", u.name)
            assert xp == [(1,)], u.name

        # ---- the old room is unchanged: a general room on the same seed offers no answer modes
        g.land_general(srv, users)
        prepare_zone(srv, o, users[0], 0)
        for u in users:
            walk_to(u, "z0-boss", dz=1.0)
        marks = g.start_battle(users)
        for u in users:
            pays = g.battle_payloads(u, marks[users.index(u)])
            assert pays and not [p for p in pays if p.get("mode_offer") or p.get("my_mode")], pays
            b = (o.current(u.name) or {}).get("battle") or {}
            assert not b.get("modes"), b
    finally:
        srv.close()
