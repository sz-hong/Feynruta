"""日影盤端對端（PR #72 驗收）：真的 Server（uvicorn）＋ 1–4 個真的 MainWindow，訊息走真的 WsClient（QWebSocket）。

之前的流程測試直接送原始 payload，沒有經過 client_message() 產生的內容，所以沒發現 Server 全部拒絕。
這裡每個動作都從 `win.send`（網頁橋接呼叫的同一個入口）送出，走完放旗 → 轉太陽 → 揭曉 → 證據 → 變式／探針 → 離開。"""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from backend.tests.flow_harness import EV_OK, LAB_ENC, PATH, PREDICT_OK, PREDICT_WRONG, PROBE_OK, VARIANT_OK
from client.tests.test_e2e import (_WINDOWS, _close_windows, _encounter, _free_port, _helpers, _login,  # noqa: F401
                                   _replies, PACK)

uvicorn = pytest.importorskip("uvicorn")
NAMES = ("amy", "ben", "cal", "dee")


@pytest.fixture
def lab_server(tmp_path):
    from backend.config import Settings
    from backend.main import create_app

    port = _free_port()
    app = create_app(Settings(db_path=str(tmp_path / "e2e.db"), grace_sec=30, exp_ai_enabled=True, lab_roles=False,
                              lab_start_open_s=0.0))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", app.state.hub
    srv.should_exit = True
    thread.join(timeout=5)


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_the_whole_lab_works_from_real_windows(qapp, lab_server, n):
    url, hub = lab_server
    until, send = _helpers(qapp)
    names = NAMES[:n]
    wins = _login(until, url, names)
    host = wins["amy"]
    host.start_expedition({"pack_id": PACK, "team_size": n})
    until(lambda: host.screen == "explore" and "EXP_STATE" in host.exp)
    for name in names[1:]:
        w = wins[name]
        w.rooms = []
        w._refresh_rooms()
        until(lambda: any(r.get("mode") == "expedition" for r in w.rooms))
        w.start_expedition({"code": next(r["code"] for r in w.rooms if r.get("mode") == "expedition")})
        until(lambda: w.screen == "explore" and "EXP_STATE" in w.exp)
    hub.lobby.room_of("amy").game.opened.update({"z0-boss", "z1-boss"})       # 第三區直接打開：關主另有測試

    def ask(w, action, payload):
        k = len(_replies(w, action))
        send(w, action, payload)
        until(lambda: len(_replies(w, action)) > k)
        r = _replies(w, action)[-1]
        assert r["ok"], (w.state.user, action, payload, r)
        return r["payload"]

    def lab(w, action, **fields):
        return ask(w, "EXP_LAB", {"lab_id": lab_id, "action_id": uuid.uuid4().hex, "action": action, **fields})

    def sun(w):
        return w.exp["EXP_LAB"]["lab"]["controls"]["sun"]

    for w in wins.values():
        e = _encounter(w, LAB_ENC)
        time.sleep(0.06)                                                      # Server 的移動節流
        w.exp_move(e["x"], e["z"] + 1, 0.0)
    r = ask(host, "EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "solo_lab" if n == 1 else "group_lab"})
    lab_id = r["lab"]["lab_id"]
    if n > 1:
        for name in names[1:]:
            lab(wins[name], "join")
        assert lab(host, "start")["lab"]["phase"] == "predict"

    watcher = names[2] if n >= 3 else None                                    # 第三人觀摩
    players = [x for x in names if x != watcher]
    wrong = names[1] if n > 1 else None                                       # 第二人答錯 → 變式題
    for name in names:
        if name == watcher:
            assert lab(wins[name], "observe")["private"]["stage"] == "observing"
        else:
            p = lab(wins[name], "predict", choice_id=PREDICT_WRONG if name == wrong else PREDICT_OK, level=2)
            assert p["private"]["stage"] == "locked"
    until(lambda: all((w.exp.get("EXP_LAB") or {}).get("lab", {}).get("phase") == "operate" for w in wins.values()))

    holder = sun(host)["holder"]
    if n > 1:                                                                 # 讓出 → 隊友接手
        lab(wins[holder], "yield")
        taker = next(x for x in players if x != holder)
        until(lambda: sun(wins[taker])["holder"] != holder)
        lab(wins[taker], "take", control_id="sun", rev=sun(wins[taker])["rev"])
        holder = taker
    for v in PATH[1:]:
        last = lab(wins[holder], "move", control_id="sun", value_id=v, rev=sun(wins[holder])["rev"])
    assert last["lab"]["phase"] == "revealed"
    until(lambda: all(w.exp["EXP_LAB"]["lab"]["phase"] == "revealed" for w in wins.values()))

    for name in players:
        ev = lab(wins[name], "evidence", item_id="sa-p2-ev", choice_ids=EV_OK)["private"]
        if name == wrong:
            assert ev["stage"] == "variant"
            vid = ev["variant"]["item_id"]
            assert lab(wins[name], "transfer", item_id=vid, choice_ids=VARIANT_OK[vid])["private"]["stage"] == "done"
        else:
            assert ev["stage"] == "done"
    assert lab(host, "predict", choice_id=PROBE_OK[0], level=2)["result"]["probe"]["verdict"] == "ok"
    for w in wins.values():
        assert lab(w, "leave")["lab"] is None
        assert not [e for e in w.bridge.sent if e["kind"] == "toast" and e.get("level") == "error"]
