"""PySide6 Client。

QtWebEngine 必須在建立 QApplication 之前載入（否則建立 3D 揭曉視窗時會當掉），
所以在 client 套件一被匯入時就先載入（specs/interfaces.md §4.9）。
"""
import os

if hasattr(os, "geteuid") and os.geteuid() == 0:
    # Chromium 不允許 root 使用沙箱（例如在容器中執行測試）
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")

try:
    from PySide6.QtCore import QCoreApplication, Qt

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    import PySide6.QtWebEngineWidgets  # noqa: F401
except Exception:  # QtWebEngine 不可用時改用 2D
    pass
