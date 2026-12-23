"""W4 acceptance, security review repros (qa-security). Findings: docs/security/eai-p0-review.md §W4.

Every assertion cites its rule. A probe that shows a defect is strict xfail with the finding id, so it flips
when the owner fixes it. Real Hub + WebSocket (flow_harness), FakeAI, fake clock.
"""
from __future__ import annotations

import logging
import shutil

import pytest

from backend.config import get_settings
from backend.tests.flow_05c import canary, draft_text, lab_snapshot
from backend.tests.flow_harness import (LAB_ENC, PACKS, PREDICT_OK, FlowServer, Oracle, land, walk_to)
from backend.tests.flow_w4 import frames_text, group_to_operate, lab_users, scan_db
from shared.protocol import ProtocolError, parse_client_message

ON = {"lab_roles": True, "lab_continue_solo": True, "strategy_registry_enabled": True, "cross_pack_recall": True}


@pytest.fixture
def srv_on(tmp_path):
    s = FlowServer(tmp_path / "w4sec.db", **ON)
    yield s
    s.close()


# ============================================================ drafts (PM-4, protocol EAI P1-A draft/draft_view)

def _draft_round(srv, caplog) -> str:
    """amy+ben group, ben (verifier+explainer) drafts a canary, ben reconnects, amy reveals and opens it,
    cal (on the island, not in the group) tries to open it, both leave, server closes. Returns the canary."""
    caplog.set_level(logging.DEBUG)
    o, (amy, ben, cal) = lab_users(srv, 3)
    lab_id = group_to_operate([amy, ben], PREDICT_OK)              # amy operator+observer, ben verifier+explainer
    secret = canary("ben02", "draft")
    m_amy, m_cal = amy.mark(), cal.mark()
    r = ben.lab_ok("draft", lab_id, text=secret)
    assert set(r["private"]) == {"draft"} and r["private"]["draft"]["text"] == secret          # I-15
    assert draft_text(amy.lab("draft_view", lab_id, user="ben02")) is None           # PM-4: no joint reveal yet
    amy.barrier(); cal.barrier()
    assert secret not in frames_text(amy.frames[m_amy:])            # has_draft only (protocol 439)
    assert secret not in frames_text(cal.frames[m_cal:])
    ben.disconnect(); srv.advance(1); ben.connect(); ben.barrier()
    assert secret not in frames_text([lab_snapshot(ben, lab_id)])  # reconnect EXP_LAB carries no draft (439)
    rev = lab_snapshot(amy, lab_id)["controls"]["sun"]["rev"]
    for v in ("a45", "a60"):
        rev = amy.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)["lab"]["controls"]["sun"]["rev"]
    assert draft_text(amy.lab("draft_view", lab_id, user="ben02")) == secret          # PM-4 after joint reveal
    assert draft_text(cal.lab("draft_view", lab_id, user="ben02")) is None           # outsider (roster check)
    for u in (amy, ben):
        u.lab_ok("leave", lab_id)
    srv.close()
    return secret


def test_draft_text_reaches_only_its_author_and_the_post_reveal_viewer(srv_on, caplog):
    """protocol 424/439: draft content only in RESULT to one recipient; never in pushes, EXP_STATE,
    the reconnect snapshot, another player's frames, or logs (protocol W4c)."""
    secret = _draft_round(srv_on, caplog)
    assert secret not in caplog.text


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W4-SEC-3 (backend-core main.py): the Hub's EXP_LAB event log row keeps the full draft "
                          "payload text in `events` (30-day retention); protocol 424 names exp_lab_actions only")
def test_draft_text_is_stored_only_in_the_action_ledger(srv_on, caplog):
    secret = _draft_round(srv_on, caplog)
    hits = {h for h in scan_db(srv_on.db_path, secret) if h[0] != "exp_lab_actions"}
    assert hits == set(), hits


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W4-SEC-4 (lab-engine lab.py private_of with_draft): the author's own draft rides in every "
                          "EXP_LAB RESULT.private (here leave) and its ledger row; protocol 439/450 says draft content "
                          "goes only through the draft/draft_view RESULT")
def test_draft_text_rides_only_on_draft_and_draft_view_results(srv_on, caplog):
    secret = _draft_round(srv_on, caplog)
    rows = {(u, a) for t, u, a in scan_db(srv_on.db_path, secret) if t == "exp_lab_actions"}
    assert rows == {("ben02", "draft"), ("amy01", "draft_view")}, rows


def test_outsider_cannot_write_or_open_another_groups_draft(srv_on):
    """SYNC §4.1 step 4 order: roster member before anything else → NOT_YOUR_TURN, no content."""
    o, (amy, ben, cal) = lab_users(srv_on, 3)
    lab_id = group_to_operate([amy, ben], PREDICT_OK)
    ben.lab_ok("draft", lab_id, text=canary("ben02", "d"))
    for action, kw in (("draft", {"text": "x"}), ("draft_view", {"user": "ben02"})):
        e = cal.lab(action, lab_id, **kw)
        assert e["type"] == "ERROR" and e["payload"]["code"] == "NOT_YOUR_TURN", e
        assert canary("ben02", "d") not in frames_text([e])


def test_draft_before_operate_and_by_operator_is_refused(srv_on):
    """protocol 424: only after operate starts, only a verifier/explainer seat → WRONG_STEP."""
    o, (amy, ben) = lab_users(srv_on, 2)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    ben.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    e = ben.lab("draft", lab_id, text="early")
    assert e["type"] == "ERROR" and e["payload"]["code"] == "WRONG_STEP", e
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    e = amy.lab("draft", lab_id, text="operator")                   # operator+observer seat
    assert e["type"] == "ERROR" and e["payload"]["code"] == "WRONG_STEP", e


def _draft(text):
    return parse_client_message({"type": "EXP_LAB", "req_id": 1, "payload": {
        "lab_id": "lab_1", "action_id": "a1", "action": "draft", "text": text}}).payload.text


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W4-SEC-2 (backend-core, shared/protocol.py clean_draft): one-pass <[^<>]*> strip leaves "
                          "markup when tags are nested or unclosed; protocol 424 says markup is removed")
@pytest.mark.parametrize("raw", ["<scr<script>ipt>alert(1)</script>", "<img src=x onerror=alert(1)//"])
def test_draft_markup_never_survives_cleaning(raw):
    assert "<" not in _draft(raw)


def test_draft_length_counts_after_cleaning():
    """protocol 424: 1–200 characters after cleaning; control-only text is empty → INVALID_MESSAGE."""
    assert len(_draft("字" * 200)) == 200
    for bad in ("字" * 201, "\u202e\u202c", "<b></b>"):
        with pytest.raises(ProtocolError):
            _draft(bad)


# ============================================================ follow-ups (I-12)

def _villager_followup(srv, o, amy):
    enc = next(e["encounter_id"] for e in amy.world["encounters"] if e["kind"] == "villager" and e.get("zone") == 0)
    walk_to(amy, enc)
    amy.ok("EXP_INTERACT", {"encounter_id": enc})
    m = amy.mark()
    amy.ok("EXP_ANSWER", {"encounter_id": enc, "level": 2, "answer": o.answer_for("amy01")})
    amy.wait(lambda f: f.get("type") == "EXP_RESULT", since=m)
    amy.barrier()
    t = o.player("amy01").talk
    assert t and t["stage"] == "followup", t
    return enc, t, m


def test_followup_pushes_carry_no_key_and_teammates_see_nothing(tmp_path):
    """I-12 / protocol 452: Followup.public() only; no answer_card, wrongs or misconception ids in EXP_STATE;
    a teammate's frames never carry the follow-up prompt."""
    srv = FlowServer(tmp_path / "fu.db", **ON)
    try:
        o = Oracle(srv)
        amy, ben = srv.user("amy01"), srv.user("ben02")
        land(srv, [amy, ben])
        mb = ben.mark()
        enc, t, m = _villager_followup(srv, o, amy)
        for f in amy.frames[m:]:
            if f["type"] in ("EXP_STATE",):
                txt = frames_text([f])
                for k in ("answer_card", "wrongs", "misconception_id", "answer_choice"):
                    assert k not in txt, (k, f)
        ben.barrier()
        assert t["question"] not in frames_text(ben.frames[mb:])
    finally:
        srv.close()


@pytest.mark.parametrize("bad", [{"choice_id": "c_sun_higher"}, {"choice_id": "c_sun_higher", "text": "x"}])
def test_choice_id_cannot_answer_a_text_followup(tmp_path, bad):
    """I-12 check_followup_answer: a text follow-up takes text only → INVALID_MESSAGE, nothing graded."""
    srv = FlowServer(tmp_path / "fu2.db", **ON)
    try:
        o = Oracle(srv)
        amy = srv.user("amy01")
        land(srv, [amy])
        enc, t, _ = _villager_followup(srv, o, amy)
        lights = o.player("amy01").lights
        e = amy.req("EXP_TALK", {"encounter_id": enc, "stage": "followup", **bad})
        assert e["type"] == "ERROR" and e["payload"]["code"] == "INVALID_MESSAGE", e
        assert o.player("amy01").lights == lights and o.player("amy01").talk["stage"] == "followup"
    finally:
        srv.close()


# ============================================================ registry control ids (protocol 426)

def test_registered_control_id_of_another_activity_cannot_move_this_lab(srv_on):
    """protocol 426: control_id must be registered; a registered id this activity does not own must not move it."""
    o, (amy, ben) = lab_users(srv_on, 2)
    lab_id = group_to_operate([amy, ben], PREDICT_OK)
    before = lab_snapshot(amy, lab_id)["controls"]
    for cid in ("page", "mark", "nosuch"):
        e = amy.lab("move", lab_id, control_id=cid, value_id="a45", rev=before["sun"]["rev"])
        assert e["type"] == "ERROR", (cid, e)
    amy.barrier()
    assert lab_snapshot(amy, lab_id)["controls"] == before


# ============================================================ pending packs (PM-3, content-pack §1.8)

@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W4-SEC-1 (backend-core main.py/packs loader): production get_settings() loads and lists a "
                          "status:pending pack placed in packs_dir; PM-3 says pending packs load only on test/dev islands")
def test_pending_pack_is_not_served_by_a_production_server(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copy(PACKS / "jh-science-seasons.json", d)
    shutil.copy(PACKS / "dev" / "harbor-history.json", d)
    monkeypatch.setenv("FEYNRUTA_PACKS_DIR", str(d))
    monkeypatch.setenv("FEYNRUTA_DB_PATH", str(tmp_path / "prod.db"))
    monkeypatch.setenv("FEYNRUTA_AI", "off")
    app = main.create_app(get_settings())
    with TestClient(app) as tc:
        tc.post("/auth/register", json={"username": "prod01", "password": "pw-123456"})
        tok = tc.post("/auth/login", json={"username": "prod01", "password": "pw-123456"}).json()["token"]
        ids = [p["pack_id"] for p in tc.get("/packs", headers={"Authorization": f"Bearer {tok}"}).json()]
    assert "jh-science-seasons" in ids
    assert "harbor-history" not in ids, ids
