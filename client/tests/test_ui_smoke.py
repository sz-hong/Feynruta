"""冒煙測試（interfaces §3.3；client-ui §6；FR-UI-2）。"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from shared.protocol import ErrorCode  # noqa: E402


def test_main_window_shows_login(qtbot):
    from client.app import WEBENGINE, MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    assert win.screen == "login"
    if WEBENGINE:
        assert win.view is not None and win.view.url().fileName() == "index.html"


def test_error_text_team_full():
    from client.ui.common import error_text

    t = error_text("TEAM_FULL")
    assert isinstance(t, str) and t.strip() and t != "TEAM_FULL"


@pytest.mark.parametrize("code", [c.value for c in ErrorCode])
def test_error_text_all_codes(code):
    from client.ui.common import error_text

    t = error_text(code)
    assert isinstance(t, str) and t.strip() and t != code
