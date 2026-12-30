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


@pytest.fixture(autouse=True)
def _delete_closed_widgets():
    """每個測試（含 qtbot 與各檔 fixture 的收尾）之後，真的刪除已 deleteLater 的物件。

    close()+deleteLater() 只是排一個 DeferredDelete 事件；測試之間沒有事件迴圈，processEvents() 也不處理它，
    所以關掉的 MainWindow、QWebEngineView／Page（連同 renderer 行程）與 QNetworkAccessManager 執行緒會一路累積到
    行程結束（證據與回歸測試：test_test_lifetimes.py）。這個 fixture 最先建立、最後收尾，排在 qtbot 之後。"""
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent

    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
