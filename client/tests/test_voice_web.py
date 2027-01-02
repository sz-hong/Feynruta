"""G11 語音的網頁案例（client/tests/web/voice_cases.js；ADR-0002 §8 T3、T6、T12、T14、T15 的畫面部分）。"""
from __future__ import annotations

import json

import pytest

from client.tests.test_lab_web import HERE, REPO, _names, _run

VOICE_JS = HERE / "voice_cases.js"


@pytest.fixture(scope="module")
def voice_results():
    return _run(VOICE_JS, str(REPO))


@pytest.mark.parametrize("name", _names(VOICE_JS))
def test_voice_web(voice_results, name):
    r = voice_results.get(name)
    assert r is not None, f"{name} 沒有結果"
    assert r["ok"], json.dumps(r["detail"], ensure_ascii=False)[:1500]
