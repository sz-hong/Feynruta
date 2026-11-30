"""interfaces §5.7：GameState.learning_update、validate() 的 single_bet、LearningView、CalibrationChart、大廳按鈕。"""
from __future__ import annotations

import importlib
import inspect
import os
import pkgutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from client.rules.validate import ValidationContext, validate  # noqa: E402
from client.state.game_state import GameState  # noqa: E402
from shared.protocol import server_message  # noqa: E402

UPDATE = {"xp_awarded": [{"reason": "review", "amount": 4}],
          "new_badges": [{"code": "flipper", "name": "錯題翻轉", "tier": "bronze"}],
          "lesson_added": 1,
          "stage_changes": [{"pack_id": "test-pack", "chapter_id": "ch1", "from": "novice", "to": "transition"}]}


def raw(t, p=None):
    return {"type": t, "req_id": None, "payload": p or {}}


# ======================================================================
# protocol / GameState
# ======================================================================

def test_learning_update_is_server_type():
    m = server_message("LEARNING_UPDATE", UPDATE)
    assert m["type"] == "LEARNING_UPDATE" and m["payload"] == UPDATE


def test_learning_update_initially_none():
    assert GameState().learning_update is None


def test_learning_update_applied():
    st = GameState()
    st.user = "alice"
    changed = st.apply(raw("LEARNING_UPDATE", UPDATE))
    assert "learning_update" in changed
    assert st.learning_update == UPDATE


def test_single_bet_context_from_assignment():
    st = GameState()
    st.user = "alice"
    st.apply(raw("GAME_START", {"concepts": [{"concept_id": "c1", "title": "一", "point_count": 3}],
                                "teams": {"A": ["alice"], "B": ["AI學徒B"]}, "order": ["c1"]}))
    st.apply(raw("ASSIGNMENT", {"concept_id": "c1", "stage": "expert", "bet_mode": "single", "sampled": None,
                                "primer": None,
                                "points": [{"point_id": "p1", "name": None}, {"point_id": "p2", "name": None},
                                           {"point_id": "p3", "name": None}]}))
    st.apply(raw("STEP", {"step": "BET", "concept_id": "c1", "actors": ["alice"]}))
    ctx = st.to_validation_context()
    assert ctx.single_bet is True
    ok = {"concept_id": "c1", "stage": "pre", "bets": [{"point_id": "*", "level": 2}]}
    assert validate("BET", ok, ctx) is None


def test_per_point_context_from_assignment():
    st = GameState()
    st.user = "alice"
    st.apply(raw("ASSIGNMENT", {"concept_id": "c1", "stage": "novice", "bet_mode": "per_point", "sampled": None,
                                "primer": None, "points": [{"point_id": "p1", "name": "一"}]}))
    st.apply(raw("STEP", {"step": "BET", "concept_id": "c1", "actors": ["alice"]}))
    assert st.to_validation_context().single_bet is False


# ======================================================================
# validate: single_bet
# ======================================================================

def ctx(single_bet, step="BET", **kw):
    base = dict(me="a1", my_team="A", step=step, actors=["a1"], assigned_points=["p1", "p2", "p3"],
                point_count=3, submitted_steps=set(), hints_left=2, hinted_points=set(), stone_teams={},
                asked_own=False, must_asked_on_opponent=False, flags_moved=False, single_bet=single_bet)
    base.update(kw)
    return ValidationContext(**base)


def bet(bets, stage="pre"):
    return {"concept_id": "c1", "stage": stage, "bets": bets}


def test_single_bet_default_false():
    c = ValidationContext(me="a1", my_team="A", step="BET", actors=["a1"])
    assert c.single_bet is False


@pytest.mark.parametrize("level", [1, 2, 3])
def test_single_bet_star_ok(level):
    assert validate("BET", bet([{"point_id": "*", "level": level}]), ctx(True)) is None
    assert validate("BET", bet([{"point_id": "*", "level": level}], "post"), ctx(True, step="REBET")) is None


@pytest.mark.parametrize("bets", [
    [],
    [{"point_id": "*", "level": 2}, {"point_id": "*", "level": 2}],
    [{"point_id": "p1", "level": 2}, {"point_id": "p2", "level": 2}, {"point_id": "p3", "level": 2}],
    [{"point_id": "p1", "level": 2}],
    [{"point_id": "*", "level": 2}, {"point_id": "p1", "level": 2}],
    [{"point_id": "*", "level": 0}],
    [{"point_id": "*", "level": 4}],
])
def test_single_bet_invalid(bets):
    assert validate("BET", bet(bets), ctx(True)) == "INVALID_MESSAGE"


def test_per_point_rejects_star():
    assert validate("BET", bet([{"point_id": "*", "level": 2}]), ctx(False)) == "INVALID_MESSAGE"
    full = [{"point_id": p, "level": 2} for p in ("p1", "p2", "p3")]
    assert validate("BET", bet(full), ctx(False)) is None


def test_single_bet_still_checks_step_and_actor():
    good = bet([{"point_id": "*", "level": 2}])
    assert validate("BET", good, ctx(True, step="EXPLAIN")) == "WRONG_STEP"
    assert validate("BET", good, ctx(True, actors=["b1"])) == "NOT_YOUR_TURN"
    assert validate("BET", good, ctx(True, paused=True)) == "SESSION_PAUSED"


# ======================================================================
# Qt widgets
# ======================================================================

def _ui_classes(name):
    """在 client.ui（含子模組）中找出名為 name 的類別。"""
    import client.ui as ui

    found = []
    for mod in pkgutil.walk_packages(ui.__path__, ui.__name__ + "."):
        try:
            m = importlib.import_module(mod.name)
        except Exception:  # noqa: BLE001
            continue
        obj = getattr(m, name, None)
        if inspect.isclass(obj) and obj not in found:
            found.append(obj)
    return found


def _main_window(qtbot):
    from client.app import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    return win


def test_learning_view_object_name(qtbot):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QWidget

    win = _main_window(qtbot)
    view = win.findChild(QWidget, "LearningView")
    if view is None:
        classes = _ui_classes("LearningView")
        assert classes, "LearningView not found (neither as MainWindow child nor in client.ui)"
        view = classes[0]()
        qtbot.addWidget(view)
    assert view.objectName() == "LearningView"


def test_learning_view_tabs(qtbot):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QTabWidget, QWidget

    win = _main_window(qtbot)
    view = win.findChild(QWidget, "LearningView")
    if view is None:
        view = _ui_classes("LearningView")[0]()
        qtbot.addWidget(view)
    tabs = view if isinstance(view, QTabWidget) else view.findChild(QTabWidget)
    assert tabs is not None
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    for want in ("歷史", "歷程", "獎章", "複習"):
        assert any(want in t for t in labels), labels


# spec: §5.6 profile「calibration_curve:[{session_id, ended_at, average}]」——校準曲線唯一有定義的資料格式
CURVE = [
    {"session_id": 1, "ended_at": "2026-01-05T08:00:00+00:00", "average": 1.0},
    {"session_id": 2, "ended_at": "2026-01-06T08:00:00+00:00", "average": -0.5},
    {"session_id": 5, "ended_at": "2026-01-12T08:00:00+00:00", "average": 2.5},
]


def test_calibration_chart_with_data(qtbot):
    pytest.importorskip("PySide6")
    classes = _ui_classes("CalibrationChart")
    assert classes, "CalibrationChart not found in client.ui"
    cls = classes[0]
    try:
        chart = cls(CURVE)
    except TypeError:
        # spec 未定建構參數：退而以無參數建構，再以 set_* 方法給資料
        chart = cls()
        setter = next((getattr(chart, n) for n in ("set_data", "set_curve", "set_points", "setData")
                       if hasattr(chart, n)), None)
        assert setter is not None, "CalibrationChart accepts neither data in __init__ nor a set_data method"
        setter(CURVE)
    qtbot.addWidget(chart)
    chart.resize(320, 200)
    chart.show()
    qtbot.wait(20)
    assert not chart.grab().isNull()


def test_calibration_chart_empty(qtbot):
    pytest.importorskip("PySide6")
    classes = _ui_classes("CalibrationChart")
    assert classes
    try:
        chart = classes[0]([])
    except TypeError:
        chart = classes[0]()
    qtbot.addWidget(chart)
    chart.show()
    qtbot.wait(10)
    chart.grab()


def _buttons_with(win, text):
    from PySide6.QtWidgets import QAbstractButton

    return [b for b in win.findChildren(QAbstractButton) if text in b.text()]


def test_lobby_has_solo_and_learning_buttons(qtbot):
    pytest.importorskip("PySide6")
    win = _main_window(qtbot)
    assert _buttons_with(win, "速橋"), "no 速橋 button"
    assert _buttons_with(win, "學習歷程"), "no 學習歷程 button"
