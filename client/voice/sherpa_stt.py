"""裝置端轉寫（ADR-0002 §4 第 1 點，§11 改為 sherpa-onnx）：多語 Whisper base，language="zh"，再經 OpenCC s2twp。

- 純記憶體：PCM16 → float 清單交給 sherpa-onnx；不寫檔、不記音訊或文字。
- 模型只在第一次 transcribe() 時載入（VoiceSession 在背景執行緒呼叫），載入前三個檔的 SHA-256 都要相符；不符就永遠不可用。
- available() 只做快速檢查（三個檔在、大小對），不讀內容、不載模型；安裝時已驗過整包與每個檔。
- 不需要 numpy（規格排除）：sherpa-onnx 的 accept_waveform 接受一般的 float 序列。
"""
from __future__ import annotations

import array
import gc
import logging
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from client.voice.devices import TranscribeFailed
from client.voice.pack import WHISPER_BASE, PackSpec, files_present, sha256_file

log = logging.getLogger("feynruta.client.voice")

SAMPLE_RATE = 16000
NUM_THREADS = 2                     # 學校筆電 4 核：留給畫面與遊戲


def pcm16_to_floats(pcm: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        a.byteswap()
    return array.array("f", (x / 32768.0 for x in a))


def _sherpa_engine(folder: Path, language: str = "zh") -> Callable[[array.array], str]:
    import sherpa_onnx                                  # 只在真的要轉寫時才匯入（打包時一定收進去）

    rec = sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=str(folder / "base-encoder.int8.onnx"), decoder=str(folder / "base-decoder.int8.onnx"),
        tokens=str(folder / "base-tokens.txt"), language=language, task="transcribe", num_threads=NUM_THREADS)

    def run(samples: array.array) -> str:
        s = rec.create_stream()
        s.accept_waveform(SAMPLE_RATE, samples)
        rec.decode_stream(s)
        return s.result.text or ""
    return run


def _opencc() -> Callable[[str], str]:
    import opencc
    cc = opencc.OpenCC("s2twp")
    return cc.convert


class SherpaWhisperTranscriber:
    """Transcriber（ADR-0002 §6）。folder() 每次問語音套件目前的位置（安裝、移除後立即生效）。"""

    def __init__(self, folder: Callable[[], Optional[Path]], spec: PackSpec = WHISPER_BASE,
                 engine_factory: Callable[[Path], Callable] = _sherpa_engine,
                 convert_factory: Callable[[], Callable[[str], str]] = _opencc) -> None:
        self.folder, self.spec = folder, spec
        self.engine_factory, self.convert_factory = engine_factory, convert_factory
        self._engine = None
        self._loaded_from: Optional[Path] = None
        self._convert = None
        self._bad: set = set()                          # SHA-256 不符的資料夾：之後一律不可用
        self._lock = threading.Lock()
        self._retired = False                           # 正在移除：不再使用（不需要拿鎖）
        self._drop_pending = False
        self.loads = 0

    def available(self) -> bool:
        if self._retired:
            return False
        f = self.folder()
        return f is not None and f not in self._bad and files_present(f, self.spec)

    def retire(self) -> None:
        """移除開始：立刻停用（主執行緒，不等鎖）；模型由背景的 unload(wait=True) 放掉。"""
        self._retired = True

    def revive(self) -> None:
        """重新裝好：可以再用（模型仍然要到第一次轉寫才載入）。"""
        self._retired = False

    def _load(self) -> None:
        if self._retired:
            raise TranscribeFailed("voice pack removed")
        f = self.folder()
        if f is None or f in self._bad or not files_present(f, self.spec):
            raise TranscribeFailed("voice pack missing")
        if self._engine is not None and self._loaded_from == f:
            return
        for pf in self.spec.files:                      # 載入前：三個檔都要符合釘住的 SHA-256
            try:
                ok = sha256_file(f / pf.name) == pf.sha256
            except OSError:
                ok = False
            if not ok:
                self._bad.add(f)
                log.info("voice_error code=model_hash")
                raise TranscribeFailed("voice pack changed")
        self._engine = self.engine_factory(f)
        self._loaded_from = f
        self._convert = self.convert_factory()
        self.loads += 1
        log.info("voice_model_loaded")

    def transcribe(self, pcm: bytes, lang: str = "zh-TW") -> str:
        with self._lock:
            try:
                self._load()
                try:
                    text = self._engine(pcm16_to_floats(pcm))
                except Exception as e:  # noqa: BLE001
                    raise TranscribeFailed(type(e).__name__) from e
                return self._convert(text.strip()) if text else ""
            finally:
                if self._drop_pending:
                    self._drop()

    def _drop(self) -> None:
        self._engine, self._loaded_from, self._convert = None, None, None
        self._drop_pending = False
        gc.collect()                                    # 讓原生的模型馬上釋放（Windows 上檔案才刪得掉）

    def unload(self, wait: bool = True) -> bool:
        """放掉模型。wait=False（主執行緒）：拿不到鎖就交給正在跑的轉寫結束時放掉，不等。回傳是否已放掉。"""
        if wait:
            with self._lock:
                self._drop()
            return True
        if self._lock.acquire(blocking=False):
            try:
                self._drop()
            finally:
                self._lock.release()
            return True
        self._drop_pending = True
        return False
