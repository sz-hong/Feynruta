"""端對端測試：真的啟動 Server（uvicorn），兩個 PySide6 Client 透過網路玩完一場。

涵蓋課程 Server 1–8、Client 1–5 的主要路徑：註冊登入、配對與缺額、步驟控制、
動作轉送、合法性檢查、斷線偵測。
"""
from __future__ import annotations

import os
import socket
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

uvicorn = pytest.importorskip("uvicorn")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(tmp_path, **kw):
    from backend.config import Settings
    from backend.main import create_app

    port = _free_port()
    app = create_app(Settings(db_path=str(tmp_path / "e2e.db"), grace_sec=30, discuss_sec=30, **kw))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    return srv, thread, f"http://127.0.0.1:{port}"


@pytest.fixture
def server(tmp_path):
    srv, thread, url = _start_server(tmp_path)
    yield url
    srv.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def ai_server(tmp_path):
    srv, thread, url = _start_server(tmp_path, ai="fake")
    yield url
    srv.should_exit = True
    thread.join(timeout=5)


def test_two_clients_play_a_full_game(qapp, server):
    from client.app import MainWindow

    def until(cond, sec=10):
        end = time.time() + sec
        while time.time() < end:
            qapp.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timeout waiting for condition")

    def send(win, action, payload):
        problem = win.send(action, payload)
        assert problem is None, (action, problem)

    wins = {u: MainWindow(server) for u in ("alice", "bob")}
    for name, win in wins.items():
        done = {}
        win.rest.base_url = server
        win.rest.register(name, "password1", lambda s, p: done.setdefault("r", s))
        until(lambda: "r" in done)
        assert done["r"] == 201
        win._login(server, name, "password1")
        until(lambda: win.state.connected and bool(win.packs))
    a, b = wins["alice"], wins["bob"]

    # 配對：建立者看到還缺 1 人，加入後缺額為 0（Server 2）
    a.ws.send("CREATE_ROOM", {"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "team_size": 1},
              a._lobby_reply)
    until(lambda: a.state.lobby is not None)
    assert a.state.lobby["missing"] == 1
    b._join_room(a.state.lobby["code"], "B")
    until(lambda: a.state.lobby["missing"] == 0 and b.state.lobby is not None)

    # 不合法動作在 Client 端就被擋下（Client 4）
    a.ws.send("START_GAME", {})
    until(lambda: a.state.step == "BET" and b.state.step == "BET")
    assert a.screen == "game"                       # 3D 畫面切到遊戲
    assert a.send("SUBMIT_STONES", {"concept_id": a.state.concept_id, "stones": [], "chain": ""}) is not None

    cid = a.state.concept_id
    for w in (a, b):
        pts = w.state.assignment[cid]
        send(w, "BET", {"concept_id": cid, "stage": "pre", "bets": [{"point_id": p["point_id"], "level": 2} for p in pts]})
    until(lambda: a.state.step == "EXPLAIN" and b.state.step == "EXPLAIN")
    for w in (a, b):
        send(w, "SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "地軸傾斜約 23.5 度"}, {"text": "陽光越直射越熱"}],
                                  "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: a.state.step == "QA" and b.state.bridges is not None)

    # 轉送：對方的石頭與問題顯示在另一個 Client（Server 6、Client 3）
    for w in (a, b):
        other = "B" if w.state.my_team == "A" else "A"
        target = w.state.bridges[other][0]["stone_id"]
        send(w, "ASK", {"concept_id": cid, "target_stone_id": target, "card": "must", "text": "請說明這一句的意思是什麼"})
        until(lambda: w.state.must_asked)
        send(w, "ASK", {"concept_id": cid, "target_stone_id": target, "card": "cause", "text": "為什麼會這樣呢請說明原因"})
    until(lambda: len(a.state.questions) == 4 and len(b.state.questions) == 4)
    for w in (a, b):
        mine = {s["stone_id"] for s in w.state.bridges[w.state.my_team]}
        for q in list(w.state.questions.values()):
            if q["target_stone_id"] in mine:
                send(w, "ANSWER", {"question_id": q["question_id"], "text": "因為入射角度"})
    until(lambda: a.state.step == "REBET")
    for w in (a, b):
        pts = w.state.assignment[cid]
        send(w, "BET", {"concept_id": cid, "stage": "post", "bets": [{"point_id": p["point_id"], "level": 3} for p in pts]})
    until(lambda: a.state.step == "FLAG" and a.state.fog is not None and b.state.fog is not None)
    for w in (a, b):
        send(w, "PLACE_FLAGS", {"concept_id": cid, "opponent_stone_id": None, "fog_reason": {"choice": 0}})
    until(lambda: a.state.step == "DISCUSS")
    send(a, "CHAT", {"text": "我覺得第二句怪怪的"})
    until(lambda: len(b.state.chat) == 1)
    for w in (a, b):
        send(w, "PLACE_FLAGS", {"concept_id": cid, "final": True, "opponent_stone_id": None})
    until(lambda: a.state.step == "MARK" and a.state.answer_card is not None)
    for w in (a, b):
        stones = [s for s in w.state.bridges[w.state.my_team] if s.get("author") == w.state.user]
        pts = [p["point_id"] for p in w.state.assignment[cid]]
        marks = [{"stone_id": s["stone_id"], "point_id": None if s["chain"] else pts[0], "verdict": "ok"} for s in stones]
        send(w, "SELF_MARK", {"concept_id": cid, "marks": marks})
    until(lambda: a.state.step == "INTERLEAVE" and a.state.reveal is not None)
    for w in (a, b):
        send(w, "INTERLEAVE_ANSWER", {"item_id": w.state.interleave_item["item_id"], "text": "赤道終年陽光直射"})
    until(lambda: a.state.step == "REPAIR" and a.state.repair_todo is not None and b.state.repair_todo is not None)
    for w in (a, b):
        items = [{"point_id": it["point_id"], "chain": it["chain"], "text": "重新講對",
                  "why_wrong": "原本說錯" if it["needs_why"] else None} for it in w.state.repair_todo["items"]]
        send(w, "REPAIR", {"items": items, "flag_responses": []})
    until(lambda: a.state.step == "SUMMARY" and a.state.score and "xp" in a.state.score)
    assert 0 < a.state.score["brightness"] <= a.state.score["max"]

    # 斷線偵測：bob 的連線中斷，alice 收到暫停（Server 8、Client 5）
    for w in (a, b):
        send(w, "COMPARE", {"text": "對方講得比較完整"})
    b.ws._sock.abort()
    until(lambda: b.ws._authed is False)


def test_ai_mode_with_apprentices(qapp, ai_server):
    """M2：1 對 1 由 AI 學徒補成 2 對 2；AI 驗橋，討論結束直接揭曉（不經過自評）。"""
    from client.app import MainWindow

    server = ai_server

    def until(cond, sec=10):
        end = time.time() + sec
        while time.time() < end:
            qapp.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timeout waiting for condition")

    def send(win, action, payload):
        problem = win.send(action, payload)
        assert problem is None, (action, problem)

    wins = {u: MainWindow(server) for u in ("carol", "dave")}
    for name, win in wins.items():
        done = {}
        win.rest.base_url = server
        win.rest.register(name, "password1", lambda s, p: done.setdefault("r", s))
        until(lambda: "r" in done)
        win._login(server, name, "password1")
        until(lambda: win.state.connected and bool(win.packs))
    a, b = wins["carol"], wins["dave"]
    a.ws.send("CREATE_ROOM", {"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "team_size": 2,
                              "ai_fill": True}, a._lobby_reply)
    until(lambda: a.state.lobby is not None)
    b._join_room(a.state.lobby["code"], "B")
    until(lambda: a.state.lobby["missing"] == 2 and a.state.lobby["ai_fill_slots"] == 2)
    assert a.state.lobby["can_start"]
    a.ws.send("START_GAME", {})
    until(lambda: a.state.step == "BET" and b.state.step == "BET")
    assert any(u.startswith("AI學徒") for u in a.state.teams["A"])

    cid = a.state.concept_id
    for w in (a, b):
        send(w, "BET", {"concept_id": cid, "stage": "pre",
                        "bets": [{"point_id": p["point_id"], "level": 2} for p in w.state.assignment[cid]]})
    until(lambda: a.state.step == "EXPLAIN" and b.state.step == "EXPLAIN")
    for w in (a, b):
        send(w, "SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "地軸傾斜約 23.5 度"}, {"text": "月亮是起司做的"}],
                                  "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: a.state.step == "QA" and b.state.bridges is not None)
    for w in (a, b):
        other = "B" if w.state.my_team == "A" else "A"
        target = next(s["stone_id"] for s in w.state.bridges[other] if not s.get("author", "").startswith("AI") and not s["chain"])
        send(w, "ASK", {"concept_id": cid, "target_stone_id": target, "card": "must", "text": "請說明這一句的意思是什麼"})
        until(lambda: w.state.must_asked)
        send(w, "ASK", {"concept_id": cid, "target_stone_id": target, "card": "cause", "text": "為什麼會這樣呢請說明原因"})
    until(lambda: len(a.state.questions) >= 6)   # 2 位真人各 2 題 + 2 位學徒各 1 題
    for w in (a, b):
        mine = {s["stone_id"] for s in w.state.bridges[w.state.my_team]}
        for q in list(w.state.questions.values()):
            if q["target_stone_id"] in mine and not q.get("answer"):
                w.send("ANSWER", {"question_id": q["question_id"], "text": "因為入射角度"})
    until(lambda: a.state.step == "REBET")
    for w in (a, b):
        send(w, "BET", {"concept_id": cid, "stage": "post",
                        "bets": [{"point_id": p["point_id"], "level": 3} for p in w.state.assignment[cid]]})
    until(lambda: a.state.step == "FLAG" and a.state.fog is not None and b.state.fog is not None)
    assert a.state.fog["sentences"][0]["sentence_id"] == "ai1"      # AI 產生的迷霧講法
    for w in (a, b):
        send(w, "PLACE_FLAGS", {"concept_id": cid, "opponent_stone_id": None, "fog_reason": {"choice": 0}})
    until(lambda: a.state.step == "DISCUSS")
    for w in (a, b):
        send(w, "PLACE_FLAGS", {"concept_id": cid, "final": True, "opponent_stone_id": None})
    until(lambda: a.state.reveal is not None and a.state.step == "INTERLEAVE")
    verdicts = {v["stone_id"]: v["verdict"] for v in a.state.reveal["verdicts"]}
    assert "irrelevant" in verdicts.values() and "ok" in verdicts.values()
    assert any(e["kind"] == "state" and "reveal" in e["changed"] for e in a.bridge.sent)   # 揭曉已推給 3D 畫面
    for w in (a, b):
        send(w, "INTERLEAVE_ANSWER", {"item_id": w.state.interleave_item["item_id"], "text": "赤道終年陽光直射"})
    until(lambda: a.state.step == "REPAIR" and a.state.repair_todo is not None and b.state.repair_todo is not None)
    for w in (a, b):
        items = [{"point_id": it["point_id"], "chain": it["chain"], "text": "重新講對",
                  "why_wrong": "原本說錯" if it["needs_why"] else None} for it in w.state.repair_todo["items"]]
        send(w, "REPAIR", {"items": items, "flag_responses": []})
    until(lambda: a.state.step == "SUMMARY" and a.state.score and "xp" in a.state.score)
    assert 0 < a.state.score["brightness"] <= a.state.score["max"]
    for w in (a, b):
        w.ws.close()


def test_solo_speed_bridge_and_learning_history(qapp, server):
    """M3：一個人玩速橋（學徒當對手）→ 學習更新 → 學習歷程頁讀得到歷史、獎章與錯題。"""
    from client.app import MainWindow

    def until(cond, sec=10):
        end = time.time() + sec
        while time.time() < end:
            qapp.processEvents()
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError("timeout waiting for condition")

    def send(action, payload):
        problem = w.send(action, payload)
        assert problem is None, (action, problem)

    w = MainWindow(server)
    done = {}
    w.rest.base_url = server
    w.rest.register("erin", "password1", lambda s, p: done.setdefault("r", s))
    until(lambda: "r" in done)
    w._login(server, "erin", "password1")
    until(lambda: w.state.connected and bool(w.packs))
    w.start_solo({"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "team_size": 1, "mode": "solo"})
    until(lambda: w.state.step == "BET")
    assert w.screen == "game"
    cid = w.state.concept_id
    meta = w.state.meta
    assert meta["bet_mode"] == "single" and len(meta["sampled"]) == 2 and meta["primer"]
    assert w.send("BET", {"concept_id": cid, "stage": "pre", "bets": [{"point_id": "p1", "level": 2}]}) is not None
    send("BET", {"concept_id": cid, "stage": "pre", "bets": [{"point_id": "*", "level": 3}]})
    until(lambda: w.state.step == "EXPLAIN")
    send("SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "夏天比較熱是因為離太陽比較近"}, {"text": "地軸傾斜"}],
                           "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: w.state.step == "QA" and len(w.state.questions) == 2)   # 學徒問 2 題，玩家不必提問
    for q in list(w.state.questions.values()):
        send("ANSWER", {"question_id": q["question_id"], "text": "因為入射角度不同"})
    until(lambda: w.state.step == "REBET")
    send("BET", {"concept_id": cid, "stage": "post", "bets": [{"point_id": "*", "level": 3}]})
    until(lambda: w.state.step == "FLAG" and w.state.fog is not None)
    send("PLACE_FLAGS", {"concept_id": cid, "opponent_stone_id": None, "fog_reason": {"choice": 0}})
    until(lambda: w.state.step == "DISCUSS")
    send("PLACE_FLAGS", {"concept_id": cid, "final": True, "opponent_stone_id": None})
    until(lambda: w.state.step == "MARK")
    mine = [s for s in w.state.bridges[w.state.my_team] if s.get("author") == "erin"]
    pts = [p["point_id"] for p in w.state.assignment[cid]]
    marks = [{"stone_id": mine[0]["stone_id"], "point_id": pts[0], "verdict": "wrong"},
             {"stone_id": mine[1]["stone_id"], "point_id": pts[1], "verdict": "ok"},
             {"stone_id": mine[2]["stone_id"], "point_id": None, "verdict": "ok"}]
    send("SELF_MARK", {"concept_id": cid, "marks": marks})
    until(lambda: w.state.step == "INTERLEAVE")
    assert w.state.reveal["sampled"] == meta["sampled"]
    send("INTERLEAVE_ANSWER", {"item_id": w.state.interleave_item["item_id"], "text": "赤道終年直射"})
    until(lambda: w.state.step == "REPAIR")
    items = [{"point_id": it["point_id"], "chain": it["chain"], "text": "重新講對",
              "why_wrong": "原本以為是距離" if it["needs_why"] else None} for it in w.state.repair_todo["items"]]
    send("REPAIR", {"items": items, "flag_responses": []})
    until(lambda: w.state.step == "SUMMARY" and w.state.learning_update is not None)
    assert w.state.score["max"] == 3 * len(pts) + 1
    assert any(e["kind"] == "state" and "learning_update" in e["changed"] for e in w.bridge.sent)   # 結算畫面拿得到學習更新

    def learning(key):
        found = [e[key] for e in w.bridge.sent if e["kind"] == "learning" and key in e]
        return found[-1] if found else None

    w.bridge.showScreen("learning")               # 3D 畫面點「學習歷程」
    assert w.screen == "learning"
    until(lambda: learning("history") is not None and learning("profile") is not None and learning("review") is not None)
    assert len(learning("history")) == 1 and len(learning("profile")["badges"]) == 12
    assert learning("profile")["calibration_curve"]        # 有校準紀錄
    sampled_failed = pts[0] in meta["sampled"]
    if sampled_failed:                          # 押 3 箱但講錯的抽查重點進錯題本
        assert len(learning("review")["lessons"]) >= 1
    w.bridge.replay(learning("history")[0]["session_id"])
    until(lambda: any(e["kind"] == "replay" for e in w.bridge.sent))
    w.ws.close()
