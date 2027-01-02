"""W5h：組句的兩個試玩指標（PM PR #82 補充：關主組句 §5.3；specs/learning-events.md 作答方式）。
`compose_excluded_distractors`／`compose_order_ok` 是 `answered` 的選填布林，只在 answer_kind = compose 時出現；
寫進證據表、讀回不變；其他事件一律不帶。"""
from __future__ import annotations

import json

import pytest

from backend.learning.events import VERB_FIELDS, EventError, event_to_row, row_to_event, validate_event
from backend.tests import flow_g08 as g
from backend.tests.learning_builders import Visit
from backend.tests.test_learning_w5g import _boss

FLAGS = ("compose_excluded_distractors", "compose_order_ok")


def test_w5h_b3_fields_are_optional_on_answered_only():
    assert all(VERB_FIELDS["answered"].get(f) is False for f in FLAGS)
    assert not any(f in spec for verb, spec in VERB_FIELDS.items() if verb != "answered" for f in FLAGS)


def test_w5h_b3_compose_flags_validate_and_roundtrip():
    v = Visit("amy", 1)
    e = _boss(v, 5, 1, "partial", "compose", item_id="ib1")
    e.update(compose_excluded_distractors=False, compose_order_ok=True)
    back = row_to_event(json.loads(json.dumps(event_to_row(e))))
    assert back == validate_event(e)
    assert back["compose_excluded_distractors"] is False and back["compose_order_ok"] is True


@pytest.mark.parametrize("kind", ["explain", None])
def test_w5h_b3_flags_only_with_compose(kind):
    v = Visit("amy", 1)
    e = _boss(v, 5, 1, "ok", kind or "explain", item_id="ib1")
    if kind is None:
        e.pop("answer_kind")
    e["compose_order_ok"] = True
    with pytest.raises(EventError):
        validate_event(e)


def test_w5h_b3_flags_not_allowed_on_other_verbs():
    v = Visit("amy", 1)
    for e in (v.predicted(5, 1, "ok", 2), v.add("encounter_left", 7, encounter_id="e1", left_reason="close")):
        e["compose_excluded_distractors"] = True
        with pytest.raises(EventError):
            validate_event(e)


def test_w5h_b3_flags_reach_the_event_table_and_nothing_else_carries_them(tmp_path, monkeypatch):
    g.compose_packs(tmp_path, monkeypatch)
    g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2)
    try:
        o, (amy, ben) = g.users_at_boss(srv, 2)
        marks = g.start_battle([amy, ben])
        rnd = g.last_offer(amy, marks[0])["round"]
        for u, m in ((amy, "compose"), (ben, "free")):
            g.mode(u, "ready", rnd)
            assert g.mode(u, m, rnd)["type"] == "RESULT"
        pid = o.game(amy.name).players[amy.name].current["key"]["point_id"]
        ans = list(reversed(g.compose_answer(pid)))                       # 真因果卡、順序錯、沒有干擾卡
        assert amy.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": ans})["type"] == "RESULT"
        assert ben.req("EXP_ANSWER", {"encounter_id": g.BOSS, "level": 1, "answer": o.answer_for(ben.name, True)}
                       )["type"] == "RESULT"
        a = [r for r in g.evidence_rows(srv, amy.name) if r.get("verb") == "answered"]
        assert a and a[-1]["compose_excluded_distractors"] is True and a[-1]["compose_order_ok"] is False, a[-1]
        others = [r for r in g.evidence_rows_all(srv, amy.name) + g.evidence_rows_all(srv, ben.name)
                  if r is not a[-1]]
        assert not any(f in r["_text"] or r.get(f) is not None for r in others for f in FLAGS
                       if not (r.get("verb") == "answered" and r.get("answer_kind") == "compose"))
    finally:
        srv.close()
