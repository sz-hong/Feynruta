"""interfaces §2.9、§6.7；protocol §2–3；FR-ACC-1～4、FR-LOB-4。"""
from __future__ import annotations

import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.config import Settings

main = pytest.importorskip("backend.main")

RECV_TIMEOUT = 5.0


class Closed(Exception):
    pass


def recv(ws, timeout=RECV_TIMEOUT):
    """有逾時的 receive_json；連線關閉時拋 Closed。避免實作錯誤時整個測試卡住。"""
    box = {}

    def run():
        try:
            box["msg"] = ws.receive_json()
        except WebSocketDisconnect as exc:
            box["closed"] = exc
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        pytest.fail("timed out waiting for a websocket message")
    if "closed" in box:
        raise Closed(box["closed"])
    if "err" in box:
        raise box["err"]
    return box["msg"]


def recv_until(ws, pred, limit=30):
    seen = []
    for _ in range(limit):
        m = recv(ws)
        seen.append(m)
        if pred(m):
            return m, seen
    pytest.fail(f"message not found; saw {[m.get('type') for m in seen]}")


def expect_closed(ws, limit=5):
    """伺服器應關閉連線（可先送 ERROR）；不得回 RESULT。"""
    for _ in range(limit):
        try:
            m = recv(ws)
        except Closed:
            return
        assert m.get("type") != "RESULT"
    pytest.fail("connection was not closed")


@pytest.fixture
def settings(tmp_path, packs_dir):
    return Settings(db_path=str(tmp_path / "api.db"), packs_dir=str(packs_dir))


@pytest.fixture
def client(settings):
    app = main.create_app(settings)
    with TestClient(app) as c:
        yield c


def username_of(user):
    """protocol 只寫 `user`；接受字串或 {"username": ...}。"""
    return user if isinstance(user, str) else user["username"]


def register(client, username, password="password123"):
    return client.post("/auth/register", json={"username": username, "password": password})


def login(client, username, password="password123"):
    return client.post("/auth/login", json={"username": username, "password": password})


def token_for(client, username):
    register(client, username)
    r = login(client, username)
    assert r.status_code == 200
    return r.json()["token"]


def auth(ws, token, req_id=1):
    ws.send_json({"type": "AUTH", "req_id": req_id, "payload": {"token": token}})
    m, _ = recv_until(ws, lambda m: m.get("req_id") == req_id)
    return m


def send(ws, mtype, payload=None, req_id=None):
    ws.send_json({"type": mtype, "req_id": req_id, "payload": payload or {}})


def test_module_level_app_exists():
    assert main.app is not None


# ---------------- REST ----------------

def test_register_login_logout(client):
    r = register(client, "alice")
    assert r.status_code == 201 and r.json()["username"] == "alice"
    r = register(client, "alice")
    assert r.status_code == 409 and r.json()["code"] == "USERNAME_TAKEN"
    r = login(client, "alice")
    assert r.status_code == 200
    body = r.json()
    assert username_of(body["user"]) == "alice" and body["token"]
    r = client.post("/auth/logout", headers={"Authorization": f"Bearer {body['token']}"})
    assert r.status_code == 204
    r = client.post("/auth/logout", headers={"Authorization": f"Bearer {body['token']}"})
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHORIZED"


def test_register_validation(client):
    r = register(client, "ab")
    assert r.status_code == 422 and r.json()["code"] == "INVALID_MESSAGE"
    r = register(client, "x" * 21)
    assert r.status_code == 422 and r.json()["code"] == "INVALID_MESSAGE"
    r = register(client, "validname", "short")
    assert r.status_code == 422 and r.json()["code"] == "INVALID_MESSAGE"


def test_bad_credentials(client):
    register(client, "alice")
    r = login(client, "alice", "wrongpassword")
    assert r.status_code == 401 and r.json()["code"] == "BAD_CREDENTIALS"
    r = login(client, "nobody", "password123")
    assert r.status_code == 401 and r.json()["code"] == "BAD_CREDENTIALS"


def test_logout_without_token(client):
    r = client.post("/auth/logout")
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHORIZED"


def test_password_not_stored_in_plaintext(client, settings):
    register(client, "alice", "super-secret-pw")
    con = sqlite3.connect(settings.db_path)
    try:
        rows = []
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            rows += con.execute(f'SELECT * FROM "{name}"').fetchall()
    finally:
        con.close()
    assert "alice" in repr(rows)
    assert "super-secret-pw" not in repr(rows)


def test_users_persist_across_app_instances(settings):
    with TestClient(main.create_app(settings)) as c:
        assert register(c, "alice").status_code == 201
    with TestClient(main.create_app(settings)) as c:
        assert login(c, "alice").status_code == 200
        assert register(c, "alice").status_code == 409


def test_packs(client):
    tok = token_for(client, "alice")
    r = client.get("/packs")
    assert r.status_code == 401
    r = client.get("/packs", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    packs = r.json()
    assert [p["pack_id"] for p in packs] == ["test-pack"]
    p = packs[0]
    assert p["title"] == "測試主題包"
    assert [c["concept_id"] for c in p["concepts"]] == ["c1", "c2", "c3"]
    assert all("title" in c for c in p["concepts"])


# ---------------- WebSocket ----------------

def test_ws_auth_success(client):
    tok = token_for(client, "alice")
    with client.websocket_connect("/ws") as ws:
        m = auth(ws, tok)
        assert m["type"] == "RESULT" and username_of(m["payload"]["user"]) == "alice"
        send(ws, "LIST_ROOMS", req_id=2)
        m, _ = recv_until(ws, lambda m: m.get("req_id") == 2)
        assert m["type"] == "RESULT" and m["payload"]["rooms"] == []


def test_ws_bad_token_closes(client):
    with client.websocket_connect("/ws") as ws:
        send(ws, "AUTH", {"token": "bogus"}, req_id=1)
        expect_closed(ws)


def test_ws_first_message_must_be_auth(client):
    token_for(client, "alice")
    with client.websocket_connect("/ws") as ws:
        send(ws, "LIST_ROOMS", req_id=1)
        expect_closed(ws)


def test_ws_old_token_rejected_after_logout(client):
    tok = token_for(client, "alice")
    client.post("/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    with client.websocket_connect("/ws") as ws:
        send(ws, "AUTH", {"token": tok}, req_id=1)
        expect_closed(ws)


def test_ws_invalid_message_gets_error(client):
    tok = token_for(client, "alice")
    with client.websocket_connect("/ws") as ws:
        auth(ws, tok)
        send(ws, "CHAT", {"text": ""}, req_id=7)
        m, _ = recv_until(ws, lambda m: m.get("req_id") == 7)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "INVALID_MESSAGE"
        send(ws, "JOIN_ROOM", {"code": "NOPE", "team": "B"}, req_id=8)
        m, _ = recv_until(ws, lambda m: m.get("req_id") == 8)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "ROOM_NOT_FOUND"


def test_ws_lobby_flow(client):
    ta = token_for(client, "alice")
    tb = token_for(client, "bob")
    with client.websocket_connect("/ws") as wa, client.websocket_connect("/ws") as wb:
        auth(wa, ta)
        auth(wb, tb)
        send(wa, "CREATE_ROOM", {"pack_id": "test-pack", "concept_ids": ["c1"], "team_size": 1}, req_id=2)
        res, seen = recv_until(wa, lambda m: m.get("req_id") == 2)
        assert res["type"] == "RESULT"
        code = res["payload"]["code"]
        st = next((m for m in seen if m["type"] == "LOBBY_STATUS"), None)
        if st is None:
            st, _ = recv_until(wa, lambda m: m["type"] == "LOBBY_STATUS")
        assert st["payload"]["missing"] == 1 and st["payload"]["can_start"] is False
        assert st["payload"]["mode"] == "bridge"

        send(wb, "LIST_ROOMS", req_id=2)
        m, _ = recv_until(wb, lambda m: m.get("req_id") == 2)
        assert code in [r["code"] for r in m["payload"]["rooms"]]
        assert next(r for r in m["payload"]["rooms"] if r["code"] == code)["mode"] == "bridge"

        send(wb, "JOIN_ROOM", {"code": code, "team": "A"}, req_id=3)
        m, _ = recv_until(wb, lambda m: m.get("req_id") == 3)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "TEAM_FULL"

        send(wb, "JOIN_ROOM", {"code": code, "team": "B"}, req_id=4)
        m, _ = recv_until(wb, lambda m: m.get("req_id") == 4)
        assert m["type"] == "RESULT"
        for ws in (wa, wb):
            st, _ = recv_until(ws, lambda m: m["type"] == "LOBBY_STATUS" and m["payload"]["missing"] == 0)
            assert st["payload"]["can_start"] is True

        send(wb, "START_GAME", req_id=5)
        m, _ = recv_until(wb, lambda m: m.get("req_id") == 5)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "NOT_CREATOR"

        send(wa, "START_GAME", req_id=3)
        for ws in (wa, wb):
            recv_until(ws, lambda m: m["type"] == "GAME_START")
            st, _ = recv_until(ws, lambda m: m["type"] == "STEP")
            assert st["payload"]["step"] == "BET"

        send(wa, "CHAT", {"text": "嗨"}, req_id=9)
        m, _ = recv_until(wa, lambda m: m.get("req_id") == 9)
        assert m["type"] == "ERROR" and m["payload"]["code"] == "WRONG_STEP"


def test_duplicate_login_kicks_old_socket(client):
    tok = token_for(client, "alice")
    with client.websocket_connect("/ws") as old:
        auth(old, tok)
        r = login(client, "alice")
        assert r.status_code == 200
        new_tok = r.json()["token"]
        assert new_tok != tok
        with client.websocket_connect("/ws") as new:
            m = auth(new, new_tok)
            assert m["type"] == "RESULT"
            kicked = False
            for _ in range(5):
                try:
                    msg = recv(old)
                except Closed:
                    break
                if msg["type"] == "KICKED":
                    kicked = True
                    break
            assert kicked
    with client.websocket_connect("/ws") as ws:
        send(ws, "AUTH", {"token": tok}, req_id=1)
        expect_closed(ws)


# ======================================================================
# 共用的 WebSocket 驅動器（test_api_ai／test_api_m3／test_modes_api 使用）
# ======================================================================

class WS:
    """記錄所有收到的訊息；wait() 取出第一則尚未取用且符合條件的訊息。"""

    def __init__(self, ws, name):
        self.ws = ws
        self.name = name
        self.all: list[dict] = []
        self.used: set[int] = set()
        self.req = 100

    def wait(self, pred, limit=400):
        i = 0
        while True:
            while i < len(self.all):
                if i not in self.used and pred(self.all[i]):
                    self.used.add(i)
                    return self.all[i]
                i += 1
            if len(self.all) >= limit:
                pytest.fail(f"{self.name}: not found; saw {[m.get('type') for m in self.all]}")
            self.all.append(recv(self.ws))

    def raw_request(self, mtype, payload=None):
        self.req += 1
        rid = self.req
        send(self.ws, mtype, payload, req_id=rid)
        return self.wait(lambda m: m.get("req_id") == rid)

    def request(self, mtype, payload=None):
        m = self.raw_request(mtype, payload)
        assert m["type"] == "RESULT", (mtype, m)
        return m["payload"]

    def step(self, name):
        return self.wait(lambda m: m["type"] == "STEP" and m["payload"]["step"] == name)

    def types(self):
        return [m["type"] for m in self.all]

    def mark_all_used(self):
        self.used.update(range(len(self.all)))


class Player:
    """一個已認證的 WebSocket 連線（WS 包裝）＋ token。"""

    def __init__(self, client, name):
        self.name = name
        self.token = token_for(client, name)
        self.ctx = client.websocket_connect("/ws")
        raw = self.ctx.__enter__()
        auth(raw, self.token)
        self.w = WS(raw, name)

    def close(self):
        try:
            self.ctx.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


ANSWER_WS = "因為入射角度不同"
QUESTION_WS = "請問這一句的意思是什麼呢？"


def play_bridge_ws(players_teams, verdict=lambda name, pid: "ok", level=3, card="explain", manual=True,
                   point_text=None):
    """以 WebSocket 驅動一場築橋類遊戲（bridge 1v1 或 solo）到 SUMMARY。

    players_teams：[(Player, "A"/"B")]；對手隊的人數由 STONES_REVEALED 得知（學徒也會挑戰一次）。
    manual=True：走對照模式（MARK）；False：等 AI 揭曉（不自評）。
    point_text(name, pid) → 石頭文字（預設含名字）。回傳 {name: info}。
    """
    info = {p.name: {"team": t} for p, t in players_teams}
    ps = [p for p, _ in players_teams]
    for p in ps:
        asg = p.w.wait(lambda m: m["type"] == "ASSIGNMENT")["payload"]
        info[p.name]["asg"] = asg
        info[p.name]["points"] = [x["point_id"] for x in asg["points"]]
        info[p.name]["game_start"] = p.w.wait(lambda m: m["type"] == "GAME_START")["payload"]
    cid = info[ps[0].name]["asg"]["concept_id"]
    for p in ps:
        p.w.step("BET")
        asg = info[p.name]["asg"]
        if asg.get("bet_mode") == "single":
            bets = [{"point_id": "*", "level": level}]
        else:
            bets = [{"point_id": x, "level": level} for x in info[p.name]["points"]]
        p.w.request("BET", {"concept_id": cid, "bets": bets})
    for p in ps:
        p.w.step("EXPLAIN")
        mk = point_text or (lambda name, pid: f"{name}說明{pid}的內容")
        texts = {mk(p.name, x): x for x in info[p.name]["points"]}
        info[p.name]["text2pid"] = texts
        p.w.request("SUBMIT_STONES", {"concept_id": cid,
                                      "stones": [{"kind": "text", "text": t} for t in texts],
                                      "chain": f"因為{p.name}的甲所以乙"})
    for p in ps:
        bridges = p.w.wait(lambda m: m["type"] == "STONES_REVEALED")["payload"]["bridges"]
        info[p.name]["bridges"] = bridges
        info[p.name]["mine"] = {s["stone_id"] for s in bridges[info[p.name]["team"]]}
        p.w.step("CHALLENGE")
    for p in ps:
        opp = "B" if info[p.name]["team"] == "A" else "A"
        target = next(s for s in info[p.name]["bridges"][opp] if not s["chain"])["stone_id"]
        p.w.request("CHALLENGE", {"concept_id": cid, "target_stone_id": target, "card": card,
                                  "text": QUESTION_WS, "flag_stone_id": None})
    for p in ps:
        mine = info[p.name]["mine"]
        opp = "B" if info[p.name]["team"] == "A" else "A"
        n_opp = len(info[p.name]["game_start"]["teams"][opp])
        for _ in range(n_opp):
            q = p.w.wait(lambda m: m["type"] == "QUESTION_POSTED" and m["payload"]["target_stone_id"] in mine)
            p.w.request("ANSWER", {"question_id": q["payload"]["question_id"], "text": ANSWER_WS})
    if manual:
        for p in ps:
            p.w.step("MARK")
            marks = []
            for s in info[p.name]["bridges"][info[p.name]["team"]]:
                if s.get("author") != p.name:
                    continue
                if s["chain"]:
                    marks.append({"stone_id": s["stone_id"], "point_id": None, "verdict": "ok"})
                else:
                    pid = info[p.name]["text2pid"][s["text"]]
                    marks.append({"stone_id": s["stone_id"], "point_id": pid, "verdict": verdict(p.name, pid)})
            p.w.request("SELF_MARK", {"concept_id": cid, "marks": marks})
    for p in ps:
        info[p.name]["reveal"] = p.w.wait(lambda m: m["type"] == "REVEAL")["payload"]
    for p in ps:
        nxt = p.w.wait(lambda m: m["type"] == "STEP" and m["payload"]["step"] in ("REPAIR", "SUMMARY"))
        if nxt["payload"]["step"] == "REPAIR" and p.name in nxt["payload"]["actors"]:
            todo = p.w.wait(lambda m: m["type"] == "REPAIR_TODO")["payload"]
            items = [{"point_id": it.get("point_id"), "chain": bool(it.get("chain", False)), "text": "修好的說法",
                      "why_wrong": "原本錯是因為弄反了" if it.get("needs_why") else None}
                     for it in todo.get("items", [])]
            p.w.request("REPAIR", {"items": items})
        info[p.name]["repair_step"] = nxt["payload"]["step"] == "REPAIR"
    for p in ps:
        if info[p.name]["repair_step"]:
            p.w.step("SUMMARY")
        info[p.name]["score"] = p.w.wait(lambda m: m["type"] == "SCORE_REPORT" and "xp" in m["payload"])["payload"]
        info[p.name]["update"] = p.w.wait(lambda m: m["type"] == "LEARNING_UPDATE")["payload"]
    return info
