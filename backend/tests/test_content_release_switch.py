"""PM（PR #82）：港史包只限開發／測試，即使改成 reviewed＋review_record 也不得自動上線（SPEC-PACK §1.15）。

預設載入目錄 `content/packs` 讀不到 `content/packs/dev`、`content/packs/test`；即使把目錄指到 dev
（FEYNRUTA_PACKS_DIR）或把檔案搬進根目錄，Server 的 `_servable_packs` 也不載入 dev_only 包。
最小的明確開關：包層 `dev_only: true`（false 時不序列化），
`Pack.shippable` = reviewed 且不是 dev_only。"""
from __future__ import annotations

import json
import shutil

import pytest

from backend.packs.loader import load_packs, pack_revision

HARBOR = "content/packs/dev/harbor-history.json"
SEASONS_REVISION = "9b1178fdc914ad61c65645a3599f3d4ecb417a0fc89699ffc290a5bd6a7c5047"


def reviewed_harbor(tmp_path):
    d = json.loads(open(HARBOR, encoding="utf-8").read())
    d["status"] = "reviewed"
    d["review_record"] = {"reviewer": "測試", "reviewed_on": "2026-12-01", "scope": "測試用"}
    (tmp_path / "harbor-history.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return load_packs(str(tmp_path))["harbor-history"]


def test_pm_harbor_and_test_pack_are_dev_only():
    assert load_packs("content/packs/dev")["harbor-history"].dev_only is True
    assert load_packs("content/packs/test")["dev-compose-test"].dev_only is True


def test_pm_reviewed_harbor_is_still_not_shippable(tmp_path):
    pack = reviewed_harbor(tmp_path)
    assert pack.status == "reviewed" and pack.review_record is not None
    assert pack.dev_only is True and pack.shippable is False


def test_pm_seasons_shippable_and_revision_unchanged():
    pack = load_packs("content/packs")["jh-science-seasons"]
    assert pack.dev_only is False and pack.shippable is True
    assert "dev_only" not in pack.model_dump(mode="json")
    assert pack_revision(pack) == SEASONS_REVISION


def test_pm_default_loader_never_reads_dev_or_test(tmp_path):
    root = tmp_path / "packs"
    shutil.copytree("content/packs", root)
    d = json.loads((root / "dev" / "harbor-history.json").read_text(encoding="utf-8"))
    d["status"] = "reviewed"
    d["review_record"] = {"reviewer": "測試", "reviewed_on": "2026-12-01", "scope": "測試用"}
    (root / "dev" / "harbor-history.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    assert set(load_packs(str(root))) == {"jh-science-seasons"}


def test_pm_dev_only_must_be_boolean(tmp_path):
    from backend.packs.loader import PackError
    d = json.loads(open(HARBOR, encoding="utf-8").read())
    d["dev_only"] = "yes"
    (tmp_path / "h.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PackError, match="dev_only"):
        load_packs(str(tmp_path))


def test_pm_server_does_not_serve_reviewed_dev_only_pack(tmp_path):
    from backend.config import Settings
    from backend.main import _servable_packs
    pack = reviewed_harbor(tmp_path)
    assert "harbor-history" not in _servable_packs({"harbor-history": pack}, Settings())


def test_pm_dev_only_pack_is_served_only_with_allow_pending(tmp_path):
    from backend.config import Settings
    from backend.main import _servable_packs
    pack = reviewed_harbor(tmp_path)
    assert "harbor-history" in _servable_packs({"harbor-history": pack}, Settings(allow_pending_packs=True))
