"""W5 G08 Client 傳遞層（docs/plans/w5-g08-contract.md §G；specs/protocol.md「EAI W5（G08）」）。

Server 訊息以 shared.protocol.server_message／result 建立（模型驗證），送出的 payload 經 FakeWs 以 client_message 驗證。
- 本人欄位白名單、選方式時不洩題（G.2「先選再看題」）、隊友只看得到答了沒。
- EXP_BOSS_MODE 送出前檢查；組句答案送出前檢查（同 check_compose_answer）。
- 重新載入：倒數只會往下走（G.1「都不重新計時」）；選定後還原題面；作答後、戰鬥結束後不還原。
- G11：確認的語音講解帶 input_mode "voice"；鍵入不帶（預設 text）。
- 回顧重播被限流：溫和提示，不是錯誤。
"""
from __future__ import annotations

import pytest

from client.tests.test_lab_app import FakeWs, on_island  # noqa: F401
from client.tests.test_w5_app import exp_events, sent, win  # noqa: F401
from shared.protocol import error, ErrorCode, result, server_message

pytest.importorskip("PySide6")

BOSS = "z0-boss"
ENC = {"encounter_id": BOSS, "kind": "boss", "name": "巨蟹守衛", "zone": 0, "question": None, "line": "來吧！", "boss_name": "巨蟹守衛"}
BATTLE = {"hp": 6, "hp_max": 6, "round": 1, "max_rounds": 8,
          "members": [{"user": "alice", "alive": True, "answered": False}, {"user": "bob", "alive": True, "answered": True}],
          "waiting": ["alice"], "last": [], "last_damage": 0}
OFFER = {"round": 1, "options": ["free", "compose"], "can_skip": True, "left_s": 30}
FREE_Q = {"type": "talk", "prompt": "用自己的話說說看", "concept_id": "c1"}
COMPOSE_Q = {"qtype": "talk", "mode": "compose", "point_id": "p1", "point_name": "季節成因", "prompt": "排出因果",
             "evidence": [{"evidence_id": "e1", "text": "地軸傾斜"}, {"evidence_id": "e2", "text": "太陽高度角變大"},
                          {"evidence_id": "e3", "text": "月亮繞地球"}], "slots": 2}
REASON = {"reason_key": "weak_point", "point_id": "p1"}


def battle_msg(**owner):
    return server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": ENC, "battle": BATTLE, **owner})


def battles(w):
    return exp_events(w, "EXP_BATTLE")


@pytest.fixture
def isle(win):
    on_island(win)
    clk = {"t": 1000.0}
    win.clock = lambda: clk["t"]
    win.clk = clk
    return win


def offered(w, **kw):
    w._on_message(battle_msg(mode_offer={**OFFER, **kw}))


# ---------------------------------------------------------------- 白名單、不洩題
def test_g08_offer_forwarded_and_question_hidden(isle):
    offered(isle)
    ev = battles(isle)[-1]
    assert ev["mode_offer"] == OFFER and "next_question" not in ev and "pick_reason" not in ev
    assert ev["encounter"]["question"] is None


def test_g08_offer_extra_fields_and_pick_reason_dropped(isle):
    raw = {"type": "EXP_BATTLE", "req_id": None, "payload": {
        "encounter_id": BOSS, "encounter": {**ENC, "question": FREE_Q}, "pick_reason": REASON,
        "battle": {**BATTLE, "members": [{"user": "bob", "alive": True, "answered": True, "mode": "compose", "my_mode": "compose"}],
                   "modes": {"bob": "compose"}},
        "mode_offer": {**OFFER, "point_name": "季節成因", "concept_id": "c1"}}}
    isle._on_message(raw)
    ev = battles(isle)[-1]
    assert ev["mode_offer"] == OFFER and "pick_reason" not in ev and ev["encounter"]["question"] is None
    assert ev["battle"]["members"] == [{"user": "bob", "alive": True, "answered": True}] and "modes" not in ev["battle"]


def test_g08_public_last_round_never_says_who_skipped(isle):
    """§G「隊友只看得到答了沒」：舊版逐人公布的 last 也不留未作答原因或作答方式。"""
    isle._on_message({"type": "EXP_BATTLE", "req_id": None, "payload": {"encounter_id": BOSS, "battle": {**BATTLE, "last": [
        {"user": "bob", "verdict": None, "level": None, "damage": 0, "unanswered": "skipped", "mode": "skip"}]}}})
    assert battles(isle)[-1]["battle"]["last"] == [{"user": "bob", "verdict": None, "level": None, "damage": 0}]


def test_g08_inconsistent_owner_fields_dropped(isle):
    isle._on_message({"type": "EXP_BATTLE", "req_id": None, "payload": {
        "encounter_id": BOSS, "battle": BATTLE, "mode_offer": OFFER, "next_question": FREE_Q}})
    ev = battles(isle)[-1]
    assert not any(k in ev for k in ("mode_offer", "my_mode", "next_question", "unanswered"))


def test_g08_compose_question_whitelisted(isle):
    leak = {**COMPOSE_Q, "answers": [["e1", "e2"]], "source": "課本",
            "evidence": [{**COMPOSE_Q["evidence"][0], "distractor_reason": "x"}, *COMPOSE_Q["evidence"][1:]]}
    isle._on_message({"type": "EXP_BATTLE", "req_id": None, "payload": {
        "encounter_id": BOSS, "battle": BATTLE, "my_mode": "compose", "next_question": leak}})
    assert battles(isle)[-1]["next_question"] == COMPOSE_Q


def test_g08_owner_fields_in_exp_result_are_whitelisted(isle):
    isle._on_message({"type": "EXP_RESULT", "req_id": None, "payload": {
        "encounter_id": BOSS, "verdict": "ok", "battle": BATTLE, "pick_reason": REASON, "mode_offer": {**OFFER, "round": 2}}})
    ev = exp_events(isle, "EXP_RESULT")[-1]
    assert ev["mode_offer"]["round"] == 2 and "pick_reason" not in ev


# ---------------------------------------------------------------- EXP_BOSS_MODE
def test_g08_boss_mode_checked_before_sending(isle):
    offered(isle, options=["free"], can_skip=False)
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 2, "mode": "free"})        # 不是這一回合
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "compose"})     # 不在 options
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "skip"})        # 不能跳過
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": "z1-boss", "round": 1, "mode": "ready"})
    assert sent(isle, "EXP_BOSS_MODE") == []
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "ready"}) is None
    assert sent(isle, "EXP_BOSS_MODE") == [{"encounter_id": BOSS, "round": 1, "mode": "ready"}]


def test_g08_boss_mode_without_offer_is_refused(isle):
    assert isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "ready"})
    assert sent(isle, "EXP_BOSS_MODE") == []


def answer_reply(w, payload):
    cb = w.ws.sent[-1][2]
    cb(payload)


def test_g08_choose_compose_reply_whitelisted_and_answer_checked(isle):
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "compose"})
    answer_reply(isle, result(1, {"my_mode": "compose", "next_question": COMPOSE_Q}))
    rep = [e for e in isle.bridge.sent if e["kind"] == "reply" and e["action"] == "EXP_BOSS_MODE"][-1]
    assert rep["ok"] and rep["payload"] == {"my_mode": "compose", "next_question": COMPOSE_Q}
    base = {"encounter_id": BOSS, "level": 2}
    for bad in (["e1"], ["e1", "e1"], ["e1", "zz"], "e1 e2"):
        assert isle.send("EXP_ANSWER", {**base, "answer": bad}), bad
    assert sent(isle, "EXP_ANSWER") == []
    assert isle.send("EXP_ANSWER", {**base, "answer": ["e2", "e1"]}) is None
    assert sent(isle, "EXP_ANSWER")[-1]["answer"] == ["e2", "e1"]


@pytest.mark.parametrize("code", [ErrorCode.ALREADY_SUBMITTED, ErrorCode.WRONG_STEP])
def test_g08_settled_round_is_a_neutral_notice(isle, code):
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "free"})
    answer_reply(isle, error(1, code, "x"))
    toasts = [e for e in isle.bridge.sent if e["kind"] == "toast"]
    assert toasts and toasts[-1]["level"] == "info" and "錯" not in toasts[-1]["text"]


@pytest.mark.parametrize("code", [ErrorCode.ALREADY_SUBMITTED, ErrorCode.WRONG_STEP])
def test_g08_automatic_ready_refused_never_toasts(isle, code):
    """審查第 7 項：重新載入後自動送的 ready 被拒（已選、已過）→ 不出任何提示；ready 不是玩家的動作。"""
    offered(isle)
    before = len([e for e in isle.bridge.sent if e["kind"] == "toast"])
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "ready"})
    answer_reply(isle, error(1, code, "x"))
    assert [e for e in isle.bridge.sent if e["kind"] == "toast"][before:] == []
    reply = [e for e in isle.bridge.sent if e["kind"] == "reply"][-1]
    assert reply["action"] == "EXP_BOSS_MODE" and reply["ok"] is False


# ---------------------------------------------------------------- 重新載入
def restored(w):
    before = len(battles(w))
    w.push_all()
    return battles(w)[before:]


def test_g08_reload_restores_offer_with_countdown_never_restarted(isle):
    offered(isle)
    isle.clk["t"] += 12.4
    r = restored(isle)
    assert len(r) == 1 and r[0]["mode_offer"]["left_s"] == 18 and r[0]["encounter"]["encounter_id"] == BOSS
    isle.clk["t"] += 100
    assert restored(isle)[0]["mode_offer"]["left_s"] == 0


def test_g08_reload_keeps_null_countdown_null(isle):
    offered(isle, left_s=None)
    isle.clk["t"] += 9
    assert restored(isle)[0]["mode_offer"]["left_s"] is None


def test_g08_ready_reply_updates_the_countdown(isle):
    offered(isle, left_s=None)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "ready"})
    answer_reply(isle, result(1, {"mode_offer": {**OFFER, "left_s": 30}}))
    isle.clk["t"] += 5
    assert restored(isle)[0]["mode_offer"]["left_s"] == 25


def test_g08_reload_after_choosing_restores_the_question(isle):
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "compose"})
    answer_reply(isle, result(1, {"my_mode": "compose", "next_question": COMPOSE_Q}))
    r = restored(isle)[0]
    assert r["my_mode"] == "compose" and r["next_question"] == COMPOSE_Q and "mode_offer" not in r


def test_g08_reload_after_skip_shows_unanswered(isle):
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "skip"})
    answer_reply(isle, result(1, {"my_mode": "skip", "unanswered": {"round": 1, "reason": "skipped"}}))
    r = restored(isle)[0]
    assert r["my_mode"] == "skip" and r["unanswered"] == {"round": 1, "reason": "skipped"}


def test_g08_no_restore_after_answering_or_when_battle_ends(isle):
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "free"})
    answer_reply(isle, result(1, {"my_mode": "free", "next_question": FREE_Q}))
    isle.send("EXP_ANSWER", {"encounter_id": BOSS, "level": 1, "answer": "地軸傾斜讓太陽高度角改變"})
    answer_reply(isle, result(2, {"pending": True}))
    assert restored(isle) == []
    offered(isle, round=2)
    isle._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "battle": {**BATTLE, "retreat": True}}))
    assert restored(isle) == []


def test_g08_reload_on_next_round_offer_keeps_the_encounter(isle):
    """實機 4 人：作答後，下一回合的 mode_offer 由結算的 EXP_BATTLE 帶來（沒有 encounter）；
    重新載入仍要回到選方式（卡片要有遭遇資料才能開）。"""
    offered(isle)
    isle.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "compose"})
    answer_reply(isle, result(1, {"my_mode": "compose", "next_question": COMPOSE_Q}))
    isle.send("EXP_ANSWER", {"encounter_id": BOSS, "level": 2, "answer": ["e1", "e2"]})
    answer_reply(isle, result(2, {"result": {"encounter_id": BOSS, "verdict": "ok", "lights": 2, "hp_loss": 0, "charm_used": False,
                                             "correction": "c", "source": "s", "reward": None, "completed": False, "battle": BATTLE}}))
    assert restored(isle) == []
    isle._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "battle": {**BATTLE, "round": 2},
                                                   "mode_offer": {**OFFER, "round": 2}}))
    r = restored(isle)
    assert len(r) == 1 and r[0]["mode_offer"]["round"] == 2 and r[0]["encounter"]["encounter_id"] == BOSS
    assert r[0]["encounter"]["question"] is None


def test_g08_no_restore_after_leaving_or_flags_off(isle):
    offered(isle)
    isle.send("EXP_LEAVE_ENCOUNTER", {})
    assert restored(isle) == []
    isle._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "encounter": {**ENC, "question": FREE_Q},
                                                   "battle": BATTLE, "start": True}))
    assert restored(isle) == []                          # 旗標關（沒有本人欄位）：照舊，不還原


# ---------------------------------------------------------------- G11 input_mode、回顧限流
def test_g11_confirmed_voice_carries_input_mode_and_typed_does_not(isle):
    from client.voice.controller import VoiceController
    from client.voice.fakes import FakeMic, FakeSpeaker, FakeTranscriber
    v = VoiceController(isle, mic_factory=lambda: FakeMic(chunks=[b"\x01\x02" * 800] * 5),
                        transcriber=FakeTranscriber("影子中午最短"), speaker_factory=FakeSpeaker,
                        run=lambda job, done: done(job()))
    isle.voice = v
    v._caps = {"stt": True, "tts": True}
    v.enable(True)
    v.press(); v.tick(); v.release()
    assert v.confirm("EXP_TALK", {"encounter_id": "z0-villager-1", "stage": "retell", "text": "影子中午最短"}) is None
    isle.send("EXP_TALK", {"encounter_id": "z0-villager-1", "stage": "retell", "text": "打字的"})
    talks = sent(isle, "EXP_TALK")
    assert talks[0]["input_mode"] == "voice" and "input_mode" not in talks[1]


def test_g11_voice_never_marks_a_compose_answer():
    from client.voice.controller import VoiceController
    assert "input_mode" not in VoiceController.mark_voice("EXP_ANSWER", {"answer": ["e1", "e2"]})


def test_replay_rate_limited_is_a_gentle_info_toast(win):
    from client.app import RATE_SLOW_TEXT
    win.rest.replay = lambda sid, cb: cb(429, {"code": "RATE_LIMITED", "message": "too many requests, retry after 3s"})
    win._replay(7)
    t = [e for e in win.bridge.sent if e["kind"] == "toast"][-1]
    assert t == {"kind": "toast", "text": RATE_SLOW_TEXT, "level": "info"}


# ---------------------------------------------------------------- PR #82／G04：組句結果的 compose_reveal
from shared.protocol import ComposeReveal                       # 測試資料由共用模型建出（不手寫形狀）
REVEAL = ComposeReveal.model_validate(
    {"order": [{"evidence_id": "e1", "text": "地軸傾斜", "source": "課本第 3 章"},
               {"evidence_id": "e2", "text": "太陽高度角變大", "source": "課本第 3 章"}],
     "matched": False, "one_of_several": True,
     "difference": {"kind": "distractor", "slot": 1, "evidence_id": "e3", "expected_id": "e2", "reason": "月亮和季節無關。"}}).model_dump()


def compose_answered(w, reveal, **extra):
    offered(w)
    w.send("EXP_BOSS_MODE", {"encounter_id": BOSS, "round": 1, "mode": "compose"})
    answer_reply(w, result(1, {"my_mode": "compose", "next_question": COMPOSE_Q}))
    w.send("EXP_ANSWER", {"encounter_id": BOSS, "level": 2, "answer": ["e1", "e3"]})
    answer_reply(w, result(2, {"result": {"encounter_id": BOSS, "verdict": "partial", "lights": 1, "hp_loss": 0, "charm_used": False,
                                          "correction": "c", "source": "s", "reward": None, "completed": False, "battle": BATTLE,
                                          "compose_reveal": reveal, **extra}}))
    return [e for e in w.bridge.sent if e["kind"] == "reply"][-1]["payload"]["result"]


def test_compose_reveal_kept_only_in_the_answer_result(isle):
    r = compose_answered(isle, REVEAL)
    assert r["compose_reveal"] == REVEAL
    isle._on_message(server_message("EXP_BATTLE", {"encounter_id": BOSS, "battle": BATTLE, "compose_reveal": REVEAL,
                                                   "mode_offer": {**OFFER, "round": 2}}))
    assert "compose_reveal" not in battles(isle)[-1]                 # 只給答題的人、只在作答的 RESULT


@pytest.mark.parametrize("bad", [
    {**REVEAL, "matched": True},                                                       # 對上了卻有不同之處
    {**REVEAL, "difference": None},                                                    # 沒對上卻沒有不同之處
    {**REVEAL, "difference": {**REVEAL["difference"], "expected_id": "e1"}},           # 和 order 那一格不一致
    {**REVEAL, "difference": {**REVEAL["difference"], "kind": "guess"}},
    {**REVEAL, "order": []},
    "e1",
    {**REVEAL, "order": [{**REVEAL["order"][0], "source": None}, REVEAL["order"][1]]},   # 共用模型：每張卡都要有出處
    {**REVEAL, "difference": {**REVEAL["difference"], "reason": "長" * 81}},             # 共用模型：理由最多 80 字
    {**REVEAL, "order": [{**REVEAL["order"][0], "text": "字" * 201}, REVEAL["order"][1]]},
])
def test_compose_reveal_inconsistent_is_dropped(isle, bad):
    r = compose_answered(isle, bad)
    assert "compose_reveal" not in r


def test_compose_reveal_drops_unknown_card_fields(isle):
    order = [{**REVEAL["order"][0], "is_key": True}, REVEAL["order"][1]]
    r = compose_answered(isle, {**REVEAL, "order": order, "extra": 1})
    assert r["compose_reveal"] == REVEAL                             # 多出來的欄位一律拿掉（同模型白名單）


def test_g08_cached_countdown_not_replaced_by_a_later_null_left_s(isle):
    """實機 2 人：已知的倒數之後又來一份 left_s null 的同回合副本 → 快取照舊往下算（G.1 倒數只往下走）。"""
    offered(isle, left_s=30)
    isle.clk["t"] += 4
    offered(isle, left_s=None)
    isle.clk["t"] += 2
    assert restored(isle)[0]["mode_offer"]["left_s"] == 24
