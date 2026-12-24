"""主視窗與語音之間（ADR-0002 §4、§5.2）：總開關、按住說話、預覽、確認送出、朗讀。

- 預設全部關閉；轉寫器不可用（沒有語音套件、SHA-256 不符）時 caps.stt = False，網頁就不顯示按鈕。
- 總開關關著：press() 不開麥克風、不載模型。
- 確認的文字只能填進「講解」的文字欄位（VOICE_TARGETS），經 MainWindow.send 送出：與鍵入同一條路、同樣的檢查與上限。
- 朗讀是獨立的開關，只在有 zh-TW 語音時提供；字幕由網頁永遠顯示。
"""
from __future__ import annotations

import logging
import os
import time
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from client.voice.devices import MicDevice, NullSpeaker, NullTranscriber, Speaker, Transcriber
from client.voice.session import ERROR_TEXT, Runner, VoiceSession

if TYPE_CHECKING:  # pragma: no cover
    from client.app import MainWindow

log = logging.getLogger("feynruta.client.voice")

VOICE_TARGETS = {"EXP_TALK": "text", "EXP_ANSWER": "answer"}   # 只有講解文字可以用說的（操作證據永遠不行，ADR §7）
TICK_MS = 100
NOT_READY_TEXT = "沒有可以送出的語音，請再按住說一次或改用打字。"


class _Done(QObject):
    finished = Signal(object, object)                  # (done callback, result)；在主執行緒呼叫


class _Job(QRunnable):
    def __init__(self, job, done, relay: _Done) -> None:
        super().__init__()
        self.job, self.done, self.relay = job, done, relay

    def run(self) -> None:
        try:
            res: object = self.job()
        except Exception as e:  # noqa: BLE001
            res = e
        self.relay.finished.emit(self.done, res)


class VoiceController(QObject):
    def __init__(self, win: "MainWindow", mic_factory: Optional[Callable[[], MicDevice]] = None,
                 transcriber: Optional[Transcriber] = None, speaker_factory: Optional[Callable[[], Speaker]] = None,
                 clock: Callable[[], float] = time.monotonic, run: Optional[Runner] = None, max_s: float = 30.0) -> None:
        super().__init__(win)
        self.win = win
        self.mic_factory = mic_factory or _default_mic
        self.stt: Transcriber = transcriber or NullTranscriber()
        self.speaker_factory = speaker_factory
        self.clock = clock
        self.max_s = max_s
        self.on = False                                # 語音輸入總開關（預設關）
        self.read_aloud = False                        # 朗讀（預設關，與總開關分開）
        self._caps: Optional[dict] = None
        self._target: tuple = ("", {}, "")
        self._result: dict = {}
        self._speaker: Optional[Speaker] = None
        self._turn: Optional[str] = None               # 網頁目前顯示的題目（換題時舊的語音作廢，PM-17）
        if run is None:
            self._relay = _Done(self)
            self._relay.finished.connect(lambda done, res: done(res))
            run = lambda job, done: QThreadPool.globalInstance().start(_Job(job, done, self._relay))  # noqa: E731
        self.run = run
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self.session = self._new_session()

    # ---------------------------------------------------------------- 能力
    def _new_session(self) -> VoiceSession:
        return VoiceSession(_LazyMic(self.mic_factory), self.stt, self._send_text, self.clock, self.max_s, self.run, self._changed)

    def caps(self) -> dict:
        if self._caps is None:
            try:
                stt = bool(self.stt.available())
            except Exception:  # noqa: BLE001
                stt = False
            self._caps = {"stt": stt, "tts": bool(self.speaker().voices("zh-TW"))}
        return dict(self._caps)

    def pack_changed(self) -> None:
        """語音套件裝好或移除：重新判斷能力；移除時放掉模型、關掉語音輸入。"""
        self._caps = None
        if not self.caps()["stt"]:
            if hasattr(self.stt, "unload"):
                self.stt.unload(wait=False)            # 主執行緒不等轉寫的鎖；移除時由背景再確實放掉
            if self.on:
                self.on = False
                self.cancel("user")
        self.push()

    def speaker(self) -> Speaker:
        if self._speaker is None:
            try:
                self._speaker = self.speaker_factory() if self.speaker_factory else NullSpeaker()
            except Exception:  # noqa: BLE001
                self._speaker = NullSpeaker()
        return self._speaker

    # ---------------------------------------------------------------- 給網頁
    def push(self) -> None:
        s = self.session
        self.win.bridge.emit_event("voice", caps=self.caps(), on=self.on, read_aloud=self.read_aloud, state=s.state,
                                   text=s.text if s.state == "preview" else "", error=s.error,
                                   error_text=ERROR_TEXT.get(s.error or "", ""))

    def _changed(self, s: VoiceSession) -> None:
        if s.state == "listening" and self._speaker is not None:
            self._speaker.stop()                       # PM-18：收音時暫停朗讀
        if s.state in ("listening", "transcribing"):   # 轉寫中也要 tick：逾時（PM-17）
            self._timer.start()
        else:
            self._timer.stop()
        self.push()

    # ---------------------------------------------------------------- 操作
    def enable(self, on: bool) -> None:
        self.on = bool(on) and self.caps()["stt"]
        if not self.on:
            self.cancel("user")
        self.push()

    def press(self) -> None:
        if not self.on or not self.caps()["stt"] or self.win.screen != "explore":
            return
        self.session.press()

    def release(self) -> None:
        self.session.release()

    def tick(self) -> None:
        self.session.tick()

    def buffered(self) -> int:
        return self.session.buffered()

    def cancel(self, reason: str = "user") -> None:
        self.session.cancel(reason)

    def set_turn(self, key: str) -> None:
        """網頁每次畫出語音列時告知目前的題目；換題時進行中的收音、轉寫或預覽作廢，舊結果不進新回合（PM-17）。"""
        key = str(key or "")[:200]
        if self._turn is not None and key != self._turn:
            self.cancel("question")
        self._turn = key

    def on_renderer_lost(self) -> None:
        self.cancel("renderer")

    def confirm(self, action: str, payload: dict) -> Optional[str]:
        """網頁按「送出」：payload 與鍵入時要送的一樣（文字放在講解欄位）。只在預覽狀態送一次。"""
        field = VOICE_TARGETS.get(action)
        if field is None or not isinstance(payload, dict) or self.session.state != "preview":
            return NOT_READY_TEXT
        self.session.edit(payload.get(field) if isinstance(payload.get(field), str) else "")
        self._target, self._result = (action, payload, field), {}
        ok = self.session.confirm()
        return None if ok else (self._result.get("problem") or NOT_READY_TEXT)

    def _send_text(self, text: str) -> Optional[str]:
        action, payload, field = self._target
        problem = self.win.send(action, self.mark_voice(action, {**payload, field: text}))
        self._result["problem"] = problem
        return problem

    @staticmethod
    def mark_voice(action: str, payload: dict) -> dict:
        """input_mode 的掛鉤（ADR §4 第 5 點、§7）：G01／G03 定義欄位後，在這裡加上 payload["input_mode"] = "voice"。
        protocol「鍵入講解的輸入方式（G11 預留）」：只在講解文字上標 voice；不影響判定。"""
        field = VOICE_TARGETS.get(action)
        if field is None or not isinstance(payload.get(field), str):
            return payload
        return {**payload, "input_mode": "voice"}

    # ---------------------------------------------------------------- 朗讀
    def set_read_aloud(self, on: bool) -> None:
        self.read_aloud = bool(on) and self.caps()["tts"]
        if not self.read_aloud and self._speaker is not None:
            self._speaker.stop()
        self.push()

    def say(self, text: str) -> None:
        if self.session.state == "listening":          # PM-18：收音中不念
            return
        if self.read_aloud and isinstance(text, str) and text.strip():
            self.speaker().say(text[:300])

    def shutdown(self) -> None:
        self.cancel("exit")
        self._timer.stop()
        if self._speaker is not None:
            self._speaker.stop()


class _LazyMic:
    """第一次 open() 才建立真正的裝置（總開關關著時連 QAudioSource 都不建）。"""

    def __init__(self, factory: Callable[[], MicDevice]) -> None:
        self.factory = factory
        self.dev: Optional[MicDevice] = None

    def open(self, sample_rate: int = 16000) -> None:
        if self.dev is None:
            self.dev = self.factory()
        self.dev.open(sample_rate)

    def read(self) -> bytes:
        return self.dev.read() if self.dev is not None else b""

    def close(self) -> None:
        if self.dev is not None:
            self.dev.close()


def _default_mic() -> MicDevice:
    from client.voice.qt_devices import QtMic
    return QtMic()


def voice_setting_on() -> bool:
    return os.environ.get("FEYNRUTA_VOICE", "").strip().lower() in ("1", "true", "yes", "on")


def default_voice_pack():
    """FEYNRUTA_VOICE 開著才有語音套件與轉寫器（PM-15）；建立時不讀模型、不連網、不碰麥克風。
    回傳 (VoicePack, SherpaWhisperTranscriber) 或 (None, None)。"""
    if not voice_setting_on():
        return None, None
    from client.voice.pack import VoicePack
    from client.voice.sherpa_stt import SherpaWhisperTranscriber
    pack = VoicePack()
    return pack, SherpaWhisperTranscriber(pack.folder)


def default_speaker_factory() -> Optional[Callable[[], Speaker]]:
    """FEYNRUTA_VOICE（Client 設定，預設關）：實機驗證（PM-16、PM-17）前，語音功能不對一般玩家出現，也不碰系統語音。"""
    if not voice_setting_on():
        return None
    from client.voice.qt_devices import QtSpeaker
    return QtSpeaker
