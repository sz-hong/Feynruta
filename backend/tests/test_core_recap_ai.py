"""G01 W5-16：AI 改寫的回顧接線（SPEC-PROTOCOL「AI 改寫的回顧」；SPEC-AI §7 G10、§8.6）。真的 Server、FakeAI。

規則回顧送到本人之後，房鎖外 build_request → produce → Hub.on_recap_result；採用時只送本人 EXP_RECAP。"""
from __future__ import annotations

import json

import pytest

from backend.ai import recap as ai_recap
from backend.tests.flow_harness import FlowServer, Oracle, land, play_encounter

NAMES = ("amy01", "ben01")


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**kw):
        kw.setdefault("port_cards", True)
        s = FlowServer(tmp_path / f"recap{len(made)}.db", **kw)
        made.append(s)
        return s
    yield build
    for s in reversed(made):                 # 後建的先關：FlowServer.close 還原的是建它之前的 new_seed
        s.close()


def fake(srv):
    return srv.hub.ai.backend if srv.hub.ai is not None else None


def recap_calls(srv):
    b = fake(srv)
    return [d for k, d in b.calls if k == "exp_recap"] if b is not None else []


def idle(srv):
    """等背景的 exp_recap 全部結束（不經房鎖）。"""
    for _ in range(400):
        if not getattr(srv.hub, "_recap_tasks", set()):
            break
        srv.tick()
    srv.tick()
    for u in srv.users.values():
        u.barrier()


def played(srv, n=1):
    """登島並留下本人本趟可回顧的事件。只有實驗的結算事件（predicted／variant…）進 events_mem；
    這裡直接放兩筆（一項成功、一項修正），規則回顧怎麼挑事實由 lab-engine 的測試驗。"""
    o = Oracle(srv)
    users = [srv.user(name) for name in NAMES[:n]]
    land(srv, users)
    for u in users:
        srv.call(_seed, srv, u.name)
    return o, users


async def _seed(srv, user):
    room = srv.hub.lobby.room_of(user)
    async with srv.hub._room_lock(room):
        p = room.game.players[user]
        for k, (verb, verdict, point) in enumerate((("predicted", "ok", "p2"), ("predicted", "wrong", "p1"),
                                                     ("variant", "ok", "p1"))):   # W5-19：修正要先有答錯
            p.events_mem.append({"verb": verb, "verdict": verdict, "concept_id": "solar-altitude", "point_id": point,
                                 "event_id": f"{p.visit_id}:{verb}:{k}"})


async def _unseed(srv, user):
    """離島前拿掉種下的事件（它們不是完整的事件列，不能進學習報告）。"""
    room = srv.hub.lobby.room_of(user)
    async with srv.hub._room_lock(room):
        p = room.game.players[user]
        keep = [e for e in p.events_mem if ":predicted:" not in e["event_id"] and ":variant:" not in e["event_id"]]
        p.events_mem.clear()
        p.events_mem.extend(keep)


def leave(srv, u):
    srv.call(_unseed, srv, u.name)
    u.ok("LEAVE_ROOM", {})


def recaps(u, since=0):
    return [f["payload"] for f in u.frames[since:] if f.get("type") == "EXP_RECAP"]


def test_normal_ai_recap_reaches_only_the_owner_and_sticks(make):
    srv = make()
    o, (amy,) = played(srv)
    ben = srv.user("ben01")                                         # 在港口，不同房
    log = amy.ok("EXP_LOG", {})
    assert log["recap"]["source"] == "rule" and log["recap"]["facts"], log["recap"]
    idle(srv)
    got = recaps(amy)
    assert len(got) == 1 and got[0]["recap"]["source"] == "ai", got
    assert got[0]["visit_id"] == o.player("amy01").visit_id
    assert [f["fact_id"] for f in got[0]["recap"]["facts"]] == [f["fact_id"] for f in log["recap"]["facts"]]
    assert recaps(ben) == []
    again = amy.ok("EXP_LOG", {})
    assert again["recap"] == got[0]["recap"]                       # 重複 EXP_LOG：採用後的版本
    assert len(recap_calls(srv)) == 1                               # 每趟最多 1 次
    data = recap_calls(srv)[0]
    assert "amy01" not in json.dumps(data, ensure_ascii=False)       # 不送帳號
    fid = got[0]["recap"]["facts"][0]["fact_id"]
    amy.disconnect()                                                 # 重連：EXP_LOG 仍是採用後的版本
    amy.connect()
    amy.barrier()
    assert amy.ok("EXP_LOG", {})["recap"] == got[0]["recap"]
    leave(srv, amy)
    save = srv.call(srv.hub.db.get_expedition_save, "amy01", "jh-science-seasons")
    assert fid in save["eai_v1"]["port"]["recap_used"]               # p.eai 的改動進了存檔
    rows = srv.rows("SELECT type, payload_json FROM events WHERE type IN ('AI_RESULT','AI_FALLBACK')")
    assert any('"exp_recap"' in p and '"adopted": true' in p for _, p in rows), rows


def test_flag_off_is_identical_to_today(make):
    srv = make(port_cards=False)
    _, (amy,) = played(srv)
    assert "recap" not in amy.ok("EXP_LOG", {})
    idle(srv)
    assert recap_calls(srv) == [] and recaps(amy) == []
    assert "exp_recap" not in srv.hub.ai.timeouts                    # 旗標關不註冊


def test_timeout_keeps_the_rule_recap_and_counts_retries(make):
    srv = make()
    _, (amy,) = played(srv)
    fake(srv).fail_times = 99
    log = amy.ok("EXP_LOG", {})
    idle(srv)
    assert recaps(amy) == [] and len(recap_calls(srv)) == 3          # 3 次嘗試
    assert amy.ok("EXP_LOG", {})["recap"] == log["recap"]
    assert srv.hub.stats.reject_reason.get("timeout")


def test_private_call_cap_per_visit_stops_retries(make):
    srv = make(exp_private_calls_per_visit=2)
    _, (amy,) = played(srv)
    fake(srv).fail_times = 99
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 2 and srv.hub.stats.reject_reason.get("budget_visit")


def test_player_budget_counts_each_attempt(make):
    from backend.security import AIBudget
    srv = make()
    _, (amy,) = played(srv)
    srv.hub.ai_budget = AIBudget(1, 0)                               # 本人每小時 1 次（登島的迷霧題不算進來）
    fake(srv).fail_times = 99
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 1 and srv.hub.stats.reject_reason.get("budget_user")


@pytest.mark.parametrize("bad", [
    {"fact_id": "f9", "template_id": "recap.success.1", "slots": {"point": "pt1"}},
    {"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "自由文字"}},
    {"fact_id": "f1", "template_id": "recap.success.1", "slots": {"point": "pt1"}, "extra": 1},
])
def test_invalid_output_keeps_the_rule_recap(make, bad):
    srv = make()
    _, (amy,) = played(srv)
    fake(srv).responses["exp_recap"] = bad
    log = amy.ok("EXP_LOG", {})
    idle(srv)
    assert recaps(amy) == [] and amy.ok("EXP_LOG", {})["recap"] == log["recap"]


def test_leaving_during_the_call_discards_it(make):
    srv = make()
    _, (amy,) = played(srv)
    fake(srv).delay = 0.3
    amy.ok("EXP_LOG", {})
    leave(srv, amy)
    idle(srv)
    assert recaps(amy) == [] and len(recap_calls(srv)) == 1


def test_two_players_at_once_each_get_their_own(make):
    srv = make()
    o, (amy, ben) = played(srv, 2)
    la, lb = amy.ok("EXP_LOG", {}), ben.ok("EXP_LOG", {})
    idle(srv)
    ra, rb = recaps(amy), recaps(ben)
    assert len(ra) == 1 and len(rb) == 1
    assert {f["fact_id"] for f in ra[0]["recap"]["facts"]} == {f["fact_id"] for f in la["recap"]["facts"]}
    assert {f["fact_id"] for f in rb[0]["recap"]["facts"]} == {f["fact_id"] for f in lb["recap"]["facts"]}
    assert not {f["fact_id"] for f in ra[0]["recap"]["facts"]} & {f["fact_id"] for f in rb[0]["recap"]["facts"]}


def test_the_ai_is_never_awaited_under_the_room_lock(make):
    srv = make()
    _, (amy,) = played(srv)
    held = []

    def out(data):
        room = srv.hub.lobby.room_of("amy01")
        held.append(room._lock.locked())
        return ai_recap.fake_output(data)
    fake(srv).responses["exp_recap"] = out
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert held == [False] and len(recaps(amy)) == 1


def test_no_facts_means_no_call(make):
    srv = make()
    amy = srv.user("amy01")
    land(srv, [amy])
    assert amy.ok("EXP_LOG", {})["recap"]["facts"] == []
    idle(srv)
    assert recap_calls(srv) == []


def test_control_group_is_never_called(make, tmp_path):
    reg = tmp_path / "teams.json"
    reg.write_text(json.dumps({"teams": [{"team_key": "T01", "members": ["amy01"], "dialogue_arm": "template"}]}),
                   encoding="utf-8")
    srv = make(trial_teams_path=str(reg))
    _, (amy,) = played(srv)
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert recap_calls(srv) == [] and recaps(amy) == []


def test_clear_push_also_triggers_once(make):
    srv = make()
    o, (amy,) = played(srv)
    g = o.game("amy01")
    srv.call(_clear, srv, g, "amy01")
    idle(srv)
    assert len(recaps(amy)) == 1
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 1                               # 之後的 EXP_LOG 不再呼叫


async def _clear(srv, g, user):
    room = srv.hub.lobby.room_of(user)
    async with srv.hub._room_lock(room):
        await srv.hub.dispatch(room, g._clear(g.players[user]))


def test_a_result_for_an_earlier_visit_is_dropped(make):
    srv = make()
    o, (amy,) = played(srv)
    first = o.player("amy01").visit_id
    fake(srv).delay = 0.3
    amy.ok("EXP_LOG", {})
    leave(srv, amy)
    land(srv, [amy])                                                 # 下一趟（新的 visit_id）
    assert o.player("amy01").visit_id != first
    idle(srv)
    assert recaps(amy) == [] and len(recap_calls(srv)) == 1


def test_p0_schema_list_is_unchanged_with_the_flag_on(make):
    from backend.ai import schemas
    srv = make()
    assert srv.hub.ai.timeouts["exp_recap"] == ai_recap.TIMEOUT_S
    assert "exp_recap" not in schemas.SCHEMAS                       # AC-AI-09


# ====================================================================== W5-16 追加（g01-w5e）

def _play_lab(srv, o, amy):
    """真的玩：打倒第一、二區關主 → 第三區的影子實驗（預測對 → 轉到正午 → 證據）→ 離開實驗。不種事件。"""
    from backend.tests.flow_05c import lab_snapshot
    from backend.tests.flow_harness import EV_OK, LAB_ENC, PREDICT_OK, to_lab_zone, walk_to
    to_lab_zone(srv, o, [amy])
    walk_to(amy, LAB_ENC)
    lab_id = amy.ok("EXP_INTERACT", {"encounter_id": LAB_ENC, "path": "group_lab"})["lab"]["lab_id"]
    amy.lab_ok("start", lab_id)
    amy.lab_ok("predict", lab_id, choice_id=PREDICT_OK, level=2)
    rev = lab_snapshot(amy, lab_id)["controls"]["sun"]["rev"]
    for v in ("a45", "a60"):
        rev = amy.lab_ok("move", lab_id, control_id="sun", value_id=v, rev=rev)["lab"]["controls"]["sun"]["rev"]
    assert amy.lab_ok("evidence", lab_id, item_id="sa-p2-ev", choice_ids=EV_OK)["private"]["stage"] == "done"
    amy.lab_ok("leave", lab_id)
    amy.barrier()


def test_real_lab_play_to_settlement_feeds_the_ai_recap(make):
    """事實來自真的玩到結算（沒有種事件）：EXP_LOG（規則）→ EXP_RECAP（只本人）→ 離島 → 存檔有 recap_used。"""
    srv = make()
    o = Oracle(srv)
    amy = srv.user("amy01")
    land(srv, [amy])
    _play_lab(srv, o, amy)
    verbs = {e["verb"] for e in o.player("amy01").events_mem}
    assert {"predicted", "provided_evidence"} <= verbs, verbs
    log = amy.ok("EXP_LOG", {})
    assert log["recap"]["source"] == "rule" and log["recap"]["facts"], log["recap"]
    assert [f["kind"] for f in log["recap"]["facts"]] == ["success"], log["recap"]   # W5-19：全對沒有「修正」
    assert all("修正" not in f["text"] for f in log["recap"]["facts"])
    idle(srv)
    got = recaps(amy)
    assert len(got) == 1 and got[0]["recap"]["source"] == "ai", got
    assert [f["fact_id"] for f in got[0]["recap"]["facts"]] == [f["fact_id"] for f in log["recap"]["facts"]]
    assert amy.ok("EXP_LOG", {})["recap"] == got[0]["recap"]
    adopted = [f["fact_id"] for f in got[0]["recap"]["facts"]]
    amy.ok("LEAVE_ROOM", {})
    save = srv.call(srv.hub.db.get_expedition_save, "amy01", "jh-science-seasons")
    assert set(save["eai_v1"]["port"]["recap_used"]) & set(adopted), save["eai_v1"]["port"]
    assert len(recap_calls(srv)) == 1


def test_log_opened_before_any_lab_does_not_freeze_an_empty_recap(make):
    """W5-18（取代「空回顧凍結整趟」的釘選）：登島後先開紀錄 → 空回顧，不凍結、不呼叫 AI；
    真的玩完實驗再開紀錄 → 有本人事實 → 觸發一次 exp_recap → EXP_RECAP 只送本人。"""
    srv = make()
    o = Oracle(srv)
    amy = srv.user("amy01")
    land(srv, [amy])
    assert amy.ok("EXP_LOG", {})["recap"] == {"facts": [], "source": "rule"}
    idle(srv)
    assert recap_calls(srv) == []
    _play_lab(srv, o, amy)
    log = amy.ok("EXP_LOG", {})["recap"]
    assert log["source"] == "rule" and log["facts"], log
    assert {f["fact_id"] for f in log["facts"]} <= {e["event_id"] for e in o.player("amy01").events_mem}
    idle(srv)
    got = recaps(amy)
    assert len(recap_calls(srv)) == 1 and len(got) == 1 and got[0]["recap"]["source"] == "ai", got
    assert [f["fact_id"] for f in got[0]["recap"]["facts"]] == [f["fact_id"] for f in log["facts"]]
    amy.ok("LEAVE_ROOM", {})


def test_site_budget_exhausted_stops_the_recap(make):
    """全站額度（ai_global_hour）用完：第二位玩家的回顧不呼叫，記 budget_global；第一位照常。"""
    from backend.security import AIBudget
    srv = make()
    _, (amy, ben) = played(srv, 2)
    srv.hub.ai_budget = AIBudget(0, 1)                               # 全站每小時 1 次、不限個人
    amy.ok("EXP_LOG", {})
    idle(srv)
    ben.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 1 and len(recaps(amy)) == 1 and recaps(ben) == []
    assert srv.hub.stats.reject_reason.get("budget_global") == 1
    rows = srv.rows("SELECT payload_json FROM events WHERE type = 'AI_FALLBACK'")
    assert any('"budget_global"' in p and '"exp_recap"' in p for (p,) in rows), rows


def test_site_budget_exhausted_mid_retry_gives_up(make):
    from backend.security import AIBudget
    srv = make()
    _, (amy,) = played(srv)
    srv.hub.ai_budget = AIBudget(0, 2)
    fake(srv).fail_times = 99
    amy.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 2 and srv.hub.stats.reject_reason.get("budget_global") == 1


@pytest.mark.parametrize("limits", [
    pytest.param({"ai_concurrency": 1}, id="ai_concurrency"),
    pytest.param({"ai_room_pending_max": 1}, id="ai_room_pending_max"),
])
def test_recap_respects_ai_concurrency_and_room_pending(make, limits):
    """回顧算進 ai_concurrency 與 ai_room_pending_max（進行中）。滿了不排隊：queue_full，規則回顧不換。"""
    srv = make(**limits)
    _, (amy, ben) = played(srv, 2)
    idle(srv)
    before = srv.hub.stats.reject_reason.get("queue_full", 0)        # 登島的迷霧題在 room_pending 1 時可能已被擋
    fake(srv).delay = 0.3
    amy.ok("EXP_LOG", {})
    assert srv.hub.ai_queue_depth()[0] == 1                          # 進行中的回顧算進 AI 佇列的進行中
    ben.ok("EXP_LOG", {})
    idle(srv)
    assert len(recap_calls(srv)) == 1 and len(recaps(amy)) == 1 and recaps(ben) == []
    assert srv.hub.stats.reject_reason.get("queue_full", 0) - before == 1


def test_a_request_queued_behind_a_recap_starts_when_it_ends(make):
    """ai_concurrency 1：回顧進行中時，隊友的村民講解（verify_repair）排隊；回顧結束才開始，不卡住。"""
    from backend.tests.flow_harness import play_villager
    srv = make(ai_concurrency=1)
    o, (amy, ben) = played(srv, 2)
    idle(srv)
    b = fake(srv)
    recap_running = []

    def verify(data):
        from backend.ai.fake import default_output
        recap_running.append(len(srv.hub._recap_tasks))
        return default_output("verify_repair", data)
    b.responses["verify_repair"] = verify
    b.delay = 0.3
    amy.ok("EXP_LOG", {})
    assert srv.hub.ai_queue_depth()[0] == 1
    vil = next(e["encounter_id"] for e in ben.world["encounters"] if e["kind"] == "villager" and e.get("zone") == 0)
    play_villager(srv, o, ben, vil)
    idle(srv)
    assert len(recaps(amy)) == 1
    assert recap_running == [0], recap_running                      # 等回顧結束才開始（沒有同時兩個）
    assert srv.hub.ai_queue_depth() == (0, 0)
