"""G01 W5（G10）：回港卡的 Hub 投遞與 EXP_PORT_CHOICE（protocol「EAI W5（G10）」投遞、W5-1）。

lab-engine 的卡片計算尚未合併：PortStub 在 remove_player 把一張卡寫進本人存檔（與 lab-engine 的接點相同）。"""
from __future__ import annotations

import pytest

from backend.store.db import port_state, with_port
from backend.tests.core_hub import Harness, TimedExpedition, settings
from backend.tests.fake_clock import FakeClock

main = pytest.importorskip("backend.main")
SECRET = "CANARY-port-7f1"


def card(user, n=1, kind="supported_retry"):
    return {"card_id": f"card_{user}_{n}", "kind": kind, "template_id": "port_retry_1", "text": f"再試一次 {SECRET}",
            "target": None if kind == "none" else {"concept_id": "seasons", "point_id": "p1", "zone": 1},
            "reason_key": "corrected_once", "state": "offered", "created_at": 1.0, "basis": ["ev_1"]}


class PortStub(TimedExpedition):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.cards: dict = {}                       # user -> 這次離島寫進存檔的卡

    def remove_player(self, user):
        out = super().remove_player(user)
        c = self.cards.get(user)
        if c is not None and self.flags.get("port_cards"):
            self._saves = [(u, with_port(st, {**port_state(st), "card": c}) if u == user else st)
                           for u, st in self._saves]
        return out


@pytest.fixture
async def make(tmp_path, packs_dir, monkeypatch):
    hubs = []

    async def build(port_cards=True, exp_ai=True, grace_sec=60):
        clock = FakeClock()
        real = main.default_machine

        def machine(pack, room, judge="manual", items=None, **mkw):
            if room.mode == "expedition":
                return PortStub(pack, room.creator, judge=judge, grace_sec=mkw.get("grace_sec", grace_sec))
            return real(pack, room, judge=judge, items=items, **mkw)
        monkeypatch.setattr(main, "default_machine", machine)
        hub = main.Hub(settings(tmp_path, packs_dir, exp_ai_enabled=True, port_cards=port_cards, grace_sec=grace_sec),
                       mono_clock=clock, sleep_until=clock.sleep_until)
        monkeypatch.setattr(hub, "pack_supports_lab", lambda pack: exp_ai)
        await hub.db.init()
        h = Harness(hub, clock)
        for u in ("alice", "bob"):
            await h.connect(u)
        code = (await h.send("alice", "CREATE_ROOM", {"mode": "expedition", "pack_id": "test-pack", "team_size": 4,
                                                     "exp_ai_v1": True}))["payload"]["code"]
        await h.send("bob", "JOIN_ROOM", {"code": code, "team": "A", "exp_ai_v1": True})
        h.room("alice").game.cards = {"alice": card("alice"), "bob": card("bob")}
        hubs.append(hub)
        return h
    yield build
    for hub in hubs:
        await hub.shutdown()


def cards(h, user, since=0):
    return [m["payload"] for m in h.sent(user)[since:] if m["type"] == "EXP_PORT_CARD"]


def no_secret_for(h, user, since=0):
    assert SECRET not in str(h.sent(user)[since:]), user


async def test_card_is_sent_to_the_leaver_after_leave_room_and_never_to_teammates(make):
    h = await make()
    n_a, n_b = len(h.sent("alice")), len(h.sent("bob"))
    r = await h.send("alice", "LEAVE_ROOM")
    assert r["type"] == "RESULT"
    msgs = h.sent("alice")[n_a:]
    i_res = msgs.index(r)
    got = [i for i, m in enumerate(msgs) if m["type"] == "EXP_PORT_CARD"]
    assert len(got) == 1 and got[0] > i_res                              # LEAVE_ROOM 的 RESULT 之後
    c = msgs[got[0]]["payload"]
    assert c == {"pack_id": "test-pack", "card_id": "card_alice_1", "kind": "supported_retry",
                 "template_id": "port_retry_1", "text": f"再試一次 {SECRET}",
                 "target": {"concept_id": "seasons", "point_id": "p1", "zone": 1}, "reason_key": "corrected_once"}
    no_secret_for(h, "bob", n_b)                                         # 隊友什麼都沒收到
    saved = await h.hub.db.get_expedition_save("alice", "test-pack")
    assert port_state(saved)["card"]["state"] == "offered"


async def test_grace_expiry_card_is_resent_on_harbor_enter_once_per_connection(make):
    h = await make(grace_sec=5)
    await h.disconnect("alice")
    await h.clock.advance(6)                                             # 寬限期滿：離島、卡寫進存檔
    assert h.room("bob") is not None and "alice" not in h.room("bob").game.players
    await h.connect("alice")
    n = len(h.sent("alice"))
    r = await h.send("alice", "HARBOR_ENTER")
    assert r["type"] == "RESULT"
    after = h.sent("alice")[n:]
    assert [m["type"] for m in after].index("EXP_PORT_CARD") > after.index(r)
    assert [c["card_id"] for c in cards(h, "alice", n)] == ["card_alice_1"]
    await h.send("alice", "HARBOR_LEAVE")
    n2 = len(h.sent("alice"))
    await h.send("alice", "HARBOR_ENTER")                                # 同一條連線：不再送
    assert cards(h, "alice", n2) == []
    await h.connect("alice")                                             # 重連：新連線再送同一張
    n3 = len(h.sent("alice"))
    await h.send("alice", "HARBOR_ENTER")
    assert [c["card_id"] for c in cards(h, "alice", n3)] == ["card_alice_1"]
    no_secret_for(h, "bob")


async def test_choice_accept_and_decline(make):
    h = await make()
    r = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "accept"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"   # 還在房內
    await h.send("alice", "LEAVE_ROOM")
    r = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "accept"})
    assert r["type"] == "RESULT" and r["payload"] == {"card_id": "card_alice_1", "state": "chosen"}, r
    r2 = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "accept"})
    assert r2["payload"] == r["payload"]                                 # 冪等
    bad = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "decline"})
    assert bad["type"] == "ERROR" and bad["payload"]["code"] == "WRONG_STEP"
    saved = await h.hub.db.get_expedition_save("alice", "test-pack")
    assert port_state(saved)["card"]["state"] == "chosen" and port_state(saved)["declined"] == []
    n = len(h.sent("alice"))
    await h.send("alice", "HARBOR_ENTER")                                # 已選過的卡不再送
    assert cards(h, "alice", n) == []
    unknown = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_x", "action": "accept"})
    assert unknown["type"] == "ERROR" and unknown["payload"]["code"] == "WRONG_STEP"

    await h.send("bob", "LEAVE_ROOM")
    r = await h.send("bob", "EXP_PORT_CHOICE", {"card_id": "card_bob_1", "action": "decline"})
    assert r["payload"] == {"card_id": "card_bob_1", "state": "declined"}
    saved = await h.hub.db.get_expedition_save("bob", "test-pack")
    assert port_state(saved)["declined"] == [["supported_retry", "seasons", "p1"]]
    r = await h.send("bob", "EXP_PORT_CHOICE", {"card_id": "card_bob_1", "action": "decline"})
    assert r["payload"] == {"card_id": "card_bob_1", "state": "declined"}
    assert port_state(await h.hub.db.get_expedition_save("bob", "test-pack"))["declined"] == [
        ["supported_retry", "seasons", "p1"]]


async def test_flag_off_sends_no_card_and_refuses_the_choice(make):
    h = await make(port_cards=False)
    assert h.room("alice").game.flags.get("port_cards") is False
    n = len(h.sent("alice"))
    await h.send("alice", "LEAVE_ROOM")
    await h.send("alice", "HARBOR_ENTER")
    assert cards(h, "alice", n) == []
    r = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "accept"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


async def test_flag_on_is_passed_into_game_flags(make):
    h = await make()
    assert h.room("alice").game.flags.get("port_cards") is True


async def test_a_malformed_card_in_the_save_is_not_sent(make, caplog):
    h = await make()
    h.room("alice").game.cards["alice"] = {**card("alice"), "kind": "boss"}
    n = len(h.sent("alice"))
    await h.send("alice", "LEAVE_ROOM")
    assert cards(h, "alice", n) == []
    assert any(r.levelname == "ERROR" and "port card" in r.getMessage() for r in caplog.records)
    assert SECRET not in "\n".join(r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------- W5-4 學徒檢查：EXP_PORT_CHECK

from backend.game.expedition import apprentice as ap            # noqa: E402
from backend.tests.test_expedition import seasons  # noqa: E402,F401（fixture）
from shared import protocol as P                                   # noqa: E402


def tc_card(seasons, user):
    eai: dict = {}
    ap.on_settled(eai, seasons, ap.Fact(kind="talk_answered", concept_id="solar-altitude", point_id="p2",
                                        event_id="att_a:answered:1", verdict="ok"))
    tc = ap.teach_check_start(eai, seasons, concept_id="solar-altitude")
    return {**card(user), "kind": "teach_check", "target": {"concept_id": "solar-altitude", "point_id": "p2"},
            "teach_check": tc.public(), "teach_check_state": tc.state}


def test_actions_match_companion():
    assert P.TEACH_CHECK_ACTIONS == ap.TEACH_CHECK_ACTIONS


async def checked(make, seasons):
    h = await make()
    h.room("alice").game.cards["alice"] = tc_card(seasons, "alice")
    n = len(h.sent("alice"))
    await h.send("alice", "LEAVE_ROOM")
    h.hub.packs["test-pack"] = seasons                                   # 卡上的檢查用真的主題包內容
    return h, n


async def test_the_card_carries_the_view_and_check_steps_update_the_save(make, seasons):
    h, n = await checked(make, seasons)
    [c] = cards(h, "alice", n)
    assert c["teach_check"]["result"] is None and "teach_check_state" not in c       # 狀態不送出
    pick = c["teach_check"]["evidence_choices"][0]["card_id"]
    r = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s1",
                                                 "action": "missing_evidence", "choice_id": pick})
    assert r["type"] == "RESULT" and r["payload"]["card_id"] == "card_alice_1", r
    view = r["payload"]["teach_check"]
    assert view["result"]["picked"] == pick and "missing_evidence" not in view["actions"]
    saved = port_state(await h.hub.db.get_expedition_save("alice", "test-pack"))["card"]
    assert saved["teach_check"] == view and saved["teach_check_state"]["picked"] == pick
    assert saved["teach_check_last"] == {"action_id": "s1", "action": "missing_evidence", "choice_id": pick}
    again = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s1",
                                                     "action": "missing_evidence", "choice_id": pick})
    assert again["payload"] == r["payload"]                              # 同 action_id：不再走一步
    clash = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s1", "action": "finish"})
    assert clash["type"] == "ERROR" and clash["payload"]["code"] == "INVALID_MESSAGE"
    r = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s2",
                                                 "action": "change_condition"})
    assert r["type"] == "RESULT" and r["payload"]["teach_check"]["result"] is None
    saved = port_state(await h.hub.db.get_expedition_save("alice", "test-pack"))["card"]
    assert len(saved["exposed"]) == 1 and saved["exposed"][0] == r["payload"]["teach_check"]["scene"]["variant_id"]
    assert [e["verb"] for e in saved["pending_events"]] == ["answer_seen"]
    r = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s3", "action": "finish"})
    assert r["payload"]["teach_check"]["done"] is True and r["payload"]["teach_check"]["actions"] == []
    late = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s4", "action": "finish"})
    assert late["type"] == "ERROR" and late["payload"]["code"] == "WRONG_STEP"          # companion 拒絕
    assert port_state(await h.hub.db.get_expedition_save("alice", "test-pack"))["card"]["teach_check"]["done"]
    no_secret_for(h, "bob")


async def test_check_is_refused_in_a_room_on_other_cards_and_after_decline(make, seasons):
    h = await make()
    h.room("alice").game.cards["alice"] = tc_card(seasons, "alice")
    step = {"card_id": "card_bob_1", "action_id": "s1", "action": "finish"}
    r = await h.send("bob", "EXP_PORT_CHECK", step)
    assert r["payload"]["code"] == "WRONG_STEP"                                         # 在房內
    await h.send("bob", "LEAVE_ROOM")
    r = await h.send("bob", "EXP_PORT_CHECK", step)
    assert r["payload"]["code"] == "WRONG_STEP"                                         # 不是學徒檢查卡
    await h.send("alice", "LEAVE_ROOM")
    h.hub.packs["test-pack"] = seasons
    await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "decline"})
    r = await h.send("alice", "EXP_PORT_CHECK", {**step, "card_id": "card_alice_1"})
    assert r["payload"]["code"] == "WRONG_STEP"                                         # 已拒絕


async def test_a_bad_view_from_companion_is_not_sent(make, seasons, monkeypatch, caplog):
    h, _ = await checked(make, seasons)
    real = ap.teach_check_act

    def leaky(pack, state, action, choice_id=None):
        t = real(pack, state, action, choice_id=choice_id)
        return ap.TeachCheck(t.state, {**t.view, "answer": SECRET}, t.display_events, t.exposed_variant_ids)
    monkeypatch.setattr(main, "teach_check_act", leaky)
    before = await h.hub.db.get_expedition_save("alice", "test-pack")
    r = await h.send("alice", "EXP_PORT_CHECK", {"card_id": "card_alice_1", "action_id": "s1", "action": "finish"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP" and SECRET not in str(r)
    assert await h.hub.db.get_expedition_save("alice", "test-pack") == before          # 不改存檔
    assert SECRET not in "\n".join(x.getMessage() for x in caplog.records)
