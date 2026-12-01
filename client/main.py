"""Client 進入點：python -m client.main [伺服器網址]"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from client.app import WEBENGINE, MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    if not WEBENGINE:
        QMessageBox.critical(None, "拱心群島", "此電腦無法執行 3D 遊戲畫面：找不到 QtWebEngine。\n"
                                             "請安裝完整的 PySide6（pip install PySide6）後再試。")
        return 1
    server = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    window = MainWindow(server)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
