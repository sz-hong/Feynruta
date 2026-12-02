"""interfaces §3.3、§4.9：GameState.ai_status、3D 遊戲頁面（index.html、本機 Three.js、不連網）。"""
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
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice"]}))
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
    st.apply(msg("STEP", {"step": "CHALLENGE", "concept_id": "c1", "actors": ["alice"]}))
    p = {"request_id": "ai2", "kind": "verify_bridge", "attempt": 3, "state": "fallback"}
    st.apply(msg("AI_STATUS", p))
    assert st.ai_status == p
    st.apply(msg("STEP", {"step": "REPAIR", "concept_id": "c1", "actors": ["alice"]}))
    assert st.ai_status is None


# ======================================================================
# web files（3D 遊戲畫面，interfaces §3.3、§4.9）
# ======================================================================

def test_index_html_exists_and_offline():
    html = WEB / "index.html"
    assert html.is_file()
    text = html.read_text(encoding="utf-8")
    # 只載入本機檔案（qwebchannel.js 由 Qt 內建的 qrc 提供）
    assert not re.search(r'(src|href)\s*=\s*"https?://', text, re.IGNORECASE), "index.html must not load http(s) resources"
    for src in re.findall(r'<script src="([^"]+)"', text):
        if src.startswith("qrc:"):
            continue
        assert (WEB / src).is_file(), src


def test_web_page_never_talks_to_network():
    """畫面只繪圖：所有連線都在 Python（client/net）。"""
    for js in [*WEB.glob("js/**/*.js"), WEB / "models.js"]:
        code = js.read_text(encoding="utf-8")
        for api in ("fetch(", "XMLHttpRequest", "new WebSocket", "EventSource"):
            assert api not in code, f"{js.name} uses {api}"


def test_local_three_js():
    three = WEB / "three.min.js"
    assert three.is_file()
    assert three.stat().st_size > 100_000  # 真正的 Three.js，不是空殼
    assert (WEB / "THREE_LICENSE.txt").is_file()
    assert (WEB / "KENNEY_LICENSE.txt").is_file()


def test_every_screen_is_registered():
    for name in ("login", "lobby", "room", "game", "learning"):
        assert (WEB / "js" / "screens" / f"{name}.js").is_file()
        assert f"APP.screens.{name} =" in (WEB / "js" / "screens" / f"{name}.js").read_text(encoding="utf-8")
