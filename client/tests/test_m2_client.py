"""interfaces §4.9：GameState.ai_status、3D 揭曉（Reveal3DView、reveal.html、本機 Three.js）、toggle3d。"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 容器中以 root 執行時 Chromium 需要關閉沙箱；離屏也不需要 GPU
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

try:  # QtWebEngine 必須在 QApplication 建立前匯入
    import PySide6.QtWebEngineWidgets  # noqa: F401
    HAVE_WEBENGINE = True
except Exception:  # noqa: BLE001
    HAVE_WEBENGINE = False

from client.state.game_state import GameState  # noqa: E402
from shared.protocol import server_message  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "client" / "web"


def msg(t, p=None):
    return server_message(t, p or {})


# ======================================================================
# GameState.ai_status
# ======================================================================

def test_ai_status_initially_none():
    assert GameState().ai_status is None


def test_ai_status_set_and_cleared():
    st = GameState()
    st.user = "alice"
    st.apply(msg("STEP", {"step": "DISCUSS", "concept_id": "c1", "actors": ["alice"]}))
    st.apply(msg("STEP", {"step": "AI_PENDING", "concept_id": "c1", "actors": []}))
    p = {"request_id": "ai3", "kind": "verify_bridge", "attempt": 1, "state": "working"}
    changed = st.apply(msg("AI_STATUS", p))
    assert "ai_status" in changed
    assert st.ai_status == p
    p2 = {"request_id": "ai3", "kind": "verify_bridge", "attempt": 2, "state": "retrying"}
    st.apply(msg("AI_STATUS", p2))
    assert st.ai_status == p2
    # 仍在 AI_PENDING：不清空
    st.apply(msg("STEP", {"step": "AI_PENDING", "concept_id": "c1", "actors": []}))
    assert st.ai_status == p2
    # 進入非 AI_PENDING 的步驟 → None
    changed = st.apply(msg("STEP", {"step": "MARK", "concept_id": "c1", "actors": ["alice"]}))
    assert st.ai_status is None
    assert "ai_status" in changed


def test_ai_status_fallback_then_next_step():
    st = GameState()
    st.user = "alice"
    st.apply(msg("STEP", {"step": "QA", "concept_id": "c1", "actors": ["alice"]}))
    p = {"request_id": "ai2", "kind": "verify_bridge", "attempt": 3, "state": "fallback"}
    st.apply(msg("AI_STATUS", p))
    assert st.ai_status == p
    st.apply(msg("STEP", {"step": "REBET", "concept_id": "c1", "actors": ["alice"]}))
    assert st.ai_status is None


# ======================================================================
# web files
# ======================================================================

def test_reveal_html_exists_and_offline():
    html = WEB / "reveal.html"
    assert html.is_file()
    text = html.read_text(encoding="utf-8")
    assert not re.search(r"https?://", text, re.IGNORECASE), "reveal.html must not reference http(s) URLs"
    assert "showReveal" in text
    assert "three.min.js" in text
    # spec: qwebchannel.js 由 qrc:///qtwebchannel/qwebchannel.js 提供
    assert "qrc:///qtwebchannel/qwebchannel.js" in text


def test_local_three_js():
    three = WEB / "three.min.js"
    assert three.is_file()
    assert three.stat().st_size > 100_000  # 真正的 Three.js，不是空殼
    assert (WEB / "THREE_LICENSE.txt").is_file()


# ======================================================================
# Reveal3DView
# ======================================================================

REVEAL = {
    "order": ["sa1", "sb1", "sa2"],
    "verdicts": [
        {"stone_id": "sa1", "verdict": "ok", "point_id": "p1", "note": "", "correction": None, "flag_count": 0},
        {"stone_id": "sb1", "verdict": "wrong", "point_id": "p2", "note": "講反了", "correction": "正確說法",
         "flag_count": 1},
        {"stone_id": "sa2", "verdict": "pending", "point_id": None, "note": "", "correction": None,
         "flag_count": 0},
    ],
    "fog": {"sentences": [{"sentence_id": "s2", "is_error": True, "correction": "更正"}]},
}


def test_reveal3d_smoke(qtbot):
    pytest.importorskip("PySide6")
    from client.ui.reveal3d import Reveal3DView

    # spec: 「QtWebEngine 無法載入時 Reveal3DView.available 為 False」——接受類別或實例屬性
    view = Reveal3DView()
    qtbot.addWidget(view)
    assert isinstance(view.available, bool)
    view.show_reveal(REVEAL)
    view.show_reveal({"order": [], "verdicts": []})
    qtbot.wait(50)


def test_reveal3d_bridge_object(qtbot):
    if not HAVE_WEBENGINE:
        pytest.skip("QtWebEngine unavailable")
    from PySide6.QtWebChannel import QWebChannel

    from client.ui.reveal3d import Reveal3DView

    view = Reveal3DView()
    qtbot.addWidget(view)
    if not view.available:
        pytest.skip("Reveal3DView reports QtWebEngine unavailable")
    channels = view.findChildren(QWebChannel)
    if not channels:
        pytest.skip("QWebChannel is not a child of the view; cannot inspect")
    objs = {}
    for ch in channels:
        objs.update(ch.registeredObjects())
    assert "bridge" in objs
    view.show_reveal(REVEAL)
    data = objs["bridge"].property("revealData")
    assert data  # 已傳入揭曉資料（字串或物件）


# ======================================================================
# GameView toggle
# ======================================================================

def test_toggle3d_button_in_game_view(qtbot):
    from PySide6.QtWidgets import QAbstractButton

    from client.app import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    root = getattr(win, "game_view", win)
    btn = root.findChild(QAbstractButton, "toggle3d")
    assert btn is not None
