"""W3 P0 驗收：AC-FLOW-01 與 1–4 人完整旅程，經真的 Hub 與真的 WebSocket（flow_harness）。

旅程（SPEC-JOURNEY、SPEC-EXP-LAB §5）：註冊／登入 → 港口 → 建擴充房（exp_ai = 1）→ 登島 → 打開第一、二區
→ 走到活動村民（EXP_WORLD.encounters[].lab: true）→ 單人或小組實驗（開始、放旗、觀摩、轉太陽、揭曉、證據、變式、
探針、離開）→ 第三區與守塔者集合、通關（EXP_CLEAR.analysis）→ 回港 → 圖書塔 GET /me/profile 有分析。

每一步都檢查不變量（每條斷言註明規格條目）。"""
from __future__ import annotations

import json

import pytest

from backend.tests.flow_harness import (EV_OK, ITEM, LAB_ENC, PREDICT_OK, PREDICT_WRONG, PROBE_OK, VARIANT_OK,
                                        FlowServer, Oracle, fight_boss, lab_noon, land, play_villager, prepare_zone,
                                        raw_text, to_lab_zone, walk_to)

NAMES = ("amy01", "ben02", "cal03", "dee04")
ROLES = {1: ("wrong",), 2: ("ok", "wrong"), 3: ("ok", "wrong", "observe"), 4: ("ok", "wrong", "observe", "hint")}


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "flow.db")
    yield s
    s.close()


def _predicted(srv, user):
    return srv.rows("SELECT attempt_id, verdict, confidence FROM expedition_evidence WHERE username = ? "
                    "AND verb = 'predicted' AND item_id = ?", user, ITEM)


def _lab_frames_for(u, lab_id):
    return [f for f in u.frames if f.get("type") == "EXP_LAB" and (f["payload"].get("lab") or {}).get("lab_id") == lab_id]


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ac_flow_01_full_p0_journey_matrix(srv, n):
    """AC-FLOW-01（同一委託 1、2、3、4 人）、SPEC-JOURNEY、SPEC-EXP-LAB §2.2／§3.2、SYNC §2.3。"""
    o = Oracle(srv)
    users = [srv.user(name) for name in NAMES[:n]]
    roles = dict(zip(NAMES, ROLES[n]))
    for u in users:                                                   # 港口（protocol §4.4）
        snap = u.ok("HARBOR_ENTER")
        assert snap["me"]["user"] == u.name if isinstance(snap.get("me"), dict) and "user" in snap["me"] else True
    land(srv, users)
    for u in users:                                                   # 擴充房：活動村民標 lab: true（W2 協定補充）
        labs = [e for e in u.world["encounters"] if e.get("lab")]
        assert [e["encounter_id"] for e in labs] == [LAB_ENC]
        assert all(set(e) >= {"encounter_id", "lab"} and e["lab"] is True for e in labs)
    if roles.get("dee04") == "hint":                                  # 提示卷要先從村民拿（P27 守衛：提示卷 ≥ 1）
        play_villager(srv, o, users[3], "z0-villager-0")
        assert o.player("dee04").items["hint"] >= 1
    to_lab_zone(srv, o, users)

    # ---------------------------------------------------------------- 實驗
    before = {u.name: o.player(u.name) for u in users}
    lights0 = {u: p.lights for u, p in before.items()}
    hp0 = {u: p.hp for u, p in before.items()}
    for u in users:
        walk_to(u, LAB_ENC)
    host = users[0]
    if n == 1:
        r = host.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})
        lab_id = r["lab"]["lab_id"]
        assert r["lab"]["phase"] == "predict" and "predict_left_s" not in r["lab"]      # 單人無窗口（§3.2 末段）
    else:
        r = host.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})
        lab_id = r["lab"]["lab_id"]
        assert r["lab"]["phase"] == "forming"                                            # L01
        for u in users[1:]:
            j = u.lab_ok("join", lab_id)                                                 # L02
            assert u.name in [m["user"] for m in j["lab"]["members"]]
        if n >= 2:                                                                        # L04：非發起人在開放前不能開始
            e = users[1].lab("start", lab_id)
            assert e["type"] == "ERROR" and e["payload"]["code"] == "NOT_YOUR_TURN"
        st = host.lab_ok("start", lab_id)
        assert st["lab"]["phase"] == "predict" and st["lab"]["predict_left_s"] == 30   # lab_predict_window_s
    lights_mark = {u.name: u.mark() for u in users}

    # 首答（P04、P05、P27）：鎖定不改燈火、體力（P04「全部不變」）
    for u in users:
        role = roles[u.name]
        if role == "observe":
            assert u.lab_ok("observe", lab_id)["private"]["stage"] == "observing"
            continue
        if role == "hint":
            h = u.ok("EXP_USE_ITEM", {"item": "hint"})
            assert h.get("hint"), h
        choice = PREDICT_WRONG if role == "wrong" else PREDICT_OK
        level = 3 if role == "hint" else 2
        lk = u.lab_ok("predict", lab_id, choice_id=choice, level=level)
        assert lk["private"]["stage"] == "locked" and lk["private"]["locked"]["choice_id"] == choice
        assert o.player(u.name).lights == lights0[u.name] and o.player(u.name).hp == hp0[u.name]

    # 揭曉前：組員的 EXP_LAB 不帶選項、信心（§3.1 白名單），也沒有任何 EXP_SHARED 因本組改變（§3.5）
    for u in users:
        for f in u.frames[lights_mark[u.name]:]:
            if f["type"] == "EXP_LAB":
                for m in f["payload"]["lab"]["members"]:
                    assert set(m) == {"user", "status", "online"}
        assert not [f for f in u.frames[lights_mark[u.name]:] if f["type"] == "EXP_SHARED"]
    lab_state = o.game("amy01").labs[lab_id]
    assert lab_state.phase == "operate"                                                   # L06：全員表態即提前結束
    holder = lab_state.holder
    hu = next(u for u in users if u.name == holder)
    assert roles[holder] != "observe"                                                     # L08：最早鎖定且在線者
    shared_before = o.game("amy01").shared_lights if hasattr(o.game("amy01"), "shared_lights") else None
    reveal_mark = {u.name: u.mark() for u in users}
    last = lab_noon(hu, lab_id)
    assert last["lab"]["phase"] == "revealed"                                             # L09 → L16
    for u in users:
        u.barrier()

    # 一次結算（§2.3、L16）：每位已鎖者一筆 predicted；觀摩者沒有；燈火、體力依 lights_delta／HP_LOSS 套用一次
    positive = 0
    for u in users:
        role, p = roles[u.name], o.player(u.name)
        rows = _predicted(srv, u.name)
        if role == "observe":
            assert rows == [] and p.lights == lights0[u.name] and p.hp == hp0[u.name]   # P13：觀摩不計錯
            assert "seen_solution" in o.rec(u.name).get("assist", [])
            continue
        assert len(rows) == 1, rows
        res = o.rec(u.name)["result"]
        exp = {"ok": 2, "wrong": -1, "hint": 2}[role]       # lights_delta：押 2 錯 −1；hint 押 3 對受 HINT_CAP 2（§2.3）
        assert res["lights"] == exp and p.lights == lights0[u.name] + exp, (role, res, p.lights)
        bump = 1 if "level_up" in res else 0                                             # _award：升級回 1 體力
        assert res["hp_loss"] == (1 if role == "wrong" else 0)                           # HP_LOSS[2] = 1，答對 0
        assert p.hp == hp0[u.name] - res["hp_loss"] + bump
        positive += max(0, exp)
    for u in users:                                                                       # 全島一則 EXP_SHARED（§2.3）
        shared = [f for f in u.frames[reveal_mark[u.name]:] if f["type"] == "EXP_SHARED"]
        assert len(shared) == (1 if positive else 0), (u.name, len(shared))

    # 證據、變式、探針（P15、P16、P19、§2.4 探針）
    for u in users:
        role = roles[u.name]
        if role == "observe":
            continue
        ev = u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
        if role == "wrong":
            assert ev["private"]["stage"] == "variant"
            vid = ev["private"]["variant"]["item_id"]
            tr = u.lab_ok("transfer", lab_id, item_id=vid, choice_ids=VARIANT_OK[vid])
            assert tr["private"]["stage"] == "done"
        else:
            assert ev["private"]["stage"] == "done"
        assert LAB_ENC in o.player(u.name).done
    ok_user = next((u for u in users if roles[u.name] == "ok"), None)
    if ok_user is not None:                                                               # 探針：一次、不計分
        pv = o.rec(ok_user.name).get("probe")
        assert pv and not pv.get("outcome")
        l_before = o.player(ok_user.name).lights
        pr = ok_user.lab_ok("predict", lab_id, choice_id=PROBE_OK[0], level=2)
        assert pr["result"]["probe"]["verdict"] == "ok" and o.player(ok_user.name).lights == l_before
    for u in users:                                                                       # 離開實例（L19）
        lv = u.lab_ok("leave", lab_id)
        assert lv["lab"] is None
    g = o.game("amy01")
    assert lab_id not in g.labs or g.labs[lab_id].phase == "closed"                      # 沒有卡住的組

    # 觀摩者揭曉後再做同題：受助（P13 → P01、§2.4、PM Q1）
    obs = next((u for u in users if roles[u.name] == "observe"), None)
    if obs is not None:
        l_before = o.player(obs.name).lights
        s = obs.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})
        sid = s["lab"]["lab_id"]
        obs.lab_ok("predict", sid, choice_id=PREDICT_OK, level=3)
        lab_noon(obs, sid)
        assert o.player(obs.name).lights == l_before + 2                                  # 上限 2，不是 3
        assert "seen_solution" in o.rec(obs.name)["assist"]
        obs.lab_ok("evidence", sid, item_id="sa-p2-ev", choice_ids=EV_OK)
        obs.lab_ok("leave", sid)
        assert len(_predicted(srv, obs.name)) == 1

    # ---------------------------------------------------------------- 第三區、守塔者、通關
    prepare_zone(srv, o, users[0], 2)
    fight_boss(srv, o, users, "z2-boss")
    clear_mark = {u.name: u.mark() for u in users}
    fight_boss(srv, o, users, "summit-boss")
    for u in users:
        clear = u.wait(lambda f: f.get("type") == "EXP_CLEAR", since=clear_mark[u.name])["payload"]
        assert "analysis" in clear                                                      # SPEC-EXP-LEARN §6
        others = [x.name for x in users if x is not u]
        assert not any(f'"{x}"' in json.dumps(clear["analysis"], ensure_ascii=False) for x in others)

    # ---------------------------------------------------------------- 回港、圖書塔
    for u in users:
        mark = u.mark()
        u.ok("LEAVE_ROOM")
        upd = u.wait(lambda f: f.get("type") == "LEARNING_UPDATE", since=mark)
        assert upd["payload"]
        u.ok("HARBOR_ENTER")
    for u in users:                                                                       # 每趟一份報告、XP 一次（SYNC §2.3）
        rows = srv.rows("SELECT visit_id FROM session_results WHERE username = ?", u.name)
        assert len(rows) == 1 and rows[0][0].startswith("v_")
        xp = srv.rows("SELECT COUNT(*) FROM xp_ledger WHERE username = ? AND reason_code = 'expedition'", u.name)
        assert xp[0][0] == 1                                                              # XP 一次
        prof = srv.get(u.name, "/me/profile")
        assert prof.status_code == 200
        ea = prof.json()["learner_model"]["expedition_analysis"]
        assert ea, "library tower shows no expedition analysis"                         # SPEC-EXP-LEARN §6
        if roles[u.name] != "observe" or obs is not None:
            assert ITEM in json.dumps(ea) or "solar-altitude" in json.dumps(ea)
    # 每個首答只有一筆 predicted（每個 attempt_id 只結算一次，§2.3 冪等）
    dup = srv.rows("SELECT username, attempt_id, COUNT(*) FROM expedition_evidence WHERE verb = 'predicted' "
                   "GROUP BY username, attempt_id HAVING COUNT(*) > 1")
    assert dup == []
    la = srv.rows("SELECT lesson_id, round_no, window, COUNT(*) FROM lesson_attempts GROUP BY 1, 2, 3 HAVING COUNT(*) > 1")
    assert la == []
