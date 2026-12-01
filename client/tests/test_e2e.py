"""端對端測試：真的啟動 Server（uvicorn），PySide6 Client（MainWindow）透過網路玩完各種模式（規則 v8）。

涵蓋課程 Server 1–8、Client 1–5 的主要路徑：註冊登入、配對與缺額、步驟控制、
動作轉送、合法性檢查、斷線偵測；以及速橋、抓冒牌句、每日一橋與學習歷程。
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


_WINDOWS: list = []


@pytest.fixture(autouse=True)
def _close_windows(qapp):
    """每個測試結束後關閉並刪除所有 MainWindow；殘留的 QtWebEngine 頁面會讓下一個測試建立視窗時當掉。"""
    yield
    while _WINDOWS:
        win = _WINDOWS.pop()
        win.ws.close()
        win.close()
        win.deleteLater()
    for _ in range(20):
        qapp.processEvents()
        time.sleep(0.01)


def _helpers(qapp):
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

    return until, send


def _login(until, server, names):
    from client.app import MainWindow

    wins = {}
    for name in names:
        win = MainWindow(server)
        _WINDOWS.append(win)
        done = {}
        win.rest.base_url = server
        win.rest.register(name, "password1", lambda s, p: done.setdefault("r", s))
        until(lambda: "r" in done)
        assert done["r"] == 201
        win._login(server, name, "password1")
        until(lambda: win.state.connected and bool(win.packs))
        wins[name] = win
    return wins


def _opp(w):
    return "B" if w.state.my_team == "A" else "A"


def _challenge_and_answer(until, send, wins, cid, flag=None):
    """每位真人挑戰一次，並回答所有針對自己隊的問題。"""
    for w in wins:
        target = next(s["stone_id"] for s in w.state.bridges[_opp(w)] if not s["chain"])
        send(w, "CHALLENGE", {"concept_id": cid, "target_stone_id": target, "card": "why",
                              "text": "為什麼會這樣呢？請說明原因", "flag_stone_id": flag(w) if flag else None})
        until(lambda: w.state.challenged)
    for w in wins:
        mine = {s["stone_id"] for s in w.state.bridges[w.state.my_team]}
        for q in list(w.state.questions.values()):
            if q["target_stone_id"] in mine and not q.get("answer"):
                w.send("ANSWER", {"question_id": q["question_id"], "text": "因為陽光的入射角度不同"})


def _repair_all(until, send, wins):
    for w in wins:
        todo = (w.state.repair_todo or {}).get("items") or []
        if todo and w.state.user in w.state.actors:
            items = [{"point_id": it["point_id"], "chain": it["chain"], "text": "重新講對",
                      "why_wrong": "原本以為是距離" if it["needs_why"] else None} for it in todo]
            send(w, "REPAIR", {"items": items})


def test_two_clients_play_a_full_game(qapp, server):
    until, send = _helpers(qapp)
    wins = _login(until, server, ("alice", "bob"))
    a, b = wins["alice"], wins["bob"]

    # 配對：建立者看到還缺 1 人，加入後缺額為 0（Server 2）
    a.ws.send("CREATE_ROOM", {"mode": "bridge", "pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"],
                              "team_size": 1}, a._lobby_reply)
    until(lambda: a.state.lobby is not None)
    assert a.state.lobby["missing"] == 1 and a.state.lobby["mode"] == "bridge"
    b._join_room(a.state.lobby["code"], "B")
    until(lambda: a.state.lobby["missing"] == 0 and b.state.lobby is not None)

    a.ws.send("START_GAME", {})
    until(lambda: a.state.step == "BET" and b.state.step == "BET")
    assert a.screen == "game" and a.state.mode == "bridge"
    # 不合法動作在 Client 端就被擋下（Client 4）
    assert a.send("SUBMIT_STONES", {"concept_id": a.state.concept_id, "stones": [], "chain": ""}) is not None

    cid = a.state.concept_id
    for w in (a, b):
        send(w, "BET", {"concept_id": cid, "bets": [{"point_id": p["point_id"], "level": 2} for p in w.state.assignment[cid]]})
    until(lambda: a.state.step == "EXPLAIN" and b.state.step == "EXPLAIN")
    for w in (a, b):
        send(w, "SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "地軸傾斜約 23.5 度"}, {"text": "陽光越直射越熱"}],
                                  "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: a.state.step == "CHALLENGE" and b.state.bridges is not None)

    # 轉送：挑戰的問題與聊天顯示在另一個 Client（Server 6、Client 3）
    send(a, "CHAT", {"text": "我覺得第二句怪怪的"})
    until(lambda: len(b.state.chat) == 1)
    _challenge_and_answer(until, send, (a, b), cid, flag=lambda w: w.state.bridges[_opp(w)][1]["stone_id"])
    until(lambda: len(a.state.questions) == 2 and len(b.state.questions) == 2)
    assert a.send("CHALLENGE", {"concept_id": cid, "target_stone_id": a.state.bridges["B"][0]["stone_id"], "card": "why",
                                "text": "再問一次可以嗎可以嗎"}) is not None   # 只能挑戰一次
    until(lambda: a.state.step == "MARK" and a.state.answer_card is not None)
    for w in (a, b):
        stones = [s for s in w.state.bridges[w.state.my_team] if s.get("author") == w.state.user]
        pts = [p["point_id"] for p in w.state.assignment[cid]]
        marks = [{"stone_id": s["stone_id"], "point_id": None if s["chain"] else pts[0], "verdict": "ok"} for s in stones]
        send(w, "SELF_MARK", {"concept_id": cid, "marks": marks})
    until(lambda: a.state.reveal is not None and a.state.step in ("REPAIR", "SUMMARY"))
    assert any(v["flag_count"] for v in a.state.reveal["verdicts"])
    _repair_all(until, send, (a, b))
    until(lambda: a.state.step == "SUMMARY" and a.state.score and "xp" in a.state.score)
    assert 0 < a.state.score["brightness"] <= a.state.score["max"]

    # 斷線偵測：bob 的連線中斷（Server 8、Client 5）
    b.ws._sock.abort()
    until(lambda: b.ws._authed is False)


def test_ai_mode_with_apprentices(qapp, ai_server):
    """1 對 1 由 AI 學徒補成 2 對 2；AI 驗橋，挑戰結束直接揭曉（不經過自評）。"""
    until, send = _helpers(qapp)
    wins = _login(until, ai_server, ("carol", "dave"))
    a, b = wins["carol"], wins["dave"]
    a.ws.send("CREATE_ROOM", {"mode": "bridge", "pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"],
                              "team_size": 2, "ai_fill": True}, a._lobby_reply)
    until(lambda: a.state.lobby is not None)
    b._join_room(a.state.lobby["code"], "B")
    until(lambda: a.state.lobby["missing"] == 2 and a.state.lobby["ai_fill_slots"] == 2)
    a.ws.send("START_GAME", {})
    until(lambda: a.state.step == "BET" and b.state.step == "BET")
    assert any(u.startswith("AI學徒") for u in a.state.teams["A"])
    cid = a.state.concept_id
    for w in (a, b):
        send(w, "BET", {"concept_id": cid, "bets": [{"point_id": p["point_id"], "level": 2} for p in w.state.assignment[cid]]})
    until(lambda: a.state.step == "EXPLAIN" and b.state.step == "EXPLAIN")
    for w in (a, b):
        send(w, "SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "地軸傾斜約 23.5 度"}, {"text": "月亮是起司做的"}],
                                  "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: a.state.step == "CHALLENGE" and b.state.bridges is not None)
    until(lambda: len(a.state.questions) >= 2)          # 兩位學徒各問一題
    _challenge_and_answer(until, send, (a, b), cid)
    until(lambda: a.state.reveal is not None and a.state.step in ("REPAIR", "SUMMARY", "AI_PENDING"))
    verdicts = {v["stone_id"]: v["verdict"] for v in a.state.reveal["verdicts"]}
    assert "irrelevant" in verdicts.values() and "ok" in verdicts.values()
    _repair_all(until, send, (a, b))
    until(lambda: a.state.step == "SUMMARY" and a.state.score and "xp" in a.state.score)
    for w in (a, b):
        w.ws.close()


def test_solo_speed_bridge_and_learning_history(qapp, server):
    """速橋：學徒的橋藏 1 句錯；插中後揭曉 → 學習更新 → 學習歷程讀得到歷史、獎章與重播。"""
    until, send = _helpers(qapp)
    w = _login(until, server, ("erin",))["erin"]
    w.start_solo({"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "mode": "solo"})
    until(lambda: w.state.step == "BET")
    assert w.screen == "game" and w.state.mode == "solo"
    cid = w.state.concept_id
    meta = w.state.meta
    assert meta["bet_mode"] == "per_point" and meta["primer"]
    pts = [p["point_id"] for p in w.state.assignment[cid]]
    send(w, "BET", {"concept_id": cid, "bets": [{"point_id": pid, "level": 3} for pid in pts]})
    until(lambda: w.state.step == "EXPLAIN")
    send(w, "SUBMIT_STONES", {"concept_id": cid, "stones": [{"text": "夏天比較熱是因為離太陽比較近"}, {"text": "地軸傾斜"}],
                              "chain": "因為地軸傾斜所以有季節", "input": {"pasted_stones": []}})
    until(lambda: w.state.step == "CHALLENGE" and len(w.state.questions) == 1)   # 學徒問 1 題
    planted = next(s["stone_id"] for s in w.state.bridges["B"] if "離太陽比較近" in s["text"])
    _challenge_and_answer(until, send, (w,), cid, flag=lambda _w: planted)
    until(lambda: w.state.step == "MARK")
    mine = [s for s in w.state.bridges["A"] if s.get("author") == "erin"]
    marks = [{"stone_id": mine[0]["stone_id"], "point_id": pts[0], "verdict": "wrong"},
             {"stone_id": mine[1]["stone_id"], "point_id": pts[1], "verdict": "ok"},
             {"stone_id": mine[2]["stone_id"], "point_id": None, "verdict": "ok"}]
    send(w, "SELF_MARK", {"concept_id": cid, "marks": marks})
    until(lambda: w.state.step == "REPAIR")
    assert next(v for v in w.state.reveal["verdicts"] if v["stone_id"] == planted)["verdict"] == "wrong"
    _repair_all(until, send, (w,))
    until(lambda: w.state.step == "SUMMARY" and w.state.learning_update is not None)
    assert w.state.score["max"] == 3 * len(pts) + 1
    assert any(i["reason"] == "flag" and i["amount"] == 2 for i in w.state.score["xp_items"])
    assert w.state.learning_update["lesson_added"] >= 1      # 押 3 箱但講錯的重點進錯題本

    def learning(key):
        found = [e[key] for e in w.bridge.sent if e["kind"] == "learning" and key in e]
        return found[-1] if found else None

    w.bridge.showScreen("learning")
    assert w.screen == "learning"
    until(lambda: learning("history") is not None and learning("profile") is not None and learning("review") is not None)
    assert len(learning("history")) == 1 and len(learning("profile")["badges"]) == 12
    assert learning("profile")["calibration_curve"]
    assert len(learning("review")["lessons"]) >= 1
    w.bridge.replay(learning("history")[0]["session_id"])
    until(lambda: any(e["kind"] == "replay" for e in w.bridge.sent))
    w.ws.close()


def test_hunt_mode(qapp, server):
    """抓冒牌句：每輪送出後立即揭曉，最後結算並寫入學習紀錄。"""
    until, send = _helpers(qapp)
    w = _login(until, server, ("fay",))["fay"]
    w.start_solo({"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "mode": "hunt", "difficulty": "normal"})
    until(lambda: w.state.step == "HUNT" and w.state.hunt_round is not None)
    assert w.state.mode == "hunt"
    total = w.state.hunt_round["total"]
    for r in range(1, total + 1):
        until(lambda: w.state.hunt_round["round"] == r or w.state.step == "SUMMARY")
        first = w.state.hunt_round["sentences"][0]["sentence_id"]
        send(w, "HUNT", {"round": r, "sentence_ids": [first], "reason": {"choice": 0, "text": None}})
        until(lambda: r in w.state.hunt_results)
    until(lambda: w.state.step == "SUMMARY" and w.state.score and "hits" in w.state.score)
    assert w.state.score["rounds"] == total
    until(lambda: w.state.learning_update is not None)
    w.ws.close()


def test_daily_mode(qapp, server):
    """每日一橋（沒有 AI）：作答 → 對照答案卡自評 → 方塊成績。"""
    until, send = _helpers(qapp)
    w = _login(until, server, ("gus",))["gus"]
    w.start_solo({"pack_id": "jh-science-seasons", "mode": "daily"})
    until(lambda: w.state.step == "DAILY" and w.state.daily_items)
    items = w.state.daily_items
    assert len(items) == 3 and all(it["kind"] == "practice" for it in items)   # 新玩家：補 3 題練習
    for it, verdict in zip(items, ("ok", "partial", "wrong")):
        send(w, "RECALL", {"item_id": it["item_id"], "text": "地軸傾斜造成季節"})
        until(lambda: it["item_id"] in w.state.recall_checks)
        send(w, "RECALL_MARK", {"item_id": it["item_id"], "verdict": verdict})
        until(lambda: it["item_id"] in w.state.daily_results)
    until(lambda: w.state.step == "SUMMARY" and w.state.score and "grid" in w.state.score)
    assert w.state.score["grid"] == "🟩🟨🟥" and w.state.score["xp"] == 3
    w.ws.close()
