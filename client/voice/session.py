"""按住說話的一次語音輸入（ADR-0002 §5.2、§6）：idle → listening → transcribing → preview → (sent | cancelled)。

- 麥克風只在 listening 開著；放開、取消、失焦、離開、斷線、結束、30 秒硬上限都會關（close 在轉寫之前）。
- 音訊只在記憶體的 bytearray；結束時清零再丟棄，從不寫檔。
- 轉寫結果當純文字（只去掉控制字元）；本人可修改、取消；confirm() 只在 preview 送一次。
- 日誌只記類別與毫秒數，不記音訊或文字。
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Optional

from client.voice.devices import MicDenied, MicDevice, MicUnavailable, Transcriber

log = logging.getLogger("feynruta.client.voice")

SAMPLE_RATE = 16000
BYTES_PER_SEC = SAMPLE_RATE * 2                      # PCM16 單聲道
PREVIEW_MAX = 400                                    # 預覽的長度上限（送出時另照鍵入的上限檢查）
ERROR_TEXT = {
    "denied": "沒有麥克風權限，請改用打字。",
    "missing": "找不到麥克風，請改用打字。",
    "unclear": "沒聽清楚，請改用打字或再試一次。",
}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")

Runner = Callable[[Callable[[], str], Callable[[object], None]], None]


def plain(text: object) -> str:
    """轉寫或修改後的文字：只留可見字元與一般空白，頭尾去空白。不轉 HTML、不解析任何標記。"""
    s = _CONTROL.sub("", str(text or ""))
    return re.sub(r"[ \t\r\n]+", " ", s).strip()[:PREVIEW_MAX]


def run_inline(job: Callable[[], str], done: Callable[[object], None]) -> None:
    try:
        res: object = job()
    except Exception as e:  # noqa: BLE001 - 轉寫失敗一律當「沒聽清楚」
        res = e
    done(res)


class VoiceSession:
    def __init__(self, mic: MicDevice, stt: Transcriber, send: Callable[[str], Optional[str]],
                 clock: Callable[[], float], max_s: float = 30.0, run: Optional[Runner] = None,
                 on_change: Optional[Callable[["VoiceSession"], None]] = None) -> None:
        self.mic, self.stt, self.send, self.clock, self.max_s = mic, stt, send, clock, max_s
        self.run = run or run_inline
        self.on_change = on_change
        self.state = "idle"
        self.text = ""
        self.error: Optional[str] = None
        self._buf = bytearray()
        self._mic_open = False
        self._started = 0.0
        self._gen = 0

    # ---------------------------------------------------------------- 狀態
    def _set(self, state: str, error: Optional[str] = None) -> None:
        self.state, self.error = state, error
        if self.on_change:
            self.on_change(self)

    def _ms(self) -> int:
        return int(max(0.0, self.clock() - self._started) * 1000)

    def buffered(self) -> int:
        return len(self._buf)

    def _wipe(self) -> None:
        self._buf[:] = bytes(len(self._buf))             # 先清零再丟棄
        self._buf.clear()

    def _close_mic(self) -> None:
        if self._mic_open:
            self._mic_open = False
            self.mic.close()

    def _drain(self) -> None:
        cap = int(self.max_s * BYTES_PER_SEC)
        while self._mic_open:
            chunk = self.mic.read()
            if not chunk:
                return
            room = cap - len(self._buf)
            if room > 0:
                self._buf += chunk[:room]
            if len(self._buf) >= cap:
                return

    # ---------------------------------------------------------------- 操作
    def press(self) -> None:
        if self.state in ("listening", "transcribing"):
            return
        self.text = ""
        self._gen += 1
        try:
            self.mic.open(SAMPLE_RATE)
        except MicDenied:
            log.info("voice_error code=denied")
            self._set("idle", "denied")
            return
        except (MicUnavailable, OSError, RuntimeError):
            log.info("voice_error code=missing")
            self._set("idle", "missing")
            return
        self._mic_open = True
        self._wipe()
        self._started = self.clock()
        log.info("voice_started")
        self._set("listening")

    def tick(self) -> None:
        if self.state != "listening":
            return
        self._drain()
        if self.clock() - self._started >= self.max_s:
            log.info("voice_capped ms=%d", self._ms())
            self.release()

    def release(self) -> None:
        if self.state != "listening":
            return
        self._drain()
        self._close_mic()                                 # 放開即停止收音：關在轉寫之前（T8）
        pcm = bytes(self._buf)
        self._wipe()
        self._gen += 1
        gen = self._gen
        self._set("transcribing")
        self.run(lambda: self.stt.transcribe(pcm, "zh-TW"), lambda res: self._done(gen, res))

    def _done(self, gen: int, res: object) -> None:
        if gen != self._gen or self.state != "transcribing":
            return                                        # 已取消、已離開：結果丟棄
        text = "" if isinstance(res, BaseException) else plain(res)
        if not text:
            log.info("voice_error code=unclear ms=%d", self._ms())
            self._set("idle", "unclear")
            return
        self.text = text
        log.info("voice_preview ms=%d", self._ms())
        self._set("preview")

    def edit(self, text: str) -> None:
        if self.state == "preview":
            self.text = plain(text)

    def confirm(self) -> bool:
        if self.state != "preview" or not self.text:
            return False
        problem = self.send(self.text)
        if problem:
            self._set("preview", "invalid")
            return False
        self.text = ""
        log.info("voice_confirmed ms=%d", self._ms())
        self._set("sent")
        return True

    def cancel(self, reason: str = "user") -> None:
        if self.state == "listening":
            self._close_mic()
            self._wipe()
        elif self.state == "transcribing":
            pass
        elif self.state == "preview":
            if reason == "blur":                          # 失焦：預覽保留、不送出（ADR §5.2）
                return
            self.text = ""
        else:
            self._close_mic()
            self._wipe()
            return
        self._gen += 1
        log.info("voice_cancelled reason=%s ms=%d", reason, self._ms())
        self._set("cancelled")
