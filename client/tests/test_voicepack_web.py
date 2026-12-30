"""G11 語音套件安裝畫面的網頁案例（client/tests/web/voicepack_cases.js；PM-15）。"""
from __future__ import annotations

import json

import pytest

from client.tests.test_lab_web import HERE, REPO, _names, _run

VP_JS = HERE / "voicepack_cases.js"


@pytest.fixture(scope="module")
def vp_results():
    return _run(VP_JS, str(REPO))


@pytest.mark.parametrize("name", _names(VP_JS))
def test_voicepack_web(vp_results, name):
    r = vp_results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
