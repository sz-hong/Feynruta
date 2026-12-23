"""裝置端語音的介面（ADR-0002 §6）。真正的轉寫引擎（whisper.cpp＋OpenCC）不在這一版：預設的 NullTranscriber 一律不可用，
語音按鈕就不出現、其他一切照舊。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


class MicUnavailable(RuntimeError):
    """沒有麥克風或開不起來。"""


class MicDenied(RuntimeError):
    """系統拒絕麥克風權限。"""


class TranscribeFailed(RuntimeError):
    """轉寫失敗或逾時。"""


@runtime_checkable
class MicDevice(Protocol):
    def open(self, sample_rate: int = 16000) -> None: ...   # 失敗丟 MicUnavailable / MicDenied
    def read(self) -> bytes: ...                              # PCM16 單聲道，非阻塞，可回空
    def close(self) -> None: ...                              # 冪等


@runtime_checkable
class Transcriber(Protocol):
    def available(self) -> bool: ...                          # 模型存在且 SHA-256 相符
    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str: ...   # 純記憶體，不寫檔


@runtime_checkable
class Speaker(Protocol):
    def voices(self, lang: str = "zh-TW") -> list[str]: ...
    def say(self, text: str) -> None: ...
    def stop(self) -> None: ...


class NullTranscriber:
    """沒有語音套件：不可用；轉寫一律失敗（不會被呼叫）。"""

    def available(self) -> bool:
        return False

    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str:
        raise TranscribeFailed("no transcriber")


class NullSpeaker:
    def voices(self, lang: str = "zh-TW") -> list[str]:
        return []

    def say(self, text: str) -> None:
        pass

    def stop(self) -> None:
        pass
