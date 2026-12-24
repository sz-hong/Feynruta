"""Qt 的麥克風與朗讀（ADR-0002 §4 第 1、2 點）。麥克風：QAudioSource 收 16 kHz 單聲道 PCM16 到記憶體；
朗讀：QTextToSpeech 用作業系統內建語音。沒有裝置、權限被拒、模組不存在時丟 MicUnavailable／MicDenied 或回空的語音清單。
真機行為（Windows／macOS 權限畫面、延遲）〔未驗證〕，見 ADR §10。"""
from __future__ import annotations

from typing import Optional

from client.voice.devices import MicDenied, MicUnavailable


class _QtPerms:
    """Qt 的麥克風權限（QCoreApplication.checkPermission／requestPermission）。狀態用字串：granted／denied／undetermined／None（不知道）。"""

    def __init__(self) -> None:
        self._ctx = None                                  # requestPermission 的 context：刪掉它，之後的回覆就不會進來

    def check(self) -> Optional[str]:
        try:
            from PySide6.QtCore import QCoreApplication, QMicrophonePermission, Qt
        except ImportError:
            return None
        app = QCoreApplication.instance()
        if app is None:
            return None
        try:
            status = app.checkPermission(QMicrophonePermission())
        except Exception:  # noqa: BLE001 - 舊版 Qt 沒有權限 API
            return None
        return {Qt.PermissionStatus.Granted: "granted", Qt.PermissionStatus.Denied: "denied",
                Qt.PermissionStatus.Undetermined: "undetermined"}.get(status)

    def request(self, cb) -> None:
        from PySide6.QtCore import QCoreApplication, QMicrophonePermission, QObject, Qt
        app = QCoreApplication.instance()
        if app is None:
            cb("denied")
            return
        self._ctx = QObject()
        app.requestPermission(QMicrophonePermission(), self._ctx,
                              lambda perm: cb("granted" if perm.status() == Qt.PermissionStatus.Granted else "denied"))

    def forget(self) -> None:
        if self._ctx is not None:
            self._ctx.deleteLater()
            self._ctx = None


class _QtSource:
    """QAudioSource 收 16 kHz 單聲道 PCM16 到記憶體（QIODevice），不錄檔。"""

    def __init__(self) -> None:
        self._src = None

    def check(self, sample_rate: int) -> None:
        try:
            from PySide6.QtMultimedia import QAudioFormat, QMediaDevices
        except ImportError as e:
            raise MicUnavailable("QtMultimedia missing") from e
        dev = QMediaDevices.defaultAudioInput()
        if dev.isNull():
            raise MicUnavailable("no input device")
        if not dev.isFormatSupported(self._fmt(sample_rate)):
            raise MicUnavailable("format not supported")

    @staticmethod
    def _fmt(sample_rate: int):
        from PySide6.QtMultimedia import QAudioFormat
        fmt = QAudioFormat()
        fmt.setSampleRate(sample_rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return fmt

    def start(self, sample_rate: int):
        from PySide6.QtMultimedia import QAudioSource, QMediaDevices
        self._src = QAudioSource(QMediaDevices.defaultAudioInput(), self._fmt(sample_rate))
        io = self._src.start()
        if io is None:
            self.stop()
        return io

    def failed(self) -> bool:
        try:
            from PySide6.QtMultimedia import QAudio
        except ImportError:
            return False
        return self._src is not None and self._src.error() != QAudio.Error.NoError

    def stop(self) -> None:
        if self._src is not None:
            self._src.stop()
            self._src.deleteLater()
        self._src = None


class QtMic:
    """perms、source 可以換成假的（測試）；預設用 Qt。"""

    def __init__(self, perms=None, source=None) -> None:
        self._perms = perms if perms is not None else _QtPerms()
        self._source = source if source is not None else _QtSource()
        self._io = None
        self._ask = 0                                     # 第幾次要求權限；close() 或下一次 open() 之後，舊的回覆一律不理
        self._waiting = False
        self._refused = False
        self._broken = False                               # 准了卻開不起來：下一次 read() 報 MicUnavailable

    def open(self, sample_rate: int = 16000) -> None:
        """權限「未決定」（macOS 第一次使用）：送出要求就回來（不擋視窗），准了才開始收音；
        在那之前 read() 回空。放開、取消、離開（都是 close()）之後才到的「准」不開麥克風。"""
        self._drop_request()
        check = getattr(self._source, "check", None)
        if check is not None:
            check(sample_rate)                            # 沒有裝置或格式不支援：MicUnavailable（先於權限）
        status = self._perms.check()
        if status == "denied":
            raise MicDenied("microphone permission denied")
        if status == "undetermined":
            self._ask += 1
            ask = self._ask
            self._waiting = True
            self._perms.request(lambda answer: self._answered(ask, answer, sample_rate))
            return
        self._start(sample_rate)

    def _answered(self, ask: int, answer: str, sample_rate: int) -> None:
        if ask != self._ask or not self._waiting:        # 已經放開、取消、離開，或是更早那次的回覆
            return
        self._waiting = False
        if answer != "granted":
            self._refused = True                          # 下一次 read() 丟 MicDenied → 改用打字
            return
        try:
            self._start(sample_rate)
        except MicUnavailable:
            self._broken = True                           # 審查第 8 項：下一次 read() 丟 MicUnavailable → 照常改用打字

    def _drop_request(self) -> None:
        self._ask += 1
        self._waiting = self._refused = self._broken = False
        forget = getattr(self._perms, "forget", None)
        if forget is not None:
            forget()

    def _start(self, sample_rate: int) -> None:
        self._io = self._source.start(sample_rate)
        if self._io is None:
            self.close()
            raise MicUnavailable("could not start")

    def read(self) -> bytes:
        if self._refused:
            self._refused = False
            raise MicDenied("microphone permission denied")
        if self._broken:
            self._broken = False
            raise MicUnavailable("could not start after permission was granted")
        if self._io is None:
            return b""
        if self._perms.check() == "denied":               # PM-18：收音中撤回權限
            raise MicDenied("microphone permission withdrawn")
        failed = getattr(self._source, "failed", None)
        if failed is not None and failed():               # 拔掉裝置
            raise MicUnavailable("input stopped")
        data = self._io.readAll()
        return bytes(data.data()) if hasattr(data, "data") else bytes(data)

    def close(self) -> None:
        self._drop_request()
        if self._io is not None:
            self._source.stop()
        self._io = None


class QtSpeaker:
    def __init__(self) -> None:
        self._tts = None
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
            self._tts = QTextToSpeech()
        except Exception:  # noqa: BLE001
            self._tts = None

    def voices(self, lang: str = "zh-TW") -> list[str]:
        if self._tts is None:
            return []
        out: list[str] = []
        for loc in self._tts.availableLocales():
            if loc.name() in ("zh_TW", "zh-TW"):
                self._tts.setLocale(loc)
                out += [v.name() for v in self._tts.availableVoices()]
        return out

    def say(self, text: str) -> None:
        if self._tts is not None and self.voices():
            self._tts.say(text)

    def stop(self) -> None:
        if self._tts is not None:
            self._tts.stop()


def default_speaker() -> Optional[QtSpeaker]:
    return QtSpeaker()
