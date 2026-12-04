"""端對端測試：真的啟動 Server（uvicorn），PySide6 Client（MainWindow）透過網路玩各種模式。

涵蓋課程 Server 1–8、Client 1–5 的主要路徑：註冊登入、建立與加入、動作轉送、合法性檢查；
以及島嶼探險（兩人同島、AI 判定、存檔接續、學習歷程）、抓冒牌句、每日一橋。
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


PACK = "jh-science-seasons"


def _replies(w, action):
    return [e for e in w.bridge.sent if e["kind"] == "reply" and e["action"] == action]


def _exp_events(w, t):
    return [e["payload"] for e in w.bridge.sent if e["kind"] == "exp" and e["type"] == t]


def _encounter(w, eid):
    return next(e for e in w.exp["EXP_WORLD"]["encounters"] if e["encounter_id"] == eid)


def _interact(until, send, w, eid):
    """走到遭遇旁邊（EXP_MOVE 不需回覆）再按 Enter（EXP_INTERACT），回傳題目。"""
    e = _encounter(w, eid)
    time.sleep(0.06)                                   # Server 的移動節流
    w.exp_move(e["x"], e["z"] + 1, 0.0)
    n = len(_replies(w, "EXP_INTERACT"))
    send(w, "EXP_INTERACT", {"encounter_id": eid})
    until(lambda: len(_replies(w, "EXP_INTERACT")) > n)
    r = _replies(w, "EXP_INTERACT")[-1]
    assert r["ok"], r
    return r["payload"]["encounter"]["question"]


def test_two_players_on_one_expedition_island(qapp, server):
    """探險港出航 → 外圍的探險島出現 → 另一人登島 → 互相看得到 → 作答 → 離開 → 從存檔接續、學習歷程有紀錄。"""
    until, send = _helpers(qapp)
    wins = _login(until, server, ("alice", "bob"))
    a, b = wins["alice"], wins["bob"]
    a.start_expedition({"pack_id": PACK, "team_size": 2})
    until(lambda: a.screen == "explore" and "EXP_STATE" in a.exp)
    assert a.exp["EXP_WORLD"]["first_visit"] is True and a.exp["EXP_STATE"]["hp"] == 10
    b._refresh_rooms()
    until(lambda: any(r.get("mode") == "expedition" for r in getattr(b, "rooms", [])))
    code = next(r["code"] for r in b.rooms if r["mode"] == "expedition")
    b._join_room(code, "B")                            # 不分隊：一律登上同一座島
    until(lambda: b.screen == "explore" and "EXP_WORLD" in b.exp)
    assert [p["user"] for p in b.exp["EXP_WORLD"]["players"]] == ["alice"]
    until(lambda: any(p.get("user") == "bob" and p.get("joined") for p in _exp_events(a, "EXP_PLAYERS")))
    # alice 採奇花（是非題，由 Server 判定）
    q = _interact(until, send, a, "z0-flower-0")
    assert q["type"] == "quiz" and len(q["choices"]) == 2
    assert a.send("EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 0, "answer": 0})   # 沒選信心：不送出
    send(a, "EXP_ANSWER", {"encounter_id": "z0-flower-0", "level": 1, "answer": 0})
    until(lambda: _replies(a, "EXP_ANSWER"))
    result = _replies(a, "EXP_ANSWER")[-1]["payload"]["result"]
    assert result["verdict"] in ("ok", "wrong")
    # bob 看得到 alice 移動
    until(lambda: any(p.get("user") == "alice" and "joined" not in p for p in _exp_events(b, "EXP_PLAYERS")))
    # alice 離開島 → 學習紀錄；再出航時從存檔接續
    a._leave_room()
    until(lambda: a.screen == "lobby" and a.state.learning_update is not None)
    a.start_expedition({"pack_id": PACK, "team_size": 1})
    until(lambda: a.screen == "explore" and "EXP_STATE" in a.exp)
    assert a.exp["EXP_WORLD"]["first_visit"] is False
    a._leave_room()
    until(lambda: a.screen == "lobby")

    def learning(key):
        found = [e[key] for e in a.bridge.sent if e["kind"] == "learning" and key in e]
        return found[-1] if found else None

    a.bridge.sent.clear()                              # 大廳畫面先前取過一次（當時還沒有紀錄）
    a.bridge.showScreen("learning")
    a.refresh_learning()
    until(lambda: learning("history") and learning("profile") is not None)
    assert [h["mode"] for h in learning("history")] == ["expedition"]
    assert learning("profile")["mode_counts"] == {"expedition": 1}
    for w in (a, b):
        w.ws.close()


def test_two_players_ask_each_other(qapp, server):
    """互問（expedition §7）：兩個 Client 同島，邀請 → 接受 → 各出一題 → 各答一題 → 互相評分。"""
    until, send = _helpers(qapp)
    wins = _login(until, server, ("erin", "finn"))
    a, b = wins["erin"], wins["finn"]
    a.start_expedition({"pack_id": PACK, "team_size": 2})
    until(lambda: a.screen == "explore" and "EXP_STATE" in a.exp)
    b._refresh_rooms()
    until(lambda: any(r.get("mode") == "expedition" for r in getattr(b, "rooms", [])))
    b._join_room(next(r["code"] for r in b.rooms if r["mode"] == "expedition"), "A")
    until(lambda: b.screen == "explore" and "EXP_STATE" in b.exp)
    me = a.exp["EXP_WORLD"]["me"]
    time.sleep(0.06)
    b.exp_move(me["x"] + 1.0, me["z"], 0.0)                  # 走到對方旁邊
    until(lambda: any(p.get("user") == "finn" and "joined" not in p for p in _exp_events(a, "EXP_PLAYERS")))

    def view(w, cond):
        until(lambda: any(cond(v) for v in _exp_events(w, "EXP_PEER")))
        return [v for v in _exp_events(w, "EXP_PEER") if cond(v)][-1]

    send(a, "EXP_PEER_INVITE", {"user": "finn"})
    inv = view(b, lambda v: v["status"] == "invited")
    pid, point = inv["peer_id"], inv["concept"]["points"][0]["point_id"]
    send(b, "EXP_PEER_REPLY", {"peer_id": pid, "accept": True})
    for w in (a, b):
        view(w, lambda v: v["status"] == "active")
        send(w, "EXP_PEER_ASK", {"peer_id": pid, "point_id": point, "card": "why", "text": "為什麼地軸傾斜會造成季節？"})
    for w in (a, b):
        view(w, lambda v: v["question"] is not None)
        send(w, "EXP_PEER_ANSWER", {"peer_id": pid, "level": 3, "text": "因為太陽直射的位置會改變"})
    for w, verdict in ((a, "ok"), (b, "wrong")):
        view(w, lambda v: v["to_grade"] is not None)
        send(w, "EXP_PEER_GRADE", {"peer_id": pid, "verdict": verdict})
    da = view(a, lambda v: v["status"] == "done")
    db = view(b, lambda v: v["status"] == "done")
    assert da["result"]["verdict"] == "wrong" and da["result"]["hp_loss"] == 3 and da["bonus"] == 2
    assert db["result"]["verdict"] == "ok" and db["result"]["lights"] == 3 and db["bonus"] == 1
    # 兩人幾乎同時評分：最後收到的 EXP_STATE 必須是最新的（Hub 依場次鎖定，訊息照順序送出）
    until(lambda: a.exp["EXP_STATE"]["hp"] == 7 and b.exp["EXP_STATE"]["lights"] == 4)
    # 聊天：一人送出，兩邊的聊天室都收到
    assert send(a, "EXP_CHAT", {"text": "謝謝你的問題！"}) is None
    for w in (a, b):
        until(lambda w=w: {"user": "erin", "text": "謝謝你的問題！"} in _exp_events(w, "EXP_CHAT"))
    for w in (a, b):
        w.ws.close()


def test_two_players_repair_a_ruin_together(qapp, server):
    """拼圖遺跡（expedition §4.1）：兩個 Client 同島 → 都到遺跡集合 → 各自放自己的石塊 → 都同意 → 兩人各自拿到結果。"""
    until, send = _helpers(qapp)
    wins = _login(until, server, ("gina", "hugo"))
    a, b = wins["gina"], wins["hugo"]
    a.start_expedition({"pack_id": PACK, "team_size": 2})
    until(lambda: a.screen == "explore" and "EXP_STATE" in a.exp)
    b._refresh_rooms()
    until(lambda: any(r.get("mode") == "expedition" for r in getattr(b, "rooms", [])))
    b._join_room(next(r["code"] for r in b.rooms if r["mode"] == "expedition"), "A")
    until(lambda: b.screen == "explore" and "EXP_STATE" in b.exp)
    ruin = next(e for e in a.exp["EXP_WORLD"]["encounters"] if e["kind"] == "cliff" and e["zone"] == 0)
    eid = ruin["encounter_id"]
    for w in (a, b):
        time.sleep(0.06)
        w.exp_move(ruin["x"], ruin["z"] + 1, 0.0)
    send(a, "EXP_INTERACT", {"encounter_id": eid})
    until(lambda: _replies(a, "EXP_INTERACT"))
    assert _replies(a, "EXP_INTERACT")[-1]["payload"]["rally"]["need"] == ["gina", "hugo"]
    until(lambda: any(r["encounter_id"] == eid and not r.get("closed") for r in _exp_events(b, "EXP_RALLY")))
    send(b, "EXP_INTERACT", {"encounter_id": eid})
    until(lambda: _replies(b, "EXP_INTERACT") and any(v.get("start") for v in _exp_events(a, "EXP_JIGSAW")))
    views = {"gina": [v for v in _exp_events(a, "EXP_JIGSAW") if v.get("start")][-1],
             "hugo": _replies(b, "EXP_INTERACT")[-1]["payload"]["jigsaw"]}
    n = len(views["gina"]["slots"])
    assert len(views["gina"]["hand"]) + len(views["hugo"]["hand"]) == n
    slot = 0
    for w, name in ((a, "gina"), (b, "hugo")):         # 不知道正確順序：照手上的順序放滿就好
        for c in views[name]["hand"]:
            k = len(_replies(w, "EXP_JIGSAW_PLACE"))
            send(w, "EXP_JIGSAW_PLACE", {"encounter_id": eid, "card_id": c["card_id"], "slot": slot})
            until(lambda w=w, k=k: len(_replies(w, "EXP_JIGSAW_PLACE")) > k)
            assert _replies(w, "EXP_JIGSAW_PLACE")[-1]["ok"]
            slot += 1
    assert _replies(b, "EXP_JIGSAW_PLACE")[-1]["payload"]["jigsaw"]["full"]
    send(a, "EXP_JIGSAW_AGREE", {"encounter_id": eid, "level": 1})
    until(lambda: _replies(a, "EXP_JIGSAW_AGREE"))
    send(b, "EXP_JIGSAW_AGREE", {"encounter_id": eid, "level": 1})
    until(lambda: _replies(b, "EXP_JIGSAW_AGREE"))
    mine = _replies(b, "EXP_JIGSAW_AGREE")[-1]["payload"]["jigsaw"]["result"]
    until(lambda: any(v.get("result") for v in _exp_events(a, "EXP_JIGSAW")))
    hers = [v for v in _exp_events(a, "EXP_JIGSAW") if v.get("result")][-1]["result"]
    assert mine["verdict"] == hers["verdict"] and mine["encounter_id"] == hers["encounter_id"] == eid
    for w in (a, b):
        w.ws.close()


def test_expedition_talk_judged_by_ai(qapp, ai_server):
    """有 AI：村民的「講」送出後等待判定，結果以 EXP_RESULT 回來（不需要自評）。"""
    until, send = _helpers(qapp)
    w = _login(until, ai_server, ("dora",))["dora"]
    w.start_expedition({"pack_id": PACK, "team_size": 1})
    until(lambda: w.screen == "explore" and "EXP_STATE" in w.exp)
    q = _interact(until, send, w, "z0-villager-0")
    assert q["type"] == "talk"
    send(w, "EXP_ANSWER", {"encounter_id": "z0-villager-0", "level": 2, "answer": "地球的自轉軸傾斜約 23.5 度"})
    until(lambda: _replies(w, "EXP_ANSWER"))
    assert _replies(w, "EXP_ANSWER")[-1]["payload"] == {"pending": "ai"}
    until(lambda: _exp_events(w, "EXP_RESULT"))
    assert _exp_events(w, "EXP_RESULT")[-1]["encounter_id"] == "z0-villager-0"
    w.ws.close()


def test_hunt_mode(qapp, server):
    """抓冒牌句：每輪送出後立即揭曉，最後結算並寫入學習紀錄。"""
    until, send = _helpers(qapp)
    w = _login(until, server, ("fay",))["fay"]
    w.start_single({"pack_id": "jh-science-seasons", "concept_ids": ["seasons-cause"], "mode": "hunt", "difficulty": "normal"})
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
    w.start_single({"pack_id": "jh-science-seasons", "mode": "daily"})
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


def _race_events(w, t):
    return [e["payload"] for e in w.bridge.sent if e["kind"] == "race" and e["type"] == t]


def test_two_players_treasure_race(qapp, server):
    """寶藏競速島：建立 → 另一人加入 → 開始 → 兩人都進競速畫面 → 走到寶箱旁打開作答 → 雙方看到分數。"""
    import math

    until, send = _helpers(qapp)
    wins = _login(until, server, ("cara", "dino"))
    a, b = wins["cara"], wins["dino"]
    a.create_room({"mode": "race", "pack_id": PACK})
    until(lambda: a.screen == "room")
    b._refresh_rooms()
    until(lambda: any(r.get("mode") == "race" for r in getattr(b, "rooms", [])))
    b._join_room(next(r["code"] for r in b.rooms if r["mode"] == "race"), "A")
    until(lambda: b.screen == "room")
    a.bridge.startGame()
    until(lambda: a.screen == "race" and b.screen == "race")
    start = a.race["RACE_START"]
    assert start["me"] == "cara" and {p["user"] for p in start["players"]} == {"cara", "dino"}
    assert start["chests"] and start["remaining"] > 0
    # cara 一步步走到最近的寶箱（Server 會限制速度與移動頻率）
    me = next(p for p in start["players"] if p["user"] == "cara")
    x, z = me["x"], me["z"]
    chest = min(start["chests"], key=lambda c: math.hypot(c["x"] - x, c["z"] - z))
    while math.hypot(chest["x"] - x, chest["z"] - z) > 1.5:
        d = math.hypot(chest["x"] - x, chest["z"] - z)
        step = min(0.4, d)
        x += (chest["x"] - x) / d * step
        z += (chest["z"] - z) / d * step
        end = time.time() + 0.07                      # 讓 Qt 事件迴圈把移動送出去（Server 的移動節流 0.05 秒）
        while time.time() < end:
            qapp.processEvents()
            time.sleep(0.01)
        a.race_move(x, z, 0.0)
    until(lambda: any(p["user"] == "cara" and math.hypot(p["x"] - chest["x"], p["z"] - chest["z"]) < 3
                      for p in _race_events(b, "RACE_POS")))
    send(a, "RACE_OPEN", {"chest_id": chest["chest_id"]})
    until(lambda: _replies(a, "RACE_OPEN"))
    r = _replies(a, "RACE_OPEN")[-1]
    assert r["ok"], r
    q = r["payload"]["question"]
    answer = {"sentence_id": q["sentences"][0]["sentence_id"], "choice": 0} if q["type"] == "fog" else \
        ([c["card_id"] for c in q["cards"]] if q["type"] == "chain" else 0)
    send(a, "RACE_ANSWER", {"chest_id": chest["chest_id"], "level": 1, "answer": answer})
    until(lambda: _replies(a, "RACE_ANSWER"))
    assert _replies(a, "RACE_ANSWER")[-1]["ok"]
    until(lambda: _race_events(a, "RACE_RESULT") and _race_events(b, "RACE_SCORES"))
    assert _race_events(a, "RACE_RESULT")[-1]["verdict"] in ("ok", "partial", "wrong")
    a._leave_room()
    until(lambda: a.screen == "lobby")
