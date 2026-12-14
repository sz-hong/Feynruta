"""日影盤畫面（client/web/js/explore/lab.js）的瀏覽器案例：SPEC-UI §7.1、SPEC-EXP-LAB §2–§3、SPEC-EXP-SYNC §4。

案例在 client/tests/web/lab_cases.js，以無頭 Chromium（Playwright）在全新頁面逐一執行；這裡把結果逐案斷言。
沒有 node 或 Playwright 的環境略過。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent / "web"
CASES_JS = HERE / "lab_cases.js"
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node22/lib/node_modules"


def _names() -> list[str]:
    src = CASES_JS.read_text(encoding="utf-8")
    body = src[src.index("const CASES = {"):]
    return re.findall(r"\n  async (\w+)\(page\)", body)


@pytest.fixture(scope="module")
def results():
    node = shutil.which("node")
    if not node or not (Path(NODE_PATH) / "playwright").exists():
        pytest.skip("需要 node 與 Playwright")
    proc = subprocess.run([node, str(CASES_JS)], capture_output=True, text=True, timeout=300,
                          env={**os.environ, "NODE_PATH": NODE_PATH})
    if proc.returncode != 0 or not proc.stdout.strip():
        pytest.fail(f"lab_cases.js 執行失敗：{proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


@pytest.mark.parametrize("name", _names())
def test_lab_web(results, name):
    r = results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
