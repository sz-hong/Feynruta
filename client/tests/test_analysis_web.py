"""個人學習分析畫面（client/web/js/explore/analysis.js 與探險日誌、通關、圖書塔）：SPEC-UI §7「回港與圖書塔」、
SPEC-EXP-LEARN §3.2、§3.5、§6。測試資料用 Server 的 build_analysis 產生（client/tests/analysis_fixtures.py）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from client.tests.analysis_fixtures import all_fixtures

HERE = Path(__file__).resolve().parent / "web"
CASES = {"unit": HERE / "analysis_cases.js", "screens": HERE / "analysis_screen_cases.js"}
REPO = Path(__file__).resolve().parents[2]
NODE_PATH = os.environ.get("NODE_PATH") or "/opt/node22/lib/node_modules"


def _names(js: Path) -> list[str]:
    if not js.exists():
        return []
    body = js.read_text(encoding="utf-8")
    body = body[body.index("const CASES = {"):]
    return re.findall(r"\n  async (\w+)\(page\)", body)


def test_fixtures_have_the_server_shape():
    f = all_fixtures()
    for a in f.values():
        assert set(a) == {"version", "overall", "concepts", "truncated"}
        for k in ("first", "supported", "repair", "transfer", "sure_wrong"):
            assert set(a["overall"][k]) >= {"num", "den", "rate"}
    assert f["truncated"]["truncated"] is True and f["empty"]["overall"]["first"]["den"] == 0
    c1 = f["rich"]["concepts"][0]
    assert c1["metrics"]["first"]["num"] == 1 and c1["next"]["template_id"] == "next.supported"


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    node = shutil.which("node")
    if not node or not (Path(NODE_PATH) / "playwright").exists():
        pytest.skip("需要 node 與 Playwright")
    fx = tmp_path_factory.mktemp("an") / "fixtures.json"
    fx.write_text(json.dumps(all_fixtures(), ensure_ascii=False), encoding="utf-8")
    out = {}
    for key, js in CASES.items():
        if not js.exists():
            continue
        proc = subprocess.run([node, str(js), str(fx), str(REPO)], capture_output=True, text=True, timeout=600,
                              env={**os.environ, "NODE_PATH": NODE_PATH})
        if proc.returncode != 0 or not proc.stdout.strip():
            pytest.fail(f"{js.name} 執行失敗：{proc.stderr[-2000:]}")
        out[key] = json.loads(proc.stdout)
    return out


@pytest.mark.parametrize("key,name", [(k, n) for k, js in CASES.items() for n in _names(js)])
def test_analysis_web(results, key, name):
    r = results[key].get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
