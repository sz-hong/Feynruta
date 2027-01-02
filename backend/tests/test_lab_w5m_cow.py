"""W5m B：plan 的玩家工作副本寫入時複製（lab.py `_clone_player`），即時狀態在提交前一律不被動到。

證明分三層：
1. AC-W5M-B1：長途的一般動作不再深複製 log、mistakes、visit、talks、events_mem（CPU 隨旅程增長的來源）。
2. AC-W5M-B2：每一種 plan、每一步：拿到 plan 後先把即時狀態整個深拍下來，再把工作副本的每個欄位（巢狀內容
   也一樣）全部改掉，即時狀態必須和拍下的完全相同；然後丟掉這個 plan（= 交易失敗），重新規劃一次再照常執行。
3. AC-W5M-B3：所有 Box 型的實驗測試（test_lab_*.py 裡不帶參數的函式）重跑一次，每個 plan 建好時檢查：
   工作副本已複製的欄位和即時物件沒有共用的可變物件（events_mem 例外：清單本身獨立，元素是建立後不再修改的
   事件紀錄，整段期間把即時的事件元素換成一改就丟例外的 dict，任何就地修改都會讓測試失敗）。
`current`、`talk` 照舊只換參照（plan 不就地修改它們，舊版就是如此），不在這裡的範圍。
"""
from __future__ import annotations

import copy
import importlib
import inspect
import pathlib

import pytest

from backend.game.expedition import lab as L
from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import EV_OK, Box
from shared.protocol import ExpInteractPayload, ExpLabPayload, EmptyPayload

HERE = pathlib.Path(__file__).parent
DEEP = L._PLAYER_DEEP
APPEND_ONLY = ("events_mem",)


# ---------------------------------------------------------------- 工具

class _Works:
    """記下這段期間建立的每個 _Work（plan 的工作副本）。"""

    def __init__(self, monkeypatch):
        self.items: list = []
        orig = L._Work.__init__
        works = self.items

        def init(w, g):
            orig(w, g)
            works.append(w)
        monkeypatch.setattr(L._Work, "__init__", init)

    def take(self) -> list:
        out, self.items[:] = list(self.items), []
        return out


def _live_state(g) -> dict:
    players = {("p", u): p for u, p in g.players.items()}
    players.update({("g", u): p for u, p in g._gone.items()})
    return copy.deepcopy({k: {f: v for f, v in p.__dict__.items() if not f.startswith("_cow")}
                          for k, p in players.items()})


SENTINEL = "w5m-scribble"


def _scribble(v):
    """把一個值的每一層都改掉（就地）。回傳替代值（不可變的值換成 SENTINEL）。"""
    if isinstance(v, dict):
        for k in list(v):
            v[k] = _scribble(v[k])
        v[SENTINEL] = SENTINEL
        return v
    if isinstance(v, list):
        for i in range(len(v)):
            v[i] = _scribble(v[i])
        v.append(SENTINEL)
        return v
    if isinstance(v, set):
        v.add(SENTINEL)
        return v
    return SENTINEL


def _scribble_clone(c) -> None:
    for f in DEEP:
        val = getattr(c, f)                       # 第一次讀：寫入時複製
        if f in APPEND_ONLY:                      # 只 append 的清單：改清單本身（加、刪、換元素）
            val.append({SENTINEL: 1})
            if len(val) > 1:
                del val[0]
                val[0] = {SENTINEL: 2}
            continue
        _scribble(val)
    for f in ("hp", "lights", "peak", "x", "z", "visit_lights", "event_seq", "chest_count"):
        setattr(c, f, -7)


def _probe(b, works, build):
    """build() 回傳一個 plan：拍下即時狀態 → 改掉所有工作副本 → 即時狀態不變 → 丟掉 plan，重新規劃並執行。"""
    works.take()
    before = _live_state(b.g)
    plan = build()
    assert isinstance(plan, LabPlan), plan
    for w in works.take():
        for c in w.players.values():
            _scribble_clone(c)
    assert _live_state(b.g) == before, "a working copy shares state with the live player"
    again = build()                               # 交易失敗後重新規劃
    return b.run(again)


def _lab_plan(b, user, action, lab_id=None, **kw):
    lab_id = lab_id or b.lab_id(user)
    return lambda: b.g.handle(user, "EXP_LAB", ExpLabPayload(lab_id=lab_id, action_id=f"a{next(b._aid)}",
                                                            action=action, **kw))


def _move_plan(b, user, value):
    return lambda: b.g.handle(user, "EXP_LAB", ExpLabPayload(lab_id=b.lab_id(user), action_id=f"a{next(b._aid)}",
                                                            action="move", control_id="sun", value_id=value,
                                                            rev=b.rev(user)))


def _interact_plan(b, user, path):
    return lambda: b.g.handle(user, "EXP_INTERACT", ExpInteractPayload(encounter_id=b.enc_id, path=path))


def _leave_plan(b, user):
    return lambda: b.g.handle(user, "EXP_LEAVE_ENCOUNTER", EmptyPayload())


def _long_visit(p, n=400):
    """長途：日誌、錯題、這一趟的紀錄與事件都很多，而且有巢狀內容。"""
    p.log = [{"t": i, "text": f"log {i}", "tags": ["a", "b"]} for i in range(200)]
    p.mistakes = [{"concept_id": f"c{i}", "point_id": f"p{i}", "prompt": "q", "wrong": None, "repaired": i % 2 == 0,
                   "seen": [i]} for i in range(30)]
    p.visit = [{"item_id": f"q{i}", "ok": True, "conf": 2, "path": ["a"]} for i in range(n)]
    p.talks = [{"v": i, "kind": "again", "w": {"n": i}} for i in range(n // 10)]
    p.events_mem = [{"verb": "observed", "event_id": f"e{i}", "visit_id": p.visit_id, "username": p.user,
                     "detail": {"obs": [i]}} for i in range(n)]


# ---------------------------------------------------------------- AC-W5M-B1

def test_ac_w5m_b1_a_lab_move_on_a_long_visit_does_not_deep_copy_the_growing_fields(monkeypatch):
    b = Box(("alice",))
    p = b.p("alice")
    p.lights = p.peak = 5
    b.interact("alice", "solo_lab")
    b.lab("alice", "predict", choice_id="inside", level=3)
    _long_visit(p)
    grow = {id(getattr(p, f)): f for f in ("log", "mistakes", "visit", "talks", "events_mem")}
    copied: list[str] = []
    real = copy.deepcopy

    def spy(x, memo=None, _nil=[]):
        if memo is None and id(x) in grow:
            copied.append(grow[id(x)])
        return real(x, memo) if memo is not None else real(x)
    monkeypatch.setattr(L.copy, "deepcopy", spy)
    r = b.move("alice", "a45")
    assert "result" not in r
    assert copied == [], f"deep-copied on every action: {copied}"


# ---------------------------------------------------------------- AC-W5M-B2

def test_ac_w5m_b2_solo_flow_every_plan_scribbled_working_copies_leave_live_state_untouched(monkeypatch):
    works = _Works(monkeypatch)
    b = Box(("alice",))
    p = b.p("alice")
    p.lights = p.peak = 5
    p.hp = 10
    _long_visit(p, 50)
    _probe(b, works, _interact_plan(b, "alice", "solo_lab"))
    _probe(b, works, _lab_plan(b, "alice", "predict", choice_id="outside", level=2))
    _probe(b, works, _move_plan(b, "alice", "a45"))
    r = _probe(b, works, _move_plan(b, "alice", "a60"))                 # 正午：答錯結算，錯題 +1
    assert r["result"]["verdict"] == "wrong"
    r = _probe(b, works, _lab_plan(b, "alice", "evidence", item_id="sa-p2-ev", choice_ids=EV_OK))
    vid = r["private"]["variant"]["item_id"]
    r = _probe(b, works, _lab_plan(b, "alice", "transfer", item_id=vid, choice_ids=["b_09"]))
    assert r["result"]["transfer"]["verdict"] == "ok"
    _probe(b, works, _leave_plan(b, "alice"))
    assert b.enc_id in b.p("alice").done


def test_ac_w5m_b2_group_flow_join_start_leave_continue_and_timers(monkeypatch):
    works = _Works(monkeypatch)
    b = Box(("amy", "ben", "dee"))
    for u in ("amy", "ben", "dee"):
        _long_visit(b.p(u), 30)
    _probe(b, works, _interact_plan(b, "amy", "group_lab"))
    lab = b.lab_id("amy")
    _probe(b, works, _lab_plan(b, "ben", "join", lab_id=lab))
    _probe(b, works, _lab_plan(b, "dee", "join", lab_id=lab))
    _probe(b, works, _lab_plan(b, "amy", "start", lab_id=lab))
    b.clock.advance(2)
    _probe(b, works, _lab_plan(b, "amy", "predict", choice_id="inside", level=2))
    _probe(b, works, _leave_plan(b, "amy"))                             # 鎖定後離組：凍結、暫存
    _probe(b, works, _lab_plan(b, "ben", "predict", choice_id="outside", level=1))
    b.deliver(b.g.on_disconnect("dee"))
    b.clock.advance(3600)                                               # 伺服器端轉移（計時器的 plan）
    for _ in range(10):
        nd = b.g.next_deadline()
        if nd is None or nd > b.clock.t:
            break
        works.take()
        before = _live_state(b.g)
        its = b.g.on_timer(b.clock.t)
        plans = [it for it in its if isinstance(it, LabPlan)]
        for w in works.take():
            for c in w.players.values():
                _scribble_clone(c)
        assert _live_state(b.g) == before
        if not plans:
            b.deliver(its)
            continue
        # 交易失敗：計時器會再觸發同一個轉移；重新規劃並執行
        for it in b.g.on_timer(b.clock.t):
            b.run(it) if isinstance(it, LabPlan) else b.deliver([it])


def test_ac_w5m_b2_continue_solo_and_roles_when_flags_are_on(monkeypatch):
    works = _Works(monkeypatch)
    b = Box(("amy", "ben"))
    b.g.flags.update({"lab_continue_solo": True, "lab_roles": True})
    _probe(b, works, _interact_plan(b, "amy", "group_lab"))
    lab = b.lab_id("amy")
    _probe(b, works, _lab_plan(b, "ben", "join", lab_id=lab))
    _probe(b, works, _lab_plan(b, "amy", "start", lab_id=lab))
    b.clock.advance(2)
    _probe(b, works, _lab_plan(b, "amy", "predict", choice_id="inside", level=3))
    _probe(b, works, _lab_plan(b, "amy", "continue_solo", lab_id=lab))
    r = _probe(b, works, _move_plan(b, "amy", "a45"))
    assert r is not None


def test_ac_w5m_b2_failed_commit_after_writes_leaves_live_state_untouched(monkeypatch):
    """writes 讀存檔（save）之後交易失敗：即時狀態不變，重新規劃的結果和沒失敗過一樣。"""
    b = Box(("alice",))
    p = b.p("alice")
    p.lights = p.peak = 5
    _long_visit(p, 40)
    b.interact("alice", "solo_lab")
    b.lab("alice", "predict", choice_id="outside", level=2)
    b.move("alice", "a45")
    before = _live_state(b.g)
    plan = b.g.handle("alice", "EXP_LAB", ExpLabPayload(lab_id=b.lab_id("alice"), action_id="x1", action="move",
                                                        control_id="sun", value_id="a60", rev=b.rev("alice")))

    class Boom(Exception):
        pass

    class Tx:
        def save_expedition(self, *a):
            pass

        def add_evidence(self, row):
            raise Boom()

        def __getattr__(self, name):
            return lambda *a, **kw: None
    with pytest.raises(Boom):
        plan.writes(Tx())
    assert _live_state(b.g) == before
    r = b.move("alice", "a60")
    assert r["result"]["verdict"] == "wrong" and p.lights == 4


# ---------------------------------------------------------------- AC-W5M-B3

class CowLeak(Exception):
    """工作副本和即時狀態共用了可變物件，或事件紀錄被就地修改（和被包裝測試自己的 AssertionError 分開）。"""


class _Tripwire(dict):
    """事件紀錄建立後不再修改：任何就地修改都丟例外。"""

    def _no(self, *a, **kw):
        raise CowLeak("an events_mem record was mutated in place")
    __setitem__ = __delitem__ = update = pop = popitem = clear = setdefault = _no

    def __ior__(self, other):
        self._no()

    def __deepcopy__(self, memo):
        return _Tripwire(copy.deepcopy(dict(self), memo))


def _walk_ids(v, out: set, skip_elements: bool = False) -> None:
    if isinstance(v, (dict, list, set)):
        if id(v) in out:
            return
        out.add(id(v))
        if skip_elements:
            return
        for x in (v.values() if isinstance(v, dict) else v):
            _walk_ids(x, out)


def _check_disjoint(g, w) -> None:
    live_ids: set = set()
    for p in list(g.players.values()) + list(g._gone.values()):
        for f in DEEP:
            if f in p.__dict__:
                _walk_ids(p.__dict__[f], live_ids, skip_elements=f in APPEND_ONLY)
        em = p.__dict__.get("events_mem")
        if em:
            em[:] = [e if isinstance(e, _Tripwire) else _Tripwire(e) for e in em]
    for c in w.players.values():
        for f in DEEP:
            if f not in c.__dict__:
                continue                                    # 沒碰過：拿不到即時物件
            mine: set = set()
            _walk_ids(c.__dict__[f], mine, skip_elements=f in APPEND_ONLY)
            shared = mine & live_ids
            if shared:
                raise CowLeak(f"{c.user}.{f} shares a mutable object with live state")


def _box_tests():
    out = []
    for path in sorted(HERE.glob("test_lab_*.py")):
        if path.stem in ("test_lab_w5m_cow",):
            continue
        mod = importlib.import_module(f"backend.tests.{path.stem}")
        for name, fn in vars(mod).items():
            if (name.startswith("test_") and inspect.isfunction(fn) and fn.__module__ == mod.__name__
                    and not inspect.iscoroutinefunction(fn) and not inspect.signature(fn).parameters):
                out.append(pytest.param(fn, f"backend/tests/{path.name}::{name}", id=f"{path.stem}::{name}"))
    return out


@pytest.mark.parametrize("case,nodeid", _box_tests())
def test_ac_w5m_b3_every_box_plan_keeps_working_copies_disjoint_from_live_state(case, nodeid, monkeypatch, request):
    from backend.tests.flow_flags import EXPECTED_OFF_ONLY, _wanted
    w4_flags_forced = "backend.tests.flow_flags" in request.config.pluginmanager._name2plugin and _wanted(request.config)
    orig = L.LabMixin._plan

    def checked(self, w, reply, outbound):
        _check_disjoint(self, w)
        return orig(self, w, reply, outbound)
    monkeypatch.setattr(L.LabMixin, "_plan", checked)
    if w4_flags_forced and nodeid in EXPECTED_OFF_ONLY:      # 被包裝的測試在旗標開啟時本來就不成立：只看工作副本
        try:
            case()
        except CowLeak:
            raise
        except AssertionError:
            pass
        return
    case()
