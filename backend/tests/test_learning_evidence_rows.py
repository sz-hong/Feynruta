"""事件 ↔ expedition_evidence 列（SPEC-EXP-SYNC §2.2）：寫入前驗證、動詞專屬欄位存 detail，讀回後還原成同一筆事件。"""
from __future__ import annotations

import pytest

from backend.learning.events import EventError, event_to_row, row_to_event, validate_event
from backend.store.db import Database
from backend.tests.learning_builders import Visit, at, lab


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "ev.db"), clock=lambda: 1_700_000_000.0)
    await d.init()
    return d


def _events():
    v = Visit("amy", 1, arm="lab", team_key="T1", team_size=2, mixed=False)
    v.add("first_action", 3, action_kind="lab_submit")
    v.add("encounter_entered", 4, encounter_id="e1", path="group_lab", resume=False)
    v.add("hint_used", 5, encounter_id="e1", covers_item_ids=["i1"])
    v.predicted(10, 1, "ok", 3, assistance=["hint"], settled=40, group_size=2)
    v.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked",
          ready_at=at(30))
    v.answered(50, 2, "partial", 2, item_id="i2", repair_offered=True, stage_after="variant")
    v.add("probe_offered", 60, encounter_id="e1", item_id="probe1", probe_outcome="answered")
    return [validate_event(e) for e in v.events]


async def test_round_trip_through_evidence_table(db):
    events = _events()
    async with db.transaction() as tx:
        for e in events:
            tx.add_evidence(event_to_row(e))
    back = [row_to_event(r) for r in await db.evidence("amy")]
    key = lambda e: e["event_id"]  # noqa: E731
    assert sorted(back, key=key) == sorted(events, key=key)


def test_event_to_row_validates_first():
    e = _events()[3]
    e["confidence"] = 9
    with pytest.raises(EventError):
        event_to_row(e)


def test_row_detail_holds_only_verb_fields():
    row = event_to_row(_events()[0])
    assert row["detail"] == {"arm": "lab", "entry_source": "unknown", "mixed": False, "team_key": "T1",
                             "team_size": 2}
