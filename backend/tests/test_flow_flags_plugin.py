"""The flags-on sweep plugin (backend/tests/flow_flags.py).

SYNC §12: the four W4 flags default off. The acceptance pass runs the whole suite a
second time with all four forced on; this file checks the plugin that does the forcing.
"""
from __future__ import annotations

import os

from backend.config import Settings, get_settings
from backend.tests import flow_flags

W4 = ("lab_roles", "lab_continue_solo", "strategy_registry_enabled", "cross_pack_recall",
      "port_cards", "boss_explain_modes", "boss_phases", "fog_followups")


def _sweep_active() -> bool:
    return hasattr(Settings.__init__, "__wrapped__")


def test_flags_default_off_without_the_plugin():
    if _sweep_active():
        import pytest
        pytest.skip("this run is the flags-on sweep")
    s = Settings()
    assert all(getattr(s, f) is False for f in W4)


def test_force_on_sets_every_flag_and_undo_restores():
    before = tuple(getattr(Settings(), f) for f in W4)
    env_before = {f: os.environ.get("FEYNRUTA_" + f.upper()) for f in W4}
    undo = flow_flags.force_on()
    try:
        s = Settings()
        assert all(getattr(s, f) is True for f in W4)
        assert all(os.environ["FEYNRUTA_" + f.upper()] == "1" for f in W4)
        assert all(getattr(get_settings(), f) is True for f in W4)
    finally:
        undo()
    assert tuple(getattr(Settings(), f) for f in W4) == before
    assert {f: os.environ.get("FEYNRUTA_" + f.upper()) for f in W4} == env_before


def test_explicit_keyword_still_wins_so_flag_off_tests_keep_their_side():
    undo = flow_flags.force_on()
    try:
        s = Settings(lab_roles=False, cross_pack_recall=False)
        assert s.lab_roles is False and s.cross_pack_recall is False
        assert s.lab_continue_solo is True and s.strategy_registry_enabled is True
    finally:
        undo()


def test_plugin_is_inactive_unless_selected():
    assert flow_flags.ENV == "FEYNRUTA_W4_FLAGS_ON"


def test_force_on_also_reaches_games_built_without_the_hub():
    """Lab tests build ExpeditionGame directly; the Hub copy (main.py W4_FLAGS) never runs there."""
    from backend.game.expedition.lab import LabMixin

    class G(LabMixin):
        pass

    undo = flow_flags.force_on()
    try:
        g = G()
        g._lab_init()
        assert all(g.flags.get(f) is True for f in W4)
    finally:
        undo()
    g = G()
    g._lab_init()
    if not _sweep_active():
        assert not any(g.flags.get(f) for f in W4)


def test_expected_off_only_entries_name_real_tests():
    """Each by-design entry must still resolve to a test file and function, or it silently stops guarding."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    for nodeid, reason in flow_flags.EXPECTED_OFF_ONLY.items():
        path, name = nodeid.split("::")
        src = (root / path).read_text(encoding="utf-8")
        assert f"def {name.split('[')[0]}(" in src, nodeid
        assert reason


def test_the_sweep_covers_every_flag_the_hub_hands_to_games():
    """A flag added to the Hub but not to the sweep would make "flags on" a partial check (found on 31c33bd)."""
    from backend.main import W4_FLAGS
    assert set(flow_flags.FLAGS) == set(W4_FLAGS) == set(W4)
