"""G08 acceptance, whole game: four players from landing through every zone to the summit and back to the harbour.

Coordinator (W5): the G08 flags on together with every W4/W5 flag in one four-player game, and the same game with
only one of the three G08 flags on at a time (the W4/W5 flags stay on). Assert at every boss and fog monster:
nobody stuck, one outcome per player per round, nothing leaked, flags gate exactly their feature.

Clauses: docs/plans/w5-g08-contract.md §A.1–§A.5 (answer modes), §B + §G.3 (phases), §C + §G.4 (fog follow-ups:
normal ≤ 1, elite ≤ 2), §G.1 (timeout / skip / reconnect / unanswered_reason), §G.2 (compose never leaks),
§G.6 (1–4 players, reconnect before and after choosing, no double payout, next round continues, flags off
unchanged); SPEC-EXP-SYNC §2.3 (settle once) and §12 (flags); SPEC-JOURNEY (summit → EXP_CLEAR → harbour).
FakeAI, FakeClock, fixed map seeds; the compose blocks come from a test copy of the seasons pack (§G.2: the
shipped pack may not mark them approved).
"""
from __future__ import annotations

import collections
import json

import pytest

from backend.tests import flow_g08 as g
from backend.tests.flow_05c import lab_snapshot, predicted
from backend.tests.flow_harness import (EV_OK, LAB_ENC, PATH, PREDICT_OK, FlowServer, Oracle, land, prepare_zone,
                                        walk_to)
from backend.tests.flow_w4 import W4_FLAGS, holder_of, reconnect

G08 = ("boss_explain_modes", "boss_phases", "fog_followups")
W5_OTHER = ("port_cards",)
VARIANTS = {"all": G08, **{f"only-{f}": (f,) for f in G08}}
BOSSES = ("z0-boss", "z1-boss", "z2-boss", "summit-boss")
OWN_TYPES = {"RESULT", "EXP_BATTLE", "EXP_TALK", "EXP_RESULT", "EXP_STATE", "EXP_GUIDE", "EXP_DIRECTOR"}

# What each player does when a talk round offers a choice (§G.6 四人案例), per boss.
#   amy compose, ben free, cal skip; dee: times out (z0), reconnects before choosing (z1),
#   reconnects after choosing (z2), composes at the summit.
DEE = {"z0-boss": "wait", "z1-boss": "reconnect-before", "z2-boss": "reconnect-after", "summit-boss": "compose"}


def plan(i: int, boss: str) -> str:
    return ("compose", "free", "skip")[i] if i < 3 else DEE[boss]


def server(tmp_path, monkeypatch, variant: str) -> FlowServer:
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)                     # every boss opens with a talk round, so each one offers modes
    flags = {f: True for f in (*W4_FLAGS, *W5_OTHER)}
    flags.update({f: f in VARIANTS[variant] for f in G08})
    return FlowServer(tmp_path / f"g08-journey-{variant}.db", boss_mode_timeout_s=g.TIMEOUT_S, **flags)


# ---------------------------------------------------------------------------------------------- fog monsters

def play_monsters(srv, o, users, zone, stats) -> None:
    """Every fog monster of the zone, players in turn; answer each follow-up by text, skip or leaving (§C, I-12)."""
    acts = ("text", "skip", "leave")
    mons = [e for e in users[0].world["encounters"] if e.get("zone") == zone and e["kind"] == "monster"]
    for k, e in enumerate(mons):
        u = users[k % len(users)]
        enc = e["encounter_id"]
        if enc in o.player(u.name).done:
            continue
        walk_to(u, enc)
        u.ok("EXP_INTERACT", {"encounter_id": enc})
        r = u.ok("EXP_ANSWER", {"encounter_id": enc, "level": 3, "answer": o.answer_for(u.name)})
        asked = 0
        elite = False
        for _ in range(4):
            t = o.player(u.name).talk
            if t is None or t.get("encounter_id") != enc:
                break
            assert t.get("asker") == "monster", t                                   # §C: the monster asks
            assert asked or "talk" in r or "talk" in (r.get("result") or {}), r      # announced in the RESULT
            asked += 1
            elite = elite or _is_elite(o, u, t)
            act = acts[stats["followups"] % 3]
            stats["followups"] += 1
            if act == "text":
                r = u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "text": "因為影子變短了"})
            elif act == "skip":
                r = u.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})
            else:
                r = u.ok("EXP_LEAVE_ENCOUNTER", {})
            res = r.get("talk_result")
            if res is not None:
                assert res.get("correction", {}).get("correction"), res              # §G.4 closing line always
        assert asked <= (2 if elite else 1), (enc, asked, elite)                     # §C: normal ≤ 1, elite ≤ 2
        stats["monsters"] += 1
        stats["elite_second"] += asked == 2
        if o.current(u.name) is not None:
            u.ok("EXP_LEAVE_ENCOUNTER", {})
        assert o.player(u.name).talk is None and o.current(u.name) is None           # nobody stuck
        assert enc in o.player(u.name).done                                          # settled once, then released


def _is_elite(o, u, t) -> bool:
    try:
        c = o.game(u.name).pack.concept(t["concept_id"])
    except KeyError:
        return False
    fog_id = (t.get("key") or {}).get("fog_id")
    return any(f.elite for f in c.fog if f.fog_id == fog_id)


# ---------------------------------------------------------------------------------------------- bosses

def fight(srv, o, users, boss, stats, modes_on: bool) -> None:
    """Rally → every round: choose per plan() when offered, answer correctly, let the clock expire for `wait`."""
    gm = o.game(users[0].name)
    for u in users:
        walk_to(u, boss, dz=1.0)
    for u in users:
        r = u.req("EXP_INTERACT", {"encounter_id": boss})
        assert r["type"] == "RESULT", (u.name, r)
    offered_rounds = set()
    for _ in range(60):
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
                assert modes_on, b                                                     # §12: flag off → no choice
                offered_rounds.add(rnd)
                act = plan(i, boss)
                if act == "wait":
                    continue
                if act == "reconnect-before":                                         # §A.5 未選：重送 mode_offer
                    snap = reconnect(srv, u)
                    offers = [p.get("mode_offer") for f in snap for p in [f.get("payload") or {}]
                              if isinstance(p, dict) and p.get("mode_offer")]
                    assert offers and offers[-1]["round"] == rnd, [f["type"] for f in snap]
                    stats["reconnect_before"] += 1
                    act = "free"
                choice = "free" if act == "reconnect-after" else act
                u.ok("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": "ready"})
                r = u.req("EXP_BOSS_MODE", {"encounter_id": boss, "round": rnd, "mode": choice})
                assert r["type"] == "RESULT" and r["payload"].get("my_mode") == choice, r
                stats[choice] += 1
                stats[f"{choice}:{u.name}"] += 1
                if choice == "skip":
                    assert r["payload"]["unanswered"]["reason"] == "skipped", r
                    moved = True
                    continue
                if act == "reconnect-after":                                          # §A.5 已選：題面，不再 offer
                    snap = reconnect(srv, u)
                    mine = [f["payload"] for f in snap if f["type"] == "EXP_BATTLE"]
                    assert mine and mine[-1].get("my_mode") == "free" and not mine[-1].get("mode_offer"), mine
                    assert mine[-1].get("next_question"), mine
                    stats["reconnect_after"] += 1
                cur = o.current(u.name)
            if cur.get("boss_mode") == "compose":
                ans = list(cur["compose_answers"][0])
            else:
                ans = o.answer_for(u.name)
            r = u.req("EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": ans})
            assert r["type"] == "RESULT", (u.name, boss, r)
            now = o.current(u.name)
            if now is not None and "battle" in now and now["battle"]["round"] + 1 == rnd \
                    and u.name in now["battle"]["answered"]:                           # round still open
                dup = u.req("EXP_ANSWER", {"encounter_id": boss, "level": 3, "answer": ans})
                assert dup["type"] == "ERROR" and dup["payload"]["code"] == "ALREADY_SUBMITTED", dup   # §G.6 不重領
                stats["dups"] += 1
            stats["answers"] += 1
            moved = True
        if not moved:
            srv.advance(g.READY_GRACE_S + g.TIMEOUT_S + 1)                              # §G.1: the clock settles it
            stats["timeouts"] += 1
    assert boss in gm.opened, f"{boss} not defeated"
    stats["offered_rounds"] += len(offered_rounds)


# ---------------------------------------------------------------------------------------------- the lab (W4 flags)

def group_lab(srv, o, users) -> None:
    """Zone-3 shadow lab with lab_roles / lab_continue_solo on: join, start, predict, noon, evidence, leave."""
    for u in users:
        walk_to(u, LAB_ENC)
    amy, rest = users[0], users[1:]
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in rest:
        u.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    for u in users:
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    for u in users:
        u.barrier()
    hu = holder_of(o, lab_id, users)
    rev = lab_snapshot(hu, lab_id)["controls"]["sun"]["rev"]
    for v in PATH[1:]:
        r = hu.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)
        rev = r["lab"]["controls"]["sun"]["rev"]
    assert r["lab"]["phase"] == "revealed", r["lab"]
    for u in users:
        u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
        u.lab_ok("leave", lab_id)
    for u in users:
        assert len(predicted(srv, u.name)) == 1, u.name                                 # SYNC §2.3


# ---------------------------------------------------------------------------------------------- the journey

@pytest.mark.parametrize("variant", list(VARIANTS))
def test_g08_four_player_journey(tmp_path, monkeypatch, variant):
    srv = server(tmp_path, monkeypatch, variant)
    try:
        _journey(srv, variant)
    finally:
        srv.close()


def _journey(srv, variant):
    on = set(VARIANTS[variant])
    o = Oracle(srv)
    users = [srv.user(x) for x in g.NAMES[:4]]
    marks = {u.name: u.mark() for u in users}
    land(srv, users)
    stats = collections.Counter()
    modes_on = "boss_explain_modes" in on
    for z, boss in enumerate(BOSSES):
        if z <= 2:
            play_monsters(srv, o, users, z, stats)
            prepare_zone(srv, o, users[0], z)
        if z == 2:
            group_lab(srv, o, users)
        clear_mark = {u.name: u.mark() for u in users}
        fight(srv, o, users, boss, stats, modes_on)
        for u in users:
            u.barrier()
            assert o.current(u.name) is None or "battle" not in o.current(u.name), (u.name, boss)   # not stuck
    for u in users:                                                                      # summit → EXP_CLEAR
        clear = u.wait(lambda f: f.get("type") == "EXP_CLEAR", since=clear_mark[u.name])["payload"]
        assert "analysis" in clear, clear

    # ---- flags gate exactly their feature (SYNC §12)
    if modes_on:
        assert stats["offered_rounds"] >= len(BOSSES), stats                            # pinned talk opens each boss
        assert stats["compose"] and stats["free"] and stats["skip"], stats
        assert stats["timeouts"] >= 1 and stats["reconnect_before"] == 1 and stats["reconnect_after"] == 1, stats
    else:
        assert stats["offered_rounds"] == 0 and not stats["compose"], stats
    if "fog_followups" in on:
        assert stats["followups"] >= 1, stats                                           # §C: monsters do ask
    else:
        assert stats["followups"] == 0, stats

    # ---- one outcome per player per boss round, reasons as chosen (§G.1, SYNC §2.3)
    for i, u in enumerate(users):
        rows = g.evidence_rows_all(srv, u.name)
        un = [r for r in rows if r.get("verb") == "unanswered"]
        keys = collections.Counter((r.get("encounter_id"), r.get("round")) for r in un)
        assert all(c == 1 for c in keys.values()), keys                                 # never twice per round
        reasons = collections.Counter(r.get("unanswered_reason") for r in un)
        if not modes_on:
            assert not un, un
        elif i == 2:
            assert reasons == {"skipped": stats["offered_rounds"]}, reasons              # cal skips every offer
        elif i == 3:
            assert reasons == {"timeout": 1}, reasons                                   # dee at z0 only
        else:
            assert not un, un
        compose = [r for r in rows if r.get("verb") == "answered" and r.get("answer_kind") == "compose"]
        assert all(r.get("modality") == "operate" and r.get("qtype") == "talk" for r in compose), compose   # §A.3
        if modes_on and i == 0:
            assert len(compose) == stats[f"compose:{u.name}"] >= len(BOSSES), (compose, stats)   # one per choice
        att = collections.Counter(r.get("attempt_id") for r in rows if r.get("verb") == "answered")
        assert all(c == 1 for c in att.values()), att                                   # settled once
        assert not [r for r in rows if r.get("verb") == "unanswered" and r.get("verdict") == "wrong"]

    # ---- nothing private crosses players; content-only fields are never sent (§G.2, §A.2)
    for u in users:
        u.barrier()
        frames = u.frames[marks[u.name]:]
        for path, k in g.walk_keys(g.battle_payloads(u, marks[u.name])):                # boss payloads (§A.2)
            assert k not in g.CONTENT_ONLY_KEYS, (u.name, path, k)
        for path, k in g.walk_keys([f.get("payload") for f in frames]):
            assert k not in ("compose_answers", "distractor_reason", "compose_question", "free_question"), \
                (u.name, path, k)
        for f in frames:
            if f.get("type") not in OWN_TYPES:
                txt = json.dumps(f, ensure_ascii=False)
                assert '"my_mode"' not in txt and '"mode_offer"' not in txt, (u.name, f.get("type"))
            p = f.get("payload") if isinstance(f.get("payload"), dict) else {}
            for _, k in g.walk_keys(p.get("battle")):
                assert k not in ("my_mode", "mode", "modes"), (u.name, f.get("type"))  # battle is shared

    # ---- back to the harbour: one report, XP once (SYNC §2.3)
    for u in users:
        m = u.mark()
        u.ok("LEAVE_ROOM")
        assert u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=m)["payload"]
        u.ok("HARBOR_ENTER")
    for u in users:
        assert len(srv.rows("SELECT visit_id FROM session_results WHERE username = ?", u.name)) == 1, u.name
        xp = srv.rows("SELECT COUNT(*) FROM xp_ledger WHERE username = ? AND reason_code = 'expedition'", u.name)
        assert xp[0][0] == 1, u.name
    assert srv.rows("SELECT username, attempt_id FROM expedition_evidence WHERE verb IN ('predicted', 'answered') "
                    "GROUP BY username, verb, attempt_id HAVING COUNT(*) > 1") == []


# ---------------------------------------------------------------------------------------------- elite, real data

ELITE_PACK = "dev-compose-test"          # content/packs/test/compose-test.json: fictional, elite f1 + approved m1


@pytest.mark.parametrize("n", [1, 2])
def test_g08_elite_second_followup_and_compose_on_the_test_island(tmp_path, monkeypatch, n):
    """§C / §G.4 with the content-model test pack: the elite asks twice (two prompts), never a third time, pays no
    lights; the closing line names the observation; then the boss (compose, approved criteria) and the summit,
    back to the harbour. All W4/W5 and G08 flags on."""
    import shutil
    from backend.tests import flow_harness as fh
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(fh.PACKS / "jh-science-seasons.json", d)
    shutil.copy(fh.PACKS / "test" / "compose-test.json", d)
    monkeypatch.setattr(fh, "PACKS", d)
    g.pin_talk_first(monkeypatch)
    flags = {f: True for f in (*W4_FLAGS, *W5_OTHER, *G08)}
    # 測試包是 dev_only：只有開發／測試設定才載入（content-pack §1.15）
    srv = FlowServer(tmp_path / f"elite-{n}.db", boss_mode_timeout_s=g.TIMEOUT_S, allow_pending_packs=True, **flags)
    try:
        o = Oracle(srv)
        users = [srv.user(x) for x in g.NAMES[:n]]
        host = users[0]
        r = host.ok("CREATE_ROOM", {"mode": "expedition", "pack_id": ELITE_PACK, "team_size": 4, "exp_ai_v1": True,
                                    "fresh": True})
        host.wait(lambda f: f.get("type") == "EXP_WORLD")
        for u in users[1:]:
            u.ok("JOIN_ROOM", {"code": r["code"], "team": "A", "exp_ai_v1": True, "fresh": True})
            u.wait(lambda f: f.get("type") == "EXP_WORLD")
        for u in users:
            u.barrier()
        marks = {u.name: u.mark() for u in users}

        # ---- the elite fog monster: two follow-ups, then none
        enc = next(e["encounter_id"] for e in host.world["encounters"] if e["kind"] == "monster")
        walk_to(host, enc)
        host.ok("EXP_INTERACT", {"encounter_id": enc})
        host.ok("EXP_ANSWER", {"encounter_id": enc, "level": 3, "answer": o.answer_for(host.name)})
        lights = o.player(host.name).lights
        t1 = o.player(host.name).talk
        assert t1 and t1["asker"] == "monster" and _is_elite(o, host, t1), t1
        r1 = host.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "text": "因為日誌的日期不同"})
        assert r1["talk_result"]["correction"]["correction"], r1                    # §G.4 closing line
        t2 = o.player(host.name).talk
        assert t2 and t2["asker"] == "monster" and t2["question"] != t1["question"], (t1, t2)   # elite: a second
        assert t2["key"]["monster_id"] != t1["key"]["monster_id"]
        r2 = host.ok("EXP_TALK", {"encounter_id": enc, "stage": "followup", "skip": True})
        assert r2["talk_result"]["skipped"] and r2["talk_result"]["correction"]["correction"], r2
        assert not r2.get("talk") and o.player(host.name).talk is None              # never a third (§C)
        assert o.player(host.name).lights == lights                                  # §G.4 不額外發燈火
        if o.current(host.name) is not None:
            host.ok("EXP_LEAVE_ENCOUNTER", {})
        assert enc in o.player(host.name).done

        # ---- boss with the approved compose, then the summit
        stats = collections.Counter()
        prepare_zone(srv, o, host, 0)
        fight(srv, o, users, "z0-boss", stats, True)
        clear_mark = {u.name: u.mark() for u in users}
        fight(srv, o, users, "summit-boss", stats, True)
        assert stats["compose:" + host.name] >= 2, stats
        for u in users:
            assert "analysis" in u.wait(lambda f: f.get("type") == "EXP_CLEAR", since=clear_mark[u.name])["payload"]
            for path, k in g.walk_keys(g.battle_payloads(u, marks[u.name])):
                assert k not in g.CONTENT_ONLY_KEYS, (u.name, path, k)               # §A.2 with real content
        for u in users:
            mark = u.mark()
            u.ok("LEAVE_ROOM")
            u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=mark)         # 報告由背景 task 寫入，寫完才送（SYNC §11.5）
            u.ok("HARBOR_ENTER")
        for u in users:
            assert len(srv.rows("SELECT visit_id FROM session_results WHERE username = ?", u.name)) == 1
        assert srv.rows("SELECT username, attempt_id FROM expedition_evidence WHERE verb = 'answered' "
                        "GROUP BY username, attempt_id HAVING COUNT(*) > 1") == []
    finally:
        srv.close()
