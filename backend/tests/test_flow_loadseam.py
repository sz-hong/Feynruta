"""W3 qa-load：壓測接縫（tools/loadserver.py）預設關閉、正式設定不可能打開（SPEC-EXP-SYNC §11.4）。"""
from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from tools import loadserver

ROOT = pathlib.Path(__file__).resolve().parents[2]
TOKEN = "loadtest-token-0123456789"


def _env(tmp_path, **extra):
    env = {"FEYNRUTA_DB_PATH": str(tmp_path / "seam.db"), "FEYNRUTA_PACKS_DIR": str(ROOT / "content" / "packs")}
    env.update(extra)
    return env


def test_launcher_refuses_without_flag_or_with_short_token(tmp_path, monkeypatch):
    for k in (loadserver.ENV_FLAG, loadserver.ENV_TOKEN):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path))                                   # 沒有旗標
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_TOKEN=TOKEN))    # 有 token、沒旗標
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="true", FEYNRUTA_LOADTEST_TOKEN=TOKEN))  # 只認 "1"
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="1", FEYNRUTA_LOADTEST_TOKEN="short"))
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="1", FEYNRUTA_LOADTEST_TOKEN=TOKEN,
                                  FEYNRUTA_FAKE_AI="nope"))
    with pytest.raises(SystemExit):
        loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="1", FEYNRUTA_LOADTEST_TOKEN=TOKEN,
                                  FEYNRUTA_LOADTEST_SQLITE="memory"))


def test_production_app_has_no_seam_even_with_the_env_flag(tmp_path, monkeypatch):
    """正式進入點 backend.main（create_app(get_settings())）就算環境變數全設好，也沒有 /_loadtest/*。"""
    monkeypatch.setenv(loadserver.ENV_FLAG, "1")
    monkeypatch.setenv(loadserver.ENV_TOKEN, TOKEN)
    monkeypatch.setenv("FEYNRUTA_DB_PATH", str(tmp_path / "prod.db"))
    monkeypatch.setenv("FEYNRUTA_PACKS_DIR", str(ROOT / "content" / "packs"))
    from backend.config import get_settings
    from backend.main import create_app
    app = create_app(get_settings())
    assert not [r for r in app.routes if getattr(r, "path", "").startswith("/_loadtest")]
    with TestClient(app) as tc:
        auth = {"Authorization": f"Bearer {TOKEN}"}
        assert tc.post("/_loadtest/open_gates", json={"user": "x"}, headers=auth).status_code == 404
        assert tc.get("/_loadtest/state", headers=auth).status_code == 404


def test_production_code_and_image_never_include_the_launcher():
    """backend／shared 不 import tools；Dockerfile 只複製 backend、shared、content，映像檔裡沒有這個檔案。"""
    for path in list((ROOT / "backend").rglob("*.py")) + list((ROOT / "shared").rglob("*.py")):
        if "tests" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import)\s+tools\b", text, re.M), path
    copies = [ln.split()[1] for ln in (ROOT / "Dockerfile").read_text().splitlines() if ln.startswith("COPY ")]
    assert not any(c.startswith("tools") for c in copies), copies
    cmd = (ROOT / "Dockerfile").read_text()
    assert '"backend.main:app"' in cmd and "loadserver" not in cmd


def test_seam_endpoints_require_the_token(tmp_path):
    app = loadserver.build_app(_env(tmp_path, FEYNRUTA_LOADTEST_SEAM="1", FEYNRUTA_LOADTEST_TOKEN=TOKEN))
    with TestClient(app) as tc:
        assert tc.get("/_loadtest/state").status_code == 401
        assert tc.get("/_loadtest/state", headers={"Authorization": "Bearer wrong-token-0123456789"}).status_code == 401
        r = tc.get("/_loadtest/state", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200 and r.json()["active_labs"] == 0
        assert tc.post("/_loadtest/open_gates", json={"user": "nobody"},
                       headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 409
