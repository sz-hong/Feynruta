"""W5-18：回顧同趟累加，不在第一次展示就凍結（docs/plans/w4-rulings.md §7；specs/protocol.md「回顧」；
docs/plans/w5-g10.md §5）。真的 Server、FakeAI（AI 呼叫以閘門控制，不用真的 sleep）。

1. 空的回顧不凍結。2. 已展示的事實保留 fact_id、順序與文字（含已採用的 AI 句）。3. 之後每次展示（EXP_LOG／
EXP_CLEAR）依一般順序接上尚未展示的種類，合計 ≤ 3。4. AI 每趟 ≤ 1 次，由第一次非空的規則回顧觸發；採用依
fact_id 套在當下的回顧；採用後 source 維持 ai，不再觸發。另含真的多人組實驗與預測錯的實驗。
"""
from __future__ import annotations

import asyncio

from backend.tests.flow_05c import lab_snapshot
from backend.tests.flow_harness import EV_OK, PREDICT_WRONG, Oracle, land
from backend.tests.flow_w4 import group_to_operate, lab_users
from backend.tests.test_core_recap_ai import (_play_lab, _unseed, fake, idle, make, recap_calls,  # noqa: F401
                                              recaps)


def _seed_one(srv, user, verb, k, verdict="ok", point="p2"):
    async def go():
        room = srv.hub.lobby.room_of(user)
        async with srv.hub._room_lock(room):
            p = room.game.players[user]
            p.events_mem.append({"verb": verb, "verdict": verdict, "concept_id": "solar-altitude", "point_id": point,
                                 "event_id": f"{p.visit_id}:{verb}:{k}"})
    srv.call(go)


def _seed_repair(srv, user, k):
    """真的修正：同一重點先答錯（p1），再做對變式（W5-19）。"""
    _seed_one(srv, user, "predicted", k, verdict="wrong", point="p1")
    _seed_one(srv, user, "variant", k + 1, point="p1")


def _gate(srv):
    """exp_recap 的 FakeAI 呼叫停在閘門前，直到 release()。"""
    box = {}

    async def mk():
        box["e"] = asyncio.Event()
    srv.call(mk)
    b = fake(srv)
    orig = b.call

    async def held(kind, data, timeout=0):
        if kind == "exp_recap":
            await box["e"].wait()
        return await orig(kind, data, timeout)
    b.call = held

    def release():
        async def go():
            box["e"].set()
        srv.call(go)
    return release


def _solo(make_):
    srv = make_()
    o = Oracle(srv)
    amy = srv.user("amy01")
    land(srv, [amy])
    return srv, o, amy


def _ids(recap):
    return [f["fact_id"] for f in recap["facts"]]


def test_w5_18_fact_earned_after_adoption_is_appended_and_source_stays_ai(make):
    srv, o, amy = _solo(make)
    _seed_one(srv, "amy01", "predicted", 0)
    first = amy.ok("EXP_LOG", {})["recap"]
    assert [f["kind"] for f in first["facts"]] == ["success"]
    idle(srv)
    adopted = recaps(amy)[0]["recap"]
    assert adopted["source"] == "ai" and _ids(adopted) == _ids(first)
    _seed_repair(srv, "amy01", 1)
    now = amy.ok("EXP_LOG", {})["recap"]
    assert now["source"] == "ai"
    assert now["facts"][0] == adopted["facts"][0]                      # 已展示（且已採用）的句子不改寫
    assert [f["kind"] for f in now["facts"]] == ["success", "repair"]
    idle(srv)
    assert len(recap_calls(srv)) == 1 and len(recaps(amy)) == 1        # 不觸發第二次
    amy.disconnect(); amy.connect(); amy.barrier()                     # 重連：同一份
    assert amy.ok("EXP_LOG", {})["recap"] == now
    srv.call(_unseed, srv, "amy01")


def test_w5_18_fact_earned_while_ai_call_is_in_flight(make):
    srv, o, amy = _solo(make)
    release = _gate(srv)
    _seed_one(srv, "amy01", "predicted", 0)
    first = amy.ok("EXP_LOG", {})["recap"]
    _seed_repair(srv, "amy01", 1)
    mid = amy.ok("EXP_LOG", {})["recap"]
    assert mid["source"] == "rule" and mid["facts"][0] == first["facts"][0]
    assert [f["kind"] for f in mid["facts"]] == ["success", "repair"]
    release()
    idle(srv)
    got = recaps(amy)
    assert len(got) == 1 and len(recap_calls(srv)) == 1
    rec = got[0]["recap"]
    assert rec["source"] == "ai" and _ids(rec) == _ids(mid)            # 採用套在當下的回顧
    assert rec["facts"][1] == mid["facts"][1]                          # 之後接上的事實保留規則句
    assert amy.ok("EXP_LOG", {})["recap"] == rec
    srv.call(_unseed, srv, "amy01")


def test_w5_18_after_first_non_empty_showing_new_kind_is_appended_ids_kept(make):
    srv, o, amy = _solo(make)
    release = _gate(srv)                                               # AI 不回來：純規則
    _seed_one(srv, "amy01", "predicted", 0)
    r1 = amy.ok("EXP_LOG", {})["recap"]
    _seed_one(srv, "amy01", "predicted", 2)                            # 同種類的新事實不接（已有 success）
    assert amy.ok("EXP_LOG", {})["recap"] == r1
    _seed_one(srv, "amy01", "variant", 3)                              # 全對的變式：不是修正（W5-19）
    assert amy.ok("EXP_LOG", {})["recap"] == r1
    _seed_repair(srv, "amy01", 4)
    r3 = amy.ok("EXP_LOG", {})["recap"]
    assert _ids(r3)[:1] == _ids(r1) and len(r3["facts"]) == 2 and len(r3["facts"]) <= 3
    release()
    idle(srv)
    srv.call(_unseed, srv, "amy01")


def test_w5_18_exp_clear_after_an_early_empty_log_covers_the_visit(make):
    srv, o, amy = _solo(make)
    assert amy.ok("EXP_LOG", {})["recap"] == {"facts": [], "source": "rule"}
    _play_lab(srv, o, amy)
    since = amy.mark()

    async def clear():
        room = srv.hub.lobby.room_of("amy01")
        async with srv.hub._room_lock(room):
            outs = room.game._clear(room.game.players["amy01"])
            await srv.hub.dispatch(room, outs)
    srv.call(clear)
    amy.barrier()
    cl = [f["payload"] for f in amy.frames[since:] if f.get("type") == "EXP_CLEAR"]
    assert cl and cl[0]["recap"]["facts"], cl
    own = {e["event_id"] for e in o.player("amy01").events_mem}
    assert {f["fact_id"] for f in cl[0]["recap"]["facts"] if f["kind"] != "next"} <= own   # next：W5-19
    idle(srv)
    assert len(recap_calls(srv)) == 1 and len(recaps(amy)) == 1        # 第一次非空（EXP_CLEAR）觸發


def test_w5_18_new_visit_starts_clean(make):
    srv, o, amy = _solo(make)
    _seed_one(srv, "amy01", "predicted", 0)
    assert amy.ok("EXP_LOG", {})["recap"]["facts"]
    idle(srv)
    srv.call(_unseed, srv, "amy01")
    amy.ok("LEAVE_ROOM", {})
    land(srv, [amy], fresh=False)
    assert amy.ok("EXP_LOG", {})["recap"] == {"facts": [], "source": "rule"}
    _seed_one(srv, "amy01", "predicted", 0)
    r = amy.ok("EXP_LOG", {})["recap"]
    assert r["source"] == "rule" and r["facts"]
    idle(srv)
    assert len(recap_calls(srv)) == 2                                   # 每趟各 1 次
    srv.call(_unseed, srv, "amy01")


# ---------------------------------------------------------------------- 真的玩：多人組、預測錯

def _to_noon(o, users, lab_id):
    from backend.tests.flow_w4 import holder_of
    hu = holder_of(o, lab_id, users)
    rev = lab_snapshot(hu, lab_id)["controls"]["sun"]["rev"]
    for v in ("a45", "a60"):
        rev = hu.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)["lab"]["controls"]["sun"]["rev"]


def test_w5_18_group_lab_each_recap_has_only_own_facts(make):
    srv = make()
    o, (amy, ben) = lab_users(srv, 2)
    lab_id = group_to_operate([amy, ben], "inside")
    _to_noon(o, [amy, ben], lab_id)
    for u in (amy, ben):
        u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
        u.lab_ok("leave", lab_id)
    recs = {}
    for u in (amy, ben):
        recs[u.name] = u.ok("EXP_LOG", {})["recap"]
    for u in (amy, ben):
        own = {e["event_id"] for e in o.player(u.name).events_mem}
        other = {e["event_id"] for v in (amy, ben) if v is not u for e in o.player(v.name).events_mem}
        assert recs[u.name]["facts"], recs
        assert set(_ids(recs[u.name])) <= own and not set(_ids(recs[u.name])) & other
    idle(srv)
    for u in (amy, ben):
        assert all(r["visit_id"] == o.player(u.name).visit_id for r in recaps(u))


def test_w5_18_wrong_prediction_gets_no_praise_only_the_repair(make):
    srv = make()
    o, (amy,) = lab_users(srv, 1)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": "z2-villager-1", "path": "group_lab"})["lab"]["lab_id"]
    amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=3)
    _to_noon(o, [amy], lab_id)
    amy.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
    amy.lab_ok("leave", lab_id)
    evs = {e["event_id"]: e for e in o.player("amy01").events_mem}
    assert any(e["verb"] == "predicted" and e.get("verdict") == "wrong" for e in evs.values())
    rec = amy.ok("EXP_LOG", {})["recap"]
    assert "success" not in [f["kind"] for f in rec["facts"]], rec       # 預測錯：不誇「自己完成」
    assert all("自己完成" not in f["text"] for f in rec["facts"])
    rep = [f for f in rec["facts"] if f["kind"] == "repair"]
    assert rep and evs[rep[0]["fact_id"]]["verb"] in ("provided_evidence", "variant")


def test_w5_19_real_play_through_the_summit_boss_exp_clear_recap(make):
    """真的玩到通關：實驗（全對）→ 第三區關主 → 守塔者 → EXP_CLEAR。回顧涵蓋整趟、沒有不實的修正；
    下一步（若有）只在 EXP_CLEAR，之後的 EXP_LOG 不帶；AI 只呼叫一次，請求裡沒有 next。"""
    from backend.tests.flow_harness import fight_boss, prepare_zone
    srv, o, amy = _solo(make)
    assert amy.ok("EXP_LOG", {})["recap"]["facts"] == []
    _play_lab(srv, o, amy)
    prepare_zone(srv, o, amy, 2)
    fight_boss(srv, o, [amy], "z2-boss")
    since = amy.mark()
    fight_boss(srv, o, [amy], "summit-boss")
    clear = amy.wait(lambda f: f.get("type") == "EXP_CLEAR", since=since)["payload"]
    rec = clear["recap"]
    kinds = [f["kind"] for f in rec["facts"]]
    assert kinds and kinds[0] == "success" and "repair" not in kinds and len(kinds) <= 3, rec
    own = {e["event_id"] for e in o.player("amy01").events_mem}
    visit = o.player("amy01").visit_id
    for f in rec["facts"]:
        assert f["fact_id"] in own or (f["kind"] == "next" and f["fact_id"].startswith(f"{visit}:next:"))
    assert "next" not in [f["kind"] for f in amy.ok("EXP_LOG", {})["recap"]["facts"]]
    idle(srv)
    calls = recap_calls(srv)
    assert len(calls) == 1
    assert all("next" != f.get("kind") for f in calls[0]["facts"])
    nxt = [f for f in rec["facts"] if f["kind"] == "next"]
    amy.ok("LEAVE_ROOM", {})                                           # 中間沒有新事件：回港卡與下一步一致
    card = srv.call(srv.hub.db.get_expedition_save, "amy01", "jh-science-seasons")["eai_v1"]["port"]["card"]
    if nxt:
        assert nxt[0]["fact_id"].endswith(f":next:{card['template_id']}") and nxt[0]["text"] == card["text"]
    else:
        assert card["kind"] == "none"
