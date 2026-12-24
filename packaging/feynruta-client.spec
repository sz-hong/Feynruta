# PyInstaller 設定：pyinstaller packaging/feynruta-client.spec
# 產出 dist/Feynruta/（Windows）或 dist/Feynruta.app（macOS）。
# G11（ADR-0002 §11）：語音的執行期（QtMultimedia、QtTextToSpeech、sherpa-onnx、OpenCC）收進來；模型不收（語音套件另外下載）。
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent

VOICE_IMPORTS = ["PySide6.QtMultimedia", "PySide6.QtTextToSpeech", "sherpa_onnx", "sherpa_onnx.lib._sherpa_onnx",
                 "opencc", "opencc.clib.opencc_clib", "client.voice.pack", "client.voice.pack_ctl", "client.voice.sherpa_stt", "client.voice.selftest"]

a = Analysis(
    [str(ROOT / "packaging" / "client_entry.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "client" / "web"), "client/web")]       # 3D 畫面（client/app.py 的 WEB_DIR）
    + collect_data_files("opencc", subdir="clib/share"),       # OpenCC 的 s2twp 設定與詞典（.json、.ocd2）
    binaries=collect_dynamic_libs("sherpa_onnx"),              # onnxruntime 與 sherpa-onnx 原生檔
    hiddenimports=["PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtWebSockets", *VOICE_IMPORTS],
    excludes=["backend", "pytest", "pytestqt", "tkinter", "numpy"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Feynruta",
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Feynruta")
app = BUNDLE(
    coll,
    name="Feynruta.app",
    bundle_identifier="io.github.sz-hong.feynruta",
    info_plist={
        # macOS 沒有這一條就會拒絕或結束程式（ADR-0002 §5.1）；只在玩家第一次在島上按住說話時才會問
        "NSMicrophoneUsageDescription": "按住說話時，Feynruta 會用麥克風把你說的話在這台電腦上轉成文字；聲音不會傳出去，也不會存檔。",
    },
)
