"""G01 W4b：G02 的三個請求（content-model 的登錄表接到 Hub）。

1. 控制 ID 由登錄表在啟動時登錄（register_lab_control_ids）：主題包活動實際用到的控制項（sun、page…）。
2. pack_supports_lab 改用 registry.supports(pack)：每個活動的模型版本都登錄過才開擴充房。
3. 審核中（review: pending）的包不上正式島：港口包放在 content/packs/dev，預設的正式載入器讀不到。"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.config import get_settings
from backend.packs.loader import load_packs
from backend.packs.registry import default_registry
from backend.tests.core_hub import settings
from backend.tests.fake_clock import FakeClock
from shared import protocol as P

main = pytest.importorskip("backend.main")
ROOT = Path(__file__).resolve().parents[2]
PROD = ROOT / "content" / "packs"
DEV = PROD / "dev"


def make_hub(tmp_path, packs_dir):
    clock = FakeClock()
    return main.Hub(settings(tmp_path, packs_dir, allow_pending_packs=True), mono_clock=clock, sleep_until=clock.sleep_until)


def test_pack_control_ids_come_from_the_registry():
    packs = {**load_packs(str(PROD)), **load_packs(str(DEV))}
    assert main.pack_control_ids(packs, default_registry()) == {"sun", "page"}


async def test_hub_registers_the_control_ids_at_startup(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(main, "register_lab_control_ids", lambda ids: got.append(set(ids)))
    hub = make_hub(tmp_path, DEV)
    try:
        assert got == [{"page"}]
    finally:
        await hub.shutdown()


async def test_registered_ids_are_accepted(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "LAB_CONTROL_IDS", {"sun"})
    hub = make_hub(tmp_path, DEV)
    try:
        assert "page" in P.LAB_CONTROL_IDS
    finally:
        await hub.shutdown()


async def test_pack_supports_lab_uses_the_registry(tmp_path):
    hub = make_hub(tmp_path, DEV)
    try:
        harbor = hub.packs["harbor-history"]                    # evidence_cards 模型（不是 solar_shadow）
        assert default_registry().supports(harbor)
        assert hub.pack_supports_lab(harbor) is True
        assert hub.pack_supports_lab(None) is False
    finally:
        await hub.shutdown()


async def test_pack_without_activities_does_not_support_lab(tmp_path, packs_dir):
    hub = make_hub(tmp_path, packs_dir)
    try:
        (pack,) = hub.packs.values()
        assert not any(True for _ in pack.activities())
        assert hub.pack_supports_lab(pack) is False
    finally:
        await hub.shutdown()


def test_production_loader_does_not_pick_up_dev_packs(monkeypatch):
    monkeypatch.delenv("FEYNRUTA_PACKS_DIR", raising=False)
    s = get_settings()
    assert Path(s.packs_dir).resolve() == PROD.resolve() or s.packs_dir == "content/packs"
    packs = load_packs(str(ROOT / s.packs_dir))
    assert "harbor-history" not in packs
    assert {p.status for p in packs.values()} == {"reviewed"}
    assert all(f.review == "approved" for p in packs.values() for c in p.concepts for f in c.fog)


def test_dev_pack_is_pending_and_loads_only_from_its_own_dir():
    dev = load_packs(str(DEV))
    assert dev["harbor-history"].status == "pending"


def test_packs_dir_override_reaches_the_dev_pack(monkeypatch):
    monkeypatch.setenv("FEYNRUTA_PACKS_DIR", str(DEV))
    assert "harbor-history" in load_packs(get_settings().packs_dir)
