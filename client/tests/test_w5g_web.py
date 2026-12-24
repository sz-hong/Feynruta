"""W5 G08 關主作答方式的網頁案例（client/tests/web/boss_cases.js；docs/plans/w5-g08-contract.md §G）。"""
from __future__ import annotations

import json

import pytest

from client.tests.test_lab_web import HERE, REPO, _names, _run

BOSS_JS = HERE / "boss_cases.js"


@pytest.fixture(scope="module")
def boss_results():
    return _run(BOSS_JS, str(REPO))


@pytest.mark.parametrize("name", _names(BOSS_JS))
def test_w5g_web(boss_results, name):
    r = boss_results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
