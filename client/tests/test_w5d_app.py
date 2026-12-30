"""W5-16：AI 改寫的回顧 EXP_RECAP（protocol「AI 改寫的回顧（exp_recap，W5-16，P1）」，G01 g01-w5d a88c702）。
Client 傳遞層：只在島上轉給畫面；先過白名單再以 shared ExpRecapPayload 嚴格驗證；一趟只收第一則（重複、別趟一律不轉）；
離島後遲到的不轉；畫面重新載入不重播（之後同一趟的 EXP_LOG 會回採用後的版本）。"""
from __future__ import annotations

import pytest

from client.rules import port as P
from client.tests.test_lab_app import FakeWs, on_island  # noqa: F401
from client.tests.test_w5_app import exp_events, win  # noqa: F401
from shared import protocol as SP

AI = {"visit_id": "v_amy_1", "recap": {"facts": [{"fact_id": "ev:v1:12", "kind": "success", "text": "你自己量了兩次影子，找到中午最短。"},
                                                 {"fact_id": "ev:v1:15", "text": "你把先後改對了。"}], "source": "ai"}}


def msg(payload):
    return {"type": P.RECAP_AI, "payload": payload}


def test_w5_16_name_is_the_shared_one():
    assert P.RECAP_AI == "EXP_RECAP" and P.RECAP_AI in SP.SERVER_TYPES and P.RECAP_AI in SP.PRIVATE_ONLY_TYPES


def test_w5_16_ai_recap_forwarded_on_island_and_extra_fields_dropped(win):
    on_island(win)
    extra = {**AI, "user": "bob", "score": 3,
             "recap": {**AI["recap"], "model": "x", "facts": [{**AI["recap"]["facts"][0], "reason": "secret"}, AI["recap"]["facts"][1]]}}
    win._on_message(msg(extra))
    assert exp_events(win, P.RECAP_AI) == [AI]
    win.push_all()                                         # 一次性訊息：重新載入不重播
    assert len(exp_events(win, P.RECAP_AI)) == 1


@pytest.mark.parametrize("bad", [
    {**AI, "recap": {**AI["recap"], "source": "rule"}},                       # EXP_RECAP 只帶 AI 版
    {**AI, "visit_id": "bad id!"},
    {**AI, "recap": {"facts": [{"fact_id": "f1", "text": "長" * 201}], "source": "ai"}},
    {**AI, "recap": {"facts": [{"fact_id": "f1", "text": "x"}] * 4, "source": "ai"}},
    {"recap": AI["recap"]}, {"visit_id": "v_amy_1"}, None, "x"])
def test_w5_16_malformed_ignored(win, bad):
    on_island(win)
    win._on_message(msg(bad))
    assert exp_events(win, P.RECAP_AI) == []


def test_w5_16_duplicate_or_other_visit_in_the_same_stay_ignored(win):
    on_island(win)
    win._on_message(msg(AI))
    win._on_message(msg(AI))                                                   # 重複
    win._on_message(msg({**AI, "visit_id": "v_amy_0"}))                         # 別趟
    assert exp_events(win, P.RECAP_AI) == [AI]


def test_w5_16_late_after_leaving_ignored_and_next_visit_accepts_its_own(win):
    on_island(win)
    win._leave_room()
    win._on_message(msg(AI))                                                   # 已離島：遲到
    assert exp_events(win, P.RECAP_AI) == []
    on_island(win)                                                             # 下一趟
    nxt = {**AI, "visit_id": "v_amy_2"}
    win._on_message(msg(nxt))
    assert exp_events(win, P.RECAP_AI) == [nxt]
