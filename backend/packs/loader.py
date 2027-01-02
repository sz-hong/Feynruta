"""載入並驗證主題包。"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from .schema import Pack


class PackError(Exception):
    pass


def load_packs(directory: str) -> dict[str, Pack]:
    packs: dict[str, Pack] = {}
    path = Path(directory)
    if not path.is_dir():
        raise PackError(f"pack directory not found: {directory}")
    for file in sorted(path.glob("*.json")):
        try:
            pack = Pack.model_validate(json.loads(file.read_text(encoding="utf-8")))
        except (ValidationError, json.JSONDecodeError) as exc:
            raise PackError(f"{file.name}: {exc}") from exc
        if pack.pack_id in packs:
            raise PackError(f"duplicate pack_id: {pack.pack_id}")
        packs[pack.pack_id] = pack
    # 已審核的排前面（選單的預設值），其餘維持檔名順序
    return dict(sorted(packs.items(), key=lambda kv: kv[1].status != "reviewed"))
