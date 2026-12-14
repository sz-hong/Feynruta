"""試玩指標純函式（SPEC-EXP-LEARN §7；SPEC-JOURNEY §5）。

AC-EAI-11a、11b、11c 的計算部分；AC-JNY-01、AC-JNY-05 的計算部分；分層與 <5 人不單獨報告；
以隊伍為單位的 bootstrap 區間；探針作答率與正確率；「變快但遷移下降」判定。
所有時間以 t0 起算的秒數給定 occurred_at，不用時鐘。"""
from __future__ import annotations

from backend.learning.events import validate_event
from backend.learning.metrics import (contacts, continuation_stats, faster_but_transfer_drop, first_minute,
                                      leave_latency, playtest_summary, probe_metrics, return_visits,
                                      suppress_small, team_bootstrap_ci, voluntary_extra)
from backend.tests.learning_builders import T0, Visit, at, lab

H = 3600


def _check(*visits):
    out = []
    for v in visits:
        for e in v.events:
            validate_event(e)
        out += v.events
    return out


# ---------------------------------------------------------------- AC-EAI-11a

def _scenario_11a():
    jia = Visit("jia", 1)
    jia.add("encounter_entered", 60, encounter_id="e1", path="solo_lab", resume=False)
    jia.add("encounter_left", 63, encounter_id="e1", left_reason="close")
    jia.add("encounter_entered", 100, encounter_id="e1", path="solo_lab", resume=False)
    jia.add("encounter_left", 105, encounter_id="e1", left_reason="disconnect")
    jia.add("encounter_entered", 125, encounter_id="e1", path="solo_lab", resume=True)
    jia.add("manipulated", 128, encounter_id="e1", lab_id=lab(1), control_id="sun", value_id="s1")
    jia.predicted(127, 1, "ok", 2, settled=129)
    jia.add("revealed", 129, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked")
    jia.add("encounter_left", 140, encounter_id="e1", left_reason="close")
    jia.add("encounter_entered", 200, encounter_id="e1", path="solo_lab", resume=False)
    yi = Visit("yi", 2)
    yi.add("encounter_entered", 30, encounter_id="e1", path="solo_lab", resume=False)
    yi.add("encounter_left", 50, encounter_id="e1", left_reason="close")
    bing = Visit("bing", 3)                       # 站在旁邊，沒有按 Enter
    return _check(jia, yi, bing)


def test_ac_eai_11a_contacts_and_dwell_times():
    cs = contacts(_scenario_11a())
    assert sorted(c["user"] for c in cs) == ["jia", "yi"]
    s = playtest_summary(cs)
    assert (s["contacts"], s["submitted"]["num"], s["submitted"]["rate"]) == (2, 1, 0.5)
    assert (s["unsubmitted"]["num"], s["unsubmitted"]["rate"]) == (1, 0.5)
    assert s["observed"]["num"] == 0
    jia = next(c for c in cs if c["user"] == "jia")
    assert jia["first_action_s"] == 10.0 and jia["first_feedback_s"] == 12.0
    yi = next(c for c in cs if c["user"] == "yi")
    assert yi["first_action_s"] is None and yi["first_feedback_s"] is None
    assert s["first_action"] == {"n": 1, "median": 10.0, "p90": 10.0}      # 乙不補 0
    assert s["first_feedback"] == {"n": 1, "median": 12.0, "p90": 12.0}


# ---------------------------------------------------------------- AC-EAI-11c

T = 30


def _scenario_11c():
    jia, yi = Visit("jia", 1), Visit("yi", 2)
    for v in (jia, yi):
        v.add("encounter_entered", 0, encounter_id="e1", path="group_lab", resume=False)
    jia.predicted(5, 1, "ok", 2, settled=40, group_size=2)
    yi.add("skipped", T, encounter_id="e1", lab_id=lab(1), group_size=2, skip_reason="predict_timeout")
    jia.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="locked",
            ready_at=at(T), group_size=2)
    yi.add("revealed", 40, encounter_id="e1", lab_id=lab(1), covers_item_ids=["i1"], revealed_as="observing",
           ready_at=at(T), group_size=2)
    jia.evidence(50, 1, 1, "ok", "done")
    jia.add("encounter_left", 60, encounter_id="e1", left_reason="close")
    yi.add("encounter_left", 60, encounter_id="e1", left_reason="close")
    jia.add("gate_reached", 300, zone=1)
    jia.add("encounter_entered", 320, encounter_id="chest1", path="talk", resume=False)
    jia.answered(321, 9, "ok", 1, item_id="chest-q", encounter_id="chest1")
    bing = Visit("bing", 3)
    bing.add("encounter_entered", 0, encounter_id="e1", path="solo_lab", resume=False)
    bing.add("encounter_left", 20, encounter_id="e1", left_reason="close")
    ding = Visit("ding", 4)
    ding.add("gate_reached", 400, zone=1)
    ding.add("encounter_entered", 410, encounter_id="boss1", path="talk", resume=False)
    return _check(jia, yi, bing, ding)


def test_ac_eai_11c_trichotomy_timeout_wait_and_strata():
    ev = _scenario_11c()
    cs = [c for c in contacts(ev) if c["encounter_id"] == "e1"]
    s = playtest_summary(cs)
    assert (s["submitted"]["num"], s["observed"]["num"], s["unsubmitted"]["num"]) == (1, 1, 1)
    assert s["unsubmitted"]["rate"] == 0.33
    assert s["timeouts"] == {"predict_timeout": 1, "chose_observe": 0, "group_contacts": 2, "rate": 0.5}
    assert s["wait"] == {"n": 1, "median": 25.0, "p90": 25.0}
    assert s["strata"][2] == {"contacts": 2, "submitted": 1, "users": 2}
    assert s["strata"][1] == {"contacts": 1, "submitted": 0, "users": 1}
    yi = next(c for c in cs if c["user"] == "yi")
    assert yi["category"] == "observed"
    jia = next(c for c in cs if c["user"] == "jia")
    assert jia["done_s"] == 50.0


def test_ac_eai_11c_voluntary_extra_after_gate():
    ev = _scenario_11c()
    r = voluntary_extra(ev, excluded_encounters={"boss1", "elder1"})
    assert (r["num"], r["den"], r["rate"]) == (1, 2, 0.5)


def test_restart_closed_is_not_observing():
    v = Visit("amy", 1)
    v.add("encounter_entered", 0, encounter_id="e1", path="group_lab", resume=False)
    v.add("skipped", 30, encounter_id="e1", lab_id=lab(1), group_size=2, skip_reason="restart_closed")
    c = contacts(_check(v))[0]
    assert c["category"] == "unsubmitted"


# ---------------------------------------------------------------- 分層：不足 5 人不單獨報告（§6、PM Q14）

def test_suppress_small_strata():
    strata = {1: {"contacts": 7, "submitted": 3, "users": 6}, 2: {"contacts": 4, "submitted": 4, "users": 4}}
    out = suppress_small(strata)
    assert out[1] == strata[1]
    assert out[2] == {"suppressed": True}


# ---------------------------------------------------------------- 離組續做、離開回應延遲

def test_continuation_and_interrupted():
    jia = Visit("jia", 1)
    jia.add("encounter_entered", 10, encounter_id="e1", path="solo_lab", resume=True, lab_id=lab(9))
    jia.add("revealed", 30, encounter_id="e1", lab_id=lab(9), covers_item_ids=["i1"], revealed_as="locked")
    jia.add("encounter_left", 45, encounter_id="e1", left_reason="leave")
    yi = Visit("yi", 2)
    yi.add("encounter_entered", 10, encounter_id="e1", path="solo_lab", resume=True, lab_id=lab(8))
    yi.add("encounter_left", 20, encounter_id="e1", left_reason="disconnect")
    yi.add("visit_ended", 140, end_reason="grace_expired")
    r = continuation_stats(_check(jia, yi), continuation_labs={lab(9), lab(8)})
    assert r["total"] == {"n": 1, "median": 35.0, "p90": 35.0}
    assert r["reveal_to_wrap"] == {"n": 1, "median": 15.0, "p90": 15.0}
    assert r["interrupted"] == 1


def test_leave_latency_ms():
    pairs = [(at(10), at(10.120)), (at(20), at(20.080)), (at(30), at(30.400))]
    r = leave_latency(pairs, never_left=2)
    assert r == {"n": 3, "median": 120.0, "p90": 400.0, "never_left": 2}


# ---------------------------------------------------------------- AC-EAI-11b 次日回訪

def _first_landers(m4=False):
    vs = []
    jia = Visit("jia", 1, start=0)
    jia2 = Visit("jia", 11, start=25 * H, entry_source="self" if m4 else "unknown")
    jia2.add("first_action", 25 * H + 30)
    yi = Visit("yi", 2, start=0)
    yi2 = Visit("yi", 12, start=30 * H, entry_source="assigned" if m4 else "unknown")
    yi2.add("first_action", 30 * H + 30)
    bing = Visit("bing", 3, start=0)
    ding = Visit("ding", 4, start=90 * H)                 # 只觀察了 10 小時
    wu = Visit("wu", 5, start=0)
    wu2 = Visit("wu", 15, start=26 * H)
    vs = [jia, jia2, yi, yi2, bing, ding, wu, wu2]
    return _check(*vs)


def test_ac_eai_11b_before_m4_only_interval():
    r = return_visits(_first_landers(), now=_now(100 * H), legacy={("wu", "pk")})
    assert r["den"] == 3
    assert (r["returned"]["num"], r["returned"]["rate"]) == (2, 0.67)
    assert r["by_source"] == {"self": 0, "assigned": 0, "unknown": 2}
    assert r["spontaneous"] is None and r["spontaneous_interval"] == [0.0, 0.67]
    assert r["unknown_note"] == 2


def test_ac_eai_11b_after_m4_converges():
    r = return_visits(_first_landers(m4=True), now=_now(100 * H), legacy={("wu", "pk")})
    assert r["spontaneous"] == {"num": 1, "den": 3, "rate": 0.33}
    assert r["by_source"] == {"self": 1, "assigned": 1, "unknown": 0}
    assert r["spontaneous_interval"] == [0.33, 0.33]


def _now(seconds):
    from datetime import timedelta
    return T0 + timedelta(seconds=seconds)


# ---------------------------------------------------------------- AC-JNY-05

def test_ac_jny_05_one_person_once_and_effective():
    a = Visit("amy", 1, start=0)
    b = Visit("amy", 2, start=25 * H)
    c = Visit("amy", 3, start=26 * H)
    d = Visit("amy", 4, start=30 * H)
    d.add("first_action", 30 * H + 40)
    r = return_visits(_check(a, b, c, d), now=_now(60 * H))
    assert r["den"] == 1 and r["returned"]["num"] == 1
    assert r["effective"]["num"] == 1
    assert r["spontaneous"] is None                       # 自發性未知，不當 D1 通過
    a2 = Visit("amy", 1, start=0)
    b2 = Visit("amy", 2, start=25 * H)
    b2.add("visit_ended", 25 * H + 5, end_reason="leave")   # 只有開場就離開
    r2 = return_visits(_check(a2, b2), now=_now(60 * H))
    assert r2["returned"]["num"] == 1 and r2["effective"]["num"] == 0


def test_day7_window():
    a = Visit("amy", 1, start=0)
    b = Visit("amy", 2, start=170 * H)
    b.add("first_action", 170 * H + 10)
    r = return_visits(_check(a, b), now=_now(200 * H), window_h=(168, 192))
    assert r["den"] == 1 and r["returned"]["num"] == 1 and r["effective"]["num"] == 1
    r = return_visits(_check(a, b), now=_now(191 * H), window_h=(168, 192))
    assert r["den"] == 0


# ---------------------------------------------------------------- AC-JNY-01 第一分鐘

def test_ac_jny_01_first_minute():
    jia = Visit("jia", 1, start=0)
    jia.add("first_action", 20)                           # 交奇花
    yi = Visit("yi", 2, start=0)
    yi.add("visit_ended", 15, end_reason="leave")
    bing = Visit("bing", 3, start=0)
    bing.add("encounter_entered", 60, encounter_id="e1", path="solo_lab", resume=False)
    bing.add("first_action", 65)                          # 65 秒才放旗
    ding = Visit("ding", 4, start=100)                    # 在線僅 40 秒、沒有動作、仍在進行
    ev = _check(jia, yi, bing, ding)
    r = first_minute(ev, now=_now(140))
    assert (r["acted"]["num"], r["acted"]["den"]) == (1, 3)
    assert r["pending"] == 1
    assert r["time_to_first_action"] == {"n": 2, "median": 42.5, "p90": 65.0}
    # 未接觸日影盤者不入村民提交分母
    assert [c["user"] for c in contacts(ev)] == ["bing"]


# ---------------------------------------------------------------- 探針（§7.3）

def test_probe_rate_and_accuracy():
    a = Visit("amy", 1)
    a.add("probe_offered", 50, encounter_id="e1", item_id="probe1", probe_outcome="answered",
          event_id=f"{a.visit_id}:probe_offered:probe1")
    a.predicted(52, 1, "ok", 2, item_id="probe1", context_id="probe-ctx")
    b = Visit("bob", 2)
    b.add("probe_offered", 50, encounter_id="e1", item_id="probe1", probe_outcome="skipped",
          event_id=f"{b.visit_id}:probe_offered:probe1")
    c = Visit("cat", 3)
    c.add("probe_offered", 50, encounter_id="e1", item_id="probe1", probe_outcome="answered",
          event_id=f"{c.visit_id}:probe_offered:probe1")
    c.predicted(52, 3, "partial", 2, item_id="probe1", context_id="probe-ctx")
    d = Visit("dan", 4)
    d.add("probe_offered", 50, encounter_id="e1", item_id="probe1", probe_outcome="answered",
          event_id=f"{d.visit_id}:probe_offered:probe1")
    d.predicted(52, 4, "ok", 2, item_id="probe1", context_id="probe-ctx", assistance=["hint"])
    r = probe_metrics(_check(a, b, c, d), probe_items={"probe1"})
    assert r["answer_rate"] == {"num": 3, "den": 4, "rate": 0.75}
    assert r["accuracy"] == {"num": 1, "den": 2, "rate": 0.5}
    assert r["assisted"] == 1


# ---------------------------------------------------------------- 隊伍 bootstrap、變快但遷移下降

def test_team_bootstrap_ci_deterministic_and_bounds():
    units = {"t1": (3, 4), "t2": (1, 4), "t3": (4, 4), "t4": (2, 4)}
    a = team_bootstrap_ci(units, n_boot=500, seed=7)
    b = team_bootstrap_ci(units, n_boot=500, seed=7)
    assert a == b and 0.0 <= a[0] <= 10 / 16 <= a[1] <= 1.0
    assert team_bootstrap_ci({}, seed=1) is None
    assert team_bootstrap_ci({"t1": (2, 4)}, seed=1) == (0.5, 0.5)


def test_faster_but_transfer_drop():
    lab_arm = {"completion_median": 40.0, "probe_rate": 0.50, "transfer_rate": 0.6, "observe_unsub_rate": 0.20}
    text_arm = {"completion_median": 60.0, "probe_rate": 0.62, "transfer_rate": 0.6, "observe_unsub_rate": 0.15}
    r = faster_but_transfer_drop(lab_arm, text_arm)
    assert r == {"faster": True, "transfer_drop": True, "pause_expansion": True, "faster_invalid": False}
    r = faster_but_transfer_drop({**lab_arm, "probe_rate": 0.60, "observe_unsub_rate": 0.30}, text_arm,
                                 prev_transfer=0.75)
    assert r == {"faster": False, "transfer_drop": True, "pause_expansion": True, "faster_invalid": True}
