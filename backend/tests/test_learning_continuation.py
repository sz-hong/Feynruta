"""§7.2 離組續做至離開的總歷時與「已可過關後自願再接一題」遇到重新連線（encounter_entered {resume: true}）。

SPEC-EXP-LEARN §7「時間」：秒數只累計本人在遭遇內的時間（離線不算）。§7.2：每人、每趟、每個續做實例一個樣本，
停留加總、重疊的進入不重複計；中斷每個實例最多一次；揭曉到收尾每個實例最多一個樣本。
自願再接一題：重連回到關門前就開始的遭遇不是「又進入」。"""
from __future__ import annotations

from backend.learning.events import validate_event
from backend.learning.metrics import continuation_stats, quantiles, voluntary_extra
from backend.tests.learning_builders import Visit, lab

L = lab(9)


def _check(*visits):
    out = []
    for v in visits:
        for e in v.events:
            validate_event(e)
        out += v.events
    return out


def enter(v, t, resume=True, enc="e1", lab_id=L):
    v.add("encounter_entered", t, encounter_id=enc, path="solo_lab", resume=resume, lab_id=lab_id)


def left(v, t, reason="leave", enc="e1", **kw):
    v.add("encounter_left", t, encounter_id=enc, left_reason=reason, **kw)


def reveal(v, t, lab_id=L):
    v.add("revealed", t, encounter_id="e1", lab_id=lab_id, covers_item_ids=["i1"], revealed_as="locked")


def test_drop_and_reconnect_is_one_sample_summing_the_stays():
    v = Visit("jia", 1)
    enter(v, 10)
    left(v, 20, "disconnect")                          # 離線 20–50 不算
    enter(v, 50)
    reveal(v, 55)
    left(v, 70)
    r = continuation_stats(_check(v), {L})
    assert r["total"] == {"n": 1, "median": 30.0, "p90": 30.0}          # 10 + 20
    assert r["reveal_to_wrap"] == {"n": 1, "median": 15.0, "p90": 15.0}
    assert r["interrupted"] == 0


def test_resume_without_a_leave_overlaps_and_is_not_counted_twice():
    """新的登入取代半開的連線：第二筆進入前沒有離開。停留取聯集。"""
    v = Visit("jia", 1)
    enter(v, 10)
    enter(v, 40)
    reveal(v, 45)
    left(v, 60)
    r = continuation_stats(_check(v), {L})
    assert r["total"] == {"n": 1, "median": 50.0, "p90": 50.0}
    assert r["reveal_to_wrap"]["n"] == 1 and r["reveal_to_wrap"]["median"] == 15.0
    assert r["interrupted"] == 0


def test_reveal_to_wrap_counts_only_time_in_the_instance():
    v = Visit("jia", 1)
    enter(v, 10)
    reveal(v, 15)
    left(v, 20, "disconnect")
    enter(v, 50)
    left(v, 60)
    r = continuation_stats(_check(v), {L})
    assert r["reveal_to_wrap"] == {"n": 1, "median": 15.0, "p90": 15.0}  # 5 + 10，不含離線的 30 秒
    assert r["total"]["median"] == 20.0


def test_interrupted_once_per_instance_even_after_earlier_stays():
    v = Visit("jia", 1)
    enter(v, 10)
    left(v, 20, "disconnect")
    enter(v, 50)
    left(v, 60, "disconnect")
    v.add("visit_ended", 200, end_reason="grace_expired")
    r = continuation_stats(_check(v), {L})
    assert r["interrupted"] == 1 and r["total"]["n"] == 0 and r["reveal_to_wrap"]["n"] == 0


def test_never_left_is_interrupted_once():
    v = Visit("jia", 1)
    enter(v, 10)
    enter(v, 30)
    r = continuation_stats(_check(v), {L})
    assert r["interrupted"] == 1 and r["total"]["n"] == 0


def test_recovered_after_disconnect_is_a_sample_not_an_interruption():
    v = Visit("jia", 1)
    enter(v, 10)
    left(v, 20, "disconnect")
    enter(v, 30)
    left(v, 40)
    v.add("visit_ended", 200, end_reason="grace_expired")
    r = continuation_stats(_check(v), {L})
    assert r["interrupted"] == 0 and r["total"]["median"] == 20.0


def test_one_sample_per_instance_and_per_person():
    a, b = Visit("jia", 1), Visit("yi", 2)
    other = lab(8)
    for v in (a, b):
        enter(v, 10)
        left(v, 20, "disconnect")
        enter(v, 25)
        left(v, 30)
    enter(a, 40, enc="e2", lab_id=other)
    left(a, 45, enc="e2")
    # I-6：continue_solo 同時刻原組的離開帶原組的 lab_id，不關本實例
    enter(b, 50, enc="e3", lab_id=lab(7))
    left(b, 50, enc="e3", lab_id=lab(6))
    left(b, 58, enc="e3", lab_id=lab(7))
    r = continuation_stats(_check(a, b), {L, other, lab(7)})
    assert r["total"] == quantiles([15.0, 5.0, 15.0, 8.0])        # jia×2 實例、yi×2 實例


def test_voluntary_extra_resume_of_an_encounter_begun_before_the_gate_is_not_a_new_entry():
    v = Visit("jia", 1)
    v.add("encounter_entered", 0, encounter_id="e1", path="solo_lab", resume=False)
    v.add("encounter_left", 10, encounter_id="e1", left_reason="disconnect")
    v.add("gate_reached", 20, zone=1)
    v.add("encounter_entered", 30, encounter_id="e1", path="solo_lab", resume=True)
    v.answered(31, 9, "ok", 1, item_id="q", encounter_id="e1")
    assert voluntary_extra(_check(v), excluded_encounters=set())["num"] == 0
    w = Visit("yi", 2)                                 # 關門後重新（resume=false）進入同一個遭遇：是「又進入」
    w.add("encounter_entered", 0, encounter_id="e1", path="solo_lab", resume=False)
    w.add("encounter_left", 10, encounter_id="e1", left_reason="close")
    w.add("gate_reached", 20, zone=1)
    w.add("encounter_entered", 30, encounter_id="e1", path="solo_lab", resume=False)
    w.answered(31, 10, "ok", 1, item_id="q", encounter_id="e1")
    x = Visit("bing", 3)                               # 關門後才開始、中途重連：仍是一人次
    x.add("gate_reached", 20, zone=1)
    x.add("encounter_entered", 30, encounter_id="e2", path="solo_lab", resume=False)
    x.add("encounter_left", 32, encounter_id="e2", left_reason="disconnect")
    x.add("encounter_entered", 40, encounter_id="e2", path="solo_lab", resume=True)
    x.answered(41, 11, "ok", 1, item_id="q2", encounter_id="e2")
    r = voluntary_extra(_check(v, w, x), excluded_encounters=set())
    assert (r["num"], r["den"]) == (2, 3)
