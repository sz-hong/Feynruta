"""Qt 的麥克風與朗讀（ADR-0002 §4 第 1、2 點）。麥克風：QAudioSource 收 16 kHz 單聲道 PCM16 到記憶體；
朗讀：QTextToSpeech 用作業系統內建語音。沒有裝置、權限被拒、模組不存在時丟 MicUnavailable／MicDenied 或回空的語音清單。
真機行為（Windows／macOS 權限畫面、延遲）〔未驗證〕，見 ADR §10。"""
from __future__ import annotations

from typing import Optional

from client.voice.devices import MicDenied, MicUnavailable


class QtMic:
    def __init__(self) -> None:
        self._src = None
        self._io = None

    def open(self, sample_rate: int = 16000) -> None:
        try:
            from PySide6.QtCore import QCoreApplication, QMicrophonePermission, Qt
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        except ImportError as e:
            raise MicUnavailable("QtMultimedia missing") from e
        app = QCoreApplication.instance()
        if app is not None:
            try:
                status = app.checkPermission(QMicrophonePermission())
            except Exception:  # noqa: BLE001 - 舊版 Qt 沒有權限 API
                status = None
            if status == Qt.PermissionStatus.Denied:
                raise MicDenied("microphone permission denied")
        dev = QMediaDevices.defaultAudioInput()
        if dev.isNull():
            raise MicUnavailable("no input device")
        fmt = QAudioFormat()
        fmt.setSampleRate(sample_rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            raise MicUnavailable("format not supported")
        self._src = QAudioSource(dev, fmt)
        self._io = self._src.start()                    # 收到記憶體（QIODevice），不錄檔
        if self._io is None:
            self.close()
            raise MicUnavailable("could not start")

    def read(self) -> bytes:
        if self._io is None:
            return b""
        try:                                              # PM-18：收音中撤回權限或拔掉裝置
            from PySide6.QtCore import QCoreApplication, QMicrophonePermission, Qt
            from PySide6.QtMultimedia import QAudio
            app = QCoreApplication.instance()
            if app is not None and app.checkPermission(QMicrophonePermission()) == Qt.PermissionStatus.Denied:
                raise MicDenied("microphone permission withdrawn")
            if self._src is not None and self._src.error() != QAudio.Error.NoError:
                raise MicUnavailable("input stopped")
        except ImportError:
            pass
        return bytes(self._io.readAll().data())

    def close(self) -> None:
        if self._src is not None:
            self._src.stop()
            self._src.deleteLater()
        self._src = None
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
