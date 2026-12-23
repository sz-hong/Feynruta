"""語音套件的模型檔（ADR-0002 §4 第 4 點）：載入前比對內建的 SHA-256；缺少或不符就不可用。

真正的轉寫引擎與繁簡轉換轉接（ADR-0002 §4）不在這一版：engine_factory 由之後的轉接提供（傳入已驗證的路徑，回傳 transcribe(pcm, lang)）。
available() 只驗檔、不載模型；第一次 transcribe() 才載入，而且載入前再驗一次。"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable, Optional

from client.voice.devices import TranscribeFailed

Engine = Callable[[bytes, str], str]


def verify_model(path, sha256: str) -> bool:
    p = Path(path)
    try:
        if not p.is_file():
            return False
        h = hashlib.sha256()
        with p.open("rb") as f:                         # 只讀
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return False
    return h.hexdigest() == str(sha256).lower()


class PinnedModelTranscriber:
    def __init__(self, path, sha256: str, engine_factory: Callable[[Path], Engine]) -> None:
        self.path, self.sha256, self.engine_factory = Path(path), sha256, engine_factory
        self._ok: Optional[bool] = None
        self._engine: Optional[Engine] = None

    def available(self) -> bool:
        if self._ok is None:
            self._ok = verify_model(self.path, self.sha256)
        return self._ok

    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str:
        if self._engine is None:
            if not verify_model(self.path, self.sha256):
                self._ok = False
                raise TranscribeFailed("model missing or changed")
            self._engine = self.engine_factory(self.path)
        return self._engine(pcm, lang)
