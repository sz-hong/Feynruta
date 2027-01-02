"""頁面防護的探針（ADR-0002 §4 第 3 點、§5.1；T13）：在獨立行程裡開真的 QtWebEngine 主視窗，印出一行 JSON。

用法：python -m client.tests.page_guard_probe <情境>，情境為 speech／media／crash／loop。
在獨立行程跑，是因為要真的殺掉 renderer，不能拖累 pytest 行程裡其他的 Qt 物件。
media 情境用 Chromium 的假裝置（--use-fake-device-for-media-stream），讓 getUserMedia 真的發出權限請求。
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time

SCENARIO = sys.argv[1] if len(sys.argv) > 1 else "speech"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") +
                                            " --use-fake-device-for-media-stream").strip() \
    if SCENARIO == "media" else os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")

import client  # noqa: E402,F401  QtWebEngine 先於 QApplication 載入

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv[:1])

from client.app import MainWindow  # noqa: E402

out: dict = {"scenario": SCENARIO}


def done(ok: bool, **kw) -> None:
    out.update(ok=ok, **kw)
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    os._exit(0)


def until(cond, sec: float = 20.0) -> bool:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def js(page, code: str, sec: float = 10.0):
    box: dict = {}
    page.runJavaScript(code, 0, lambda v: box.setdefault("v", v))
    until(lambda: "v" in box, sec)
    return box.get("v", "<no result>")


win = MainWindow("http://127.0.0.1:9")
win.resize(960, 600)
win.show()
pushes = {"n": 0}
real_push_all = win.push_all


def counted_push_all() -> None:
    pushes["n"] += 1
    real_push_all()


win.push_all = counted_push_all                         # bridge.ready() → push_all（重新載入後的還原路徑）
if not until(lambda: pushes["n"] >= 1, 30):
    done(False, error="page never became ready")
page = win.view.page()
guard = getattr(win, "page_guard", None)
terminated: list = []
page.renderProcessTerminated.connect(lambda status, code: terminated.append(str(status)))

if SCENARIO == "speech":
    probe = js(page, """(() => {
      const top = [typeof window.SpeechRecognition, typeof window.webkitSpeechRecognition];
      let made = "no";
      try { const C = window.SpeechRecognition || window.webkitSpeechRecognition; if (C) { new C(); made = "constructed"; } } catch (e) { made = e.name; }
      const f = document.createElement("iframe"); f.srcdoc = "<p>x</p>"; document.body.appendChild(f);
      return JSON.stringify({ top, made });
    })()""")
    time.sleep(0.5)
    sub = js(page, """JSON.stringify((() => { const w = document.querySelector("iframe").contentWindow;
      return [typeof w.SpeechRecognition, typeof w.webkitSpeechRecognition]; })())""")
    alive = js(page, "1 + 1")
    p = json.loads(probe) if isinstance(probe, str) else {}
    s = json.loads(sub) if isinstance(sub, str) and sub.startswith("[") else sub
    done(p.get("top") == ["undefined", "undefined"] and s == ["undefined", "undefined"] and alive == 2 and not terminated,
         top=p.get("top"), made=p.get("made"), sub=s, alive=alive, terminated=terminated)

if SCENARIO == "media":
    results = {}
    for name, c in (("audio", "{audio: true}"), ("video", "{video: true}"), ("both", "{audio: true, video: true}")):
        js(page, f"""window.__gum = "pending"; navigator.mediaDevices.getUserMedia({c})
            .then(s => {{ s.getTracks().forEach(t => t.stop()); window.__gum = "granted"; }}, e => {{ window.__gum = (e && e.name) + ":" + (e && e.message); }}); 0""")
        box = {"v": None}
        until(lambda: (box.__setitem__("v", js(page, "window.__gum", 2)) or box["v"]) not in (None, "", "pending", "<no result>"), 15)
        results[name] = box["v"]
    denied = list(getattr(guard, "denied", [])) if guard else []
    # QtWebEngine 6.12 把 deny() 回成 AbortError（"Invalid state"），不一定是 NotAllowedError；重點是頁面拿不到串流、
    # 每一則都已結束（不是懸著）、權限請求真的經過我們的拒絕，而且權限不落地
    policy = page.profile().persistentPermissionsPolicy().name
    settled = all(isinstance(v, str) and ":" in v and v != "granted" for v in results.values())
    done(settled and {"MediaAudioCapture", "MediaVideoCapture"} <= set(denied) and policy == "AskEveryTime",
         results=results, denied=denied, policy=policy)

if SCENARIO == "crash":
    win.set_screen("lobby")
    until(lambda: js(page, "APP.store && APP.store.screen", 2) == "lobby", 10)
    js(page, "window.__before_crash = 1")
    pid = page.renderProcessPid()
    n0 = pushes["n"]
    os.kill(pid, signal.SIGKILL)
    if not until(lambda: pushes["n"] > n0, 30):
        done(False, error="no reload after the renderer was killed", terminated=terminated, pid=pid)
    until(lambda: js(page, "APP.store && APP.store.screen", 2) == "lobby", 15)
    after = {"screen": js(page, "APP.store && APP.store.screen"), "fresh": js(page, "typeof window.__before_crash"),
             "pid": page.renderProcessPid()}
    done(after["screen"] == "lobby" and after["fresh"] == "undefined" and after["pid"] not in (0, pid) and bool(terminated),
         terminated=terminated, after=after, old_pid=pid, pushes=pushes["n"] - n0)

if SCENARIO == "loop":
    now = {"t": 1000.0}
    if guard is not None:
        guard.clock = lambda: now["t"]                   # 全部發生在同一刻：超過上限就停
    kills = []
    for i in range(6):
        pid = page.renderProcessPid()
        if not pid:
            break
        n0 = pushes["n"]
        os.kill(pid, signal.SIGKILL)
        kills.append(pid)
        until(lambda: pushes["n"] > n0 or (guard is not None and guard.gave_up), 20)
        if guard is not None and guard.gave_up:
            break
    time.sleep(1.0)
    app.processEvents()
    gave_up = bool(guard and guard.gave_up)
    shown = win.centralWidget() is not None and getattr(win, "stack", None) is not None and win.stack.currentWidget() is win.crash_label
    text = win.crash_label.text() if getattr(win, "crash_label", None) else ""
    loads_after = {"n": pushes["n"]}
    until(lambda: False, 2)                              # 放棄之後不再重新載入
    done(gave_up and shown and bool(text) and pushes["n"] == loads_after["n"] and len(kills) == (guard.max_restarts + 1 if guard else -1),
         kills=len(kills), gave_up=gave_up, shown=shown, text=text, terminated=terminated)

done(False, error=f"unknown scenario {SCENARIO}")
