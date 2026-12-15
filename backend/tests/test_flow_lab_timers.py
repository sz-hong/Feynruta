"""W3 P0 驗收：擴充房的截止時間 task 在「像正式環境一樣會前進的時鐘」下的行為（SPEC-EXP-SYNC §8）。

FakeClock 在兩次 advance 之間時間不動，所以 `lab_next_deadline()` 回傳的「現在」（`self.clock()`）與 `_fire_room`
先取的 `now` 相等；正式環境的 `time.monotonic()` 每次呼叫都會往前，兩者永遠差一點點。這裡用「每次呼叫多 1e-7 秒」
的時鐘重現（仍然可重複：只依呼叫次數）。在壓測（docs/security/eai-p0-review.md 負載節）看到的卡住組與遺漏結算
都對到這兩個缺陷。"""
from __future__ import annotations

import itertools

import pytest

from backend.tests.flow_harness import LAB_ENC, PREDICT_OK, FlowServer, Oracle, land, to_lab_zone, walk_to


@pytest.fixture
def srv(tmp_path):
    s = FlowServer(tmp_path / "flow.db")
    yield s
    s.close()


def _ticking(srv) -> dict:
    """mono_clock 每次呼叫都比上一次大（像 time.monotonic）；並計算 _fire_room 被呼叫幾次。必須在建立遊戲（登島）之前呼叫。"""
    clock, n, calls = srv.clock, itertools.count(), {"fire": 0}
    srv.hub.mono_clock = lambda: clock.t + next(n) * 1e-7
    orig = srv.hub._fire_room

    async def fire(room):
        calls["fire"] += 1
        return await orig(room)
    srv.hub._fire_room = fire
    return calls


def _three_in_operate(srv):
    """amy、ben、cal 一組（dee 在島上但不在組內）；cal 鎖定，amy、ben 窗口到期轉 observing → operate。"""
    o = Oracle(srv)
    users = [srv.user(n) for n in ("amy01", "ben02", "cal03", "dee04")]
    land(srv, users)
    to_lab_zone(srv, o, users)
    amy, ben, cal, dee = users
    for u in (amy, ben, cal):
        walk_to(u, LAB_ENC)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    ben.lab_ok("join", lab_id)
    cal.lab_ok("join", lab_id)
    amy.lab_ok("start", lab_id)
    cal.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    srv.advance(31)                                                    # lab_predict_window_s = 30
    game = srv.game_of("dee04")
    assert game.labs[lab_id].phase == "operate"
    return (amy, ben, cal, dee), lab_id, game


def _settlements(srv, user):
    return srv.rows("SELECT verb FROM expedition_evidence WHERE username = ? AND verb IN ('predicted', 'skipped') "
                    "AND item_id = 'sa-p2-flagpole'", user)


@pytest.mark.xfail(strict=True, reason="DEFECT-3: lab_next_deadline() returns a moving clock() for _lab_queue/_flush_due, "
                                       "_fire_room compares it to an earlier now -> room timer spins (~1e5 fires/s "
                                       "with time.monotonic) and never flushes (lab-engine lab.py:1513 + backend-core "
                                       "main.py:716; SYNC §8, §1 寫入時機)")
def test_island_departure_flushes_events_without_spinning(srv):
    """SPEC-EXP-SYNC §8：截止時間到了就在房鎖內處理一次；§1：離島的 visit_ended 在離島後寫入證據表。
    一人離開擴充房（沒有任何實驗）後 2 秒內：visit_ended 已寫入，截止時間 task 只觸發少數幾次（不空轉）。"""
    calls = _ticking(srv)
    amy, ben = srv.user("amy01"), srv.user("ben02")
    land(srv, [amy, ben])
    game = srv.game_of("amy01")
    amy.req("LEAVE_ROOM", {})
    f0 = calls["fire"]
    srv.advance(2)
    fires = calls["fire"] - f0
    assert srv.rows("SELECT 1 FROM expedition_evidence WHERE username = 'amy01' AND verb = 'visit_ended'"), \
        f"visit_ended not flushed (flush_due={game._flush_due}, fires={fires})"
    assert fires <= 10, f"room timer fired {fires} times in 2 s"


@pytest.mark.xfail(strict=True, reason="DEFECT-3: queued lab departures (_lab_queue) are not processed until an unrelated "
                                       "deadline (operate + lab_noon_any_s) comes due; L15 close/settle is late "
                                       "(lab-engine + backend-core; LAB L15/P09, SYNC §8)")
def test_last_member_leaving_island_closes_and_settles_promptly(srv):
    """SPEC-EXP-LAB L15（最後一位組員離組 → 關閉，已鎖者照 §2.3 結算）、P09；SYNC §8。
    三位組員都 LEAVE_ROOM 後 2 秒內：組已關閉、cal 的已鎖首答有一筆 predicted。"""
    _ticking(srv)
    (amy, ben, cal, _dee), lab_id, game = _three_in_operate(srv)
    for u in (amy, ben, cal):
        u.req("LEAVE_ROOM", {})
    srv.advance(2)
    assert lab_id not in game.labs or game.labs[lab_id].phase == "closed", game._lab_queue
    assert _settlements(srv, "cal03") == [("predicted",)]


@pytest.mark.xfail(strict=True, reason="DEFECT-4: lab_on_timer builds one plan per queued departure from the same "
                                       "pre-state; applied in sequence they lose each other's removals -> group stuck "
                                       "in operate with departed members, locked first answer never settled "
                                       "(lab-engine lab.py:1527-1576; LAB P09/L15, SYNC §11.3 遺漏結算 0)")
def test_departures_handled_in_one_timer_firing_still_settle(srv):
    """SPEC-EXP-LAB P09／L15、SPEC-EXP-SYNC §11.3「遺漏結算 0」。截止時間 task 晚到（忙碌、房鎖競爭，或 DEFECT-3）時，
    三筆離島在同一次 on_timer 處理：組仍須關閉，cal 的已鎖首答仍須結算一次（predicted 1 筆）。"""
    (amy, ben, cal, _dee), lab_id, game = _three_in_operate(srv)
    hub = srv.hub
    schedule = hub._schedule_room_timer
    hub._schedule_room_timer = lambda room: None                       # 模擬截止時間 task 晚到
    try:
        for u in (amy, ben, cal):
            u.req("LEAVE_ROOM", {})
        assert [k for k, _ in game._lab_queue] == ["remove"] * 3
    finally:
        hub._schedule_room_timer = schedule
    room = srv.room_of("dee04")

    async def rearm():
        schedule(room)
    srv.call(rearm)
    srv.advance(61)
    lab = game.labs.get(lab_id)
    assert lab is None or lab.phase == "closed", (lab.phase, lab.members, lab.departed)
    assert _settlements(srv, "cal03") == [("predicted",)]
