"""頁面防護（ADR-0002 §4 第 3 點、§5.1；T13）：與語音開不開無關，一律裝上。

1. 文件建立時（每個框架）移除 `SpeechRecognition`、`webkitSpeechRecognition`：QtWebEngine 沒有辨識服務，
   呼叫就會終止整個 renderer；Chromium 原生辨識又會把音訊送雲端。
2. 網頁的錄音、錄影、螢幕擷取權限請求一律拒絕；權限只存在記憶體、每次都問（不落地）。
   麥克風只由 Python 端的語音模組在按住說話時開（client/voice）。
3. renderer 異常終止時重新載入畫面；網頁載入後呼叫 `game.ready()`，由 MainWindow.push_all 還原狀態。
   `window_s` 秒內超過 `max_restarts` 次就停止重載，改顯示訊息，避免一直當掉一直重載。
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEnginePermission, QWebEngineProfile, QWebEngineScript

log = logging.getLogger("feynruta.client.page")

NO_SPEECH_JS = """(() => {
  const KEYS = ["SpeechRecognition", "webkitSpeechRecognition"];
  const scrub = w => {
    if (!w) return w;
    for (const k of KEYS) {
      try { delete w[k]; } catch (e) { /* 不可刪就改成唯讀的 undefined */ }
      try { Object.defineProperty(w, k, { value: undefined, writable: false, configurable: false }); } catch (e) { /* 已鎖或跨來源 */ }
    }
    return w;
  };
  scrub(window);
  // 注入腳本不一定跑到 about:srcdoc／about:blank 子框架：經由這些入口拿到的子視窗也先清掉
  const wrap = (proto, prop, pick) => {
    const d = proto && Object.getOwnPropertyDescriptor(proto, prop);
    if (!d || !d.get) return;
    Object.defineProperty(proto, prop, { configurable: false, enumerable: d.enumerable,
      get() { const v = d.get.call(this); scrub(pick(v)); return v; } });
  };
  for (const C of [window.HTMLIFrameElement, window.HTMLFrameElement, window.HTMLObjectElement]) {
    if (!C) continue;
    wrap(C.prototype, "contentWindow", v => v);
    wrap(C.prototype, "contentDocument", v => v && v.defaultView);
  }
  const open = window.open;
  if (typeof open === "function") window.open = function (...a) { return scrub(open.apply(this, a)); };
})();"""
SCRIPT_NAME = "feynruta-no-speech-recognition"

_P = QWebEnginePermission.PermissionType
CAPTURE = frozenset({_P.MediaAudioCapture, _P.MediaVideoCapture, _P.MediaAudioVideoCapture,
                     _P.DesktopVideoCapture, _P.DesktopAudioVideoCapture})
CRASH_TEXT = "畫面一直無法顯示，已停止重新載入。請關閉程式後再開一次；你的進度存在伺服器上。"


class PageGuard(QObject):
    gave_up_changed = Signal()
    renderer_lost = Signal()                 # 語音等收音中的功能據此取消（ADR §5.2）

    def __init__(self, view, on_give_up: Callable[[], None], clock: Callable[[], float] = time.monotonic,
                 max_restarts: int = 3, window_s: float = 60.0) -> None:
        super().__init__(view)
        self.view = view
        self.on_give_up = on_give_up
        self.clock = clock
        self.max_restarts = max_restarts
        self.window_s = window_s
        self.restarts: list[float] = []
        self.denied: list[str] = []          # 拒絕過的權限種類（測試與除錯用；不含網址）
        self.gave_up = False
        self.closing = False
        page = view.page()
        profile: QWebEngineProfile = page.profile()
        profile.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)
        scripts = profile.scripts()
        for old in scripts.find(SCRIPT_NAME):
            scripts.remove(old)
        s = QWebEngineScript()
        s.setName(SCRIPT_NAME)
        s.setSourceCode(NO_SPEECH_JS)
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        s.setRunsOnSubFrames(True)
        scripts.insert(s)
        page.permissionRequested.connect(self._on_permission)
        page.renderProcessTerminated.connect(self._on_terminated)

    def _on_permission(self, permission: QWebEnginePermission) -> None:
        kind = permission.permissionType()
        if kind in CAPTURE:
            self.denied.append(kind.name)
            permission.deny()
            log.info("page capture permission denied: %s", kind.name)

    def _on_terminated(self, status, exit_code: int) -> None:
        if self.closing or status == QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            return
        self.renderer_lost.emit()
        now = self.clock()
        self.restarts = [t for t in self.restarts if now - t < self.window_s]
        if self.gave_up or len(self.restarts) >= self.max_restarts:
            if not self.gave_up:
                self.gave_up = True
                log.warning("renderer terminated %d times in %.0f s (%s); not reloading", len(self.restarts) + 1, self.window_s, status.name)
                self.on_give_up()
                self.gave_up_changed.emit()
            return
        self.restarts.append(now)
        log.warning("renderer terminated (%s, exit %d); reloading", status.name, exit_code)
        QTimer.singleShot(0, self._reload)

    def _reload(self) -> None:
        if not self.closing and not self.gave_up:
            self.view.reload()


def install(view, on_give_up: Callable[[], None], **kw) -> Optional[PageGuard]:
    return PageGuard(view, on_give_up, **kw)
