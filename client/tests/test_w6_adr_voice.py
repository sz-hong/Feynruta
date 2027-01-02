"""W6-8：ADR-0002 §11 定案（PM 2026-12-26 核准 sherpa-onnx＋多語 Whisper base）。
定案後仍要：保留授權說明、下載前顯示的大小就是真的整包大小、PM-17 門檻列為尚未量測。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADR = ROOT / "docs" / "adr" / "0002-device-voice.md"
MOCK = ROOT / "client" / "web" / "js" / "mock.js"


def _sec11() -> str:
    s = ADR.read_text(encoding="utf-8")
    return s[s.index("## 11."):]


def test_w6_8_section_11_is_the_accepted_decision():
    head = _sec11().splitlines()[0]
    assert "待 PM 確認" not in head and "已接受" in head
    body = _sec11()
    assert "待確認" not in body and "需要 PM 確認" not in body
    assert "2026-12-26" in body                                     # PM 決策的日期


def test_w6_8_licence_notice_is_kept():
    body = _sec11()
    assert "Apache-2.0" in body and re.search(r"Whisper 權重 MIT", body)
    assert "OpenCC" in body


def test_w6_8_pm_17_gate_is_still_listed_as_not_measured():
    body = _sec11()
    sec = body[body.index("### 11.6"):]
    assert "PM-17" in sec and "沒有量" in sec


def test_w6_8_download_dialog_size_is_the_real_archive_size():
    from client.voice.pack import WHISPER_BASE
    assert f"`client/voice/pack.py` 的 `WHISPER_BASE`" in _sec11()
    assert f"{WHISPER_BASE.archive_size:,}" in _sec11()               # ADR 寫的整包大小＝程式用來下載與比對的大小
    m = re.search(r"DL = (\d+)", MOCK.read_text(encoding="utf-8"))
    assert m and int(m.group(1)) == WHISPER_BASE.archive_size        # 網頁測試（198 MB）用的 mock 數字也是真的
