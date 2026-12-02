import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import client  # noqa: E402,F401  必須在 QApplication 建立前載入 QtWebEngine


import sys  # noqa: E402

import pytest  # noqa: E402

_EXIT = {"status": 0}


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    _EXIT["status"] = int(exitstatus)


def pytest_unconfigure(config):
    """測試與報告都完成後直接結束行程，略過 QtWebEngine 在直譯器結束時的清理。
    該清理在無圖形環境會當掉（exit code 139），讓已全部通過的測試看起來失敗；以 pytest 的結果作為結束碼。"""
    if "PySide6.QtWebEngineCore" in sys.modules:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(_EXIT["status"])
