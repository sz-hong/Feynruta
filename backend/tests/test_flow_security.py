"""W3 資安審查的可執行證據（docs/security/eai-p0-review.md）：授權、輸入驗證、限流、body 上限，經真的 Server。

規格：SPEC-EXP-SYNC §4.1（驗證順序：組存在 → 名單成員 …）、§1（action_id 唯一範圍是 (session, user, action_id)）、
specs/deployment.md「資安與防濫用」（WebSocket 64 KB、每秒訊息數、REST body 16 KB、帳號字元）、protocol `EXP_LAB` 嚴格模型。"""
from __future__ import annotations

import json

import pytest

from backend.tests.flow_harness import (LAB_ENC, PREDICT_OK, FlowServer, Oracle, land, raw_text, to_lab_zone,
                                        walk_to)


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "sec.db")
    yield s
    s.close()


def _lab(srv, names):
    o = Oracle(srv)
    users = [srv.user(n) for n in names]
    code = land(srv, users)
    to_lab_zone(srv, o, users)
    for u in users:
        walk_to(u, LAB_ENC)
    lab_id = users[0].ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    for u in users[1:]:
        u.lab_ok("join", lab_id)
    users[0].lab_ok("start", lab_id)
    return o, users, lab_id, code


def test_lab_authz_non_member_other_room_and_harbor(srv):
    """SYNC §4.1 第 4 點：非名單成員 NOT_YOUR_TURN；別房找不到組 WRONG_STEP；不在場次 WRONG_STEP；名單凍結後 join BUSY。"""
    o, (amy, ben, dee), lab_id, code = _lab(srv, ("amy01", "ben02", "dee04"))
    dee.lab_ok("leave", lab_id)                                         # dee 變成同島的組外者
    eve = srv.user("eve05")
    land(srv, [eve])
    fay = srv.user("fay06")
    g = o.game("amy01")
    before = (g.labs[lab_id].phase, dict(g.labs[lab_id].status), g.labs[lab_id].rev)
    for action, f in (("predict", {"choice_id": PREDICT_OK, "level": 2}), ("observe", {}), ("leave", {}),
                      ("move", {"control_id": "sun", "value_id": "a60", "rev": 0}),
                      ("take", {"control_id": "sun", "rev": 0}), ("start", {})):
        r = dee.lab(action, lab_id, **f)
        assert r["type"] == "ERROR" and r["payload"]["code"] in ("NOT_YOUR_TURN", "BUSY"), (action, r)
        r = eve.lab(action, lab_id, **f)
        assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP", (action, r)
        r = fay.lab(action, lab_id, **f)
        assert r["type"] == "ERROR" and r["payload"]["code"] == "WRONG_STEP", (action, r)
    assert dee.lab("join", lab_id)["payload"]["code"] == "BUSY"          # L03
    assert dee.req("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["payload"]["code"] == "BUSY"
    assert (g.labs[lab_id].phase, dict(g.labs[lab_id].status), g.labs[lab_id].rev) == before
    for u in (eve, fay):                                                # 別房、港口的人完全看不到這個組
        assert lab_id not in raw_text(u.frames)


def test_forged_action_id_of_another_user_is_a_new_action(srv):
    """SYNC §1：action_id 的唯一範圍是 (session_id, username, action_id)；用別人的 action_id 拿不到別人的原結果。"""
    o, (amy, ben), lab_id, _ = _lab(srv, ("amy01", "ben02"))
    a = amy.lab("predict", lab_id, action_id="shared-id-1", choice_id=PREDICT_OK, level=3)
    assert a["type"] == "RESULT"
    b = ben.lab("predict", lab_id, action_id="shared-id-1", choice_id=PREDICT_OK, level=3)
    assert b["type"] == "RESULT" and not b["payload"].get("duplicate")
    assert b["payload"]["private"]["attempt_id"] != a["payload"]["private"]["attempt_id"]
    assert o.rec("ben02")["stage"] == "locked"


def test_oversized_and_malformed_ws_frames(srv):
    """deployment.md：一則訊息最大 64 KB → INVALID_MESSAGE、連線不斷；EXP_LAB 嚴格模型擋注入式 ID 與型別轉換。"""
    amy = srv.user("amy01")
    land(srv, [amy])
    m = amy.mark()
    amy.send_raw(json.dumps({"type": "EXP_CHAT", "req_id": 9001, "payload": {"text": "x" * 70000}}))
    amy.wait(lambda f: f["type"] == "ERROR" and f["payload"]["code"] == "INVALID_MESSAGE", since=m)
    amy.send_raw("{not json")
    amy.wait(lambda f: f["type"] == "ERROR" and "JSON" in f["payload"]["message"], since=m)
    for lab_id in ("x'; DROP TABLE users;--", "../../etc/passwd", "lab_" + "a" * 70, "ｌａｂ"):
        r = amy.lab("start", lab_id)
        assert r["type"] == "ERROR" and r["payload"]["code"] == "INVALID_MESSAGE", lab_id
    for bad in ({"level": "2"}, {"level": True}, {"level": 2.0}):        # 嚴格型別（W2 協定補充）
        r = amy.req("EXP_LAB", {"lab_id": "lab_x", "action_id": "a1", "action": "predict", "choice_id": "inside", **bad})
        assert r["payload"]["code"] == "INVALID_MESSAGE", bad
    r = amy.req("EXP_INTERACT", {"encounter_id": "../../../etc/passwd"})
    assert r["type"] == "ERROR"
    assert srv.rows("SELECT COUNT(*) FROM users")[0][0] == 1
    assert amy.ok("LIST_ROOMS")                                          # 連線仍可用


def test_registration_rejects_markup_in_usernames(srv):
    """deployment.md：帳號只能用字母、數字、底線與連字號（XSS 第二道防線）。"""
    for name in ("<img src=x>", "a\"b'c", "ab c", "abc‮", "x" * 21, "a;--"):
        r = srv.tc.post("/auth/register", json={"username": name, "password": "pw-123456789"})
        assert r.status_code == 422, name


def test_chat_markup_is_relayed_as_plain_data_and_rate_limited(srv):
    """聊天是唯一的自由文字廣播：Server 原樣轉送（Client 以 textContent 呈現，見審查文件），且有 CHAT_INTERVAL 限制。"""
    amy, ben = srv.user("amy01"), srv.user("ben02")
    land(srv, [amy, ben])
    payload = "<script>alert(1)</script>‮"
    amy.ok("EXP_CHAT", {"text": payload})
    got = [f["payload"]["text"] for f in ben.of_type("EXP_CHAT")]
    assert payload in got
    r = amy.req("EXP_CHAT", {"text": "again"})                          # 0.8 秒內第二則
    assert r["type"] == "ERROR" or not [f for f in ben.of_type("EXP_CHAT") if f["payload"]["text"] == "again"]


def test_ws_rate_limit_covers_exp_lab(tmp_path):
    """deployment.md WebSocket：每條連線每秒訊息數上限也套用在新的 EXP_LAB（超過回 RATE_LIMITED，不進交易）。"""
    srv = FlowServer(tmp_path / "rl.db", ws_msgs_per_sec=5)
    try:
        amy = srv.user("amy01")
        land(srv, [amy])
        codes = []
        for i in range(40):
            r = amy.req("EXP_LAB", {"lab_id": f"lab_{i}", "action_id": f"a{i}", "action": "start"}, barrier=False)
            codes.append(r["payload"].get("code"))
        assert codes.count("RATE_LIMITED") >= 20, codes
        assert srv.rows("SELECT COUNT(*) FROM exp_lab_actions")[0][0] == 0
    finally:
        srv.close()


@pytest.mark.xfail(strict=True, reason="DEFECT-1: REST 16 KB body limit only checks Content-Length; a chunked "
                                       "body without the header is read whole (backend-core, deployment.md REST)")
def test_rest_body_limit_applies_to_chunked_bodies(srv):
    """deployment.md「REST：請求 body 超過 16 KB 就回 413」。沒有 Content-Length 的分塊上傳繞過中介層，整個讀進記憶體。"""
    def gen():
        yield b'{"username":"abc","password":"'
        for _ in range(100):
            yield b"x" * 10_000
        yield b'"}'
    r = srv.tc.post("/auth/login", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413


@pytest.mark.xfail(strict=True, reason="DEFECT-2: GET /debug/stats (SPEC-EXP-SYNC §11.4) is not implemented; "
                                       "load test cannot read room-lock wait / tx time / AI queue depth (backend-core)")
def test_debug_stats_endpoint_requires_token_and_reports_metrics(tmp_path, monkeypatch):
    """SPEC-EXP-SYNC §11.4：FEYNRUTA_STATS_TOKEN 有設定時提供 GET /debug/stats（Bearer）；沒設回 404；錯的 token 不給。"""
    monkeypatch.setenv("FEYNRUTA_STATS_TOKEN", "stats-secret-123")
    s = FlowServer(tmp_path / "stats.db")
    try:
        assert s.tc.get("/debug/stats", headers={"Authorization": "Bearer nope"}).status_code in (401, 403, 404)
        r = s.tc.get("/debug/stats", headers={"Authorization": "Bearer stats-secret-123"})
        assert r.status_code == 200
        body = r.json()
        assert {"storage_retry"} <= set(body) or "storage_retry" in json.dumps(body)
    finally:
        s.close()
