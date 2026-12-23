"""tools/loadtest.py instruments used to separate client-side delay from server delay (W5 drift study).

SYNC §11.3 measures RTT at the client, so a busy client event loop inflates every RTT. The loop-lag probe
records how late each 50 ms tick wakes; the run reports its p95 per minute next to the RTT series.
"""
from __future__ import annotations

import asyncio
import time

from tools import loadtest


async def test_loop_lag_probe_records_a_blocked_loop():
    st = loadtest.LabStats()
    st.t0, st.warmup = time.perf_counter(), 0.0
    stop = time.perf_counter() + 0.6
    task = asyncio.create_task(loadtest.loop_lag_probe(st, stop, interval=0.05))
    await asyncio.sleep(0.15)
    time.sleep(0.2)                                       # block the loop on purpose
    await task
    lags = [d for _, d in st.loop_lag]
    assert lags and max(lags) >= 0.15
    assert sorted(lags)[len(lags) // 2] < 0.05            # most ticks are on time


async def test_loop_lag_probe_only_counts_after_warmup():
    st = loadtest.LabStats()
    st.t0, st.warmup = time.perf_counter(), 10.0
    await loadtest.loop_lag_probe(st, time.perf_counter() + 0.2, interval=0.05)
    assert st.loop_lag == []


# ------------------------------------------------------------------ --w4-traffic（W4 P1-A 動作的負載覆蓋）
# protocol EAI P1-A：EXP_LAB action continue_solo／role_yield／draft（text）／draft_view（user）；EXP_GUIDE
# follow／hidden／muted／help；I-12：實驗完成 result.followup 以 EXP_TALK stage=followup 作答（choice_id／text／skip）。

import pytest  # noqa: E402

from backend.tests.test_flow_loadtest_cli import FakeLabClient, _args  # noqa: E402


def test_w4_traffic_flag_defaults_off():
    assert _args().w4_traffic is False
    assert _args("--w4-traffic").w4_traffic is True


def _room(st, *clients):
    args = loadtest.build_parser().parse_args(["--scenario", "lab"])
    cs = list(clients) + [FakeLabClient(f"x{i}", st) for i in range(4 - len(clients))]
    return loadtest.Room(0, cs, st, args, seam=None)


@pytest.mark.parametrize("pick,fu,want", [
    (0.9, {"modality": "choice", "choices": [{"choice_id": "c1", "text": "t"}, {"choice_id": "c2", "text": "u"}]},
     "choice_id"),
    (0.9, {"modality": "text"}, "text"),
    (0.0, {"modality": "text"}, "skip"),
])
def test_followup_answer_uses_the_card_modality(monkeypatch, pick, fu, want):
    st = loadtest.LabStats(w4=True)
    c = FakeLabClient("a", st)
    monkeypatch.setattr(loadtest.random, "choice", lambda seq: seq[-1] if pick < 0.5 else seq[0])
    asyncio.run(_room(st, c)._followup(c, fu))
    p = c.sent[-1]
    assert p["encounter_id"] == loadtest.LAB_ENC and p["stage"] == "followup"
    assert want in p and not ({"choice_id", "text", "skip"} - {want}) & set(p)
    assert sum(st.w4_sent.values()) == 1


def test_no_followup_card_sends_nothing():
    st = loadtest.LabStats(w4=True)
    c = FakeLabClient("a", st)
    asyncio.run(_room(st, c)._followup(c, None))
    assert c.sent == [] and st.w4_sent == {}


def test_solo_copy_turns_to_noon_then_evidence_then_leaves(monkeypatch):
    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)
    st = loadtest.LabStats(w4=True)
    c = FakeLabClient("a", st)
    solo = {"lab_id": "S", "controls": {"sun": {"holder": "a", "rev": 3}}}
    asyncio.run(_room(st, c)._solo_copy(c, solo))
    acts = [(p.get("lab_id"), p.get("action"), p.get("value_id")) for p in c.sent if p.get("action")]
    assert ("S", "move", loadtest.NOON) in acts
    assert acts[-1][:2] == ("S", "leave")
    assert any(a == "evidence" for _, a, _ in acts)
    assert acts.index(("S", "move", loadtest.NOON)) < [a for _, a, _ in acts].index("evidence")


def _operate(monkeypatch, w4: bool):
    monkeypatch.setattr(loadtest.random, "random", lambda: 0.0)

    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(loadtest.asyncio, "sleep", no_sleep)
    st = loadtest.LabStats(faults=False, w4=w4)
    a, b = FakeLabClient("a", st), FakeLabClient("b", st)
    a.labs["L"] = {"lab_id": "L", "controls": {"sun": {"holder": "a", "rev": 0, "value_id": "a15"}}}
    room = _room(st, a, b)
    asyncio.run(room._operate(a, b, "L"))
    return st, [p.get("action") for p in a.sent]


def test_role_yield_then_take_back_before_moves(monkeypatch):
    st, acts = _operate(monkeypatch, w4=True)
    assert acts[:2] == ["role_yield", "take"]
    assert acts[-1] == "move"
    assert st.w4_sent.get("role_yield") == 1


def test_without_w4_traffic_no_p1a_action_is_sent(monkeypatch):
    st, acts = _operate(monkeypatch, w4=False)
    assert not set(acts) & set(("role_yield", "continue_solo", "draft", "draft_view"))
    assert st.w4_sent == {}


def test_summary_reports_w4_coverage():
    st = loadtest.LabStats(w4=True)
    st.w4_count("draft")
    st.w4_count("draft")
    assert st.w4_sent == {"draft": 2}


class _ErrClient(FakeLabClient):
    alive = True                                               # 連線在（_probe 只對在線連線送）

    async def req(self, t, payload, kind=None, timeout=30):
        self.sent.append(payload)
        return {"type": "ERROR", "payload": {"code": "INVALID_MESSAGE", "message": "no such item left"}}


def test_help_without_hint_card_is_expected_not_an_error():
    """w4-companion §3「作答前求助」：沒有提示卷時照現行回錯誤（lab_hint：INVALID_MESSAGE no such item left）。
    負載用戶的提示卷會用完：這是規格內的回覆，記在覆蓋率裡，不算錯誤；其他錯誤照記。"""
    st = loadtest.LabStats(w4=True)
    c = _ErrClient("a", st)
    room = _room(st, c)
    asyncio.run(room._probe(c, "EXP_GUIDE", {"action": "help"}, expect=("INVALID_MESSAGE",)))
    assert st.errors == {}
    assert st.w4_sent == {"EXP_GUIDE:INVALID_MESSAGE (expected)": 1}
    asyncio.run(room._probe(c, "EXP_GUIDE", {"action": "follow"}))
    assert st.errors == {"EXP_GUIDE:INVALID_MESSAGE": 1}


def test_w4_traffic_alternates_fresh_so_follow_ups_occur():
    """X-1（game.ask_slot）：探針優先於學徒追問；探針每人只出一次（eai.probes_seen），而 fresh 會清掉它。
    每輪都 fresh 時每次完成實驗都先出探針，追問永遠不出現（W5 drift 觀察：約 1300 次實驗 0 次追問）。
    --w4-traffic：每間房第一輪 fresh，之後隔輪沿用存檔（probes_seen 保留 → 完成時改出追問）；預設照舊每輪 fresh。"""
    st = loadtest.LabStats(w4=True)
    room = _room(st, FakeLabClient("a", st))
    seq = []
    for _ in range(4):
        seq.append(room.fresh_for_round())
        room.rounds += 1
    assert seq == [True, False, True, False]
    off = _room(loadtest.LabStats(w4=False), FakeLabClient("b", st))
    assert {off.fresh_for_round() for off.rounds in range(4)} == {True}
