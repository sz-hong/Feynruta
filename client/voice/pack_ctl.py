"""主視窗與語音套件之間（PM-15）：安裝畫面的資訊、安裝（背景執行緒）、進度、取消、移除。

- 只有玩家在安裝畫面按「安裝」才下載；這裡從不開麥克風、不載模型。
- 進度從背景執行緒以 Qt 訊號回到主執行緒，最多每 200 毫秒推一次給網頁。
- 安裝或移除之後，語音能力（caps.stt）重新判斷；失敗只顯示原因，遊戲照常。
- 移除（G11 審查 1、2）：安裝中一律拒絕（不等）；先停用轉寫器、關掉語音輸入（主執行緒、不等鎖），
  在背景放掉模型、刪檔、確認真的刪掉；刪不掉就顯示原因並保留「移除」。
- 玩家按「取消」不留東西；關掉程式只是暫停（保留下載到一半的檔，下次續傳）。
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from client.voice.pack import ERROR_TEXT, PackError, VoicePack

PUSH_EVERY_S = 0.2


def free_bytes(p: Path) -> Optional[int]:
    q = Path(p)
    while not q.exists() and q != q.parent:
        q = q.parent
    try:
        return shutil.disk_usage(q).free
    except OSError:
        return None


class PackController(QObject):
    _progress = Signal(str, int, int)
    _finished = Signal(str)                       # "" 成功；否則錯誤代碼

    def __init__(self, pack: VoicePack, emit: Callable[..., None], on_change: Callable[[], None],
                 stt=None, start: Optional[Callable[[Callable[[], None]], None]] = None, clock: Callable[[], float] = time.monotonic,
                 parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.pack, self.emit, self.on_change, self.clock, self.stt = pack, emit, on_change, clock, stt
        self.start = start or (lambda job: threading.Thread(target=job, name="voice-pack", daemon=True).start())
        self.phase, self.done, self.total, self.error = "idle", 0, 0, None
        self._last_push = 0.0
        self._progress.connect(self._on_progress)
        self._finished.connect(self._on_finished)

    def running(self) -> bool:
        return self.phase in ("download", "verify", "extract", "starting", "removing")

    def info(self) -> dict:
        d = self.pack.describe()
        d.update(phase=self.phase, done=self.done, total=self.total, error=self.error,
                 error_text=ERROR_TEXT.get(self.error or "", ""), free_bytes=free_bytes(self.pack.base))
        return d

    def push(self) -> None:
        self._last_push = self.clock()
        self.emit("voicepack", **self.info())

    # ------------------------------------------------------------ 操作（玩家明確按下）
    def install(self) -> None:
        if self.running():
            return
        self.phase, self.done, self.total, self.error = "starting", 0, self.pack.spec.archive_size, None
        self.push()

        def job() -> None:
            try:
                self.pack.install(lambda ph, d, t: self._progress.emit(ph, int(d), int(t)))
                self._finished.emit("")
            except PackError as e:
                self._finished.emit(e.code)
            except Exception:  # noqa: BLE001
                self._finished.emit("io")
        self.start(job)

    def cancel(self) -> None:
        if self.running() and self.phase != "removing":
            self.pack.cancel()

    def pause(self) -> None:
        """關掉程式時：停下，保留下載到一半的檔。"""
        if self.running():
            self.pack.pause()

    def remove(self) -> None:
        if self.running():                         # 安裝或移除中：不做事（網頁怎麼按都一樣），不等
            self.push()
            return
        self.phase, self.done, self.total, self.error = "removing", 0, 0, None
        if self.stt is not None and hasattr(self.stt, "retire"):
            self.stt.retire()
        self.on_change()                           # 語音輸入關掉、按鈕消失（不等轉寫的鎖）
        self.push()
        stt = self.stt

        def job() -> None:
            try:
                if stt is not None and hasattr(stt, "unload"):
                    stt.unload(wait=True)           # 先放掉模型（Windows 上開著的檔刪不掉）
                self.pack.remove()
                self._finished.emit("removed")
            except PackError as e:
                self._finished.emit(e.code)
            except Exception:  # noqa: BLE001
                self._finished.emit("remove")
        self.start(job)

    # ------------------------------------------------------------ 背景回報（主執行緒）
    def _on_progress(self, phase: str, done: int, total: int) -> None:
        if phase == "done":                        # 收尾（語音能力重新判斷）在 _on_finished；在那之前不能說裝好了
            return
        changed = phase != self.phase
        self.phase, self.done, self.total = phase, done, total
        if changed or self.clock() - self._last_push >= PUSH_EVERY_S:
            self.push()

    def _on_finished(self, code: str) -> None:
        if code == "removed":
            self.phase, self.done, self.total, self.error = "idle", 0, 0, None
        elif code == "paused":
            self.phase, self.error = "idle", None
        elif code:
            self.phase, self.error = ("cancelled" if code == "cancelled" else "failed"), code
        else:
            self.phase, self.error = "done", None
            if self.stt is not None and hasattr(self.stt, "revive"):
                self.stt.revive()
        self.on_change()
        self.push()
