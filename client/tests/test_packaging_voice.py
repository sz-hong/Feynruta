"""G11 打包（ADR-0002 §11、PM-16）：語音執行期收進打包、模型不收、macOS 麥克風說明（zh-TW）、可在 CI 跑的自我檢查。"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "packaging" / "feynruta-client.spec"


def spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


def test_spec_collects_the_voice_runtime_but_not_the_model():
    s = spec_text()
    for name in ("PySide6.QtMultimedia", "PySide6.QtTextToSpeech", "sherpa_onnx", "opencc"):
        assert f'"{name}"' in s, name
    assert 'collect_dynamic_libs("sherpa_onnx")' in s                  # onnxruntime 等原生檔
    assert 'collect_data_files("opencc"' in s                          # s2twp 設定與詞典
    assert ".onnx" not in s and "tokens" not in s and "voice_pack" not in s.lower()   # 模型不打包
    assert '"numpy"' in s.split("excludes=")[1].split("]")[0]           # 規格排除 numpy


def test_macos_bundle_has_a_zh_tw_microphone_usage_description():
    tree = ast.parse(spec_text())
    plist = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "BUNDLE":
            for kw in node.keywords:
                if kw.arg == "info_plist":
                    plist = ast.literal_eval(kw.value)
    assert plist and "NSMicrophoneUsageDescription" in plist
    text = plist["NSMicrophoneUsageDescription"]
    assert "麥克風" in text and "不會傳出去" in text and all("\u4e00" <= c <= "\u9fff" or not c.isalpha() for c in text.replace("Feynruta", ""))


def test_packaged_entry_self_test_loads_the_voice_runtime_without_mic_model_or_network(tmp_path):
    out = tmp_path / "selftest.json"
    tmp = tmp_path.parent / (tmp_path.name + "-tmp")
    tmp.mkdir()
    env = {**os.environ, "PYTHONPATH": str(REPO), "QT_QPA_PLATFORM": "offscreen", "FEYNRUTA_SELFTEST_OUT": str(out),
           "HTTPS_PROXY": "http://127.0.0.1:9", "HOME": str(tmp_path), "TMPDIR": str(tmp)}   # 連網就會失敗；家目錄是空的
    p = subprocess.run([sys.executable, str(REPO / "packaging" / "client_entry.py"), "--voice-selftest"],
                       capture_output=True, text=True, timeout=120, env=env, cwd=tmp_path)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert p.returncode == 0, data
    assert set(data) >= {"PySide6.QtMultimedia", "PySide6.QtTextToSpeech", "sherpa_onnx", "opencc", "s2twp", "whisper_api"}
    assert sorted(x.name for x in tmp_path.iterdir()) == ["selftest.json"]        # 沒寫出其他東西（沒建語音資料夾）
    assert data["opencc_path"] == "ok" and data["sherpa_path"] == "ok"            # 中文與空白路徑（G11 審查 5）
    assert list(tmp.iterdir()) == []                                              # 暫存的檢查資料夾用完就刪


def test_client_requirements_pin_the_voice_runtime_and_the_server_does_not_need_it():
    client = (REPO / "requirements-client.txt").read_text(encoding="utf-8")
    server = (REPO / "requirements-server.txt").read_text(encoding="utf-8")
    assert "sherpa-onnx==2.0.4" in client and "sherpa-onnx-core==2.0.4" in client and "opencc==1.4.2" in client
    assert "-r requirements-client.txt" in (REPO / "requirements.txt").read_text(encoding="utf-8")
    assert "sherpa" not in server.lower() and "opencc" not in server.lower()
    p = subprocess.run([sys.executable, "-c", "import sys, backend.main; print([m for m in sys.modules "
                        "if m.startswith(('sherpa_onnx', 'opencc', 'client.voice', 'PySide6'))])"],
                       capture_output=True, text=True, timeout=120, cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)})
    assert p.returncode == 0 and p.stdout.strip() == "[]", p.stderr[-500:]       # Server 不載入語音或 Qt
