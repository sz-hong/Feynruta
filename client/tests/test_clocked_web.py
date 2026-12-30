"""client/tests/web/clocked.js 的設定（假時鐘）：不依賴真實經過的時間；一案設定失敗只算那一案失敗，不拖垮整個檔案。"""
from __future__ import annotations

import json

from client.tests.test_lab_web import HERE, _run

CLOCKED_JS = HERE / "clocked_cases.js"


def test_clock_setup_survives_slow_gap_and_isolates_setup_errors():
    r = _run(CLOCKED_JS)
    assert r["paused_after_slow_setup"]["ok"], json.dumps(r["paused_after_slow_setup"], ensure_ascii=False)
    assert r["setup_throws_here"]["ok"] is False
    assert "第二頁的假時鐘裝不起來" in json.dumps(r["setup_throws_here"], ensure_ascii=False)
    assert r["later_case_still_runs"]["ok"], json.dumps(r["later_case_still_runs"], ensure_ascii=False)
