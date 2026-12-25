"""W4 步驟 5：導演接線（AC-EAI-08 伺服器部分；SPEC-EXP-AI §3.4；protocol EXP_DIRECTOR；SPEC-EVENT suggested）。

規則是 learning.director（G03）的；這裡驗觸發點、只送本人、option_id = encounter_id、和本趟上一筆不同才送／寫，
以及旗標 strategy_registry_enabled 關閉時完全不呼叫（PM-2）。歷史以假的 history_view 注入（增量＝全量由 G03 驗）。
"""
from __future__ import annotations

import json

from backend.learning.director import DirectorView, SureWrong
from backend.tests.test_lab_kit import Box
from shared.protocol import EmptyPayload, ExpMovePayload, is_private_only


class FakeHistory:
    def __init__(self, view):
        self.view = view
        self.calls = []

    def director_view(self, pack, visit_events=(), *, visit_id, concept_id, due_points=()):
        self.calls.append((concept_id, visit_id, tuple(due_points)))
        return self.view(concept_id) if callable(self.view) else self.view


def _two_wrong(cid):
    return DirectorView("jh-science-seasons", cid, firsts=(("e1", "wrong", True, "p1"), ("e2", "partial", True, "p1")))


def _box(users=("amy", "ben"), flag=True, view=_two_wrong):
    b = Box(users)
    b.g.flags["strategy_registry_enabled"] = flag
    hist = {}
    for u in users:
        hist[u] = FakeHistory(view)
        b.g.learning_ctx[u] = {"history_view": hist[u], "due_points": set()}
    return b, hist


def _move(b, user, x, z):
    b.clock.advance(5)
    reply, outs = b.g.handle(user, "EXP_MOVE", ExpMovePayload(x=x, z=z, heading=0.0))
    b.deliver(outs)
    return outs


def _to_zone1(b, user):
    p = b.p(user)
    p.x, p.z = 0.0, 0.0                                  # 第 1 區
    b.clear_sent()


def test_ac_eai_08_zone_entered_sends_exp_director_to_self_only_with_encounter_option():
    """AC-EAI-08：進區 → 本人收到 EXP_DIRECTOR（scaffold：兩次未完全答對 → 掛 inquiry 的教具），
    option_id 是掛活動的遭遇 encounter_id；乙收不到；寫一筆 suggested（source director、trigger zone_entered）。"""
    b, hist = _box()
    _to_zone1(b, "amy")
    outs = _move(b, "amy", b.enc.x, b.enc.z + 1)
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1
    m = d[0]["payload"]
    assert m["intent"] == "scaffold" and m["reason_key"] == "director.two_not_ok"
    assert m["option_id"] == b.enc_id and m["point_id"] == "p1" and m["text"]
    assert not b.got("ben", "EXP_DIRECTOR")
    assert all(is_private_only(o.message) for o in outs if o.message["type"] == "EXP_DIRECTOR")
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]
    assert len(ev) == 1
    e = ev[0]
    assert (e["source"], e["trigger"], e["intent"], e["encounter_id"], e["strategy_id"]) == (
        "director", "zone_entered", "scaffold", b.enc_id, "inquiry")
    assert e["event_id"].startswith(f"{b.p('amy').visit_id}:suggested:")
    assert hist["amy"].calls and hist["amy"].calls[0][0] == b.enc.concept_id
    assert not hist["ben"].calls


def test_ac_eai_08_same_suggestion_is_not_resent_or_rewritten_in_the_visit():
    """learning §3：只有和本趟上一筆不同才寫；同樣的建議不再送（點掉後不再催）。"""
    b, _ = _box()
    _to_zone1(b, "amy")
    _move(b, "amy", b.enc.x, b.enc.z + 1)
    _move(b, "amy", 0.0, 0.0)
    _move(b, "amy", b.enc.x, b.enc.z + 1)
    assert len(b.got("amy", "EXP_DIRECTOR")) == 1
    assert len([e for e in b.p("amy").events_mem if e["verb"] == "suggested"]) == 1


def test_ac_eai_08_moving_inside_a_zone_does_not_trigger():
    """只在四個時機更新：同區內移動不呼叫導演。"""
    b, hist = _box()
    b.clear_sent()
    _move(b, "amy", b.enc.x + 1, b.enc.z + 1)
    assert not b.got("amy", "EXP_DIRECTOR") and not hist["amy"].calls


def test_pm2_flag_off_never_calls_the_director():
    """PM-2：strategy_registry_enabled 關閉 → 不讀歷史、不送 EXP_DIRECTOR、不寫 suggested。"""
    b, hist = _box(flag=False)
    _to_zone1(b, "amy")
    _move(b, "amy", b.enc.x, b.enc.z + 1)
    assert not b.got("amy", "EXP_DIRECTOR") and not hist["amy"].calls
    assert not [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]


def test_ac_eai_08_free_explore_after_leaving_an_encounter():
    """回到自由探索（離開遭遇）是觸發點；本人在用的遭遇不當選項（占用中）。"""
    b, hist = _box(view=lambda cid: DirectorView("jh-science-seasons", cid, next={
        "template_id": "next.try_yourself", "point_id": "p1", "basis": ["e9"]}))
    b.interact("amy", "solo_lab")
    b.clear_sent()
    b.leave("amy")
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1 and d[0]["payload"]["reason_key"] == "director.fallback"
    assert d[0]["payload"]["intent"] == "next" and d[0]["payload"]["option_id"] is None
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]
    assert ev[-1]["trigger"] == "free_explore"


def test_ac_eai_08_counterexample_needs_an_option_covering_the_point():
    """第 1 列（信心 3 答錯）要 probe 策略的選項；教材只有 inquiry → 落到下一列（這裡沒有 → 第 5 列也沒有 → 不建議）。"""
    b, _ = _box(view=lambda cid: DirectorView("jh-science-seasons", cid, sure_wrong=(SureWrong("p1", ("e1",), frozenset()),)))
    _to_zone1(b, "amy")
    _move(b, "amy", b.enc.x, b.enc.z + 1)
    assert not b.got("amy", "EXP_DIRECTOR")


def test_director_never_puts_suggestions_in_shared_messages():
    """A7：建議與原因只屬於本人：其他人的任何訊息都沒有 reason_key／suggestion_id。"""
    b, _ = _box()
    _to_zone1(b, "amy")
    _move(b, "amy", b.enc.x, b.enc.z + 1)
    dump = json.dumps(b.got("ben"), ensure_ascii=False)
    assert "director." not in dump and "suggestion_id" not in dump


def _fallback(cid):
    return DirectorView("jh-science-seasons", cid, next={"template_id": "next.try_yourself", "point_id": "p1",
                                                         "basis": ["e9"]})


def test_ac_eai_08_lab_completion_is_an_encounter_done_trigger():
    """實驗做到 done（證據過）→ encounter_done；完成的遭遇不再當選項；建議在 apply 之後才送（不進交易）。"""
    from backend.tests.test_lab_kit import EV_OK
    b, hist = _box(view=_fallback)
    b.p("amy").eai["probes_seen"] = [v.variant_id for v in b.g.pack.variants if v.probe]  # probe met (g03-w5n hold)
    b.interact("amy", "solo_lab")
    b.lab("amy", "predict", choice_id="inside", level=2)
    b.noon("amy")
    b.clear_sent()
    b.lab("amy", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)
    assert not [r for tx in b.txs[-1:] for r in tx.evidence if r["verb"] == "suggested"]
    t = b.p("amy").talk                        # AC-JNY-03 (g03-w5n): held while the apprentice follow-up is open
    if t is not None:
        assert b.got("amy", "EXP_DIRECTOR") == []
        from backend.tests.test_lab_w5_followup import _talk
        _talk(b, "amy", t["encounter_id"], stage=t["stage"], skip=True)
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1 and d[0]["payload"]["option_id"] is None
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]
    assert [e["trigger"] for e in ev] == ["encounter_done"]


def test_ac_eai_08_peer_end_triggers_both_players_separately():
    """結束互問（取消也算；被拒絕的邀請沒開始，不算）→ 兩人各自的 peer_ended，各自只收到自己的。"""
    from shared.protocol import ExpPeerIdPayload, ExpPeerInvitePayload, ExpPeerReplyPayload
    b, hist = _box(view=_fallback)
    b.p("ben").x, b.p("ben").z = b.p("amy").x + 1, b.p("amy").z

    def h(user, t, pl):
        reply, outs = b.g.handle(user, t, pl)
        b.deliver(outs)
        return reply
    pid = h("amy", "EXP_PEER_INVITE", ExpPeerInvitePayload(user="ben"))["peer_id"]
    h("ben", "EXP_PEER_REPLY", ExpPeerReplyPayload(peer_id=pid, accept=False))
    assert not b.got("amy", "EXP_DIRECTOR") and not b.got("ben", "EXP_DIRECTOR")
    b.clock.advance(60)
    pid = h("amy", "EXP_PEER_INVITE", ExpPeerInvitePayload(user="ben"))["peer_id"]
    h("ben", "EXP_PEER_REPLY", ExpPeerReplyPayload(peer_id=pid, accept=True))
    h("amy", "EXP_PEER_CANCEL", ExpPeerIdPayload(peer_id=pid))
    for u in ("amy", "ben"):
        assert len(b.got(u, "EXP_DIRECTOR")) == 1, u
        assert [e["trigger"] for e in b.p(u).events_mem if e["verb"] == "suggested"] == ["peer_ended"]


def test_ac_eai_08_leaving_with_an_open_villager_followup_still_offers_free_explore():
    """I-12＋AC-EAI-08：帶著未答的村民反問離開，也是回到自由探索 → 本人收到 free_explore 建議（和 talk_result 一起）。"""
    from backend.tests.test_lab_w5_followup import _villager_followup
    b, _ = _box(view=_fallback)
    enc = _villager_followup(b)
    b.clear_sent()
    r = b.leave("amy")
    assert r["talk_result"]["left"] is True
    d = b.got("amy", "EXP_DIRECTOR")
    assert len(d) == 1 and d[0]["payload"]["reason_key"] == "director.fallback"
    ev = [e for e in b.p("amy").events_mem if e["verb"] == "suggested"]
    assert [e["trigger"] for e in ev] == ["free_explore"]
    assert ev[0]["concept_id"] == enc.concept_id
    assert not b.got("ben", "EXP_DIRECTOR")
