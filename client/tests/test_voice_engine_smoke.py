"""G11 真引擎的冒煙測試（不量準確率、不量延遲：PM-17 需要真人錄音與實機）。

只有設定 FEYNRUTA_VOICE_SMOKE_DIR（指向官方 sherpa-onnx-whisper-base 解開的資料夾，含 test_wavs）才跑；
用官方附的 test_wavs（LibriSpeech，CC BY 4.0，英文），確認：雜湊通過才載入、整條路（PCM16 → sherpa-onnx → OpenCC）可用、
不需要 numpy、不寫檔。CI 與一般測試會略過。"""
from __future__ import annotations

import os
import sys
import wave
from pathlib import Path

import pytest

SMOKE = os.environ.get("FEYNRUTA_VOICE_SMOKE_DIR", "")
pytestmark = pytest.mark.skipif(not SMOKE, reason="需要 FEYNRUTA_VOICE_SMOKE_DIR（官方模型資料夾）")


def pcm(name: str) -> bytes:
    with wave.open(str(Path(SMOKE) / "test_wavs" / name), "rb") as w:
        assert w.getframerate() == 16000 and w.getsampwidth() == 2 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


NO_NUMPY = """
import importlib.abc, sys, wave, os
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "numpy" or name.startswith("numpy."):
            raise ImportError("numpy is excluded")
sys.meta_path.insert(0, Block())
from pathlib import Path
from client.voice import sherpa_stt
d = Path(sys.argv[1])
t = sherpa_stt.SherpaWhisperTranscriber(lambda: d, engine_factory=lambda f: sherpa_stt._sherpa_engine(f, "en"))
assert t.available() and t.loads == 0
with wave.open(str(d / "test_wavs" / "0.wav"), "rb") as w:
    pcm = w.readframes(w.getnframes())
print(t.loads, t.transcribe(pcm))
"""


def test_real_engine_transcribes_the_official_test_wav_without_numpy_and_without_writing(tmp_path):
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    p = subprocess.run([sys.executable, "-c", NO_NUMPY, SMOKE], capture_output=True, text=True, timeout=300, cwd=tmp_path,
                       env={**os.environ, "PYTHONPATH": str(repo)})
    assert p.returncode == 0, p.stderr[-1500:]
    loads, _, text = p.stdout.strip().partition(" ")
    words = set(text.upper().replace(",", " ").replace(".", " ").split())
    assert loads == "0" and {"YELLOW", "LAMPS", "NIGHTFALL"} & words, text   # 冒煙：聽得出關鍵字（不是準確率）
    assert list(tmp_path.iterdir()) == []                                    # 不寫任何檔


def test_real_engine_in_zh_mode_returns_plain_traditional_text(monkeypatch):
    from client.voice.sherpa_stt import SherpaWhisperTranscriber
    t = SherpaWhisperTranscriber(lambda: Path(SMOKE))
    text = t.transcribe(pcm("0.wav"))                                  # 英文音檔、中文模式：只確認回傳純文字，不判斷內容
    assert isinstance(text, str) and "<" not in text


def test_real_engine_loads_from_a_non_ascii_path_with_spaces(tmp_path):
    """G11 審查 5：Windows 的使用者資料夾常有中文；這裡在 Linux 上確認真模型從中文＋空白路徑載入（Windows 由 CD 的自我檢查看路徑）。"""
    import shutil

    from client.voice import sherpa_stt
    from client.voice.pack import WHISPER_BASE
    d = tmp_path / "王小明 的資料" / "語音 套件"
    d.mkdir(parents=True)
    for f in WHISPER_BASE.files:
        shutil.copyfile(Path(SMOKE) / f.name, d / f.name)
    t = sherpa_stt.SherpaWhisperTranscriber(lambda: d, engine_factory=lambda f: sherpa_stt._sherpa_engine(f, "en"))
    text = t.transcribe(pcm("0.wav"))
    assert t.loads == 1 and {"YELLOW", "LAMPS", "NIGHTFALL"} & set(text.upper().replace(",", " ").replace(".", " ").split()), text
