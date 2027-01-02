"""W6-3 (ruling W6-R9, closes W4-SEC-6; specs/expedition.md §4.2): no follow-up bonus after the explanation was sent.

Judged by what the server sent to that player, never by comparing the answer text: once the server has sent this
player the correction / explanation of the same point in this encounter (the villager result card always carries
`correction`, also on ✔), the villager follow-up answered right gives no lantern, `talk_result.followed_explanation:
true`, `lights: 0`, no `talk_bonus` claim. Per player; same after reconnect, resend and save. General rooms unchanged.
"""
from __future__ import annotations

from backend.game.expedition.game import Player
from backend.tests.test_expedition import new_game, play, seasons, send  # noqa: F401（seasons 是 fixture）

V0 = "z0-villager-0"


def _talk(g, user, stage, text=None, skip=False):
    payload = {"encounter_id": V0, "stage": stage, "skip": skip}
    if text is not None:
        payload["text"] = text
    return send(g, user, "EXP_TALK", payload)


def _right(g, user):
    return g.players[user].talk["key"]["answer_card"]["content"]


def _exp(pack, users=("alice",)):
    g = new_game(pack, users=users)
    g.exp_ai = 1
    return g


def test_ac_w6_3_1_followup_after_the_correction_gives_no_bonus(seasons):
    g = _exp(seasons)
    p = g.players["alice"]
    res = play(g, "alice", V0, level=2, verdict="ok")
    assert res["correction"]                                   # the result card carried the explanation
    lights = p.lights
    r = _talk(g, "alice", "followup", _right(g, "alice"))[0]["talk_result"]
    assert r["verdict"] == "ok" and r["lights"] == 0 and r["followed_explanation"] is True and "level_up" not in r
    assert p.lights == lights and not p.talk_bonus and p.log[-1]["lights"] == 0


def test_ac_w6_3_2_retell_path_also_counts_as_explained(seasons):
    g = _exp(seasons)
    play(g, "alice", V0, level=2, verdict="wrong")
    _talk(g, "alice", "retell", _right(g, "alice"))
    r = _talk(g, "alice", "followup", _right(g, "alice"))[0]["talk_result"]
    assert r["lights"] == 0 and r["followed_explanation"] is True


def test_ac_w6_3_3_marker_survives_save_and_reconnect(seasons):
    g = _exp(seasons)
    play(g, "alice", V0, level=2, verdict="ok")
    st = g.players["alice"].save()
    q = Player.load("alice", st)
    q.move_to_island(g.world.seed)
    g.players["alice"].eai = q.eai                              # a reload of the same island keeps the record
    r = _talk(g, "alice", "followup", _right(g, "alice"))[0]["talk_result"]
    assert r["followed_explanation"] is True and r["lights"] == 0


def test_ac_w6_3_4_judged_per_player(seasons):
    g = _exp(seasons, users=("alice", "bob"))
    play(g, "alice", V0, level=2, verdict="ok")
    assert not (g.players["bob"].eai.get("explained") or [])


def test_ac_w6_3_5_wrong_followup_has_no_marker_field(seasons):
    g = _exp(seasons)
    play(g, "alice", V0, level=2, verdict="ok")
    r = _talk(g, "alice", "followup", "完全無關的一句話")[0]["talk_result"]
    assert r["verdict"] != "ok" and "followed_explanation" not in r and r["lights"] == 0


def test_ac_w6_3_6_general_room_keeps_the_bonus(seasons):
    g = new_game(seasons)
    play(g, "alice", V0, level=2, verdict="ok")
    r = _talk(g, "alice", "followup", _right(g, "alice"))[0]["talk_result"]
    assert r["lights"] == 1 and "followed_explanation" not in r
    assert "explained" not in (g.players["alice"].eai or {})


def test_ac_w6_3_7_followup_event_records_followed_explanation(seasons, monkeypatch):
    g = _exp(seasons)
    rows = []
    monkeypatch.setattr(type(g), "_buffer_event", lambda self, p, verb, **f: rows.append((verb, f)))
    play(g, "alice", V0, level=2, verdict="ok")
    _talk(g, "alice", "followup", _right(g, "alice"))
    fo = [f for v, f in rows if v == "followup_offered"]
    assert fo and fo[-1]["followed_explanation"] is True and fo[-1]["followup_outcome"] == "answered"


def test_ac_w6_3_8_no_field_when_not_followed(seasons, monkeypatch):
    g = _exp(seasons)
    rows = []
    monkeypatch.setattr(type(g), "_buffer_event", lambda self, p, verb, **f: rows.append((verb, f)))
    play(g, "alice", V0, level=2, verdict="ok")
    _talk(g, "alice", "followup", skip=True)
    fo = [f for v, f in rows if v == "followup_offered"]
    assert fo and "followed_explanation" not in fo[-1]
