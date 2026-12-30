"""AC-JNY-01 visual clause on the real page (client/web/index.html?mock&mode=explore, first visit): the elder's first
goal names zone 1 only; no later zone's title, boss, gate or encounter appears; nothing to type (SPEC-JOURNEY §1, §5).

Cases are in client/tests/web/journey_cases.js, run in headless Chromium (Playwright) on a fresh page each;
skipped where node or Playwright is missing. The server half of AC-JNY-01 is backend/tests/test_flow_ac_jny.py.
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
CASES_JS = HERE / "journey_cases.js"
REPO = Path(__file__).resolve().parents[2]
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node22/lib/node_modules"


def _names() -> list[str]:
    src = CASES_JS.read_text(encoding="utf-8")
    return re.findall(r"\n  async (\w+)\(page\)", src[src.index("const CASES = {"):])


@pytest.fixture(scope="module")
def results():
    node = shutil.which("node")
    if not node or not (Path(NODE_PATH) / "playwright").exists():
        pytest.skip("needs node and Playwright")
    proc = subprocess.run([node, str(CASES_JS), str(REPO)], capture_output=True, text=True, timeout=600,
                          env={**os.environ, "NODE_PATH": NODE_PATH})
    if proc.returncode != 0 or not proc.stdout.strip():
        pytest.fail(f"journey_cases.js failed: {proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


@pytest.mark.parametrize("name", _names())
def test_journey_web(results, name):
    r = results.get(name)
    assert r is not None, f"no result for {name}"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
