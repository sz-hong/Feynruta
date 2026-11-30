"""傳給 AI 前遮蔽疑似個資（specs/ai.md §2.7）。"""
from __future__ import annotations

import re

MASK = "［已遮蔽］"
_PATTERNS = [
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"),   # email（只用 ASCII，避免吃掉中文）
    re.compile(r"(?<!\d)09\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)"),     # 手機
    re.compile(r"(?<![A-Za-z])[A-Za-z][12]\d{8}(?!\d)"),          # 身分證字號
]


def redact(text: str) -> str:
    for pat in _PATTERNS:
        text = pat.sub(MASK, text)
    return text
