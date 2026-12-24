"""G01 W5 G08：教材報告的關主作答方式統計（learning metrics.boss_round_report，SPEC-EXP-LEARN §7.8）的 REST 路由。

GET /sessions/{session_id}/boss_report：只有營運端（FEYNRUTA_STATS_TOKEN，與 /debug/stats 同一道授權）能讀；玩家的登入
token 一律 401，沒設定 token 時 404。只有彙總數字：沒有玩家名稱、沒有作答文字。typing_free 取自 sessions.settings_json，
形狀不對時為 null（未知），報告照常。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from backend.tests.flow_harness import FlowServer, land

TOKEN = "teacher-report-token"


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**kw):
        kw.setdefault("stats_token", TOKEN)
        s = FlowServer(tmp_path / f"br{len(made)}.db", **kw)
        made.append(s)
        return s
    yield build
    for s in reversed(made):                 # 後建的先關：FlowServer.close 還原的是建它之前的 new_seed
        s.close()


def _rows(srv, session_id, rows):
    """直接寫進 expedition_evidence（彙總只看動詞與欄位）。"""
    c = sqlite3.connect(srv.db_path)
    for i, (user, verb, cols, detail) in enumerate(rows):
        base = {"username": user, "event_id": f"e{i}", "session_id": session_id, "visit_id": "v1", "verb": verb,
                "occurred_at": f"2026-12-23T10:00:{i:02d}.000Z", "t_ms": i, "pack_id": "jh-science-seasons",
                "pack_revision": "r", **cols}
        if detail:
            base["detail"] = json.dumps(detail, ensure_ascii=False)
        c.execute(f"INSERT INTO expedition_evidence ({', '.join(base)}) VALUES ({', '.join('?' * len(base))})",
                  list(base.values()))
    c.commit()
    c.close()


def _session(srv):
    return srv.rows("SELECT id FROM sessions ORDER BY id")[-1][0]


def _get(srv, path, token=TOKEN):
    return srv.tc.get(path, headers={"Authorization": f"Bearer {token}"})


SECRET = "因為地軸傾斜金絲雀"


def _seed(srv, sid):
    ans = {"path": "boss", "qtype": "talk", "verdict": "ok", "encounter_id": "z0-boss"}
    _rows(srv, sid, [
        ("amy01", "answered", {**ans, "modality": "text"}, {"answer_kind": "explain", "input_mode": "voice",
                                                            "answer_text": SECRET}),
        ("ben01", "answered", {**ans, "modality": "text", "verdict": "wrong"}, {"answer_kind": "explain"}),
        ("cat01", "answered", {**ans, "modality": "operate"}, {"answer_kind": "compose"}),
        ("dan01", "unanswered", {"encounter_id": "z0-boss"}, {"unanswered_reason": "timeout", "mode_open_ms": 30000,
                                                              "round": 1}),
        ("amy01", "boss_material_shortage", {"encounter_id": "z1-boss"}, {"round": 3}),
    ])


def test_report_is_aggregate_only_with_typing_free(make):
    srv = make()
    amy = srv.user("amy01")
    land(srv, [amy])
    sid = _session(srv)
    _seed(srv, sid)
    r = _get(srv, f"/sessions/{sid}/boss_report")
    assert r.status_code == 200, r.text
    body = r.json()
    tf = json.loads([s for (i, s) in srv.rows("SELECT id, settings_json FROM sessions") if i == sid][0])["typing_free"]
    assert body["session_id"] == sid and body["pack_id"] == "jh-science-seasons"
    rep = body["report"]
    assert rep["explain"]["voice"]["answered"] == 1 and rep["explain"]["text"]["wrong"] == 1
    assert rep["compose"]["answered"] == 1 and rep["unanswered"]["timeout"]["n"] == 1
    assert rep["material_shortage"] == {"n": 1, "encounters": ["z1-boss"]}
    assert rep["typing_free"] == tf
    text = r.text
    for name in ("amy01", "ben01", "cat01", "dan01", SECRET):           # 沒有名字、沒有作答文字
        assert name not in text


@pytest.mark.parametrize("bad", ["not json", json.dumps({"concept_ids": [], "typing_free": {"ok": "yes"}}),
                                 json.dumps({"typing_free": {"ok": True, "gaps": [{"zone": 0}]}}), json.dumps([1])])
def test_malformed_typing_free_reads_as_unknown(make, bad):
    srv = make()
    amy = srv.user("amy01")
    land(srv, [amy])
    sid = _session(srv)
    _seed(srv, sid)
    c = sqlite3.connect(srv.db_path)
    c.execute("UPDATE sessions SET settings_json = ? WHERE id = ?", (bad, sid))
    c.commit()
    c.close()
    r = _get(srv, f"/sessions/{sid}/boss_report")
    assert r.status_code == 200, r.text
    assert r.json()["report"]["typing_free"] is None and r.json()["report"]["compose"]["answered"] == 1


def test_players_cannot_read_it(make):
    srv = make()
    amy = srv.user("amy01")
    land(srv, [amy])
    sid = _session(srv)
    _seed(srv, sid)
    for tok in (amy.token, "", "wrong"):                            # 本場次的玩家也不行
        r = srv.get("amy01", f"/sessions/{sid}/boss_report", token=tok)
        assert r.status_code == 401, (tok, r.status_code)
        assert SECRET not in r.text and "compose" not in r.text


def test_unknown_session_and_no_token_configured(make):
    srv = make()
    assert _get(srv, "/sessions/999/boss_report").status_code == 404
    off = make(stats_token="")
    assert _get(off, "/sessions/1/boss_report", token="").status_code == 404
