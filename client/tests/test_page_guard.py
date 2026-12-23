"""頁面防護（ADR-0002 §4 第 3 點、§5.1；T13；不論語音開不開都有用）：
- 文件建立時移除 SpeechRecognition／webkitSpeechRecognition（含子框架）：QtWebEngine 呼叫它會終止整個 renderer。
- 網頁的錄音、錄影、螢幕擷取權限請求一律拒絕，權限不落地。
- renderer 被終止時重新載入，由既有的 push_all 路徑還原；一直當掉就停下來改顯示訊息，不無限重載。
每個情境在獨立行程裡用真的 QtWebEngine 跑（client/tests/page_guard_probe.py），真的殺掉 renderer。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWebEngineCore")

ROOT = Path(__file__).resolve().parents[2]


def probe(scenario: str) -> dict:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    r = subprocess.run([sys.executable, "-m", "client.tests.page_guard_probe", scenario], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=150)
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
    assert lines, f"probe {scenario} printed nothing (exit {r.returncode}):\n{r.stderr[-3000:]}"
    return json.loads(lines[-1])


def test_t13_speech_recognition_removed_at_document_creation():
    r = probe("speech")
    assert r["ok"], r


def test_t13_page_audio_video_capture_denied():
    r = probe("media")
    assert r["ok"], r


def test_renderer_killed_reloads_and_restores_through_push_all():
    r = probe("crash")
    assert r["ok"], r


def test_renderer_crash_loop_stops_and_shows_message():
    r = probe("loop")
    assert r["ok"], r


def test_t13_page_never_makes_subframes_or_popups():
    """注入腳本不一定跑到 about:srcdoc 子框架裡的腳本（page_guard 只能清「從外面拿到」的子視窗）：
    我們自己的頁面不建立子框架、不開新視窗，就沒有這條路。"""
    import re

    hits = []
    for f in (ROOT / "client" / "web").rglob("*"):
        if f.suffix not in (".js", ".html") or "build" in f.parts or not f.is_file():
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if re.search(r"[iI][fF]rame|<frame[\s>]|<object[\s>]|window\.open\s*\(|SpeechRecognition|getUserMedia", line):
                hits.append(f"{f.relative_to(ROOT)}:{i}")
    assert hits == []
