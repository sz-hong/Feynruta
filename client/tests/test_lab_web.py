"""日影盤畫面（client/web/js/explore/lab.js）的瀏覽器案例：SPEC-UI §7.1、SPEC-EXP-LAB §2–§3、SPEC-EXP-SYNC §4。

案例在 client/tests/web/lab_cases.js（元件）與 explore_lab_cases.js（整頁 mock：index.html?mock&mode=explore&preset=lab，
SPEC-UI §7、SPEC-JOURNEY §1），以無頭 Chromium（Playwright）在全新頁面逐一執行；這裡把結果逐案斷言。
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
EXPLORE_JS = HERE / "explore_lab_cases.js"
REPO = Path(__file__).resolve().parents[2]
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node22/lib/node_modules"


def _names(js: Path = CASES_JS) -> list[str]:
    src = js.read_text(encoding="utf-8")
    body = src[src.index("const CASES = {"):]
    return re.findall(r"\n  async (\w+)\(page\)", body)


def _run(js: Path, *args: str) -> dict:
    node = shutil.which("node")
    if not node or not (Path(NODE_PATH) / "playwright").exists():
        pytest.skip("需要 node 與 Playwright")
    proc = subprocess.run([node, str(js), *args], capture_output=True, text=True, timeout=600,
                          env={**os.environ, "NODE_PATH": NODE_PATH})
    if proc.returncode != 0 or not proc.stdout.strip():
        pytest.fail(f"{js.name} 執行失敗：{proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def results():
    return _run(CASES_JS)


@pytest.fixture(scope="module")
def explore_results():
    return _run(EXPLORE_JS, str(REPO))


@pytest.mark.parametrize("name", _names())
def test_lab_web(results, name):
    r = results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]


@pytest.mark.parametrize("name", _names(EXPLORE_JS))
def test_explore_lab_web(explore_results, name):
    r = explore_results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
