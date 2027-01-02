"""W5i：同一筆首答（attempt_id）只結算一次，不論原組與私人副本誰先收尾（w4-lab §2.2「首答仍是原鎖定那一筆，
結算一次（以 attempt_id 跳過）」；SPEC-EXP-SYNC §4.2：INVALID_MESSAGE 只給同 action_id、不同雜湊）。

真的 Hub（flow_harness）。表格列出副本揭曉前後原組可能發生的事；每一列都比對同一組不變量：
本人只有一筆 predicted 證據、燈火只加一次（等於單獨揭曉的對照列）、副本揭曉回 RESULT 且判定相同、
揭曉後仍可作證據、全程沒有 "action_id reused"。旗標開（continue_solo）與關（P09 離組＋P24 solo_lab）各跑一次。
"""
from __future__ import annotations

import uuid

import pytest

from backend.tests.flow_05c import new_server
from backend.tests.flow_harness import EV_OK, LAB_ENC, PATH, PREDICT_OK, Oracle, land, lab_noon, to_lab_zone, walk_to

ITEM = "sa-p2-flagpole"


def _setup(tmp_path, flags, names=("amy01", "ben02")):
    srv = new_server(tmp_path, flags)
    o = Oracle(srv)
    users = [srv.user(n) for n in names]
    land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    amy = users[0]
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    before = o.player("amy01").lights
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    return srv, o, users, lab_id, before


def _copy(amy, lab_id, flags):
    if flags == "on":
        return amy.lab_ok("continue_solo", lab_id)["lab"]
    amy.lab_ok("leave", lab_id)
    return amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab"})["lab"]


def _noon(amy, solo, action_id=None):
    """副本：太陽直接轉到正午（P30）。"""
    return amy.lab("move", solo["lab_id"], action_id=action_id, control_id="sun", value_id=PATH[-1],
                   rev=solo["controls"]["sun"]["rev"])


def _group_reveal(o, users, lab_id):
    """原組其餘的人鎖定、轉到正午揭曉。"""
    rest = users[1:]
    for u in rest:
        u.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    g = o.game("amy01")
    lab = g.labs[lab_id]
    assert lab.phase == "operate", lab.phase
    holder = next((u for u in rest if u.name == lab.holder), rest[0])
    if lab.holder != holder.name:
        holder.lab_ok("take", lab_id, control_id="sun", rev=lab.rev)
    lab_noon(holder, lab_id, start_rev=g.labs[lab_id].rev)
    assert lab_id not in g.labs or g.labs[lab_id].phase != "operate"


# --------------------------------------------------------------------------------- 每一列：(名稱, before, after)
# before：副本揭曉之前原組發生的事；after：之後。

def _leave(srv, o, users, lab_id):
    for u in users[1:]:
        u.lab_ok("leave", lab_id)


def _grace(srv, o, users, lab_id):
    for u in users[1:]:
        u.disconnect()
    srv.advance(srv.settings.grace_sec + 1)                    # 寬限期滿：伺服器端收尾（sweep）


def _observer_leaves(srv, o, users, lab_id):
    users[2].lab_ok("observe", lab_id)
    for u in users[1:]:
        u.lab_ok("leave", lab_id)


ROWS = [
    ("alone", None, None, 2),
    ("group_left_first", _leave, None, 2),
    ("copy_first_then_group_left", None, _leave, 2),
    ("group_revealed_first", lambda s, o, us, lid: _group_reveal(o, us, lid), None, 2),
    ("copy_first_then_group_revealed", None, lambda s, o, us, lid: _group_reveal(o, us, lid), 2),
    ("grace_expired_first", _grace, None, 2),
    ("copy_first_then_grace_expired", None, _grace, 2),
    ("observer_then_all_left", _observer_leaves, None, 3),
]


@pytest.mark.parametrize("flags", ["on", "off"])
@pytest.mark.parametrize("name,before,after,n", ROWS, ids=[r[0] for r in ROWS])
def test_w5i_first_answer_settles_once_in_any_order(tmp_path, flags, name, before, after, n):
    names = ("amy01", "ben02", "cal03")[:n]
    srv, o, users, lab_id, lights0 = _setup(tmp_path, flags, names)
    amy = users[0]
    try:
        solo = _copy(amy, lab_id, flags)
        if before:
            before(srv, o, users, lab_id)
        r = _noon(amy, solo)
        assert r["type"] == "RESULT", (name, r["payload"])
        res = r["payload"].get("result") or {}
        assert res.get("verdict") == "ok", (name, res)
        if after:
            after(srv, o, users, lab_id)
        rows = srv.rows("SELECT event_id FROM expedition_evidence WHERE username='amy01' AND verb='predicted'")
        assert len(rows) == 1, (name, rows)
        delta = o.player("amy01").lights - lights0
        assert delta == _CONTROL.setdefault(flags, delta), (name, delta, _CONTROL)      # 燈火只加一次
        ev = amy.lab("evidence", solo["lab_id"], item_id="sa-p2-ev", choice_ids=EV_OK)
        assert ev["type"] == "RESULT", (name, ev["payload"])
        if n == 3:                                               # 觀摩者沒有首答、也沒有被結算
            assert not srv.rows("SELECT 1 FROM expedition_evidence WHERE username='cal03' AND verb='predicted'")
    finally:
        srv.close()


_CONTROL: dict = {}                                              # 每個旗標第一個跑到的列定下燈火差，其餘都要相同


# --------------------------------------------------------------------------------- 重送、重連、DB 比記憶體新


@pytest.mark.parametrize("flags", ["on", "off"])
def test_w5i_same_action_id_after_group_settled_is_a_duplicate_not_reuse(tmp_path, flags):
    srv, o, users, lab_id, _ = _setup(tmp_path, flags)
    amy, ben = users
    try:
        solo = _copy(amy, lab_id, flags)
        ben.lab_ok("leave", lab_id)
        aid = uuid.uuid4().hex
        first, again = _noon(amy, solo, aid), _noon(amy, solo, aid)
        assert first["type"] == "RESULT" and again["type"] == "RESULT", (first, again)
        assert again["payload"].get("duplicate") is True
        other = amy.lab("move", solo["lab_id"], action_id=aid, control_id="sun", value_id=PATH[1],
                        rev=solo["controls"]["sun"]["rev"])
        assert other["type"] == "ERROR" and other["payload"]["message"] == "action_id reused"   # 只有不同雜湊才是
    finally:
        srv.close()


@pytest.mark.parametrize("flags", ["on", "off"])
def test_w5i_reconnect_in_the_copy_after_the_group_settled(tmp_path, flags):
    srv, o, users, lab_id, lights0 = _setup(tmp_path, flags)
    amy, ben = users
    try:
        solo = _copy(amy, lab_id, flags)
        ben.lab_ok("leave", lab_id)
        amy.disconnect()
        srv.advance(5)
        amy.connect()
        lab = o.game("amy01").labs[solo["lab_id"]]
        if lab.holder != "amy01":                                  # 斷線會釋放控制權（rev +1）：重連後先取回
            amy.lab_ok("take", solo["lab_id"], control_id="sun", rev=lab.rev)
        r = amy.lab("move", solo["lab_id"], control_id="sun", value_id=PATH[-1], rev=o.game("amy01").labs[solo["lab_id"]].rev)
        assert r["type"] == "RESULT", r["payload"]
        assert len(srv.rows("SELECT 1 FROM expedition_evidence WHERE username='amy01' AND verb='predicted'")) == 1
    finally:
        srv.close()


@pytest.mark.parametrize("flags", ["on", "off"])
def test_w5i_storage_ahead_of_memory_replans_instead_of_reuse(tmp_path, flags, caplog):
    """記憶體落後（還以為沒結算），DB 已有那筆 predicted：Hub 撞 guard → 標記已結算、重新規劃一次；
    不回 "action_id reused"，記內部錯誤但不記內容。"""
    srv, o, users, lab_id, lights0 = _setup(tmp_path, flags)
    amy, ben = users
    try:
        solo = _copy(amy, lab_id, flags)
        ben.lab_ok("leave", lab_id)
        p = o.player("amy01")
        g = o.game("amy01")
        rec = p.eai["pending"][g._pkey()][ITEM]
        lights = p.lights
        rec.update(stage="locked", settled=False)                  # 模擬記憶體落後
        rec.pop("result", None)
        caplog.clear()
        r = _noon(amy, solo)
        assert r["type"] == "RESULT", r["payload"]
        assert r["payload"]["result"]["verdict"] == "ok" and r["payload"]["result"]["lights"] == 0
        assert len(srv.rows("SELECT 1 FROM expedition_evidence WHERE username='amy01' AND verb='predicted'")) == 1
        assert p.lights == lights
        msgs = [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]
        assert any("existing settlement" in m for m in msgs), msgs
        assert not any(PREDICT_OK in m for m in msgs)
    finally:
        srv.close()


@pytest.mark.parametrize("flags", ["on", "off"])
@pytest.mark.parametrize("first", ["group", "copy"])
def test_w5i_wrong_first_answer_variant_step_after_the_copy(tmp_path, flags, first):
    """首答錯 → 副本揭曉 → 證據 → 更正變式：不論誰先結算，變式照常出現、作答一次，首答判定不變。"""
    from backend.tests.flow_harness import PREDICT_WRONG, VARIANT_OK
    srv = new_server(tmp_path, flags)
    o = Oracle(srv)
    amy, ben = (srv.user(n) for n in ("amy01", "ben02"))
    try:
        land(srv, [amy, ben])
        to_lab_zone(srv, o, [amy, ben])
        for u in (amy, ben):
            walk_to(u, LAB_ENC)
        lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
        ben.lab_ok("join", lab_id)
        amy.lab_ok("start", lab_id)
        amy.lab_ok("predict", lab_id, choice_id=PREDICT_WRONG, level=2)
        solo = _copy(amy, lab_id, flags)
        if first == "group":
            ben.lab_ok("leave", lab_id)
        r = _noon(amy, solo)
        assert r["type"] == "RESULT" and r["payload"]["result"]["verdict"] == "wrong", r["payload"]
        if first == "copy":
            ben.lab_ok("leave", lab_id)
        ev = amy.lab_ok("evidence", solo["lab_id"], item_id="sa-p2-ev", choice_ids=EV_OK)
        vid = ev["private"]["variant"]["item_id"]
        amy.lab_ok("transfer", solo["lab_id"], item_id=vid, choice_ids=VARIANT_OK[vid])
        verbs = [v for (v,) in srv.rows("SELECT verb FROM expedition_evidence WHERE username='amy01' "
                                        "AND verb IN ('predicted','answered','revised') ORDER BY occurred_at")]
        assert verbs.count("predicted") == 1, verbs
        first_verdict = srv.rows("SELECT verdict FROM expedition_evidence WHERE username='amy01' AND verb='predicted'")
        assert first_verdict == [("wrong",)]
    finally:
        srv.close()
