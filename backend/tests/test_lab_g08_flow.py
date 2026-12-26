"""G08 真實遊玩（Hub、WebSocket、真的資料庫）：1–4 人同島同輪。

- `boss_phases`：第 1 區關主每回合全隊同題型，提取 → 矛盾 → 應用，打到勝利。
- `fog_followups`：每人打第 1 區迷霧怪；結算後收到 `asker: monster` 的追問，答完不給燈火，下一步可繼續。
- 旗標關：同樣的流程沒有追問（一般房另由既有回歸測試涵蓋）。
`boss_explain_modes` 的 `EXP_BOSS_MODE` 路由屬 backend-core 第 2 階段，Hub 路由落地前以狀態機測試（test_lab_g08_modes）驗證。
"""
from __future__ import annotations

import pytest

from backend.tests.flow_harness import FlowServer, Oracle, fight_boss, land, prepare_zone, raw_text, walk_to

PHASE = {"quiz": 0, "talk": 0, "fog": 1, "scenario": 2, "chain": 2}
NAMES = ("amy", "ben", "cat", "dan")


@pytest.fixture
def srv_of(tmp_path):
    made = []

    def make(**kw):
        s = FlowServer(tmp_path / f"g08_{len(made)}.db", **kw)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


def _users(srv, n):
    us = [srv.user(name) for name in NAMES[:n]]
    land(srv, us)
    return us


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_g3_real_play_boss_phases_whole_team_same_type_until_victory(srv_of, n):
    srv = srv_of(boss_phases=True)
    us = _users(srv, n)
    oracle = Oracle(srv)
    g = oracle.game(us[0].name)
    assert g.flags["boss_phases"] is True
    prepare_zone(srv, oracle, us[0], 0)
    seen = []
    real = g._battle_questions

    def spy(b):
        ok = real(b)
        if ok:
            types = {g.players[u].current["qtype"] for u in b["alive"]}
            assert len(types) == 1
            seen.append(types.pop())
        return ok
    g._battle_questions = spy
    fight_boss(srv, oracle, us, "z0-boss")
    assert seen and [PHASE[t] for t in seen] == [i % 3 for i in range(len(seen))]
    assert all(a != c for a, c in zip(seen, seen[1:]))


@pytest.mark.parametrize("n", [1, 2, 4])
def test_c_real_play_monster_followup_after_settlement_without_reward(srv_of, n):
    srv = srv_of(fog_followups=True)
    us = _users(srv, n)
    oracle = Oracle(srv)
    mon = next(e["encounter_id"] for e in us[0].world["encounters"] if e["kind"] == "monster" and e["zone"] == 0)
    for u in us:
        marks = {o.name: o.mark() for o in us}
        walk_to(u, mon)
        u.ok("EXP_INTERACT", {"encounter_id": mon})
        r = u.ok("EXP_ANSWER", {"encounter_id": mon, "level": 1, "answer": oracle.answer_for(u.name)})
        assert oracle.current(u.name) is None                                      # 已結算、已釋放
        fu = r["result"]["talk"]["followup"]
        assert fu["asker"] == "monster" and fu["bonus_eligible"] is False
        lights = oracle.player(u.name).lights
        if fu["modality"] == "choice":
            t = u.ok("EXP_TALK", {"encounter_id": mon, "stage": "followup", "choice_id": fu["choices"][0]["choice_id"]})
        else:
            t = u.ok("EXP_TALK", {"encounter_id": mon, "stage": "followup", "skip": True})
        tr = t["talk_result"]
        assert tr["lights"] == 0 and oracle.player(u.name).lights == lights
        assert tr["correction"]["source"] and tr["talk"] is None
        for other in us:                                                           # 追問只送本人
            if other is not u:
                other.barrier()
                assert fu["prompt"] not in raw_text(other.frames[marks[other.name]:])
    assert all(mon in oracle.player(u.name).done for u in us)
    srv.advance(2)                                       # 舊路徑事件併入下一筆交易（SYNC §1）
    srv.settle()
    rows = srv.rows("SELECT username, point_id, concept_id FROM expedition_evidence WHERE verb = 'followup_offered'")
    assert sorted(r[0] for r in rows) == sorted(u.name for u in us)                 # 每人一筆、真的寫進資料庫
    assert all(r[1] == "" and r[2] for r in rows)


def test_flags_off_real_play_has_no_monster_followup(srv_of):
    srv = srv_of(fog_followups=False)
    us = _users(srv, 2)
    oracle = Oracle(srv)
    mon = next(e["encounter_id"] for e in us[0].world["encounters"] if e["kind"] == "monster" and e["zone"] == 0)
    walk_to(us[0], mon)
    us[0].ok("EXP_INTERACT", {"encounter_id": mon})
    r = us[0].ok("EXP_ANSWER", {"encounter_id": mon, "level": 1, "answer": oracle.answer_for(us[0].name)})
    assert r["result"].get("talk") is None and oracle.player(us[0].name).talk is None
    srv.advance(2)
    srv.settle()
    assert srv.rows("SELECT COUNT(*) FROM expedition_evidence WHERE verb IN "
                    "('followup_offered', 'unanswered', 'boss_material_shortage')")[0][0] == 0
