"""G01：SPEC-EXP-SYNC §12 設定鍵的預設值與 FEYNRUTA_<名稱大寫> 覆寫。"""
from __future__ import annotations

from backend.config import Settings, get_settings

SPEC_DEFAULTS = {
    "exp_ai_enabled": False, "lab_predict_window_s": 30, "lab_control_idle_s": 15, "lab_start_open_s": 15,
    "lab_departed_hold_s": 120, "lab_noon_any_s": 45, "lab_group_max": 4, "lab_evidence_tries": 2,
    "lab_variant_max_per_island": 2, "boss_invite_timeout_s": 30, "storage_retry_s": 1, "storage_retry_max": 30,
    "storage_min_free_mb": 100, "action_ledger_keep_h": 24, "evidence_keep_days": 365, "session_event_keep_days": 30,
    "evidence_max_rows": 250_000, "ai_concurrency": 8, "ai_queue_max": 32, "ai_room_pending_max": 8,
    "ai_queue_wait_s": 3,
}


def test_spec_defaults():
    s = Settings()
    for k, v in SPEC_DEFAULTS.items():
        assert getattr(s, k) == v, k
    assert s.lab_reconnect_grace_s == s.grace_sec == 60


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("FEYNRUTA_EXP_AI_ENABLED", "true")
    monkeypatch.setenv("FEYNRUTA_AI_QUEUE_MAX", "4")
    monkeypatch.setenv("FEYNRUTA_STORAGE_RETRY_S", "0.5")
    monkeypatch.setenv("FEYNRUTA_EVIDENCE_KEEP_DAYS", "180")
    monkeypatch.setenv("FEYNRUTA_GRACE_SEC", "45")
    s = get_settings()
    assert s.exp_ai_enabled is True and s.ai_queue_max == 4 and s.storage_retry_s == 0.5
    assert s.evidence_keep_days == 180 and s.grace_sec == 45 and s.lab_reconnect_grace_s == 45


def test_exp_ai_enabled_false_values(monkeypatch):
    for v in ("0", "false", "no", ""):
        monkeypatch.setenv("FEYNRUTA_EXP_AI_ENABLED", v)
        assert get_settings().exp_ai_enabled is False


W4_FLAGS = ("cross_pack_recall", "lab_roles", "lab_continue_solo", "strategy_registry_enabled")


def test_w4_flags_default_off(monkeypatch):
    """SYNC §12（W4 P1-A）：四個新開關預設都關，正式啟動也一樣。"""
    for name in W4_FLAGS:
        monkeypatch.delenv("FEYNRUTA_" + name.upper(), raising=False)
        assert getattr(Settings(), name) is False, name
        assert getattr(get_settings(), name) is False, name


def test_w4_flags_env_override(monkeypatch):
    for name in W4_FLAGS:
        for raw, want in (("1", True), ("TRUE", True), ("on", True), ("0", False), ("no", False), ("", False)):
            monkeypatch.setenv("FEYNRUTA_" + name.upper(), raw)
            assert getattr(get_settings(), name) is want, (name, raw)
