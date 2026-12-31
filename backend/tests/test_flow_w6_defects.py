"""W6-10 (qa-security): defects found in the W6 acceptance, as strict xfail repros (they flip when fixed).

Real Server (flow_harness: create_app + Database + ExpeditionGame, FakeAI, fake clock). Each test names the rule it
checks and the owner.
"""
from __future__ import annotations

import logging

import pytest

from backend.tests import flow_g08 as g

BOSS = g.BOSS
DUP_LOG = "server-side plan hit an existing settlement"


def _two_at_boss(tmp_path, monkeypatch, talk_first=False):
    g.compose_packs(tmp_path, monkeypatch)
    if talk_first:
        g.pin_talk_first(monkeypatch)
    srv = g.g08_server(tmp_path, 2, g08=talk_first)
    o, users = g.users_at_boss(srv, 2)
    g.start_battle(users)
    return srv, o, users


def _answer(u, o):
    r = u.req("EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": o.answer_for(u.name)})
    assert r["type"] == "RESULT", r
    return r


@pytest.mark.xfail(strict=True, reason="W6-D1 (backend-core, cc lab-engine): a timer-driven boss transition writes "
                   "its buffered events twice; the second write hits Duplicate and logs ERROR")
def test_w6_d1_offline_budget_expiry_writes_its_events_once_without_error(tmp_path, monkeypatch, caplog):
    """SPEC-EXP-SYNC §9.5 boss_flush ("與計時器的寫入同一路徑"; "只在 apply 清空") and §9.6 寫入: one transaction
    per transition. When the offline budget runs out (§9.4.1), on_timer returns the Outbound items and a flush LabPlan
    of the same buffered `unanswered` / `boss_waited` events; Hub dispatches the Outbound first, which commits them
    through _boss_commit (boss_flush), then commits the stale LabPlan → Duplicate → ERROR, a failed timer item and a
    storage-retry back-off. Data ends up right (each event once); the defect is the second write and the ERROR."""
    caplog.set_level(logging.WARNING)
    srv, o, (amy, ben) = _two_at_boss(tmp_path, monkeypatch)
    try:
        ben.disconnect()
        _answer(amy, o)
        srv.settle()
        srv.advance(srv.settings.boss_offline_wait_s + 1)
        srv.settle()
        rows = srv.rows("SELECT verb FROM expedition_evidence WHERE username=? AND verb='unanswered'", ben.name)
        assert len(rows) == 1                                  # holds today: written once
        waited = srv.rows("SELECT verb FROM expedition_evidence WHERE username=? AND verb='boss_waited'", amy.name)
        assert len(waited) == 1
        errs = [r for r in caplog.records if DUP_LOG in r.getMessage()]
        assert errs == [], [r.getMessage() for r in errs]
    finally:
        srv.close()


@pytest.mark.xfail(strict=True, reason="W6-D1 (backend-core, cc lab-engine): same double write on the mode countdown "
                   "expiring for an offline member (unanswered/disconnected)")
def test_w6_d1_mode_countdown_expiry_offline_writes_once_without_error(tmp_path, monkeypatch, caplog):
    """§9.4 table (選方式中的倒數照走，到期記 disconnected) + §9.5/§9.6 as above: ben offline before choosing, amy
    still choosing; ben's countdown expires on the timer."""
    caplog.set_level(logging.WARNING)
    srv, o, (amy, ben) = _two_at_boss(tmp_path, monkeypatch, talk_first=True)
    try:
        ben.disconnect()
        assert g.mode(amy, "free", 1)["type"] == "RESULT"       # amy chose but has not answered: the round stays open
        srv.advance(g.READY_GRACE_S + g.TIMEOUT_S + 1)
        srv.settle()
        rows = srv.rows("SELECT verb FROM expedition_evidence WHERE username=? AND verb='unanswered'", ben.name)
        assert len(rows) == 1
        errs = [r for r in caplog.records if DUP_LOG in r.getMessage()]
        assert errs == [], [r.getMessage() for r in errs]
    finally:
        srv.close()
