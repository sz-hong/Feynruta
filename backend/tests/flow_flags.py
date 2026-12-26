"""Flags-on sweep: run any test selection with every feature flag forced on (SYNC §12).

Use either form (both are CI-runnable):

    FEYNRUTA_W4_FLAGS_ON=1 python -m pytest -p backend.tests.flow_flags
    python -m pytest -p backend.tests.flow_flags --w4-flags-on

With the plugin selected but neither switch set, it does nothing, so the ordinary
flags-off run is unchanged. When forced on:

* every ``Settings()`` gets the flags in ``FLAGS`` True unless the caller passes the flag as a
  keyword (tests that pin a flag-off side keep it);
* every game's ``flags`` (LabMixin._lab_init) starts with them on, so lab tests that
  build ExpeditionGame without the Hub are swept too (the Hub overwrites from Settings);
* ``FEYNRUTA_<FLAG>=1`` is set, so ``get_settings()`` (production start-up) agrees.

Tests whose flags-off expectation differs by design are listed in ``EXPECTED_OFF_ONLY``;
in the sweep they become strict xfail, so the job stays green, and an entry that starts
passing (behaviour drifted) turns the job red. Every other failure is a finding.
"""
from __future__ import annotations

import functools
import os

import pytest

from backend.config import Settings

ENV = "FEYNRUTA_W4_FLAGS_ON"
FLAGS = ("lab_roles", "lab_continue_solo", "strategy_registry_enabled", "cross_pack_recall",
         "port_cards", "boss_explain_modes", "boss_phases", "fog_followups")


_DEFAULT = "asserts the flags-off default by building Settings()/a game with no flags (SYNC §12)"
_MEMBERS = "AC-LAB-13 members whitelist: lab_roles adds members[].role and has_draft (protocol P1-A)"
_HOLDER = "L08/L12 holder rule: with lab_roles the operator role keeps or passes control (SPEC-COOP roles)"
_PORT = ("the test turns the flag or the extension room off after the players landed; port_cards writes eai_v1.port "
         "at landing (SPEC-JOURNEY). Hub sets both before anyone lands")

EXPECTED_OFF_ONLY = {
    "backend/tests/test_core_config.py::test_g08_flags_default_off_and_env_override": _DEFAULT,
    "backend/tests/test_lab_port_card.py::test_ac_jny_07_flag_off_and_general_room_write_no_port_field": _PORT,
    "backend/tests/test_lab_w5v_shown.py::test_ac_w5v2_3c_general_room_records_nothing_and_save_is_unchanged": _PORT,
    "backend/tests/test_content_strategies.py::test_ext_03p_flag_off_reads_nothing": _DEFAULT,
    "backend/tests/test_content_villagers.py::test_ext_06b_flag_off_by_default": _DEFAULT,
    "backend/tests/test_core_config.py::test_w4_flags_default_off": _DEFAULT,
    "backend/tests/test_core_cross_pack_recall.py::test_flag_off_reads_nothing": _DEFAULT,
    "backend/tests/test_core_cross_pack_recall.py::test_links_come_from_packs_travels_and_follow_the_flag": _DEFAULT,
    "backend/tests/test_lab_villagers.py::test_ac_ext_06b_cross_pack_recall_needs_flag_mutual_link_and_a_valid_source": _DEFAULT,
    "backend/tests/test_lab_w4_guide.py::test_visit_started_carries_features_and_unknown_entry_source":
        "PM-2: visit_started.features lists the room's P1 flags, so it is non-empty when they are on",
    "backend/tests/test_core_lab_wiring.py::test_r4_learning_ctx_is_loaded_before_add_player_outside_the_room_lock":
        "cross_pack_recall adds learning ctx key travel_sources (main.py); the test pins the exact key set",
    "backend/tests/test_lab_group.py::test_ac_lab_13_isolation_canary_choice_never_reaches_teammate_and_chat_is_held": _MEMBERS,
    "backend/tests/test_flow_journey.py::test_ac_flow_01_full_p0_journey_matrix[2]": _MEMBERS,
    "backend/tests/test_flow_journey.py::test_ac_flow_01_full_p0_journey_matrix[3]": _MEMBERS,
    "backend/tests/test_flow_journey.py::test_ac_flow_01_full_p0_journey_matrix[4]": _MEMBERS,
    "backend/tests/test_flow_resilience.py::test_ac_flow_01_offline_takeover_and_reconnect_within_grace": _MEMBERS,
    "backend/tests/test_lab_group.py::test_l12_disconnect_releases_holder_and_keeps_membership": _HOLDER,
    "backend/tests/test_lab_w2b.py::test_l08_holder_is_the_earliest_online_locker_not_the_first_member": _HOLDER,
    "backend/tests/test_flow_resilience.py::test_grace_expiry_departed_settles_once_then_rejoin": _HOLDER,
    "backend/tests/test_flow_resilience.py::test_kick_by_rest_login_is_a_disconnect_and_old_socket_is_dead": _HOLDER,
    "backend/tests/test_flow_resilience.py::test_stale_revision_and_concurrent_take": _HOLDER,
    "backend/tests/test_lab_scenarios.py::test_ac_lab_27_scenario_d_holder_disconnects_two_take_one_wins_one_transaction":
        "AC-LAB-27 " + _HOLDER,
}


def force_on():
    """Patch Settings and the environment; return a callable that undoes both."""
    original = Settings.__init__
    saved_env = {f: os.environ.get("FEYNRUTA_" + f.upper()) for f in FLAGS}

    @functools.wraps(original)
    def __init__(self, *args, **kwargs):
        for f in FLAGS:
            kwargs.setdefault(f, True)
        original(self, *args, **kwargs)

    from backend.game.expedition.lab import LabMixin
    lab_init = LabMixin._lab_init

    @functools.wraps(lab_init)
    def _lab_init(self, *args, **kwargs):
        lab_init(self, *args, **kwargs)
        self.flags = {**self.flags, **{f: True for f in FLAGS}}

    Settings.__init__ = __init__
    LabMixin._lab_init = _lab_init
    for f in FLAGS:
        os.environ["FEYNRUTA_" + f.upper()] = "1"

    def undo():
        Settings.__init__ = original
        LabMixin._lab_init = lab_init
        for f, v in saved_env.items():
            if v is None:
                os.environ.pop("FEYNRUTA_" + f.upper(), None)
            else:
                os.environ["FEYNRUTA_" + f.upper()] = v

    return undo


def pytest_addoption(parser):
    parser.addoption("--w4-flags-on", action="store_true", default=False,
                     help="force every feature flag in FLAGS on for every Settings() in this run")


def _wanted(config) -> bool:
    return bool(config.getoption("--w4-flags-on")) or os.environ.get(ENV, "").strip() in ("1", "true", "on", "yes")


def pytest_configure(config):
    if _wanted(config):
        config._w4_flags_undo = force_on()


def pytest_collection_modifyitems(config, items):
    if not _wanted(config):
        return
    for item in items:
        reason = EXPECTED_OFF_ONLY.get(item.nodeid)
        if reason:
            item.add_marker(pytest.mark.xfail(strict=True, reason="flags-on by design: " + reason))


def pytest_unconfigure(config):
    undo = getattr(config, "_w4_flags_undo", None)
    if undo:
        undo()


def pytest_report_header(config):
    return "W4 flags: forced ON (%s)" % ", ".join(FLAGS) if _wanted(config) else None


@pytest.fixture
def w4_flags_forced(pytestconfig) -> bool:
    """True when this run is the flags-on sweep."""
    return _wanted(pytestconfig)
