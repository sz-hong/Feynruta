"""載入並驗證主題包（specs/content-pack.md §1、§2、§3）。

- 根目錄的 `*.json` 是單檔包；下一層含 `manifest.json` 的目錄是分檔包（§2），兩者合併成同一份正規化資料。
- 任何錯誤都是 PackError，訊息含檔案與欄位路徑（例如 `jh.json: concepts[2].activities[0].hint_pre: ...`）。
  一份壞包讓整次載入失敗，不回傳半份題庫（§3）。
- `pack_revision(pack)`：正規化後可執行教材的 SHA-256（UTF-8、固定鍵序、無多餘空白、保留陣列順序），
  不計實體檔名及分檔方式（§3）。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from pydantic import ValidationError

from .schema import Pack


class PackError(Exception):
    pass


# 分檔包的固定檔名（§2）。其他檔案或目錄（含 quests／characters／environments／assets 等 P1 表）一律拒絕，
# 不讀也不執行。
SPLIT_FILES = ("manifest.json", "concepts.json", "misconceptions.json", "activities.json", "assessment.json",
               "characters.json")
MANIFEST_KEYS = ("format_version", "pack_id", "title", "status", "chapters")
_PATH_IN_MSG = re.compile(r"^([A-Za-z_][\w\-]*(?:\[\d+\])*(?:\.[\w\-@]+(?:\[\d+\])*)*): ")


def _loc(loc: tuple) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


def _format(exc: ValidationError) -> str:
    """把 pydantic 的錯誤轉成「欄位路徑: 訊息」。驗證器訊息以子路徑開頭時接在 loc 後面。"""
    lines = []
    for err in exc.errors():
        loc = _loc(tuple(p for p in err["loc"] if p not in ("function-after", "function-before")))
        msg = err["msg"]
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        m = _PATH_IN_MSG.match(msg)
        if m:
            loc = f"{loc}.{m.group(1)}" if loc else m.group(1)
            msg = msg[m.end():]
        lines.append(f"{loc or '<root>'}: {msg}")
    return "; ".join(lines)


def _validate(data, where: str, registry=None) -> Pack:
    try:
        return Pack.model_validate(data, context={"registry": registry} if registry is not None else None)
    except ValidationError as exc:
        raise PackError(f"{where}: {_format(exc)}") from exc


def _read_json(file: Path, root: Path, where: str):
    resolved = file.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise PackError(f"{where}: path escapes the pack directory ({resolved})")
    try:
        return json.loads(resolved.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PackError(f"{where}: {exc}") from exc


def _load_split(folder: Path, registry=None) -> Pack:
    """分檔包（§2）：manifest＋concepts，misconceptions／activities 依 concept_id 填回，assessment 提供判準與變式。"""
    name = folder.name
    for entry in sorted(folder.iterdir()):
        if entry.name not in SPLIT_FILES:
            raise PackError(f"{name}/{entry.name}: unsupported file in a split pack")
    manifest = _read_json(folder / "manifest.json", folder, f"{name}/manifest.json")
    if not isinstance(manifest, dict) or set(manifest) - set(MANIFEST_KEYS):
        raise PackError(f"{name}/manifest.json: only {list(MANIFEST_KEYS)} are allowed")
    if not (folder / "concepts.json").is_file():
        raise PackError(f"{name}/concepts.json: missing")
    concepts = _read_json(folder / "concepts.json", folder, f"{name}/concepts.json")
    if not isinstance(concepts, list) or not all(isinstance(c, dict) for c in concepts):
        raise PackError(f"{name}/concepts.json: must be a list of concepts")
    by_id = {c.get("concept_id"): c for c in concepts}
    for fname, key in (("misconceptions.json", "misconceptions"), ("activities.json", "activities")):
        if not (folder / fname).is_file():
            continue
        table = _read_json(folder / fname, folder, f"{name}/{fname}")
        if not isinstance(table, dict):
            raise PackError(f"{name}/{fname}: must map concept_id to a list")
        for cid, items in table.items():
            if cid not in by_id:
                raise PackError(f"{name}/{fname}: {cid}: unknown concept")
            if key in by_id[cid]:
                raise PackError(f"{name}/{fname}: {cid}.{key}: declared both here and in concepts.json")
            by_id[cid][key] = items
    data = dict(manifest)
    data["concepts"] = concepts
    if (folder / "assessment.json").is_file():
        assessment = _read_json(folder / "assessment.json", folder, f"{name}/assessment.json")
        if not isinstance(assessment, dict) or set(assessment) - {"rubrics", "variants"}:
            raise PackError(f"{name}/assessment.json: only rubrics and variants are allowed")
        data.update(assessment)
    if (folder / "characters.json").is_file():   # P1 村民與跨包映射（w4-content §2 第 2 點）
        characters = _read_json(folder / "characters.json", folder, f"{name}/characters.json")
        if not isinstance(characters, dict) or set(characters) - {"villagers", "travels"}:
            raise PackError(f"{name}/characters.json: only villagers and travels are allowed")
        data.update(characters)
    return _validate(data, name, registry)


def load_packs(directory: str, registry=None) -> dict[str, Pack]:
    """`registry`：活動模型登錄表（預設 `default_registry()`；測試可注入另一份，SPEC-ACT §1）。"""
    packs: dict[str, Pack] = {}
    path = Path(directory)
    if not path.is_dir():
        raise PackError(f"pack directory not found: {directory}")
    sources: list[tuple[str, Pack]] = []
    for file in sorted(path.glob("*.json")):
        sources.append((file.name, _validate(_read_json(file, path, file.name), file.name, registry)))
    for folder in sorted(p for p in path.iterdir() if p.is_dir() and (p / "manifest.json").exists()):
        sources.append((folder.name, _load_split(folder, registry)))
    for where, pack in sources:
        if pack.pack_id in packs:
            raise PackError(f"{where}: duplicate pack_id: {pack.pack_id}")
        packs[pack.pack_id] = pack
    return packs


def pack_revision(pack: Pack) -> str:
    """§3：正規化後可執行教材的 SHA-256（hex）。同一份 Pack 只算一次。"""
    if pack._revision is None:
        data = pack.model_dump(mode="json")
        text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        pack._revision = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return pack._revision
