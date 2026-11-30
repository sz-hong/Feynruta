"""集中管理可調參數（specs/interfaces.md §2.1、§4.1）。"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    db_path: str = "feynruta.db"
    packs_dir: str = "content/packs"
    auth_timeout_sec: float = 5
    grace_sec: float = 60
    discuss_sec: float = 60
    hints_per_game: int = 2
    appeals_per_game: int = 2
    ai: str = "off"                      # "off" / "fake" / "claude"
    ai_model: str = "claude-opus-5-5"


def get_settings() -> Settings:
    s = Settings()
    s.db_path = os.environ.get("FEYNRUTA_DB_PATH", s.db_path)
    s.packs_dir = os.environ.get("FEYNRUTA_PACKS_DIR", s.packs_dir)
    s.ai = os.environ.get("FEYNRUTA_AI") or ("claude" if os.environ.get("ANTHROPIC_API_KEY") else "off")
    s.ai_model = os.environ.get("FEYNRUTA_AI_MODEL", s.ai_model)
    return s
