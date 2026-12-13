"""Client 進入點：python -m client.main [伺服器網址]

Server 網址的優先順序：命令列參數 → 環境變數 FEYNRUTA_SERVER → 正式版 Server（DEFAULT_SERVER）。
"""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from client.app import WEBENGINE, MainWindow
from client.net.rest import DEFAULT_SERVER


def main() -> int:
    app = QApplication(sys.argv)
    if not WEBENGINE:
        QMessageBox.critical(None, "拱心群島", "此電腦無法執行 3D 遊戲畫面：找不到 QtWebEngine。\n"
                                             "請安裝完整的 PySide6（pip install PySide6）後再試。")
        return 1
    server = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("FEYNRUTA_SERVER") or DEFAULT_SERVER
    window = MainWindow(server)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
