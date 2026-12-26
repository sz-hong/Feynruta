"""W5h G10 遷移卡（PM PR #82 補充 §3.1–3.3）經真的 Hub 與 WebSocket（flow_harness）：同島四人回港，
只有沒看過竹竿題的人拿到反推時刻卡；單人照同一組條件；空卡不擋回訪。

條件（§3.5 其他資格以假的 history_view 補齊：每人的下一步都是 next.transfer solar-altitude p2）：
- 甲 amy：沒看過竹竿題（實驗答對、證據對）。
- 乙 ben：首答錯 → 更正變式就是竹竿題（修正做過）。
- 丙 cal：觀摩隊友、看過解法（四人）；單人時是證據示範（P18）看過解法。
- 丁 dee：前一趟已在更正看過竹竿題（已見紀錄跨趟永久），只剩探針或 control。
"""
from __future__ import annotations

import pytest

from backend.tests.flow_harness import (EV_CONFOUNDED, EV_OK, LAB_ENC, PREDICT_OK, PREDICT_WRONG, VARIANT_OK,
                                        FlowServer, Oracle, lab_noon, land, to_lab_zone, walk_to)
from backend.tests.test_lab_port_card import FakeHistory

SA = "solar-altitude"
BAMBOO = "sa-p2-bamboo"
NEXT = {SA: ("next.transfer", "p2")}


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "flow.db", port_cards=True)
    real = s.hub._load_learning_ctx

    async def ctx(user, pack_id):
        out = await real(user, pack_id)
        fake = FakeHistory(NEXT)
        fake.rows = out["history_view"].rows                 # 證據表的舊事件照真的（已見與歷程判定要用）
        out["history_view"] = fake
        return out
    s.hub._load_learning_ctx = ctx
    yield s
    s.close()


def _lab(srv, o, users, roles):
    """第三區的旗桿實驗：roles {user: ok | wrong | observe | demo}。"""
    for u in users:
        walk_to(u, LAB_ENC)
    host = users[0]
    if len(users) == 1:
        lab_id = host.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]["lab_id"]
    else:
        lab_id = host.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
        for u in users[1:]:
            u.lab_ok("join", lab_id)
        host.lab_ok("start", lab_id)
    for u in users:
        if roles[u.name] == "observe":
            u.lab_ok("observe", lab_id)
        else:
            u.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG if roles[u.name] == "wrong" else PREDICT_OK, level=2)
    g = o.game(users[0].name)
    holder = next(u for u in users if u.name == g.labs[lab_id].holder)
    lab_noon(holder, lab_id)
    for u in users:
        u.barrier()
    for u in users:
        role = roles[u.name]
        if role == "observe":
            continue
        if role == "demo":                                   # P18：證據錯到上限 → 示範（看過解法）
            for _ in range(5):
                ev = u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_CONFOUNDED)
                if ev["private"].get("demo") or (ev.get("result") or {}).get("demo"):
                    break
            assert "evidence_shown" in o.rec(u.name)["assist"]
            ev = u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
            continue
        ev = u.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)
        if role == "wrong":
            vid = ev["private"]["variant"]["item_id"]
            assert vid == BAMBOO                              # 更正變式就是竹竿題
            u.lab_ok("transfer", lab_id, item_id=vid, choice_ids=VARIANT_OK[vid])
    for u in users:
        u.lab_ok("leave", lab_id)


def _visit(srv, users, roles):
    o = Oracle(srv)
    land(srv, users)
    to_lab_zone(srv, o, users)
    _lab(srv, o, users, roles)
    cards = {}
    for u in users:
        mark = u.mark()
        u.ok("LEAVE_ROOM")
        got = u.wait(lambda f: f.get("type") == "EXP_PORT_CARD", since=mark)["payload"]
        cards[u.name] = got
    return cards


def _earlier_correction(srv, u):
    """丁的前一趟：單人更正時看過竹竿題（之後的回港不會再把它當未見）。"""
    c = _visit(srv, [u], {u.name: "wrong"})[u.name]
    assert c["kind"] != "transfer"
    u.ok("HARBOR_ENTER")


def _assert_only_amy(cards):
    assert cards["amy"]["kind"] == "transfer", cards["amy"]
    assert cards["amy"]["target"]["variant_id"] == BAMBOO
    assert "曬穀場" not in cards["amy"]["text"]                 # 不附完整題幹；邀請句未核可 → 通用句
    for u in ("ben", "cal", "dee"):
        assert cards[u]["kind"] != "transfer", (u, cards[u])


def test_w5h_a4_same_island_four_players_only_the_unseen_one_gets_the_reverse_card(srv):
    amy, ben, cal, dee = (srv.user(n) for n in ("amy", "ben", "cal", "dee"))
    _earlier_correction(srv, dee)
    cards = _visit(srv, [amy, ben, cal, dee], {"amy": "ok", "ben": "wrong", "cal": "observe", "dee": "ok"})
    _assert_only_amy(cards)
    _reland_and_reconnect(srv, amy, cards["amy"])
    for u in (ben, cal, dee):                                  # 其他三人：空卡或別的卡，都能直接再登島
        u.ok("HARBOR_ENTER")
        land(srv, [u], fresh=False)
        st = u.last_state()
        goal = (st.get("private") or {}).get("landing_goal")
        assert goal is None or goal["kind"] != "transfer"
        u.ok("LEAVE_ROOM")


def test_w5h_a4_solo_same_four_conditions(srv):
    users = {n: srv.user(n) for n in ("amy", "ben", "cal", "dee")}
    _earlier_correction(srv, users["dee"])
    roles = {"amy": "ok", "ben": "wrong", "cal": "demo", "dee": "ok"}
    cards = {}
    for n, u in users.items():
        cards.update(_visit(srv, [u], {n: roles[n]}))
    _assert_only_amy(cards)
    _reland_and_reconnect(srv, users["amy"], cards["amy"])


def _reland_and_reconnect(srv, amy, card):
    """接受 → 再登島：登島目標與入口一致（進去就是承諾的竹竿題）；重連後不變。"""
    amy.ok("HARBOR_ENTER")
    r = amy.ok("EXP_PORT_CHOICE", {"card_id": card["card_id"], "action": "accept"})
    assert r["state"] == "chosen"
    land(srv, [amy], fresh=False)                             # 回港後再登島（不清存檔）
    o = Oracle(srv)
    goal = (amy.last_state().get("private") or {}).get("landing_goal")
    assert goal and goal["kind"] == "transfer" and goal["from_card"], goal
    assert goal["state"] == "landed" and goal["encounter_id"] == LAB_ENC, goal
    amy.disconnect()
    amy.connect()
    assert (amy.last_state().get("private") or {}).get("landing_goal") == goal
    if not {"z0-boss", "z1-boss"} <= set(o.game("amy").opened):  # 同一座島回來：門已開就不用再打
        to_lab_zone(srv, o, [amy])
    walk_to(amy, goal["encounter_id"])
    s = amy.ok("EXP_INTERACT", {"encounter_id": goal["encounter_id"], "path": "solo_lab"})
    assert s["private"]["stage"] == "variant" and s["private"]["variant"]["item_id"] == BAMBOO


# ---------------------------------------------------------------------------------------------- 開新的一局（fresh）


def test_w5h_a5_fresh_start_keeps_the_seen_history_and_the_card_stays_possible(srv):
    """玩一趟 → 開新的一局（fresh）→ 再玩一趟：已見紀錄是本人永久的，不因清存檔變成「歷程不明」而永遠沒卡。"""
    amy = srv.user("amy")
    first = _visit(srv, [amy], {"amy": "ok"})["amy"]
    assert first["kind"] == "transfer"
    amy.ok("HARBOR_ENTER")
    second = _visit(srv, [amy], {"amy": "ok"})["amy"]           # land(fresh=True)
    assert second["kind"] == "transfer", second


def test_w5h_a5_fresh_start_does_not_forget_what_was_seen(srv):
    """前一趟在更正看過竹竿題 → 開新的一局後仍是已見（不是「已知且空白」）。"""
    dee = srv.user("dee")
    _earlier_correction(srv, dee)
    c = _visit(srv, [dee], {"dee": "ok"})["dee"]
    assert c["kind"] != "transfer"
