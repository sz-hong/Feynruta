"""G11 PM 決策（docs/plans/w4-rulings.md §8 PM-17、PM-18）在 ADR-0002 之上的補充，全部用假裝置：

- PM-18 語音輸入與角色朗讀是兩個獨立開關，預設皆關；四種組合各自的行為；只開朗讀不建麥克風、不用轉寫器；
  收音時暫停朗讀；權限中斷（收音中撤回）；修訂後取消；重送。
- PM-17 逾時、換題、離開後才到的轉寫結果不得進入新回合。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from client.tests.test_lab_app import FakeWs, on_island
from client.voice.controller import VoiceController
from client.voice.fakes import FakeMic, FakeSpeaker, FakeTranscriber
from client.voice import session as _session

SAID = "影子在中午最短，因為太陽最高。"
TRANSCRIBE_TIMEOUT_S = getattr(_session, "TRANSCRIBE_TIMEOUT_S", 10.0)   # PM-17：放開到預覽 p90 ≤ 3 秒；超過這個就當逾時
TALK = {"encounter_id": "z0-villager-1", "stage": "retell"}


class Later:
    """轉寫在背景：結果由測試決定何時回來（模擬慢的轉寫）。"""

    def __init__(self) -> None:
        self.jobs: list = []

    def __call__(self, job, done) -> None:
        self.jobs.append((job, done))

    def finish_all(self) -> None:
        jobs, self.jobs = self.jobs, []
        for job, done in jobs:
            done(job())


def build(qtbot, stt_ok=True, tts_ok=True, runner=None):
    from client.app import MainWindow

    w = MainWindow(load_page=False)
    qtbot.addWidget(w)
    w.ws = FakeWs()
    w.state.user = "alice"
    clk = {"t": 100.0}
    made: list = []
    mic = FakeMic(chunks=[b"\x11\x22" * 800] * 50)
    stt = FakeTranscriber(SAID, available=stt_ok)
    spk = FakeSpeaker(zh_tw=tts_ok)
    runner = runner or (lambda job, done: done(job()))
    w.voice = VoiceController(w, mic_factory=lambda: made.append(1) or mic, transcriber=stt,
                              speaker_factory=lambda: spk, clock=lambda: clk["t"], run=runner)
    on_island(w)
    return SimpleNamespace(w=w, v=w.voice, mic=mic, stt=stt, spk=spk, clk=clk, made=made, runner=runner)


def talks(w):
    return [p for t, p, _ in w.ws.sent if t == "EXP_TALK"]


def last_voice(w):
    return [e for e in w.bridge.sent if e["kind"] == "voice"][-1]


def speak(r, seconds=1.0):
    r.v.press()
    r.v.tick()
    r.clk["t"] += seconds
    r.v.tick()
    r.v.release()


# ---------------------------------------------------------------- PM-18：四種開關組合
@pytest.mark.parametrize("voice_on,read_on", [(False, False), (True, False), (False, True), (True, True)])
def test_pm18_four_switch_combinations_are_independent(qtbot, voice_on, read_on):
    r = build(qtbot)
    r.v.push()
    ev0 = last_voice(r.w)
    assert ev0["on"] is False and ev0["read_aloud"] is False            # 預設皆關
    r.v.enable(voice_on)
    r.v.set_read_aloud(read_on)
    ev = last_voice(r.w)
    assert (ev["on"], ev["read_aloud"]) == (voice_on, read_on)          # 互不牽動
    r.v.say("村民：為什麼呢？")
    assert r.spk.said == (["村民：為什麼呢？"] if read_on else [])
    speak(r)
    if voice_on:
        assert r.mic.opens == 1 and r.v.session.state == "preview" and len(r.stt.calls) == 1
    else:
        assert r.made == [] and r.mic.opens == 0 and r.stt.calls == [] and r.v.session.state == "idle"
    r.v.set_read_aloud(False)
    assert last_voice(r.w)["on"] == voice_on                            # 關朗讀不關語音輸入
    r.v.set_read_aloud(read_on)
    r.v.enable(False)
    assert last_voice(r.w)["read_aloud"] == read_on                     # 關語音輸入不關朗讀


def test_pm18_read_aloud_alone_needs_no_model_and_no_mic(qtbot):
    r = build(qtbot, stt_ok=False)
    r.v.set_read_aloud(True)
    r.v.enable(True)                                                    # 沒有轉寫器：開不了，也不影響朗讀
    r.v.press()
    r.v.say("村民：謝謝你！")
    ev = last_voice(r.w)
    assert ev["caps"] == {"stt": False, "tts": True} and ev["read_aloud"] is True and ev["on"] is False
    assert r.spk.said == ["村民：謝謝你！"] and r.made == [] and r.stt.calls == []


def test_pm18_read_aloud_pauses_while_recording(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    r.v.set_read_aloud(True)
    r.v.say("第一句")
    stops = r.spk.stops
    r.v.press()
    assert r.spk.stops == stops + 1                                     # 開始收音：正在念的停下
    r.v.say("收音時來的句子")
    r.clk["t"] += 1
    r.v.tick()
    assert r.spk.said == ["第一句"]                                     # 收音中不念
    r.v.release()
    r.v.say("放開之後")
    assert r.spk.said == ["第一句", "放開之後"] and r.v.read_aloud is True


# ---------------------------------------------------------------- PM-17：逾時、換題、離開後的舊結果
def test_pm17_transcript_after_timeout_is_dropped(qtbot):
    r = build(qtbot, runner=Later())
    r.v.enable(True)
    speak(r)
    assert r.v.session.state == "transcribing"
    r.clk["t"] += TRANSCRIBE_TIMEOUT_S + 0.1
    r.v.tick()
    ev = last_voice(r.w)
    assert r.v.session.state == "idle" and ev["error"] == "timeout" and "打字" in ev["error_text"]
    r.runner.finish_all()                                               # 慢的結果才回來
    assert r.v.session.state == "idle" and r.v.session.text == "" and last_voice(r.w)["state"] == "idle"
    assert r.v.confirm("EXP_TALK", {**TALK, "text": SAID}) and talks(r.w) == []


@pytest.mark.parametrize("stage", ["transcribing", "preview"])
def test_pm17_new_question_drops_old_transcript(qtbot, stage):
    r = build(qtbot, runner=Later())
    r.v.enable(True)
    r.v.set_turn("z0-villager-1:question:1")
    speak(r)
    if stage == "preview":
        r.runner.finish_all()
        assert r.v.session.state == "preview"
    r.v.set_turn("z0-villager-1:talk:2")                                # 換題
    r.runner.finish_all()
    assert r.v.session.state == "cancelled" and r.v.session.text == ""
    assert r.v.confirm("EXP_TALK", {**TALK, "text": SAID}) and talks(r.w) == []


def test_pm17_same_question_rerender_keeps_preview(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    r.v.set_turn("k1")
    speak(r)
    r.v.set_turn("k1")                                                  # 同一題重畫
    assert r.v.session.state == "preview"


def test_pm17_leaving_drops_pending_transcript(qtbot):
    r = build(qtbot, runner=Later())
    r.v.enable(True)
    speak(r)
    r.w.send("EXP_LEAVE_ENCOUNTER", {})
    r.runner.finish_all()
    assert r.v.session.state == "cancelled" and r.v.confirm("EXP_TALK", {**TALK, "text": SAID}) and talks(r.w) == []


# ---------------------------------------------------------------- PM-18：權限中斷、修訂取消、重送
def test_pm18_permission_withdrawn_mid_recording(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    r.v.press()
    r.v.tick()
    assert r.v.buffered() > 0
    r.mic.revoked = True                                                # 系統設定裡撤回麥克風權限
    r.clk["t"] += 0.5
    r.v.tick()
    ev = last_voice(r.w)
    assert r.v.session.state == "idle" and ev["error"] == "denied" and "打字" in ev["error_text"]
    assert not r.mic.is_open and r.mic.closes == 1 and r.v.buffered() == 0 and r.stt.calls == []
    r.v.release()
    assert r.stt.calls == [] and talks(r.w) == []


def test_pm18_edit_then_cancel_sends_nothing_and_next_try_is_fresh(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    speak(r)
    r.v.session.edit("我改過的句子")
    r.v.cancel("user")
    assert r.v.session.state == "cancelled" and talks(r.w) == []
    assert r.v.confirm("EXP_TALK", {**TALK, "text": "我改過的句子"}) and talks(r.w) == []
    speak(r)
    assert r.v.session.state == "preview" and r.v.session.text == SAID   # 新的一次不帶舊的修訂


def test_pm18_resend_after_sent_needs_a_new_recording(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    speak(r)
    assert r.v.confirm("EXP_TALK", {**TALK, "text": SAID}) is None
    assert r.v.confirm("EXP_TALK", {**TALK, "text": SAID}) and len(talks(r.w)) == 1   # 重按送出：不重複
    speak(r)
    assert r.v.confirm("EXP_TALK", {**TALK, "text": "第二次說的"}) is None
    assert [p["text"] for p in talks(r.w)] == [SAID, "第二次說的"]


def test_pm18_resend_after_refused_confirm_sends_once(qtbot):
    r = build(qtbot)
    r.v.enable(True)
    speak(r)
    assert r.v.confirm("EXP_TALK", {**TALK, "text": ""})                # 空白：同鍵入的檢查擋下，預覽留著
    assert r.v.session.state == "preview" and talks(r.w) == []
    assert r.v.confirm("EXP_TALK", {**TALK, "text": "修好了再送"}) is None
    assert r.v.confirm("EXP_TALK", {**TALK, "text": "修好了再送"})
    assert [p["text"] for p in talks(r.w)] == ["修好了再送"]
