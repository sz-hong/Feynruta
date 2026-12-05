"""PySide6 Client。

QtWebEngine 必須在建立 QApplication 之前載入（否則建立 3D 揭曉視窗時會當掉），
所以在 client 套件一被匯入時就先載入（specs/interfaces.md §4.9）。
"""
import os

# 有 GPU 時用 GPU 畫 3D：忽略 Chromium 的顯示卡黑名單、用 GPU 點陣化、雙顯卡的筆電選獨立顯卡。
# 沒有 GPU 時 Chromium 會自己退回軟體繪圖（js/gfx.js 偵測到後改用低畫質）。
# FEYNRUTA_GPU=0 可以關掉；QTWEBENGINE_CHROMIUM_FLAGS 已有 --disable-gpu 時也不加。
GPU_FLAGS = ["--ignore-gpu-blocklist", "--enable-gpu-rasterization", "--enable-zero-copy", "--force_high_performance_gpu"]


def chromium_flags(current: str, root: bool, gpu: bool) -> str:
    flags = current.split()
    if root and "--no-sandbox" not in flags:
        flags.append("--no-sandbox")          # Chromium 不允許 root 使用沙箱（例如在容器中執行測試）
    if gpu and "--disable-gpu" not in flags:
        flags += [f for f in GPU_FLAGS if f not in flags]
    return " ".join(flags)


os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = chromium_flags(
    os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""),
    root=hasattr(os, "geteuid") and os.geteuid() == 0,
    gpu=os.environ.get("FEYNRUTA_GPU", "1") != "0",
)

if os.name == "nt":
    # Windows 上 Qt 6 預設用 Direct3D 11 合成視窗，3D 畫面上的 HTML 面板（地圖、左側欄）會閃爍；
    # 改用 OpenGL 就不會。要換回來可以在啟動前自己設定 QSG_RHI_BACKEND（例如 d3d11）。
    os.environ.setdefault("QSG_RHI_BACKEND", "opengl")

try:
    from PySide6.QtCore import QCoreApplication, Qt

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    import PySide6.QtWebEngineWidgets  # noqa: F401
except Exception:  # QtWebEngine 不可用時改用 2D
    pass
