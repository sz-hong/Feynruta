"""測試用假裝置（ADR-0002 §6）：CI 不需要麥克風或模型。"""
from __future__ import annotations

from typing import Optional

from client.voice.devices import MicDenied, MicUnavailable, TranscribeFailed


class FakeMic:
    def __init__(self, chunks: Optional[list[bytes]] = None, denied: bool = False, missing: bool = False) -> None:
        self.chunks = list(chunks if chunks is not None else [b"\x01\x02" * 160])
        self.denied, self.missing = denied, missing
        self.revoked = False                              # 收音中撤回權限（PM-18）
        self.opens = self.closes = 0
        self.is_open = False
        self.log: list[str] = []

    def open(self, sample_rate: int = 16000) -> None:
        self.opens += 1
        self.log.append("open")
        if self.denied:
            raise MicDenied("denied")
        if self.missing:
            raise MicUnavailable("missing")
        self.is_open = True

    def read(self) -> bytes:
        if not self.is_open:
            return b""
        self.log.append("read")
        if self.revoked:
            raise MicDenied("revoked")
        return self.chunks.pop(0) if self.chunks else b""

    def close(self) -> None:
        self.closes += 1
        self.log.append("close")
        self.is_open = False


class FakeTranscriber:
    def __init__(self, text: str = "影子在中午最短，因為太陽最高。", available: bool = True, fail: bool = False,
                 log: Optional[list[str]] = None) -> None:
        self.text, self._available, self.fail = text, available, fail
        self.calls: list[bytes] = []
        self.checks = 0
        self.log = log

    def available(self) -> bool:
        self.checks += 1
        return self._available

    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str:
        self.calls.append(bytes(pcm))
        if self.log is not None:
            self.log.append("transcribe")
        if self.fail:
            raise TranscribeFailed("fake failure")
        return self.text


class FakeSpeaker:
    def __init__(self, zh_tw: bool = True) -> None:
        self.zh_tw = zh_tw
        self.said: list[str] = []
        self.stops = 0

    def voices(self, lang: str = "zh-TW") -> list[str]:
        return ["Mei-Jia"] if self.zh_tw and lang in ("zh-TW", "zh_TW") else []

    def say(self, text: str) -> None:
        self.said.append(text)

    def stop(self) -> None:
        self.stops += 1
