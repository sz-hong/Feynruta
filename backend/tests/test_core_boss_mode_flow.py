"""G01 G08 第二階段：關主「講」回合的作答方式，經真的 Hub、WebSocket 與注入時鐘跑 2–4 人（契約 §G.1、§G.6）。

截止與作答同時到、重送、沒人選、選前／選後斷線重連。組句判準用測試包 content/packs/test 的核可判準，
掛到季節包每個重點上（正式包沒有核可判準）；每回合都抽 talk（階段另測）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import backend.game.expedition.coop as coop_mod
from backend.packs.schema import Compose
from backend.tests.flow_harness import PACK, FlowServer, Oracle, land, prepare_zone, walk_to
from shared import protocol as P

ROOT = Path(__file__).resolve().parents[2]
BOSS = "z0-boss"
NAMES = ("amy", "ben", "cat", "dan")
GRACE, TIMEOUT = 5, 30
_TEST_PACK = json.loads((ROOT / "content/packs/test/compose-test.json").read_text(encoding="utf-8"))
COMPOSE = Compose.model_validate(_TEST_PACK["concepts"][0]["points"][0]["compose"])
SECRET = next(e["distractor_reason"] for e in _TEST_PACK["concepts"][0]["points"][0]["compose"]["evidence"]
              if e.get("distractor_reason"))


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setattr(coop_mod, "boss_round_type", lambda pack, cids, r, last, rng, exclude=None: (cids[0], "talk"))
    made = []

    def build(n):
        srv = FlowServer(tmp_path / f"bm{len(made)}.db", boss_explain_modes=True, boss_phases=False,
                         boss_mode_timeout_s=TIMEOUT, boss_mode_ready_grace_s=GRACE)
        made.append(srv)
        for c in srv.hub.packs[PACK].concepts:
            for pt in c.points:
                object.__setattr__(pt, "compose", COMPOSE)
        us = [srv.user(name) for name in NAMES[:n]]
        land(srv, us)
        oracle = Oracle(srv)
        prepare_zone(srv, oracle, us[0], 0)
        for u in us:
            walk_to(u, BOSS)
        marks = {u.name: u.mark() for u in us}
        for u in us:
            r = u.req("EXP_INTERACT", {"encounter_id": BOSS})
            assert r["type"] == "RESULT", (u.name, r)
        g = oracle.game(us[0].name)
        assert BOSS in g.battles and set(g.battles[BOSS]["modes"]) == {u.name for u in us}
        return srv, us, g, marks
    yield build
    for s in reversed(made):                 # 後建的先關：FlowServer.close 還原的是建它之前的 new_seed
        s.close()


def owner(u, since=0):
    """本人最新的方式欄位（RESULT、本人的 EXP_BATTLE 副本，或 AI 評完的 EXP_RESULT）。"""
    u.drain()
    for f in reversed(u.frames[since:]):
        pl = f.get("payload") or {}
        if f.get("type") in ("RESULT", "EXP_BATTLE", "EXP_RESULT") and any(k in pl for k in ("mode_offer", "my_mode", "unanswered")):
            return pl
    raise AssertionError(f"{u.name}: no answer-mode fields")


def mode(u, g, m, rnd=None):
    return u.req("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": rnd or g.battles[BOSS]["round"] + 1, "mode": m})


def answer(u, g, correct=True):
    cur = g.players[u.name].current
    if cur.get("boss_mode") == "compose":
        ans = cur["compose_answers"][0] if correct else list(reversed(cur["compose_answers"][0]))
    else:
        ans = cur["key"]["answer_card"]["content"]
    return u.req("EXP_ANSWER", {"encounter_id": BOSS, "level": 2, "answer": ans})


def no_leaks(us):
    for u in us:
        u.drain()
        text = "".join(f["_raw"] for f in u.frames)
        assert SECRET not in text
        for f in u.frames:
            if f.get("type") == "EXP_BATTLE" and any(k in f["payload"] for k in P.BOSS_OWNER_KEYS):
                assert "pick_reason" not in f["payload"] or "mode_offer" not in f["payload"]
                assert not P._key_in(f["payload"].get("battle"), P.BOSS_OWNER_KEYS)


@pytest.mark.parametrize("n", [2, 3, 4])
def test_everyone_gets_an_offer_without_the_question_and_nobody_choosing_moves_on(table, n):
    srv, us, g, marks = table(n)
    b = g.battles[BOSS]
    hp = b["hp"]
    for u in us:
        o = owner(u, marks[u.name])
        assert o["mode_offer"]["round"] == 1 and o["mode_offer"]["options"] == ["free", "compose"]
        assert "next_question" not in o and o["mode_offer"]["left_s"] is None      # 寬限內、還沒 ready：尚未起算
    srv.advance(GRACE + TIMEOUT + 0.5)                                              # 沒人選：Server 起算後逾時
    assert b["round"] == 1 and b["hp"] == hp and not b["over"]                      # 不算錯、不扣血，照常進下一回合
    for u in us:
        o = owner(u)
        assert o["mode_offer"]["round"] == 2
        assert u.of_type("EXP_BATTLE", marks[u.name])
    rows = b.get("unanswered_log") or []
    assert sorted((r["user"], r["round"], r["reason"]) for r in rows) == sorted((u.name, 1, "timeout") for u in us)
    no_leaks(us)


@pytest.mark.parametrize("n", [2, 4])
def test_choice_just_before_the_deadline_counts_and_at_the_deadline_has_one_outcome(table, n):
    srv, us, g, marks = table(n)
    amy, ben = us[0], us[1]
    b = g.battles[BOSS]
    assert mode(amy, g, "ready")["type"] == "RESULT"                               # amy 從 ready 起算
    srv.advance(TIMEOUT - 0.5)
    r = mode(amy, g, "compose")                                                     # 截止前半秒：算數
    assert r["type"] == "RESULT" and r["payload"]["my_mode"] == "compose"
    assert r["payload"]["next_question"]["mode"] == "compose" and SECRET not in r["_raw"]
    srv.advance(GRACE + 0.5)                                                        # 過了其餘人的截止（Server 起算）
    late = mode(ben, g, "free", rnd=1)                                              # 截止後才到的選擇：只有一個結果
    assert late["type"] == "ERROR" and late["payload"]["code"] in ("ALREADY_SUBMITTED", "WRONG_STEP")
    assert b["modes"][ben.name]["state"] == "timeout"
    assert [r for r in b["unanswered_log"] if r["user"] == ben.name] == \
        [{"user": ben.name, "round": 1, "reason": "timeout", "mode_open_ms": TIMEOUT * 1000}]
    assert owner(ben)["unanswered"] == {"round": 1, "reason": "timeout"}
    assert answer(amy, g)["type"] == "RESULT"                                       # 選了的人仍可作答
    assert b["round"] == 1                                                          # 全員定了 → 結算進下一回合
    no_leaks(us)


def test_resend_does_not_restart_the_clock_or_change_the_choice(table):
    srv, us, g, marks = table(2)
    amy, ben = us
    first = mode(amy, g, "ready")["payload"]["mode_offer"]["left_s"]
    srv.advance(10)
    again = mode(amy, g, "ready")["payload"]["mode_offer"]["left_s"]                # 重複 ready：不重計
    assert first == TIMEOUT and again == TIMEOUT - 10
    assert mode(ben, g, "skip")["payload"]["unanswered"] == {"round": 1, "reason": "skipped"}
    assert mode(ben, g, "skip")["payload"]["code"] == "ALREADY_SUBMITTED"         # 重送 skip：已定
    r = mode(amy, g, "free")
    assert r["type"] == "RESULT" and r["payload"]["my_mode"] == "free"
    dup = mode(amy, g, "compose")                                                   # 重送另一種：已定
    assert dup["type"] == "ERROR" and dup["payload"]["code"] == "ALREADY_SUBMITTED"
    assert mode(amy, g, "ready")["payload"]["my_mode"] == "free"                    # ready 回本人現況
    assert answer(amy, g)["type"] == "RESULT"
    assert g.battles[BOSS]["round"] == 1
    twice = answer(amy, g)                                                          # 重送答案：不再算一次
    assert twice["type"] == "ERROR" and g.battles[BOSS]["round"] == 1
    no_leaks(us)


def test_four_players_compose_free_and_reconnect_before_and_after_choosing(table):
    srv, us, g, marks = table(4)
    amy, ben, cat, dan = us
    b = g.battles[BOSS]
    for u in us:
        assert mode(u, g, "ready")["type"] == "RESULT"
    assert mode(amy, g, "compose")["payload"]["my_mode"] == "compose"
    assert mode(ben, g, "free")["payload"]["my_mode"] == "free"
    assert mode(dan, g, "free")["payload"]["my_mode"] == "free"
    cat.disconnect()                                                                # 選之前斷線
    dan.disconnect()                                                                # 選之後斷線
    srv.advance(3)
    m = cat.mark()
    cat.connect()
    cat.barrier()
    o = owner(cat, m)
    assert o["mode_offer"]["round"] == 1 and 0 < o["mode_offer"]["left_s"] <= TIMEOUT - 3
    assert "next_question" not in o
    m = dan.mark()
    dan.connect()
    dan.barrier()
    o = owner(dan, m)
    assert o["my_mode"] == "free" and o["next_question"]["type"] == "talk" and "mode_offer" not in o
    assert mode(cat, g, "compose")["payload"]["my_mode"] == "compose"
    for u in (amy, ben, cat, dan):
        assert answer(u, g, correct=u is not cat)["type"] == "RESULT"
    assert b["round"] == 1 and b["hp"] < b["hp_max"]
    assert not b.get("unanswered_log")
    for u in us:                                                                    # 下一回合：每人各自的 offer
        o = owner(u)
        assert "mode_offer" in o, u.name
        assert o["mode_offer"]["round"] == 2
    no_leaks(us)


def test_offline_at_the_deadline_is_disconnected_and_the_round_still_settles(table):
    srv, us, g, marks = table(3)
    amy, ben, cat = us
    b = g.battles[BOSS]
    assert mode(amy, g, "free")["type"] == "RESULT"
    assert mode(ben, g, "skip")["type"] == "RESULT"
    cat.disconnect()
    assert answer(amy, g)["type"] == "RESULT"
    srv.advance(GRACE + TIMEOUT + 0.5)
    assert [(r["user"], r["reason"]) for r in b["unanswered_log"]] == [("ben", "skipped"), ("cat", "disconnected")]
    # W6-2（SPEC-EXP-SYNC §9.4.1）：離線者留到島上的寬限期滿，下一回合不出題給他（取代 W5u 的「結算時退出」）
    assert b["round"] == 1 and cat.name in b["alive"] and cat.name in b["out"]
    assert owner(amy)["mode_offer"]["round"] == 2
    no_leaks([amy, ben])


def test_the_last_skip_reports_the_round_it_skipped(table):
    srv, us, g, marks = table(2)
    amy, ben = us
    assert mode(amy, g, "free")["type"] == "RESULT" and answer(amy, g)["type"] == "RESULT"
    r = mode(ben, g, "skip")
    assert r["payload"]["unanswered"] == {"round": 1, "reason": "skipped"}
