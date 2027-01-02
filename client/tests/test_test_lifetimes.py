"""測試本身的物件壽命：關掉的測試視窗要真的被刪除（不是只排進 deleteLater）。

證據（W6 調查 gate 的偶發 segfault）：在同一個 pytest 行程裡，test_e2e、test_ui_smoke 與各 `win` fixture 用
close()+deleteLater() 收尾，但 deleteLater 排的 DeferredDelete 事件在測試之間沒有事件迴圈去處理（processEvents()
不處理它），所以到最後一個 client 測試時仍有 12 個 QWebEngineView、2 個 renderer 行程、150 多個 MainWindow 與
10 條 QNetworkAccessManager 執行緒活著。下面兩案依檔案順序執行：第一案照 test_ui_smoke 的方式建立有網頁的視窗，
第二案在它的 fixture 收尾之後檢查已經沒有殘留。
"""
from __future__ import annotations

import pytest


def _live_views(app):
    return [w for w in app.allWidgets() if type(w).__name__ == "QWebEngineView"]


def test_lifetime_1_window_with_page_closed_by_qtbot(qtbot):
    from client.app import WEBENGINE, MainWindow

    if not WEBENGINE:
        pytest.skip("需要 QtWebEngine")
    win = MainWindow("http://127.0.0.1:9")
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    assert win.view is not None


def test_lifetime_2_closed_windows_and_pages_are_really_deleted(qapp):
    from client.app import WEBENGINE, MainWindow

    if not WEBENGINE:
        pytest.skip("需要 QtWebEngine")
    mains = [w for w in qapp.topLevelWidgets() if isinstance(w, MainWindow)]
    assert _live_views(qapp) == [] and mains == [], (len(_live_views(qapp)), len(mains))
