import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import client  # noqa: E402,F401  必須在 QApplication 建立前載入 QtWebEngine
