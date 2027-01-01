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


G08_FLAGS = ("boss_explain_modes", "boss_phases", "fog_followups")


def test_g08_flags_default_off_and_env_override(monkeypatch):
    """SYNC §12（W5 G08）：三個開關預設關；FEYNRUTA_<名稱> 可覆寫。計時設定的預設值。"""
    for name in G08_FLAGS:
        monkeypatch.delenv("FEYNRUTA_" + name.upper(), raising=False)
        assert getattr(Settings(), name) is False and getattr(get_settings(), name) is False, name
        for raw, want in (("1", True), ("on", True), ("0", False), ("", False)):
            monkeypatch.setenv("FEYNRUTA_" + name.upper(), raw)
            assert getattr(get_settings(), name) is want, (name, raw)
    assert Settings().boss_mode_timeout_s == 30 and Settings().boss_mode_ready_grace_s == 5
    monkeypatch.setenv("FEYNRUTA_BOSS_MODE_TIMEOUT_S", "12.5")
    assert get_settings().boss_mode_timeout_s == 12.5


def test_w6_2_boss_offline_wait_default_env_and_validation(monkeypatch):
    """W6-2（SYNC §9.4.1）：隊友多等上限預設 10 秒，可用環境變數調整；0 可以，負數拒絕。"""
    import pytest
    assert Settings().boss_offline_wait_s == 10
    monkeypatch.setenv("FEYNRUTA_BOSS_OFFLINE_WAIT_S", "0")
    assert get_settings().boss_offline_wait_s == 0
    for bad in ("-1", "nan"):
        monkeypatch.setenv("FEYNRUTA_BOSS_OFFLINE_WAIT_S", bad)
        with pytest.raises(ValueError):
            get_settings()
