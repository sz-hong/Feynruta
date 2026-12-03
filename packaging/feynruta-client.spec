# PyInstaller 設定：pyinstaller packaging/feynruta-client.spec
# 產出 dist/Feynruta/（Windows）或 dist/Feynruta.app（macOS）。
from pathlib import Path

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "packaging" / "client_entry.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "client" / "web"), "client/web")],   # 3D 畫面（client/app.py 的 WEB_DIR）
    hiddenimports=["PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtWebSockets"],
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
)
