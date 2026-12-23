"""W4 步驟 4：EXP_GUIDE／EXP_IDLE 狀態機處理（w4-rulings I-4、lab G-8；protocol「Hub 路由與限次」）與
`reload_player`（I-5）。"""
from __future__ import annotations

import pytest

from backend.game.plan import LabPlan
from backend.tests.test_lab_kit import Box
from shared.protocol import EmptyPayload, ErrorCode, ExpGuidePayload, ExpGuideResult, ExpIdleResult, ProtocolError


def _call(b, user, mtype, pl):
    res = b.g.handle(user, mtype, pl)
    if isinstance(res, LabPlan):
        return b.run(res)
    reply, outs = res
    b.deliver(outs)
    return reply


def test_i4_guide_modes_are_saved_and_result_validates():
    """I-4：EXP_GUIDE follow／hidden／muted 改本人學徒模式（存檔）；RESULT 通過 ExpGuideResult。"""
    b = Box(("amy",))
    r = _call(b, "amy", "EXP_GUIDE", ExpGuidePayload(action="muted"))
    ExpGuideResult.model_validate(r)
    assert r["guide"]["mode"] == "muted" and r["guide"]["line"] is None
    assert b.p("amy").eai["companion"]["mode"] == "muted"
    r2 = _call(b, "amy", "EXP_GUIDE", ExpGuidePayload(action="follow"))
    assert r2["guide"]["mode"] == "follow" and r2["guide"]["turn_id"] > r["guide"]["turn_id"]


def test_i4_guide_help_while_predicting_spends_a_scroll_like_the_hint():
    """X-5、H-7：預測中向學徒求助＝提示卷（扣卷、hint_used；學徒未可示範時 hint_source 缺省）；RESULT 帶台詞。"""
    b = Box(("amy",))
    b.p("amy").items["hint"] = 2
    b.interact("amy", "solo_lab")
    n = 2
    r = _call(b, "amy", "EXP_GUIDE", ExpGuidePayload(action="help"))
    ExpGuideResult.model_validate(r)
    assert b.p("amy").items["hint"] == n - 1 and r["guide"]["line"]["text"]
    assert [e["verb"] for e in b.events("hint_used")] == ["hint_used"]


def test_g8_idle_gives_one_landmark_per_zone_per_visit_and_rejects_busy_players():
    """lab G-8：作答中／實驗中 → WRONG_STEP；同一趟同一區只回一次地標，之後 null；RESULT 通過 ExpIdleResult。"""
    b = Box(("amy",))
    b.interact("amy", "solo_lab")
    with pytest.raises(ProtocolError) as ei:
        _call(b, "amy", "EXP_IDLE", EmptyPayload())
    assert ei.value.code == ErrorCode.WRONG_STEP
    b.leave("amy")
    r = _call(b, "amy", "EXP_IDLE", EmptyPayload())
    ExpIdleResult.model_validate(r)
    assert r["landmark"] and r["landmark"]["zone"] == b.g.world.zone_of_z(b.p("amy").z)
    assert _call(b, "amy", "EXP_IDLE", EmptyPayload()) == {"landmark": None}


def test_i5_reload_player_rebuilds_from_the_committed_save_like_reconnect():
    """I-5：對帳失敗後 Hub 以已提交的存檔重建：存檔欄位以存檔為準、位置與趟次暫態保留；回重連的同一組訊息。"""
    b = Box(("amy",))
    p = b.p("amy")
    st = p.save()
    vid = p.visit_id
    p.lights, p.items["hint"] = 99, 0                      # 記憶體與資料庫分歧
    outs = b.g.reload_player("amy", st)
    q = b.p("amy")
    assert q.lights == st["lights"] and q.items["hint"] == st["items"]["hint"] and q.visit_id == vid
    assert any(b.g.recipients(o) == {"amy"} and o.message["type"] == "EXP_WORLD" for o in outs)


def _visit_started(b, user):
    p = b.p(user)
    return next(e for e in p.event_buf + p.events_mem if e["verb"] == "visit_started")


def test_visit_started_carries_features_and_unknown_entry_source():
    """SPEC-EVENT visit_started：features＝本趟房間開啟的 P1 旗標（去重排序、全關為空陣列）；
    entry_source 不知道時寫 unknown（M4 之前一律 unknown）。G03 coop_trial_metrics 依 features 分列。"""
    b = Box(("amy",))
    e = _visit_started(b, "amy")
    assert e["entry_source"] == "unknown" and e["features"] == []
    c = Box(("zed",))
    c.g.flags.update(lab_roles=True, cross_pack_recall=True)
    c.add("amy")
    assert _visit_started(c, "amy")["features"] == ["cross_pack_recall", "lab_roles"]
