"""Client 進入點：python -m client.main [伺服器網址]"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from client.app import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    server = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    window = MainWindow(server)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
