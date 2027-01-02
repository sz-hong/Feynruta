"""W3 修正輪（lab-engine）：離島佇列與事件 flush 的截止時間（DEFECT-3）、同一次觸發處理多個離島（DEFECT-4）。

SPEC-EXP-SYNC §8：next_deadline 回傳穩定的截止時間；Hub 先讀一次 now，再比 deadline <= now。
pending 的 flush／離島用「排入時」記下的單調時間，不在 next_deadline 裡讀時鐘（否則真時鐘下永遠略晚於 now）。
SPEC-EXP-LAB P09、L15、SYNC §11.3：多人在同一次觸發裡離島，依序折疊成一個 plan：每位成員恰好一筆結算、
組不會卡在 operate，交易失敗重試與 Conflict 重新規劃都不重複寫。
"""
from __future__ import annotations

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box, FakeTx

PREDICT_OK = "inside"


class TickingClock:
    """每次讀取前進 1e-7 秒（模擬真的單調時鐘；DEFECT-3 就是這樣被抓到的）。"""

    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        self.t += 1e-7
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def _ticking(b: Box) -> TickingClock:
    clk = TickingClock(b.clock.t)
    b.clock = clk
    b.g.clock = clk
    return clk


def _hub_fire(b: Box, max_fires: int = 10) -> int:
    """照 Hub 的 _fire_room：一次觸發先讀一次 now，deadline <= now 才呼叫 on_timer(now)。回傳觸發次數。"""
    fires = 0
    for _ in range(max_fires):
        now = b.g.clock()
        nd = b.g.next_deadline()
        if nd is None or nd > now:
            return fires
        fires += 1
        for it in b.g.on_timer(now):
            if isinstance(it, LabPlan):
                b.run(it)
            else:
                b.deliver([it])
    raise AssertionError("next_deadline stays due after on_timer")


def _three_in_operate(users=("amy", "ben", "cal", "dee")):
    """amy、ben、cal 一組（dee 在島上不在組內）；cal 鎖定，窗口到期 amy、ben 轉 observing → operate。"""
    b = Box(users)
    b.interact("amy", "group_lab")
    lab_id = b.lab_id("amy")
    for u in ("ben", "cal"):
        b.clock.advance(1)
        b.lab(u, "join", lab_id=lab_id)
    b.lab("amy", "start")
    b.lab("cal", "predict", choice_id=PREDICT_OK, level=2)
    b.tick(31)
    assert b.g.labs[lab_id].phase == "operate"
    return b, lab_id


def _settled(b: Box, user: str) -> list[str]:
    return [r["verb"] for r in b.events() if r["username"] == user and r["verb"] in ("predicted", "skipped")]


# ---------------------------------------------------------------- DEFECT-3：穩定的截止時間


def test_sync_8_pending_flush_deadline_is_the_queue_stamp_not_a_fresh_clock_read():
    """SYNC §8、§1 寫入時機：離島（沒有實驗）留下待寫事件；時鐘前進後 next_deadline 不變、且 <= 之後讀的 now。"""
    b = Box(("amy", "ben"))
    t0 = b.clock.t
    b.deliver(b.g.remove_player("amy"))
    nd1 = b.g.next_deadline()
    b.clock.advance(0.5)
    nd2 = b.g.next_deadline()
    assert nd1 == nd2 == t0
    assert nd2 <= b.clock.t


def test_sync_8_ticking_clock_departure_flushes_in_one_fire_without_spinning():
    """SYNC §8（DEFECT-3）：時鐘每次讀取都前進；Hub 先讀 now 再問 next_deadline，仍判定到期，
    一次觸發就寫入 visit_ended，之後 next_deadline 回到 None。"""
    b = Box(("amy", "ben"))
    _ticking(b)
    b.deliver(b.g.remove_player("amy"))
    fires = _hub_fire(b)
    assert fires == 1
    assert [r for r in b.events("visit_ended") if r["username"] == "amy"]
    assert b.g.next_deadline() is None


def test_sync_8_buffered_event_deadline_is_stable_and_cleared_after_flush():
    """SYNC §8：一般的緩衝事件（_buffer_event）同樣用排入時的時間；flush 之後不再有 pending 截止時間。"""
    b = Box(("amy",))
    clk = _ticking(b)
    b.g._buffer_event(b.p("amy"), "encounter_entered", encounter_id=b.enc_id, path="solo_lab", resume=False)
    nd1 = b.g.next_deadline()
    clk.advance(3)
    assert b.g.next_deadline() == nd1
    assert _hub_fire(b) == 1
    assert b.g.next_deadline() is None
    # 新的待寫事件重新記時間（不是沿用舊的）
    b.g._buffer_event(b.p("amy"), "encounter_entered", encounter_id=b.enc_id, path="solo_lab", resume=False)
    assert b.g.next_deadline() > nd1


def test_sync_8_failed_flush_keeps_the_original_stamp_for_the_retry():
    """ADR-0001 §5.3：交易失敗（writes 後不 apply）→ 記憶體不變，pending 的截止時間仍是最早排入的時間。"""
    b = Box(("amy", "ben"))
    t0 = b.clock.t
    b.deliver(b.g.remove_player("amy"))
    b.clock.advance(1)
    for it in b.g.on_timer(b.clock.t):
        if isinstance(it, LabPlan):
            it.writes(FakeTx())                               # 交易失敗：不 apply
    assert b.g.next_deadline() == t0
    b.tick(0)
    assert b.g.next_deadline() is None
    assert len([r for r in b.events("visit_ended") if r["username"] == "amy"]) == 1


def test_sync_8_giveup_clears_the_pending_stamp():
    """ADR-0001 §5.4：放棄後不再回到 next_deadline。"""
    b = Box(("amy", "ben"))
    b.deliver(b.g.remove_player("amy"))
    b.g.on_timer_giveup(b.clock.t)
    assert b.g.next_deadline() is None


# ---------------------------------------------------------------- DEFECT-4：同一次觸發的多個離島


def test_ac_lab_p09_l15_three_departures_in_one_firing_close_and_settle_once():
    """LAB P09、L15、SYNC §11.3（DEFECT-4）：amy、ben、cal 都離島後才觸發一次 → 組關閉、
    每位成員恰好一筆結算（cal 的鎖定首答 predicted、觀察者 skipped，與逐一離島的結果相同）、佇列清空、不再有到期的截止時間。"""
    b, lab_id = _three_in_operate()
    for u in ("amy", "ben", "cal"):
        b.deliver(b.g.remove_player(u))
    assert b.g._lab_queue == [("remove", "amy"), ("remove", "ben"), ("remove", "cal")]
    b.clock.advance(1)
    b.tick(0)
    assert lab_id not in b.g.labs
    assert _settled(b, "cal") == ["predicted"]
    assert _settled(b, "amy") == ["skipped"] and _settled(b, "ben") == ["skipped"]   # 觀察者：與逐一離島相同
    assert b.g._lab_queue == []
    assert b.g.next_deadline() is None
    for u in ("amy", "ben", "cal"):
        assert len([r for r in b.events("visit_ended") if r["username"] == u]) == 1


def test_ac_lab_p09_l15_batched_departures_fold_sequentially_two_of_three():
    """L15：同一次觸發兩人離島（amy、cal）→ 組仍開著、只剩 ben；cal 轉 departed、首答尚未結算；
    之後 ben 離島 → 關組，cal 恰好一筆 predicted。"""
    b, lab_id = _three_in_operate()
    for u in ("amy", "cal"):
        b.deliver(b.g.remove_player(u))
    b.tick(0)
    lab = b.g.labs[lab_id]
    assert lab.members == ["ben"] and lab.phase == "operate"
    assert "cal" in lab.departed
    assert _settled(b, "cal") == []
    b.deliver(b.g.remove_player("ben"))
    b.tick(0)
    assert lab_id not in b.g.labs
    assert _settled(b, "cal") == ["predicted"]


def test_ac_lab_l15_batched_departures_idempotent_on_failed_tx_and_replan():
    """ADR-0001 §5.3、SYNC §2.6（Conflict 重新規劃）：第一次規劃的交易失敗（只跑 writes、不 apply）、
    再呼叫 on_timer(now) 重新規劃 → 結果與一次成功相同：一筆 predicted、組關閉、無重複 event_id。"""
    b, lab_id = _three_in_operate()
    for u in ("amy", "ben", "cal"):
        b.deliver(b.g.remove_player(u))
    now = b.clock.t
    first = [it for it in b.g.on_timer(now) if isinstance(it, LabPlan)]
    assert first
    for it in first:
        it.writes(FakeTx())                                   # 失敗：記憶體不變
    assert lab_id in b.g.labs and len(b.g._lab_queue) == 3
    for it in b.g.on_timer(now):                              # Conflict → 重新規劃（同一個 now）
        if isinstance(it, LabPlan):
            b.run(it)
        else:
            b.deliver([it])
    assert lab_id not in b.g.labs
    assert {u: _settled(b, u) for u in ("amy", "ben", "cal")} == \
        {"amy": ["skipped"], "ben": ["skipped"], "cal": ["predicted"]}
    assert b.g.next_deadline() is None
    b.tick(5)                                                 # 重試沒有東西可做
    assert len(b.events("predicted") + b.events("skipped")) == 3


def test_ac_lab_l15_ticking_clock_batched_departures_settle_in_one_hub_fire():
    """DEFECT-3 + DEFECT-4：真時鐘下三人離島後，Hub 式的單次觸發就關組結算，不空轉。"""
    b, lab_id = _three_in_operate()
    _ticking(b)
    for u in ("amy", "ben", "cal"):
        b.deliver(b.g.remove_player(u))
    assert _hub_fire(b) == 1
    assert lab_id not in b.g.labs
    assert _settled(b, "cal") == ["predicted"]
