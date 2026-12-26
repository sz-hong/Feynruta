"""G08 事件（SPEC-EVENT §2–3、SPEC-EXP-LEARN §7.8）：狀態機真的寫出 answered {path: boss}、unanswered、
boss_material_shortage、followup_offered {asker: monster}；validate_event 與 boss_round_report 讀回數字正確；
重送不重複；旗標關沒有任何新事件。
"""
from __future__ import annotations

import pytest

import backend.game.expedition.boss_phases as bp
from backend.learning.events import validate_event
from backend.learning.metrics import boss_round_report
from backend.tests import test_lab_g08_fog as fog
from backend.tests import test_lab_g08_modes as modes
from backend.tests.test_lab_g08_modes import ANSWERS, BOSS, ErrorCode, _answer, _box, _code, _mode, talk_rounds  # noqa: F401
from backend.tests.test_lab_kit import Box

NEW_VERBS = {"unanswered", "boss_material_shortage"}


def _events(b, verbs=None):
    rows = [e for p in list(b.g.players.values()) + list(b.g._gone.values()) for e in p.events_mem]
    return [e for e in rows if verbs is None or e["verb"] in verbs]


def _revalidate(rows):
    for e in rows:
        assert validate_event(dict(e)) == e


def test_events_each_outcome_reads_back_through_boss_round_report(talk_rounds):
    b = _box(("amy", "ben", "cat"))
    _mode(b, "amy", "compose")
    _mode(b, "ben", "free")
    _mode(b, "cat", "skip")
    _answer(b, "amy", ANSWERS[1])                       # 組句 ok
    _answer(b, "ben", "正午太陽最高，影子最短")        # 講解
    assert b.g.battles[BOSS]["round"] == 1
    _mode(b, "amy", "ready")
    _mode(b, "ben", "free")
    b.deliver(b.g.on_disconnect("cat"))
    b.clock.advance(4)
    _answer(b, "ben", "影子最短")
    b.tick(40)                                          # amy 逾時、cat 離線到期
    rows = _events(b)
    _revalidate(rows)
    ans = [e for e in rows if e["verb"] == "answered"]
    assert sorted((e["username"], e["answer_kind"], e["modality"]) for e in ans) == [
        ("amy", "compose", "operate"), ("ben", "explain", "text"), ("ben", "explain", "text")]
    assert all(e["path"] == "boss" and e["qtype"] == "talk" for e in ans)
    assert all(e.get("input_mode") == "text" for e in ans if e["answer_kind"] == "explain")
    assert all("input_mode" not in e for e in ans if e["answer_kind"] == "compose")
    un = sorted((e["username"], e["round"], e["unanswered_reason"]) for e in rows if e["verb"] == "unanswered")
    assert un == [("amy", 2, "timeout"), ("cat", 1, "skipped"), ("cat", 2, "disconnected")]
    rep = boss_round_report(rows)
    assert rep["compose"] == {**rep["compose"], "answered": 1, "ok": 1}
    assert rep["explain"]["text"]["answered"] == 2 and rep["explain"]["voice"]["answered"] == 0
    assert {r: v["n"] for r, v in rep["unanswered"].items()} == {"skipped": 1, "timeout": 1, "disconnected": 1}
    amy_to = next(e for e in rows if e["verb"] == "unanswered" and e["username"] == "amy")
    assert amy_to["mode_open_ms"] == 30000                                         # ready 起算到截止
    assert rep["material_shortage"]["n"] == 0 and rep["monster_followups"] == {"answered": 0, "skipped": 0, "left": 0}


def test_events_replay_does_not_duplicate(talk_rounds):
    b = _box()
    _mode(b, "amy", "skip")
    assert _code(_mode, b, "amy", "skip") == ErrorCode.ALREADY_SUBMITTED
    b.tick(35)                                          # ben 到期 → 第 2 回合
    b.tick(0)
    assert _code(_mode, b, "amy", "skip", 1) == ErrorCode.WRONG_STEP                     # 舊回合重送
    un = _events(b, {"unanswered"})
    assert sorted((e["username"], e["round"]) for e in un) == [("amy", 1), ("ben", 1)]
    assert len({e["event_id"] for e in _events(b)}) == len(_events(b))


def test_events_material_shortage_once(monkeypatch):
    real = bp.boss_types_available
    monkeypatch.setattr(bp, "boss_types_available", lambda *a, **k: [t for t in real(*a, **k) if t == "quiz"])
    b = Box(("amy", "ben"), seed=3)
    b.g.flags["boss_phases"] = True
    enc = b.g.world.encounters["z2-boss"]
    for u in ("amy", "ben"):
        b.p(u).current = None
    b.deliver(b.g._battle_start(enc, ["amy", "ben"], None))
    b.deliver(b.g._battle_resolve(b.g.battles["z2-boss"]))     # 審查修正：開戰判定、這一場照原規則；只記一次
    rows = _events(b, {"boss_material_shortage"})
    _revalidate(rows)
    assert sorted((e["username"], e["round"]) for e in rows) == [("amy", 0), ("ben", 0)]
    assert boss_round_report(_events(b))["material_shortage"] == {"n": 2, "encounters": ["z2-boss"]}


def test_events_monster_followup_offered():
    b = fog._box()
    fog._fight(b)
    fog._talk(b, "amy", choice_id=fog._right_choice(b, "amy"))
    rows = _events(b, {"followup_offered"})
    _revalidate(rows)
    assert [(e["asker"], e["point_id"], e["followup_outcome"]) for e in rows] == [("monster", "", "answered")]
    assert rows[0]["concept_id"]
    assert boss_round_report(_events(b))["monster_followups"]["answered"] == 1


def test_events_flags_off_write_no_new_events(talk_rounds):
    b = _box(flag=False)
    for u in ("amy", "ben"):
        cur = b.p(u).current
        _answer(b, u, "正午太陽最高")
    rows = _events(b)
    assert not [e for e in rows if e["verb"] in NEW_VERBS or e.get("path") == "boss" or e.get("asker") == "monster"]
    b2 = fog._box(flag=False)
    fog._fight(b2)
    assert not [e for e in _events(b2) if e.get("asker") == "monster"]
