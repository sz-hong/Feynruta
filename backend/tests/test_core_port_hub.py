"""G01 W5（G10）：回港卡的 Hub 投遞與 EXP_PORT_CHOICE（protocol「EAI W5（G10）」投遞、W5-1）。

PortStub 在 remove_player 把指定的卡寫進本人存檔（與 lab-engine 的 _port_on_remove 同一個接點）；投遞走 game.port_card_of，
選擇走 lab-engine 的 port.apply_choice。"""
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
        self.card_calls: list = []

    def _port_on_remove(self, p):                   # 卡由測試指定（lab-engine 的算法另有測試）
        return None

    def port_card_of(self, user, save):
        self.card_calls.append(user)
        return super().port_card_of(user, save)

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
    late = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "decline"})
    assert late["payload"] == r["payload"]                              # 已選：lab 的 apply_choice 不改（冪等）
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


async def test_delivery_and_choice_go_through_lab_engine(make, monkeypatch):
    h = await make()
    game = h.room("alice").game
    calls = []
    real = port_mod.apply_choice

    def spy(eai, card_id, action):
        calls.append((card_id, action))
        return real(eai, card_id, action)
    monkeypatch.setattr(port_mod, "apply_choice", spy)
    await h.send("alice", "LEAVE_ROOM")
    assert game.card_calls == ["alice"]                                  # 離房後用 game.port_card_of 取卡
    r = await h.send("alice", "EXP_PORT_CHOICE", {"card_id": "card_alice_1", "action": "decline"})
    assert r["payload"] == {"card_id": "card_alice_1", "state": "declined"} and calls == [("card_alice_1", "decline")]


# ---------------------------------------------------------------- W5-4 學徒檢查：EXP_PORT_CHECK（房內）

from backend.game.expedition import apprentice as ap            # noqa: E402
from backend.game.expedition import port as port_mod            # noqa: E402
from backend.tests.test_expedition import seasons  # noqa: E402,F401（fixture）
from shared import protocol as P                                   # noqa: E402
from shared.protocol import ErrorCode, ProtocolError               # noqa: E402


def test_actions_match_companion():
    assert P.TEACH_CHECK_ACTIONS == ap.TEACH_CHECK_ACTIONS


@pytest.fixture
def views(seasons):
    eai: dict = {}
    ap.on_settled(eai, seasons, ap.Fact(kind="talk_answered", concept_id="solar-altitude", point_id="p2",
                                        event_id="att_a:answered:1", verdict="ok"))
    tc = ap.teach_check_start(eai, seasons, concept_id="solar-altitude")
    return tc.public(), ap.teach_check_act(seasons, tc.state, "finish").public()


async def test_check_in_the_room_goes_to_port_teach_check_and_only_the_sender_sees_it(make, views, monkeypatch):
    h = await make()
    game = h.room("alice").game
    calls = []

    def fake(user, action=None, choice_id=None):
        calls.append((user, action, choice_id))
        if action == "missing_evidence":
            raise ProtocolError(ErrorCode.WRONG_STEP, "bad card")
        return {"teach_check": views[1] if action == "finish" else views[0]}, []
    monkeypatch.setattr(game, "port_teach_check", fake)
    n_b = len(h.sent("bob"))
    r = await h.send("alice", "EXP_PORT_CHECK", {})
    assert r["type"] == "RESULT" and r["payload"] == {"teach_check": views[0]}, r
    r = await h.send("alice", "EXP_PORT_CHECK", {"action": "finish"})
    assert r["payload"]["teach_check"]["done"] is True
    r = await h.send("alice", "EXP_PORT_CHECK", {"action": "missing_evidence", "choice_id": "c_x"})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"
    assert calls == [("alice", None, None), ("alice", "finish", None), ("alice", "missing_evidence", "c_x")]
    assert all(m["type"] != "RESULT" for m in h.sent("bob")[n_b:])
    assert views[0]["claim"]["text"] not in str(h.sent("bob")[n_b:])


async def test_check_in_the_harbour_is_wrong_step(make):
    h = await make()
    await h.send("alice", "LEAVE_ROOM")
    r = await h.send("alice", "EXP_PORT_CHECK", {})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


async def test_a_bad_view_is_not_sent(make, views, monkeypatch, caplog):
    h = await make()
    game = h.room("alice").game
    monkeypatch.setattr(game, "port_teach_check",
                        lambda user, action=None, choice_id=None: ({"teach_check": {**views[0], "answer": SECRET}}, []))
    r = await h.send("alice", "EXP_PORT_CHECK", {})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP" and SECRET not in str(r)
    assert SECRET not in "\n".join(x.getMessage() for x in caplog.records)


async def test_the_real_game_answers_wrong_step_without_a_teach_check_goal(make):
    h = await make()
    r = await h.send("alice", "EXP_PORT_CHECK", {})
    assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP"


async def test_recap_results_reach_port_recap_result_under_the_room_lock(make, monkeypatch):
    h = await make()
    room, game = h.room("alice"), h.room("alice").game
    seen = []

    def fake(user, result, templates):
        seen.append((user, result, dict(templates), room._lock.locked()))
        return {"adopted": False, "reject_reason": "late", "recap": None}
    monkeypatch.setattr(game, "port_recap_result", fake)
    out = await h.hub.on_recap_result(room.code, "alice", {"fact_id": "f"}, {"t1": "{a}"})
    assert out == {"adopted": False, "reject_reason": "late", "recap": None}
    assert seen == [("alice", {"fact_id": "f"}, {"t1": "{a}"}, True)]
    assert await h.hub.on_recap_result("NOPE1", "alice", {}, {}) is None            # 房間已不在：丟棄
    await h.send("alice", "LEAVE_ROOM")
    assert await h.hub.on_recap_result(room.code, "alice", {}, {}) is None          # 本人已離島：丟棄


# ---------------------------------------------------------------- W5-14：港口一次只送一張邀請

def lab_shaped(pack, template_id, n=1):
    kind = {"next.lesson_due": "lesson_due", "next.try_yourself": "try_yourself", "port.teach_check": "teach_check",
            "port.none": "none"}[template_id]
    return {"card_id": f"pc_{pack.replace('-', '_')}_{n}", "kind": kind, "template_id": template_id,
            "reason_key": template_id, "text": "" if kind == "none" else f"去 {pack} 看看",
            "target": None if kind == "none" else {"concept_id": "seasons", "point_id": "p1"},
            "state": "offered", "basis": [], "visit_id": "v", "created_at": 1.0}


async def put_card(h, user, pack, template_id, n=1):
    await h.hub.db.save_expedition(user, pack, with_port({"lights": 0}, {**port_state(None),
                                                                          "card": lab_shaped(pack, template_id, n)}))


async def enter(h, user):
    n = len(h.sent(user))
    await h.send(user, "HARBOR_ENTER")
    got = cards(h, user, n)
    await h.send(user, "HARBOR_LEAVE")
    return [c["card_id"] for c in got]


async def test_w5_14_one_invitation_per_harbour_entry_by_priority_then_pack_id(make):
    h = await make()
    await h.send("alice", "LEAVE_ROOM")
    await h.send("bob", "LEAVE_ROOM")
    for pack, tid in (("a-pack", "next.try_yourself"), ("b-pack", "next.lesson_due"), ("c-pack", "next.lesson_due"),
                      ("0-pack", "port.none")):
        await put_card(h, "carol", pack, tid)
    await h.connect("carol")
    assert await enter(h, "carol") == ["pc_b_pack_1"]                  # lesson_due 先於 try_yourself；同級取 pack_id 小的
    assert await enter(h, "carol") == []                               # 同一張還沒決定：不換另一張、也不重送
    r = await h.send("carol", "EXP_PORT_CHOICE", {"card_id": "pc_b_pack_1", "action": "decline"})
    assert r["payload"]["state"] == "declined"
    assert [m for m in h.sent("carol")[-1:] if m["type"] == "EXP_PORT_CARD"] == []   # 拒絕後同一次不推下一張
    assert await enter(h, "carol") == ["pc_c_pack_1"]                  # 下一次進港才送下一張
    await h.connect("carol")                                           # 重連：仍是同一張
    assert await enter(h, "carol") == ["pc_c_pack_1"]


async def test_w5_14_leaving_an_island_sends_only_that_packs_card(make):
    h = await make()
    await put_card(h, "alice", "b-pack", "next.lesson_due")            # 別的包有更優先的卡
    n = len(h.sent("alice"))
    await h.send("alice", "LEAVE_ROOM")
    assert [c["pack_id"] for c in cards(h, "alice", n)] == ["test-pack"]
